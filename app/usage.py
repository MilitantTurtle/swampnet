"""How much of each account's plan is left, when it starts again, and how full an agent's context is."""
import calendar
import json
import time
from datetime import datetime, timedelta

from .files import Oops

REPEATS = {"day": timedelta(days=1), "week": timedelta(days=7)}      # a month is counted on the calendar
FRESH = 3600              # a number newer than this isn't asked for again
SHORT = 5 * 3600          # how long the shorter limit lasts
FARTHEST = 40 * 86400     # no plan resets later than this, so a later time is a mistake
NAMED = {"claude": "Claude", "gemini": "Google", "gpt": "OpenAI"}
BLIND = ("gemini",)       # Antigravity can't see its own usage, so asking would only use some of it
SEE = {     # how an agent can look, where its app has a way that costs nothing
    "claude": 'Run this once: claude -p "/usage"\nIt costs nothing. If it shows percentages for your plan, use them.',
}


def next_reset(every, at, now):
    """The first repeat of `at` after `now`, at the same time on the clock."""
    word, _, day = every.partition(" ")
    then = datetime.fromtimestamp(at)
    while then.timestamp() <= now:
        if word == "month":              # the 31st becomes the last day of a shorter month
            year, month = then.year + then.month // 12, then.month % 12 + 1
            then = then.replace(year=year, month=month, day=min(int(day), calendar.monthrange(year, month)[1]))
        else:
            then += REPEATS[word]
    return then.timestamp()


