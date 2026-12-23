"""Monitor agent: CPU, RAM, disk, GPU, temperatures, network, and threshold alerts."""
import asyncio
import ctypes
import os
import re
import stat
import struct
import time
from collections import Counter

import psutil

from ..plain import plain
from ..bus import ActionError, Agent, Tier, action

WARNINGS = {"memory": r"memory|ram\b|all|every", "drive": r"drive|disk|storage|space|full|all|every", "processor": r"processor|cpu|busy|all|every", "graphics": r"graphics|gpu|hot|all|every",
            "offline": r"offline|network|connection|internet|all|every"}


def gpu_stats() -> dict | None:
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        name = pynvml.nvmlDeviceGetName(h)
        return {"name": name.decode() if isinstance(name, bytes) else name,
                "load": pynvml.nvmlDeviceGetUtilizationRates(h).gpu,
                "memory": round(mem.used / mem.total * 100), "temp": pynvml.nvmlDeviceGetTemperature(h, 0)}
    except Exception:  # no NVIDIA GPU or driver
        return None


def processes() -> list[tuple[int, str, int, float]]:
    """(pid, name, bytes of memory, processor seconds) of everything running, in one call to Windows.
    psutil asks about each process in turn, which takes many seconds when hundreds are running."""
    size = ctypes.c_ulong(1 << 20)
    while True:
        data = ctypes.create_string_buffer(size.value)
        status = ctypes.windll.ntdll.NtQuerySystemInformation(5, data, size, ctypes.byref(size)) & 0xFFFFFFFF
        if status != 0xC0000004:  # the buffer was big enough
            break
        size.value += 1 << 16
    if status:
        raise OSError(f"Windows would not list the processes ({status:#x})")
    out, at = [], 0
    while True:
        step, = struct.unpack_from("<I", data, at)
        user, kernel, length, name = struct.unpack_from("<qqH6xQ", data, at + 40)
        pid, = struct.unpack_from("<Q", data, at + 80)
        memory, = struct.unpack_from("<Q", data, at + 144)
        if pid:  # 0 is the idle time
            out.append((pid, ctypes.wstring_at(name, length // 2) if name else "System", memory, (user + kernel) / 1e7))
        if not step:
            return out
        at += step


def _is_link(path: str) -> bool:
    return bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)  # junctions too, which os.walk would enter


def clear_old(root: str, age: float) -> tuple[int, int]:
    """Delete files under root untouched for that long. Links are never followed; anything in use is left."""
    freed, count, limit, seen = 0, 0, time.time() - age, []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(folder, d))]
        seen += [(os.path.join(folder, d), os.lstat(os.path.join(folder, d)).st_mtime) for d in dirs]
        for name in files:
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
                if max(info.st_mtime, info.st_ctime, info.st_atime) < limit and not _is_link(path):
                    os.unlink(path)
                    freed, count = freed + info.st_size, count + 1
            except OSError:
                continue
    for folder, changed in reversed(seen):
        if changed < limit:
            try:
                os.rmdir(folder)  # only ever succeeds when it is empty
            except OSError:
                pass
    return freed, count


