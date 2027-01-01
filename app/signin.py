"""Which account Antigravity is signed in with, and what that leaves for its agents.

Antigravity has one sign-in at a time for the whole computer, and only the owner changes it. Before and after each run its
watcher reads the account (see `signed_in` in swamp.py) and sends it here. If the owner turned that on, it reads the usage too,
and also when a task is finished in the middle of a run. An agent follows the account that is signed in, and one
that Swampnet hasn't seen before is added. An agent that its owner tied to one account (`agents.own_account`) gets no work while
another is signed in. Swampnet never signs in or out.

Claude and GPT models have limits of their own there, which are small. They are counted in a second account that is `part_of`
the first, and get only work up to `up_to`. The owner can change that on the Usage page.
"""
import json
import re
import time

from .routing import limited
from .team import TEAM

LOOK_AGAIN = 600          # seconds between looks whether the owner has switched, while an agent waits for that
UP_TO = 2                 # easy; see routing.STRENGTH_FOR
NAME = "Google"           # what new accounts are called: Google, Google 2 and so on
OTHERS = "Claude and GPT"
OTHER_MODELS = re.compile(r"claude|opus|sonnet|haiku|\bgpt", re.I)
# login: what the app calls the account, learned at the first run. up_to: the hardest work it gets, or NULL for any
COLUMNS = [("accounts", "login", "TEXT DEFAULT ''"), ("accounts", "part_of", "INTEGER"), ("accounts", "up_to", "INTEGER"),
           ("agents", "own_account", "INTEGER DEFAULT 0")]
SCHEMA = "CREATE TABLE IF NOT EXISTS logins(machine TEXT PRIMARY KEY, login TEXT, at REAL);"


