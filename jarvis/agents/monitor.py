"""Monitor agent: CPU, RAM, disk, GPU, temperatures, network, and threshold alerts."""
import asyncio
import time

import psutil

from ..plain import plain
from ..bus import Agent, Tier, action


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


class MonitorAgent(Agent):
    name = "monitor"

    def __init__(self, bus):
        super().__init__(bus)
        self._last_alert: dict[tuple, float] = {}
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
            if level:
                self.alert(level, title, message.format(value), (title, level))
        if not s["net"]["online"]:
            self.alert("warning", "You're offline", "I can't see a network connection.", ("net", "warning"))

    def alert(self, level: str, title: str, message: str, key: tuple | None = None) -> None:
        if key:
            now = time.monotonic()
            if now - self._last_alert.get(key, -1e9) < self.cfg["monitor"]["cooldown"]:
                return
            self._last_alert[key] = now
        self.bus.publish("alert", {"level": level, "title": title, "message": message}, self.name)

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

    @action(Tier.READ, "Raise a test alert", level="str?:info, warning or critical", message="str?:text")
    def alert_test(self, level="critical", message="This is a test alert."):
        if level not in ("info", "warning", "critical"):
            raise ValueError("level must be info, warning or critical")
        self.alert(level, f"Test {level} alert", message)
        return f"Done, I've raised a test {level} alert."
