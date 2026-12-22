"""Automation agent: reminders, routines and multi-step workflows."""
import asyncio
import json
import time
from datetime import datetime, timedelta

from ..bus import Agent, ActionError, Tier, action


def next_daily(hhmm: str, now: float) -> float:
    hour, minute = map(int, hhmm.split(":"))
    target = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target.timestamp() <= now:
        target += timedelta(days=1)
    return target.timestamp()


class AutomationAgent(Agent):
    name = "automation"

    def __init__(self, bus):
        super().__init__(bus)
        self.db = bus.db
        self.runner = None  # async (command) -> str, set by the app
        self._running: set[int] = set()

    async def start(self):
        self.bus.spawn(self._loop(), guard_exempt=True)

    async def _loop(self):
        while True:
            await asyncio.sleep(1)
            try:
                self.tick(time.time())
            except Exception as e:
                self.bus.publish("error", {"message": f"scheduler: {e}"}, self.name)

    def tick(self, now: float) -> None:
        if self.bus.guard.halted:
            return  # due items wait until re-armed
        for task in self.db.query("SELECT * FROM tasks WHERE enabled=1 AND next_run IS NOT NULL AND next_run <= ?", (now,)):
            if task["every_minutes"]:
                upcoming = now + task["every_minutes"] * 60
            else:
                upcoming = next_daily(task["daily_at"], now) if task["daily_at"] else None
            self.db.query("UPDATE tasks SET next_run=?, enabled=? WHERE id=?",
                          (upcoming, int(upcoming is not None), task["id"]))
            if task["kind"] == "reminder":
                self.bus.publish("alert", {"level": "warning", "title": "Reminder", "message": task["name"],
                                           "speak": True}, self.name)
            else:
                self.bus.spawn(self._run(task))

    async def _run(self, task) -> str:
        if task["id"] in self._running:
            return f"{task['name']} is already running."
        self._running.add(task["id"])
        try:
            results = []
            for step in json.loads(task["steps"]):
                self.bus.guard.check_halted()
                self.bus.publish("task", {"text": f"{task['name']}: {step}"}, self.name)
                results.append(await self.runner(step))
            summary = f"Routine '{task['name']}' finished: " + " | ".join(results)
            self.bus.publish("alert", {"level": "info", "title": "Routine finished", "message": summary[:300]}, self.name)
            return summary
        finally:
            self._running.discard(task["id"])

    def _schedule(self, at="", in_minutes=0, daily_at="", every_minutes=0) -> float | None:
        now = time.time()
        if daily_at:
            return next_daily(daily_at, now)
        if every_minutes:
            return now + max(1, every_minutes) * 60
        if in_minutes:
            return now + in_minutes * 60
        if at:
            if len(at) <= 5:
                return next_daily(at, now)
            return datetime.fromisoformat(at).timestamp()
        return None

    @action(Tier.MODIFY, "Set a reminder", text="str:what to remind about", in_minutes="int?:minutes from now",
            at="str?:HH:MM or YYYY-MM-DD HH:MM", daily_at="str?:HH:MM every day", every_minutes="int?:repeat interval")
    def reminder_add(self, text, in_minutes=0, at="", daily_at="", every_minutes=0):
        when = self._schedule(at, in_minutes, daily_at, every_minutes)
        if when is None or (when < time.time() - 1 and not daily_at):
            raise ValueError("give a future time: in_minutes, at, daily_at or every_minutes")
        self.db.insert("tasks", ts=time.time(), name=text, kind="reminder", every_minutes=every_minutes or None,
                       daily_at=daily_at or None, next_run=when, steps="[]")
        return f"Sure, I'll remind you on {datetime.fromtimestamp(when):%A at %H:%M}: {text}"

    @action(Tier.MODIFY, "Save a routine: a named list of commands, optionally on a schedule",
            name="str:routine name", steps="list:commands in plain English, run in order",
            daily_at="str?:HH:MM", every_minutes="int?:repeat interval")
    def routine_add(self, name, steps, daily_at="", every_minutes=0):
        if not steps or len(steps) > 20:
            raise ValueError("a routine needs 1 to 20 steps")
        self.db.query("DELETE FROM tasks WHERE kind='routine' AND lower(name)=lower(?)", (name,))
        self.db.insert("tasks", ts=time.time(), name=name, kind="routine", every_minutes=every_minutes or None,
                       daily_at=daily_at or None, next_run=self._schedule(daily_at=daily_at, every_minutes=every_minutes),
                       steps=json.dumps([str(s) for s in steps]))
        return f"Saved routine '{name}' with {len(steps)} steps."

    def _find(self, name: str, kind: str | None = None) -> dict:
        rows = self.db.query("SELECT * FROM tasks WHERE lower(name) LIKE ? ORDER BY ts DESC", (f"%{name.lower()}%",))
        rows = [r for r in rows if kind in (None, r["kind"])]
        if not rows:
            raise ActionError(f"no {kind or 'task'} called '{name}'")
        return rows[0]

    @action(Tier.MODIFY, "Run a saved routine now", composite=True, timeout=600, name="str:routine name")
    async def routine_run(self, name):
        return await self._run(self._find(name, "routine"))

    @action(Tier.READ, "List reminders and routines")
    def routine_list(self):
        rows = self.db.query("SELECT * FROM tasks WHERE enabled=1 ORDER BY next_run")
        lines = []
        for r in rows:
            when = f"next {datetime.fromtimestamp(r['next_run']):%a %H:%M}" if r["next_run"] else "on request"
            steps = f" steps: {'; '.join(json.loads(r['steps']))}" if r["kind"] == "routine" else ""
            lines.append(f"- {r['kind']} '{r['name']}' ({when}){steps}")
        return "\n".join(lines) or "No reminders or routines."

    @action(Tier.DESTRUCTIVE, "Delete a reminder or routine", name="str:its name or text")
    def routine_delete(self, name):
        row = self._find(name)
        self.db.query("DELETE FROM tasks WHERE id=?", (row["id"],))
        return f"Deleted {row['kind']} '{row['name']}'."