class SignIn:
    """Part of the Hub."""

    def _in_antigravity(self, a):
        return self._watch_app(a) == "antigravity"

    def _main_account(self, a):
        return self._one("SELECT * FROM accounts WHERE id=?", a["account_id"]) if a["account_id"] else None

    def _account(self, a):
        """What this agent's work is counted on."""
        acc = self._main_account(a)
        if acc and self._in_antigravity(a) and OTHER_MODELS.search(a["model"] or a["now_model"] or ""):
            return self._part(acc)
        return acc

    def _part(self, acc):
        part = self._one("SELECT * FROM accounts WHERE part_of=?", acc["id"])
        if not part:
            part = self._account_called(f"{acc['name']}: {OTHERS}")
            self._set("accounts", part["id"], part_of=acc["id"], up_to=UP_TO)
            part = self._one("SELECT * FROM accounts WHERE id=?", part["id"])
        return part

    def _fits(self, a, need):
        """May this agent's account be used for work this hard?"""
        acc = self._account(a)
        return not acc or acc["up_to"] is None or need <= acc["up_to"]

    def _reads_usage(self, a):
        """Google's rules about this aren't clear, so it's off until the owner turns it on. See the README."""
        return self._in_antigravity(a) and bool(self.options().get("antigravity_usage"))

    def _login(self, a):
        return self._one("SELECT * FROM logins WHERE machine=?", a["machine"] or "")

    def _follows(self, a):
        """Does this agent work with whichever account is signed in?"""
        return a["wake"] == "watcher" and self._in_antigravity(a) and not a["own_account"]

    def _follow(self, p, a, machine, acc):
        """Every agent that follows the sign-in is counted on this account from now on. Returns True if this one had another."""
        had = self._main_account(a)
        for x in self._all("SELECT * FROM agents WHERE COALESCE(machine,'')=? AND own_account=0 AND account_id IS NOT ?", machine, acc["id"]):
            if self._in_antigravity(x) and (x["wake"] == "watcher" or x["project_id"] == TEAM):
                self._set("agents", x["id"], account_id=acc["id"], talk="")      # the other account may not be able to open that conversation
        if not had or had["id"] == acc["id"]:
            return False
        self._post(p["id"], "Swampnet", f"Antigravity is signed in with another account now. {a['name']} goes on with it, and its usage is counted as {acc['name']}.", kind="event")
        return True

    def _new_account(self):
        """A name for an account that Swampnet hasn't seen before. One that was typed but never used is taken first."""
        n = 1
        while True:
            acc = self._account_called(NAME if n == 1 else f"{NAME} {n}")
            if not acc["login"] and not acc["part_of"]:
                return acc
            n += 1

    def _another(self, a):
        """The name of another account that should have usage left, for an agent that has run out. Its owner can switch to it."""
        mine = self._main_account(a)
        if not mine or not self._follows(a):
            return ""
        small = self._account(a)["id"] != mine["id"]
        for acc in self._all("SELECT * FROM accounts WHERE login<>'' AND id<>? ORDER BY COALESCE(left_pct,50) DESC", mine["id"]):
            counts = self._one("SELECT * FROM accounts WHERE part_of=?", acc["id"]) if small else acc
            if not limited(counts):
                return acc["name"]
        return ""

    def _elsewhere(self, a):
        """Is the app signed in with an account that isn't this agent's? Only for one that is tied to its account, and a watcher starts."""
        if a["wake"] != "watcher" or not a["own_account"] or not self._in_antigravity(a):
            return False
        now, acc = self._login(a), self._main_account(a)
        if not now or not now["login"] or not acc or acc["login"] == now["login"]:
            return False
        return bool(acc["login"] or self._one("SELECT id FROM accounts WHERE login=?", now["login"]))

    def _look_again(self, a):
        """Should its watcher see whether the owner has switched back? Not often, and only while it waits for that."""
        now = self._login(a)
        if not now and a["machine"]:           # its watcher there may not be able to tell
            return False
        if not (self._elsewhere(a) or self._follows(a) and limited(self._account(a))):
            return False
        return not now or time.time() - now["at"] >= LOOK_AGAIN

    def _do_signed(self, a, p, args):
        """The account that is signed in ("" when it couldn't be read) and its limits. Answers "wait" if this agent shouldn't start now,
        or "new" if it goes on with another account than before."""
        login, limits = args[0].strip().lower()[:200], json.loads(args[1]) if args[1:] and args[1] else {}
        machine, now = a["machine"] or "", time.time()
        if not login:                          # not a reason to hold it back; if it isn't signed in, its app will say so
            self._set_login_time(machine, now)
            return "wait" if self._is_out(a) else ""
        self.db.execute("INSERT OR REPLACE INTO logins(machine,login,at) VALUES(?,?,?)", (machine, login, now))
        acc = self._one("SELECT * FROM accounts WHERE login=?", login)
        if not acc:
            mine = self._main_account(a)
            if not mine:
                mine = self._new_account()
                self._set("agents", a["id"], account_id=mine["id"])
                a = self._agent(a["id"])
            if not mine["login"]:
                self._set("accounts", mine["id"], login=login)
                acc = self._main_account(a)
                self._post(p["id"], "Swampnet", f"The account that Antigravity is signed in with now is counted as {acc['name']}. The Usage page shows which one that is.", kind="event")
            elif self._follows(a):
                acc = self._new_account()
                self._set("accounts", acc["id"], login=login)
        moved = bool(acc) and self._follows(a) and self._follow(p, a, machine, acc)
        if limits:
            self.read_usage.discard(a["id"])
        if acc and limits.get("main"):
            self._do_limits(acc, limits["main"])
        if acc and limits.get("other"):
            self._do_limits(self._part(acc), limits["other"])
        return "wait" if self._is_out(self._agent(a["id"])) else "new" if moved else ""

    def _set_login_time(self, machine, at):
        self.db.execute("INSERT OR IGNORE INTO logins(machine,login,at) VALUES(?,'',?)", (machine, at))
        self.db.execute("UPDATE logins SET at=? WHERE machine=?", (at, machine))

    def gui_check_login(self, d):
        """Look now instead of in a few minutes."""
        self._set_login_time(self.agent_row(d["id"])["machine"] or "", 0)

    def gui_forget_login(self, d):
        """The next run decides again which account this is."""
        self._set("accounts", d["id"], login="")
