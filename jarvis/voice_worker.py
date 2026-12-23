"""Runs in .venv-voice, on its own: Qwen3-TTS or Maya1. JSON requests on stdin; JSON headers followed by raw 16-bit audio on stdout."""
import functools
import json
import os
import queue
import re
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HF_HOME", os.path.join(ROOT, "data", "hf"))
QWEN = os.path.join(ROOT, "data", "voices", "qwen")  # split into small files: Windows must reserve memory for a whole file at once
MAYA, SNAC = os.path.join(ROOT, "data", "voices", "maya"), "hubertsiuzdak/snac_24khz"
RATE = 24000
wire = sys.stdout.buffer
sys.stdout = sys.stderr  # libraries print; only our own messages may use the wire


def send(head: dict, audio: bytes = b""):
    wire.write(json.dumps(head).encode() + b"\n" + audio)
    wire.flush()


def to_bytes(wave) -> bytes:
    return (wave.float().clamp(-1, 1) * 32767).short().cpu().numpy().tobytes()


class Pace:
    """If the model is slower than speech, hold back just enough audio that playback never runs dry."""

    def __init__(self):
        self.ratio = 1.0  # seconds of work per second of speech, learned as we go

    def head_start(self, expected: float) -> float:
        return max(0.25, expected * (1 - 1 / self.ratio) * 1.1) if self.ratio > 1 else 0.25


def stream(generate, frames, decode, frame_seconds, expected, pace):
    """Run the model in one thread and turn its frames into sound in this one."""
    failure = []

    def work():
        try:
            generate()
        except Exception as e:
            failure.append(e)
        frames.put(None)

    started = time.perf_counter()
    threading.Thread(target=work, daemon=True).start()
    first = 0.0
    have, sent, need, last = [], 0, max(3, round(pace.head_start(expected) / frame_seconds)), False
    while not last:
        item = frames.get()
        last = item is None
        if not last:
            have.append(item)
        if have and (last and len(have) > sent or len(have) - sent >= need):
            raw = decode(have, sent)
            first = first or time.perf_counter() - started
            send({"bytes": len(raw), "rate": RATE}, raw)
            sent, need = len(have), 8
    if failure:
        raise failure[0]
    if have:
        ratio = (time.perf_counter() - started) / (len(have) * frame_seconds)
        pace.ratio = 0.5 * pace.ratio + 0.5 * ratio
        print(f"first sound {first * 1000:.0f} ms, {ratio:.2f} s of work per second of speech", file=sys.stderr, flush=True)


def qwen():
    import torch
    from qwen_tts import Qwen3TTSModel
    model = Qwen3TTSModel.from_pretrained(QWEN, device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa")
    talker, decoder = model.model.talker, model.model.speech_tokenizer.model.decoder
    stop, frames, pace, original = model.model.config.talker_config.codec_eos_token_id, queue.Queue(), Pace(), talker.forward

    @functools.wraps(original)
    def watched(*args, **kwargs):
        out = original(*args, **kwargs)
        codes = out.hidden_states[1]
        if codes is not None and int(codes[0, 0]) != stop:
            frames.put(codes)
        return out

    talker.forward = watched

    @torch.inference_mode()
    def decode(have, sent):
        context = min(sent, 25)
        codes = torch.stack(have[sent - context:], dim=-1).clamp(min=0)
        return to_bytes(decoder(codes)[0, 0, context * decoder.total_upsample:])

    def speak(ask):
        torch.manual_seed(11 if ask["persona"] == "jarvis" else 23)  # the same seed keeps it the same person
        text = ask["text"]
        stream(lambda: model.generate_voice_design(text=text, instruct=ask["design"], language="English", max_new_tokens=400, temperature=0.7,
                                                   subtalker_temperature=0.7), frames, decode, 0.08, len(text) / 15, pace)

    return speak


def maya():
    import torch
    from snac import SNAC as Codec
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    tokenizer = AutoTokenizer.from_pretrained(MAYA)
    model = AutoModelForCausalLM.from_pretrained(MAYA, device_map="cuda:0", dtype=torch.bfloat16, quantization_config=BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16))
    codec, frames, pace = Codec.from_pretrained(SNAC).eval().to("cuda"), queue.Queue(), Pace()
    first_code, last_code, end = 128266, 156937, 128258

    class Tap:  # what transformers calls a streamer
        def __init__(self):
            self.row, self.prompt = [], True

        def put(self, ids):
            if self.prompt:
                self.prompt = False
                return
            for i in ids.flatten().tolist():
                if first_code <= i <= last_code:
                    self.row.append((i - first_code) % 4096)
                    if len(self.row) == 7:
                        frames.put(self.row)
                        self.row = []

        def end(self):
            pass

    @torch.inference_mode()
    def decode(have, sent):
        context = min(sent, 4)
        rows = have[sent - context:]
        layers = [[c for r in rows for c in (r[i] for i in pick)] for pick in ((0,), (1, 4), (2, 3, 5, 6))]
        wave = codec.decode([torch.tensor([layer], device="cuda") for layer in layers])
        return to_bytes(wave[0, 0, context * 2048:])

    def speak(ask):
        torch.manual_seed(11 if ask["persona"] == "jarvis" else 23)
        text = re.sub(r"\[(\w+)\]", r"<\1>", ask["text"])
        ids = [128259, 128000, *tokenizer.encode(f'<description="{ask["design"]}"> {text}', add_special_tokens=False), 128009, 128260, 128261, 128257]
        ids = torch.tensor([ids], device="cuda")
        stream(lambda: model.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=1400, min_new_tokens=28, temperature=0.4, top_p=0.9, repetition_penalty=1.1,
                                      do_sample=True, eos_token_id=end, pad_token_id=end, streamer=Tap()), frames, decode, 2048 / RATE, len(text) / 15, pace)

    return speak


def main():
    try:
        speak = {"qwen": qwen, "maya": maya}[sys.argv[1]]()
    except Exception as e:
        send({"error": f"{type(e).__name__}: {e}"[:300]})
        return
    send({"ready": True})
    for line in sys.stdin:
        try:
            speak(json.loads(line))
            send({"bytes": 0})
        except Exception as e:
            send({"error": f"{type(e).__name__}: {e}"[:300]})


if __name__ == "__main__":
    main()