class MonitorAgent(Agent):
    name = "monitor"

    def __init__(self, bus):
        super().__init__(bus)
        self._last_alert: dict[tuple, float] = {}
        about, self.quiet_until = bus.db.get("quiet_warnings", ("", 0.0))  # what they asked not to be warned about
        self.quiet = re.compile(about, re.I) if about else None
        self._net = (time.monotonic(), psutil.net_io_counters())
        psutil.cpu_percent()

    async def start(self):
        self.bus.spawn(self._loop(), guard_exempt=True)  # keeps watching even when halted

    async def _loop(self):
        while True:
            await asyncio.sleep(self.cfg["monitor"]["interval"])
            try:
                stats = await asyncio.to_thread(self.sample)
                self.bus.publish("stats", stats, self.name)
                self.check(stats)
            except Exception as e:
                self.bus.publish("error", {"message": "I had trouble checking the PC just now.", "detail": repr(e)}, self.name)

    def sample(self) -> dict:
        now, io = time.monotonic(), psutil.net_io_counters()
        then, before = self._net
        self._net = (now, io)
        span = max(now - then, 0.001)
        disks = {}
        for part in psutil.disk_partitions():
            if "cdrom" not in part.opts and part.fstype:
                try:
                    disks[part.mountpoint] = psutil.disk_usage(part.mountpoint).percent
                except OSError:
                    pass
        battery = psutil.sensors_battery()
        return {
            "cpu": psutil.cpu_percent(), "ram": psutil.virtual_memory().percent, "disks": disks, "gpu": gpu_stats(),
            "net": {"up_kbs": round((io.bytes_sent - before.bytes_sent) / span / 1024, 1),
                    "down_kbs": round((io.bytes_recv - before.bytes_recv) / span / 1024, 1),
                    "online": any(s.isup for n, s in psutil.net_if_stats().items() if "loopback" not in n.lower())},
            "battery": None if battery is None else {"percent": round(battery.percent), "plugged": battery.power_plugged},
        }

    def check(self, s: dict) -> None:
        m = self.cfg["monitor"]
        readings = [("cpu", s["cpu"], "Your processor is very busy", "It's working at {:.0f} percent."),
                    ("ram", s["ram"], "Memory is running low", "It's {:.0f} percent full. Closing a few programs would help.")]
        for d, v in s["disks"].items():
            drive = plain(d).strip()
            readings.append(("disk", v, f"Your {drive} is nearly full",
                             "It's {:.0f} percent used. Clearing out some files would help."))
        if s["gpu"]:
            readings.append(("gpu_temp", s["gpu"]["temp"], "Your graphics card is running hot",
                             "It's at {:.0f} degrees."))
        for key, value, title, message in readings:
            level = "critical" if value >= m[f"{key}_crit"] else "warning" if value >= m[f"{key}_warn"] else None
            if level and key == "disk" and level == "critical":
                self.alert(level, title, message.format(value).split(" Clearing")[0] + " Want me to find the big files?", (title, level),
                           "find the big files on the " + title.removeprefix("Your ").removesuffix(" is nearly full"), every=12)
            elif level:
                self.alert(level, title, message.format(value), (title, level), every=1 if key == "gpu_temp" else 12)
        if not s["net"]["online"]:
            self.alert("warning", "You're offline", "I can't see a network connection.", ("net", "warning"))

    def alert(self, level: str, title: str, message: str, key: tuple | None = None, offer: str = "", every: int = 1) -> None:
        """`every`: how many cooldowns to keep quiet. A full drive stays full for days, and nobody wants to hear that every five minutes."""
        if key:
            now = time.monotonic()
            if self.quiet and time.time() < self.quiet_until and self.quiet.search(title):
                return
            if now - self._last_alert.get(key, -1e9) < self.cfg["monitor"]["cooldown"] * every:
                return
            self._last_alert[key] = now
        self.bus.publish("alert", {"level": level, "title": title, "message": message, "offer": offer}, self.name)

    @action(Tier.MODIFY, "Stop warning about memory, a drive, the processor, the graphics card or the connection for a while (after: ignore that, stop telling me the drive is full). Security warnings are not included",
            about="str:memory, C drive, processor, graphics, offline or all", hours="num?:how long, default 24")
    def warnings_ignore(self, about, hours=24):
        words = [w for w, said in WARNINGS.items() if re.search(said, about, re.I)]
        if not words:
            raise ActionError("I can stop warning about memory, a drive, the processor, the graphics card or the connection")
        self.quiet, self.quiet_until = re.compile("|".join(words), re.I), time.time() + max(0.5, min(hours, 168)) * 3600
        self.bus.db.put("quiet_warnings", (self.quiet.pattern, self.quiet_until))
        return f"Okay, I won't bring that up again for {hours:g} hours."

    @action(Tier.READ, "Measure the PC right now: CPU load, RAM (computer memory) use, disk space, GPU, temperature, battery, network")
    def system_status(self):
        s = self.sample()
        if s["cpu"] == 0:
            time.sleep(0.5)
            s["cpu"] = psutil.cpu_percent()
        lines = [f"Your CPU is at {s['cpu']:.0f} percent and memory is {s['ram']:.0f} percent full."]
        disks = [f"{plain(d).strip()} is {v:.0f} percent full" for d, v in s["disks"].items()]
        lines.append((", ".join(disks[:-1]) + " and " if len(disks) > 1 else "") + disks[-1] + "." if disks else "")
        g = s["gpu"]
        if g:
            lines.append(f"The graphics card is {g['load']} percent busy at {g['temp']} degrees.")
        if s["battery"]:
            lines.append(f"Battery is at {s['battery']['percent']} percent"
                         + (" and charging." if s["battery"]["plugged"] else ", not plugged in."))
        lines.append("And you're online." if s["net"]["online"] else "You're offline at the moment.")
        return " ".join(filter(None, lines))

    def _errors(self) -> list[str]:
        """Serious entries in the Windows logs from the last day, most frequent first."""
        query = "/q:*[System[(Level=1 or Level=2) and TimeCreated[timediff(@SystemTime) <= 86400000]]]"
        found = Counter()
        for log in ("System", "Application"):
            text = self.bus.guard.run_proc(["wevtutil", "qe", log, query, "/c:200", "/rd:true", "/f:xml"], 20)
            found.update(re.findall(r"<Provider Name=['\"]([^'\"]+)", text))
        return [f"{name.replace('Microsoft-Windows-', '')} ({count} time{'s' if count != 1 else ''})" for name, count in found.most_common(5)]

    @action(Tier.READ, "Full diagnostics, the 'suit status': processor, graphics, memory, temperatures, battery, disks, network, busiest programs and recent errors", timeout=60)
    def diagnostics(self):
        s, cores = self.sample(), psutil.cpu_count() or 1
        before, began = {pid: spent for pid, _, _, spent in processes()}, time.monotonic()
        try:
            errors = self._errors()
        except Exception:
            errors = []
        time.sleep(max(0, 0.6 - (time.monotonic() - began)))
        load: dict[str, list] = {}
        span = (time.monotonic() - began) * cores / 100
        for pid, name, memory, spent in processes():
            row = load.setdefault(name.removesuffix(".exe"), [0.0, 0])
            row[0] += max(0.0, spent - before.get(pid, spent)) / span
            row[1] += memory
        top = sorted(load.items(), key=lambda r: -r[1][1])[:5]
        battery, hours = s["battery"], (time.time() - psutil.boot_time()) / 3600
        free = {d: psutil.disk_usage(d).free / 1e9 for d in s["disks"]}
        self.bus.publish("diagnostics", {**s, "cpu": psutil.cpu_percent(0.2), "top": [{"name": n, "cpu": round(c, 1), "ram_mb": round(m / 1e6)} for n, (c, m) in top],
                                         "free_gb": {d: round(v, 1) for d, v in free.items()}, "errors": errors, "uptime_h": round(hours, 1)}, self.name)
        worries, offer = [], ""
        for d, v in s["disks"].items():
            if v >= self.cfg["monitor"]["disk_warn"]:
                worries.append(f"{plain(d).strip()} has only {free[d]:.0f} gigabytes left")
                offer = "clear the temp files"
        if s["ram"] >= self.cfg["monitor"]["ram_warn"]:
            worries.append(f"memory is {s['ram']:.0f} percent full, and {top[0][0]} is using the most")
        if s["gpu"] and s["gpu"]["temp"] >= self.cfg["monitor"]["gpu_temp_warn"]:
            worries.append(f"the graphics card is at {s['gpu']['temp']} degrees")
        if battery and not battery["plugged"] and battery["percent"] < 25:
            worries.append(f"the battery is down to {battery['percent']} percent")
        if not s["net"]["online"]:
            worries.append("you're offline")
        if errors:
            worries.append(f"Windows logged errors from {errors[0].split(' (')[0]}")
        if offer:
            self.bus.publish("offer", {"offer": offer}, self.name)
        if not worries:
            return "Everything's healthy. The full picture is on the display."
        return f"Mostly fine, but {'; '.join(worries[:3])}." + (" Say 'fix it' and I'll clear out old temporary files." if offer else "")

    FIXES = {"temp files": "delete temporary files nobody has touched for two days", "network": "reset the network name cache", "storage": "open Windows storage settings"}

    @action(Tier.DESTRUCTIVE, "Run a repair: temp files (deletes old temporary files), network (clears the name cache) or storage (opens storage settings)", timeout=180,
            name="str:temp files, network or storage")
    def fix_run(self, name):
        name = name.lower().strip()
        if name not in self.FIXES:
            raise ValueError("I can fix temp files, network or storage")
        if name == "network":
            self.bus.guard.run_proc(["ipconfig", "/flushdns"])
            return "Done. If a site was failing to load, try it again."
        if name == "storage":
            os.startfile("ms-settings:storagesense")
            return "Storage settings are open."
        freed, count = clear_old(os.path.join(os.environ["LOCALAPPDATA"], "Temp"), 2 * 86400)
        return f"Cleared {count} old temporary files, which freed {freed / 1e9:.1f} gigabytes." if freed > 5e7 else f"Cleared {count} old temporary files. There wasn't much in there."

    @action(Tier.READ, "Raise a test alert", level="str?:info, warning or critical", message="str?:text")
    def alert_test(self, level="critical", message="This is a test alert."):
        if level not in ("info", "warning", "critical"):
            raise ValueError("level must be info, warning or critical")
        self.alert(level, f"Test {level} alert", message)
        return f"Done, I've raised a test {level} alert."
