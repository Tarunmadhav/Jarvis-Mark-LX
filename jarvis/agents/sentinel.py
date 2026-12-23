"""Sentinel agent: watches for things that should not be there. It only watches and reports; it never blocks or kills by itself."""
import asyncio
import ctypes
import ipaddress
import json
import os
import string
import time
import winreg

import psutil

from ..bus import Agent, Tier, action
from ..config import DATA

RUN_KEYS = [(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\RunOnce")]
RISKY_PLACES = ("\\temp\\", "\\downloads\\", "\\$recycle.bin\\", "\\users\\public\\", "\\perflogs\\")
ODD_PORTS = {23: "Telnet", 1337: "a port malware likes", 4444: "a port malware likes", 5555: "a remote-control port", 6667: "IRC", 31337: "a port malware likes"}
NOT_BROWSERS = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "certutil.exe", "bitsadmin.exe"}


def startup_items() -> dict[str, str]:
    items = {}
    for hive, path in RUN_KEYS:
        try:
            with winreg.OpenKey(hive, path) as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _ = winreg.EnumValue(key, i)
                    items[name] = str(value)
        except OSError:
            continue
    for base in (os.environ.get("APPDATA", ""), os.environ.get("ProgramData", "")):
        folder = os.path.join(base, r"Microsoft\Windows\Start Menu\Programs\Startup")
        if os.path.isdir(folder):
            items.update({f: os.path.join(folder, f) for f in os.listdir(folder) if f.lower() != "desktop.ini"})
    return items


def removable_drives() -> dict[str, str]:
    out, mask = {}, ctypes.windll.kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == 2:
            name = ctypes.create_unicode_buffer(256)
            ctypes.windll.kernel32.GetVolumeInformationW(f"{letter}:\\", name, 256, None, None, None, None, 0)
            out[letter] = name.value or "unnamed"
    return out


class SentinelAgent(Agent):
    name = "sentinel"

    def __init__(self, bus):
        super().__init__(bus)
        self.path = DATA / "sentinel.json" if bus.db.conn.execute("PRAGMA database_list").fetchone()[2].endswith("jarvis.db") else None
        self.known: dict = {}
        self.findings: list[dict] = []
        self.startup = startup_items  # tests replace these
        self.drives = removable_drives

    async def start(self):
        if self.cfg["sentinel"]["enabled"]:
            self.bus.spawn(self._loop(), guard_exempt=True)  # keeps watching even when halted

    async def _loop(self):
        await asyncio.to_thread(self.baseline)
        count = 0
        while True:
            await asyncio.sleep(self.cfg["sentinel"]["interval"])
            count += 1
            try:
                await asyncio.to_thread(self.sweep, count % 12 == 0)
            except Exception as e:
                self.bus.publish("error", {"message": "My security watch hit a snag.", "detail": repr(e)}, self.name)

    def baseline(self):
        """What is normal here. Programs and startup items are remembered between runs, so a change made while JARVIS was off is noticed."""
        saved = {}
        if self.path and self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                pass
        now = {"programs": {p.info["exe"].lower() for p in psutil.process_iter(["exe"]) if p.info["exe"]}, "startup": self.startup()}
        self.known = {"programs": set(saved.get("programs", [])) | now["programs"], "startup": saved.get("startup", now["startup"]),
                      "drives": self.drives(), "links": set(), "logins": None, "pids": set(psutil.pids())}
        self._links(first=True)
        self._save()

    def _save(self):
        if self.path:
            self.path.write_text(json.dumps({"programs": sorted(self.known["programs"])[-4000:], "startup": self.known["startup"]}), encoding="utf-8")

    def report(self, level: str, title: str, message: str):
        self.findings = [*self.findings[-49:], {"ts": time.time(), "level": level, "title": title, "message": message}]
        self.bus.publish("threat", self.findings[-1], self.name)
        self.bus.publish("alert", {"level": level, "title": title, "message": message, "speak": level != "info"}, self.name)

    def sweep(self, deep: bool = False):
        self._programs()
        drives = self.drives()
        for letter in drives.keys() - self.known["drives"].keys():
            self.report("warning", "New USB drive", f"A drive called {drives[letter]} was just plugged in, as {letter} drive.")
        self.known["drives"] = drives
        startup = self.startup()
        old = self.known["startup"]
        for name in startup.keys() - old.keys():
            self.report("warning", "New startup program", f"{name} has set itself to start with Windows.")
        for name in startup.keys() & old.keys():
            if startup[name] != old[name]:
                self.report("warning", "Startup program changed", f"{name} now starts something different with Windows.")
        if startup != old:
            self.known["startup"] = startup
            self._save()
        if deep:
            self._links()
            self._logins()

    def _programs(self):
        pids = set(psutil.pids())
        fresh, self.known["pids"] = pids - self.known["pids"], pids
        changed = False
        for pid in fresh:
            try:
                exe = psutil.Process(pid).exe()
            except (psutil.Error, OSError):
                continue
            if not exe or exe.lower() in self.known["programs"]:
                continue
            self.known["programs"].add(exe.lower())
            changed = True
            name = os.path.basename(exe)
            if any(place in exe.lower() for place in RISKY_PLACES):
                self.report("warning", "Unfamiliar program", f"{name} just started from an unusual place, and I haven't seen it before.")
            elif not exe.lower().startswith((os.environ.get("SystemRoot", "C:\\Windows").lower(), os.environ.get("ProgramFiles", "C:\\Program Files").lower())):
                self.report("info", "New program", f"{name} ran for the first time since I've been watching.")
        if changed:
            self._save()

    def _links(self, first=False):
        try:
            links = psutil.net_connections("tcp")
        except psutil.Error:
            return
        for c in links:
            if c.status != "ESTABLISHED" or not c.raddr or not c.pid:
                continue
            try:
                if not ipaddress.ip_address(c.raddr.ip).is_global:
                    continue
                name = psutil.Process(c.pid).name().lower()
            except (ValueError, psutil.Error):
                continue
            key = f"{name}:{c.raddr.port}"
            if key in self.known["links"]:
                continue
            self.known["links"].add(key)
            if c.raddr.port in ODD_PORTS:
                self.report("critical", "Suspicious connection", f"{name} is talking to the internet over {ODD_PORTS[c.raddr.port]}.")
            elif not first and name in NOT_BROWSERS:
                self.report("warning", "Unexpected connection", f"{name} is talking to the internet, which it normally has no reason to.")

    def _logins(self):
        """Failed sign-ins are in the Security log, which Windows only opens to administrators."""
        if self.known["logins"] is False:
            return
        try:
            out = self.bus.guard.powershell("@(Get-WinEvent -FilterHashtable @{LogName='Security';Id=4625;StartTime=(Get-Date).AddMinutes(-10)} "
                                            "-ErrorAction SilentlyContinue).Count; if ($Error -and $Error[0].Exception -is [UnauthorizedAccessException]) { 'DENIED' }", 20)
        except Exception:
            return
        if "DENIED" in out or not ctypes.windll.shell32.IsUserAnAdmin():
            self.known["logins"] = False
            return
        count, before = int(out.split()[0]), self.known["logins"] or 0
        self.known["logins"] = count
        if count >= 3 and count > before:
            self.report("critical" if count >= 10 else "warning", "Failed sign-ins", f"Someone has got the password wrong {count} times in ten minutes.")

    @action(Tier.READ, "Security report: what the threat watch has noticed, and what it is watching")
    def threat_report(self):
        recent = [f for f in self.findings if time.time() - f["ts"] < 86400 and f["level"] != "info"]
        watch = "I'm watching new programs, USB drives, startup items and network connections."
        if not self.cfg["sentinel"]["enabled"]:
            watch = "The security watch is switched off in Settings."
        elif self.known.get("logins") is False or not ctypes.windll.shell32.IsUserAnAdmin():
            watch += " I can't see failed sign-ins unless I'm run as administrator."
        if not recent:
            return "Nothing suspicious in the last day. " + watch
        worst = sorted(recent, key=lambda f: (f["level"] != "critical", -f["ts"]))[:4]
        return f"{len(recent)} thing{'s' if len(recent) != 1 else ''} worth knowing. " + " ".join(f["message"] for f in worst) + " " + watch