class Usage:
    """Part of the Hub."""

    def _record_usage(self, acc, left, source, **more):
        self._set("accounts", acc["id"], **dict(dict(left_pct=None if left is None else round(left, 1), updated_at=time.time(),
                                                     source=source, unsure=None, was=None), **self._new_number(acc, left, source), **more))

    def _record_short(self, acc, left, source, resets=None):
        """The 5-hour limit. It has its own time, so it never says anything about the weekly one."""
        self._set("accounts", acc["id"], short_left=None if left is None else round(left, 1), short_resets=resets, short_at=time.time(), short_source=source,
                  **self._new_number(acc, left, source, "short_"))

    def _settle_accounts(self):
        """Start again whichever accounts have reached their reset time."""
        now = time.time()
        # Whenever the short one began, five hours after a number was read it has started again
        for acc in self._all("SELECT * FROM accounts WHERE short_left<100 AND COALESCE(short_resets, short_at+?)<=?", SHORT, now):
            self._set("accounts", acc["id"], short_left=100, short_resets=None, short_at=acc["short_resets"] or acc["short_at"] + SHORT, short_source="reset",
                      short_read=100, short_spent=0)
            self._bump()
        for acc in self._all("SELECT * FROM accounts WHERE resets_at<=? OR cycle_at<=?", now, now):
            cols = dict(was=acc["was"] if acc["left_pct"] is None else acc["left_pct"], source="reset", unsure=None)
            if acc["every"] and acc["cycle_at"] <= now:
                nxt = next_reset(acc["every"], acc["cycle_at"], now)
                cols.update(left_pct=100, updated_at=acc["cycle_at"], cycle_at=nxt, resets_at=nxt)
            else:
                # An app or agent may have named a shorter limit than the plan's own. When that one starts again, the longer
                # one can be anywhere, so nothing is claimed until there is a new number.
                cols.update(left_pct=100 if acc["source"] in ("you", "reset", "plan", "limit") else None, updated_at=acc["resets_at"], resets_at=acc["cycle_at"])
            self._set("accounts", acc["id"], **cols, read=cols["left_pct"], spent=0)
            self._bump()

    # ---- what agents and their watchers send

    def _do_usage(self, a, p, args):
        """The agent's own app said how much of its usage is left."""
        if args[0].startswith("{"):
            return self._do_limits(self._account(a), json.loads(args[0]))
        left, resets = float(args[0]), float(args[1]) if len(args) > 1 else None
        acc = self._account(a)
        if acc and 0 <= left <= 100:
            self._record_usage(acc, left, "app", resets_at=resets or acc["cycle_at"])
        return ""

    def _do_limits(self, acc, limits):
        """Each limit of a plan by its name. The 5-hour one is kept apart; of the weekly ones, the fullest counts."""
        good = {k: v for k, v in limits.items() if 0 <= v[0] <= 100}
        short, long = good.pop("five_hour", None), min(good.values(), key=lambda v: v[0], default=None)
        if acc and short:
            self._record_short(acc, short[0], "app", short[1])
        if acc and long:
            every = {"cycle_at": long[1]} if long[1] and acc["every"] == "week" else {}
            self._record_usage(acc, long[0], "plan", resets_at=long[1] or acc["cycle_at"], **every)
        return ""

    def _do_context(self, a, p, args):
        """Its watcher counted the conversation: tokens used, where it gets shortened (0: not known), how often it was."""
        used, full, shortened = (max(0, int(x)) for x in args[:3])
        self._set("agents", a["id"], ctx_used=used, ctx_full=full or None, ctx_short=shortened, heard_at=time.time())
        if a["trouble"] and not a["aside"]:    # its model answered
            self._bring_back(a, a["fails"])
        return ""

    def _asks_usage(self, a, p):
        """The question an agent gets before its first job, or None. Never where the number is read or can't exist."""
        if not p["ask_usage"] or a["asked"] or a["cost"] == "free" or "/" in (a["model"] or ""):
            return None
        if a["wake"] == "watcher" and self._watch_app(a) in ("claude", "codex") or a["family"] in BLIND:
            return None
        self._set("agents", a["id"], asked=1)
        acc = self._account(a)
        if acc and acc["left_pct"] is not None and time.time() - (acc["updated_at"] or 0) < FRESH:
            return None
        look = SEE.get(a["family"], "Only look at what you can already see. Do not run anything to find out.")
        return (f"ONE QUESTION BEFORE YOU START\nHow much of your plan's usage is LEFT, in percent?\n{look}\n"
                "Do not guess or work it out. Many agents can't see this, and that is fine.\n"
                "Send what is left, not what is used.\nIf you see a 5-hour limit, send that one first:\n" + self._cmd(a, "short 80")
                + "\nThen the weekly limit, or the lowest one if there are more:\n" + self._cmd(a, "left 40")
                + "\nIf you also see when that limit resets, add it in local time:\n" + self._cmd(a, 'left 40 "2026-01-31 09:00"')
                + "\nIf you can't see it:\n" + self._cmd(a, "left unknown"))

    def _do_left(self, a, p, args):
        said, acc = (args[0].strip().rstrip("%").lower() if args else ""), self._account(a)
        if said == "unknown":
            if acc:
                self._set("accounts", acc["id"], unsure=a["name"])
            return self._then_next(a, "That is fine.")
        how = f"Send the percent left, like: {self._cmd(a, 'left 40')}\nor, if you can't see it: {self._cmd(a, 'left unknown')}"
        try:
            left = float(said)
            resets = datetime.fromisoformat(" ".join(args[1:])).timestamp() if args[1:] else None
        except (ValueError, OverflowError, OSError):
            raise Oops(how)
        if not 0 <= left <= 100 or resets and not 0 < resets - time.time() < FARTHEST:
            raise Oops(how)
        if not acc:
            name = NAMED.get(a["family"], a["name"])
            acc = self._account_called(name)
            self._set("agents", a["id"], account_id=acc["id"])
        self._record_usage(acc, left, "agent", unsure=a["name"], resets_at=resets or acc["resets_at"])
        return self._then_next(a, "Thank you.")

    def _do_short(self, a, p, args):
        """The 5-hour limit, said by an agent that was asked."""
        try:
            left = float(args[0].strip().rstrip("%"))
        except (ValueError, IndexError):
            left = -1
        if not 0 <= left <= 100:
            raise Oops(f"Send the percent left, like: {self._cmd(a, 'short 80')}")
        acc = self._account(a) or self._account_called(NAMED.get(a["family"], a["name"]))
        self._set("agents", a["id"], account_id=acc["id"])
        self._record_short(acc, left, "agent")
        return "Noted. Now send the weekly limit:\n" + self._cmd(a, "left 40") + "\nor, if you can't see it:\n" + self._cmd(a, "left unknown")

    # ---- the Usage page

    def gui_update_account(self, d):
        acc = self._one("SELECT * FROM accounts WHERE id=?", d["id"])
        cols, percent = {}, lambda v: None if v in (None, "") else min(100, max(0, float(v)))
        if "left_pct" in d:
            self._record_usage(acc, percent(d["left_pct"]), "you")
        for k in ("stop_at", "soft_at", "short_stop"):
            if k in d:
                cols[k] = percent(d[k])
        if "up_to" in d:                     # the hardest work it may be used for; see signin.py
            cols["up_to"] = min(6, max(1, int(d["up_to"]))) if d["up_to"] else None
        if "short_left" in d:
            self._record_short(acc, percent(d["short_left"]), "you", acc["short_resets"])
        if "short_resets" in d:
            at = float(d["short_resets"] or 0)
            if at and not 0 < at - time.time() <= SHORT + 60:
                raise Oops("A 5-hour limit resets within 5 hours. Check the time.")
            cols["short_resets"] = at or None
        if "resets_at" in d or "every" in d:
            every = d.get("every", (acc["every"] or "").split(" ")[0])
            if every not in ("", "month", *REPEATS):
                raise Oops("Unknown setting.")
            at = float(d.get("resets_at", acc["cycle_at"] or acc["resets_at"]) or 0)
            if every and not at:
                raise Oops("Say when it resets first.")
            if every == "month":
                every += f" {datetime.fromtimestamp(at).day}"
            if at and not every and at <= time.time():
                raise Oops("That time has passed. If it has already reset, press It has reset.")
            if every:
                at = next_reset(every, at, time.time())
            cols.update(every=every, cycle_at=at if every else None, resets_at=at or None)
        if "policy" in d:
            if d["policy"] not in ("save", "normal", "spend"):
                raise Oops("Unknown setting.")
            cols["policy"] = d["policy"]
        if cols:
            self._set("accounts", d["id"], **cols)

    def gui_reset_account(self, d):
        """The provider gave the usage back early. The usual reset day stays as it was."""
        acc = self._one("SELECT * FROM accounts WHERE id=?", d["id"])
        self._record_usage(acc, 100, "reset", was=acc["was"] if acc["left_pct"] is None else acc["left_pct"], resets_at=acc["cycle_at"])
        if acc["short_left"] is not None:
            self._record_short(acc, 100, "reset")
