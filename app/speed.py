"""How fast each agent finishes tasks, measured from the real ones, and what a project cares about most.

Only the time an agent can work counts. The clock of a task stands still while the project is stopped, while the agent's app
has failed or isn't running, and once the task has been handed in for the first time.
"""
import json
import statistics
import time

from . import routing
from .checks import model_of

SIZE = {"basic": 0.5, "easy": 1, "medium": 2.5, "hard": 5, "very_hard": 6.5, "extreme": 8}
LINES = 60                # changed lines that make one unit of size
LAST = 8                  # tasks of a model that count
ENOUGH = 2                # tasks before a model's speed is compared with the others
SHORTEST = 20             # seconds; anything quicker was mostly done before the clock ran
GAP = 120                 # seconds without a sign from a running app: the computer was asleep


def size_of(difficulty, diff):
    lines = sum(1 for x in diff.splitlines() if x[:1] in "+-" and x[:3] not in ("+++", "---"))
    return (SIZE[difficulty] + min(12, max(0.3, lines / LINES))) / 2


class Speed:
    """Part of the Hub."""

    # ---- the clock of a task

    def _clock_on(self, a):
        self.db.execute("UPDATE tasks SET tick_at=? WHERE owner_id=? AND status IN ('doing','changes') AND sent_at IS NULL AND tick_at IS NULL",
                        (time.time(), a["id"]))

    def _clock_off(self, owner=None, project=None):
        column, value = ("owner_id", owner) if owner else ("project_id", project)
        self.db.execute(f"UPDATE tasks SET busy=busy+MAX(0,?-tick_at), tick_at=NULL WHERE {column}=? AND tick_at IS NOT NULL", (time.time(), value))

    def _clock_after_restart(self):
        """What happened while Swampnet was closed isn't known, so it doesn't count."""
        self.db.execute("UPDATE tasks SET busy=busy+MAX(0,COALESCE((SELECT last_seen FROM agents WHERE id=owner_id),0)-tick_at), tick_at=NULL "
                        "WHERE tick_at IS NOT NULL")

    def _clock_running(self, a):
        """Its watcher says that the app is running."""
        silent = time.time() - (a["last_seen"] or 0)
        if silent > GAP:
            self.db.execute("UPDATE tasks SET tick_at=tick_at+? WHERE owner_id=? AND tick_at IS NOT NULL", (silent, a["id"]))
        if not a["trouble"]:
            self._clock_on(a)

    def _record_speed(self, t, a, diff):
        """Once per task, when it is handed in for the first time."""
        if t["sent_at"]:
            return
        self._clock_off(owner=a["id"])
        busy = self._one("SELECT busy FROM tasks WHERE id=?", t["id"])["busy"] or 0     # none if it took over from someone
        if busy >= SHORTEST and diff:
            self._result(t, a, seconds=busy, size=size_of(t["difficulty"], diff))

    def _speeds(self):
        """{model: {n, minutes for a medium task, ratio}}. ratio: its time against the typical model, or None while that isn't known."""
        paces = {}
        for r in self._all("SELECT model, seconds, size FROM results WHERE seconds IS NOT NULL ORDER BY rowid"):
            paces.setdefault(r["model"].lower(), []).append(r["seconds"] / r["size"])
        usual = {m: statistics.median(x[-LAST:]) for m, x in paces.items()}
        known = [usual[m] for m, x in paces.items() if len(x) >= ENOUGH]
        typical = statistics.median(known) if len(known) > 1 else None
        return {m: {"n": len(x), "minutes": round(usual[m] * SIZE["medium"] / 60, 1), "ratio": usual[m] / typical if typical and len(x) >= ENOUGH else None}
                for m, x in paces.items()}

    @staticmethod
    def _pace_words(a, speeds):
        ratio = (speeds.get(model_of(a).lower()) or {}).get("ratio")
        return "" if ratio is None else ", fast" if ratio <= routing.FAST else ", slow" if ratio >= routing.SLOW else ", average speed"

    # ---- what matters most

    def _awaited(self, p, num):
        """Whether other work in the project can't start before this task is done."""
        return any(num in json.loads(t["after"]) for t in self._all("SELECT after FROM tasks WHERE project_id=? AND status IN ('planned','todo')", p["id"]))

    def _share_again(self, p):
        """What matters changed, so tasks that haven't started may fit someone else better. Chosen agents stay."""
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status IN ('planned','todo') AND refusals='[]' ORDER BY num", p["id"]):
            if t["why"].startswith("chosen") or not t["owner_id"]:
                continue
            self._set("tasks", t["id"], owner_id=None)         # so that it doesn't count as this agent's load
            ranked = self._rank(self._team(p), routing.STRENGTH_FOR[t["difficulty"]], job=self._job(p, t["num"]))
            _, g, why = ranked[0] if ranked else (0, {"id": t["owner_id"]}, [t["why"]])
            self._set("tasks", t["id"], owner_id=g["id"], why=", ".join(why))

    def _job(self, p, num):
        return {"prefer": p["prefer"], "awaited": self._awaited(p, num),
                "needs": json.loads(self._one("SELECT needs FROM tasks WHERE project_id=? AND num=?", p["id"], num)["needs"])}
