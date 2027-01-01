"""How much of a plan is left when its app can't say, such as Antigravity's.

The last number that somebody read or typed (`accounts.read_pct`) goes down a little with each piece of work (`accounts.spent`,
in units of size, see speed.py). How much one unit takes (`accounts.rate`) is learned from two numbers and the work between
them. Until then it is a guess, and a guess never stops an agent: it only makes others go first. The 5-hour limit has its own
three. Where the app gives its own numbers, work only teaches what a unit takes, and routing.wary uses that. What the owner
does in the app outside Swampnet can't be seen, so an old number also counts for less; see routing.trust.
"""
import re
import time

from .speed import size_of

REVIEW, WRITING = 0.6, 0.6         # units of size that checking a task, or a proposal or plan, takes. A medium task is about 1.5 to 2.5
GUESS = {"": 1.0, "short_": 4.0}   # percent per unit until it is learned. On the high side, so an agent isn't overloaded
LEAST = 1.5                        # units of work between two numbers before they say anything
FLOOR = 2                          # percent above the point where an agent stops, as far as a guess goes
COUNTED = ("app", "plan")          # sources that give a new number by themselves
LIMIT = re.compile(r"quota|usage limit|limit reached|(hit|reached|exceeded) (your|the|its) .{0,30}limit|(weekly|5-hour|five-hour|daily) limit", re.I)
WAIT = re.compile(r"(?:(\d+)\s*d(?:ays?)?)?[\s,]*(?:(\d+)\s*h(?:ours?|rs?)?)?[\s,]*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\b", re.I)


def learn(before, now, spent, rate):
    """Percent per unit of work after a new number, or the old rate when it says nothing."""
    if before is None or now is None or spent < LEAST or now > before:
        return rate
    seen = min(30.0, max(0.05, (before - now) / spent))
    return round(seen if rate is None else (rate + seen) / 2, 3)


def wait_in(text):
    """Seconds until a reset, from words like "resets in 3h 12m", or None."""
    m = re.search(r"\b(?:in|after)\s+(?=\d)", text, re.I)
    d, h, mins = (WAIT.match(text, m.end()).groups() if m else (None,) * 3)
    return (int(d or 0) * 86400 + int(h or 0) * 3600 + int(mins or 0) * 60) or None


class Estimate:
    """Part of the Hub."""

    def _new_number(self, acc, left, source, kind=""):
        """The columns that go with a number from outside: a fresh start for the estimate, and what was learned."""
        old = self._one("SELECT * FROM accounts WHERE id=?", acc["id"])
        before = old[kind + "read"] if old[kind + "read"] is not None else old[kind + "left" if kind else "left_pct"]
        if source in COUNTED and before is not None and left is not None and left <= before and old[kind + "spent"] < LEAST:
            return {kind + "read": before, kind + "spent": old[kind + "spent"]}       # too little work to learn from yet, so it adds up
        rate = old[kind + "rate"] if source == "reset" else learn(before, left, old[kind + "spent"], old[kind + "rate"])
        return {kind + "read": left, kind + "spent": 0, kind + "rate": rate}

    def _spend(self, a, units):
        """An agent did some work, so there is less left on its account."""
        acc = self._account(a)
        if not acc or a["cost"] == "free":
            return
        if self._reads_usage(a):
            self.read_usage.add(a["id"])
        for kind, column, source, stop, usual in (("", "left_pct", acc["source"], acc["stop_at"], 5), ("short_", "short_left", acc["short_source"], acc["short_stop"], 10)):
            if acc[column] is None:
                continue
            if source in COUNTED:
                self._set("accounts", acc["id"], **{kind + "spent": round(acc[kind + "spent"] + units, 2)})
                continue
            read = acc[column] if acc[kind + "read"] is None else acc[kind + "read"]
            spent, rate = acc[kind + "spent"] + units, acc[kind + "rate"]
            left = max(0, read - spent * (GUESS[kind] if rate is None else rate))
            if rate is None:
                left = min(read, max(left, (usual if stop is None else stop) + FLOOR))
            self._set("accounts", acc["id"], **{kind + "read": read, kind + "spent": round(spent, 2), column: round(left, 1)})
        self._bump()

    def _spend_on_task(self, a, t, diff):
        self._spend(a, size_of(t["difficulty"], diff) * (0.5 if t["sent_at"] else 1))        # a fix is less work than the task was

    def _hit_limit(self, a, text):
        """Did its app stop because its plan ran out? Then nothing is sent to it until that starts again."""
        acc = self._account(a)
        if not acc or a["cost"] == "free" or "/" in (a["model"] or "") or not LIMIT.search(text):
            return False
        wait = wait_in(text)
        week = re.search(r"week|7.day", text, re.I) or wait and wait > 5 * 3600 + 60
        until = time.time() + wait if wait else None
        if week:
            self._record_usage(acc, 0, "limit", resets_at=until or acc["resets_at"])
        else:
            self._record_short(acc, 0, "limit", until)
        return True
