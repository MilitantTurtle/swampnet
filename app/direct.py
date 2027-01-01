"""Messages from the human go into an agent's own conversation while it works, and the page shows when each was read.

A message is for now, or for after the work that an agent is on. For now: the watcher of an app that takes messages in the
middle of its work (Claude Code, OpenCode 2) gets the text when it next asks whether the run may go on, and puts it into the
conversation. Any other app is stopped and goes on in the same conversation, where its next command prints the message.

An agent that hasn't read it after a while is interrupted once, and the human is told. See LIVE in swamp.py for the other side.
"""
import json
import time

READ_WITHIN = 60          # seconds to read a message that is in its conversation already, before it's interrupted
STARTING = 60             # seconds an app gets to fetch its messages by itself after a start
LATE = 300                # the same for one that would lose its conversation, and until the human hears that an interruption didn't help

# One row for each agent that a message of the human is for. late: it was left for after `job`, which is '' once that is over.
# handed: a late one that the agent was given; the others are counted by agents.read_upto.
SCHEMA = """
CREATE TABLE IF NOT EXISTS mail(
  message_id INTEGER, agent_id INTEGER, late INTEGER DEFAULT 0, job TEXT DEFAULT '', handed INTEGER DEFAULT 0, read_at REAL,
  PRIMARY KEY(message_id, agent_id));
"""
# rush (see pause.py): the message that can't wait, rush_at: since when, or 0 to interrupt at once. rush_n: whether it was
# interrupted or started for it already. given: the one its watcher is putting into the conversation.
COLUMNS = [("agents", "rush_at", "REAL DEFAULT 0"), ("agents", "rush_n", "INTEGER DEFAULT 0"), ("agents", "given", "INTEGER DEFAULT 0")]


class Direct:
    """Part of the Hub."""

    def _address(self, p, mid, agents, later=False):
        """Note who a new message is for, and hurry those who should read it now."""
        for a in agents:
            job = self._job_of(a, p) if later else None
            self.db.execute("INSERT OR IGNORE INTO mail(message_id,agent_id,late,job) VALUES(?,?,?,?)", (mid, a["id"], int(bool(job)), json.dumps(job) if job else ""))
            if not later:
                self._press(p, a, mid)

    def _press(self, p, a, mid):
        """An agent that waits for work, or is paused, gets its messages when it starts."""
        if a["wake"] == "watcher" and self._awake(a) and not self.polling.get(a["id"]) and not p["paused"] and a["hold"] != "now":
            self._set("agents", a["id"], rush=mid, rush_at=time.time(), rush_n=0)

    def _settle_mail(self, p):
        """Free the messages that waited for some work to be over, or to be somebody else's."""
        for r in self._all("SELECT r.*, a.name FROM mail r JOIN agents a ON a.id=r.agent_id WHERE a.project_id=? AND r.job<>''", p["id"]):
            job = json.loads(r["job"])
            t = self._one("SELECT * FROM tasks WHERE id=?", job["id"]) if job["kind"] != "pass" else None
            left = t and (t["owner_id"] != r["agent_id"] or t["status"] in ("stuck", "refused") if job["kind"] == "task" else t["reviewer_id"] != r["agent_id"])
            if left or self._job_over(job):
                self.db.execute("UPDATE mail SET job='' WHERE message_id=? AND agent_id=?", (r["message_id"], r["agent_id"]))
                self._bump()

    def _handed(self, a, messages):
        self.db.executemany("UPDATE mail SET handed=1 WHERE message_id=? AND agent_id=? AND late=1 AND job=''", [(m["id"], a["id"]) for m in messages])

    def _has_read(self, a, upto, messages=()):
        self._handed(a, messages)
        self.db.execute("UPDATE agents SET read_upto=MAX(read_upto,?) WHERE id=?", (upto, a["id"]))
        self.db.execute("UPDATE mail SET read_at=? WHERE agent_id=? AND read_at IS NULL AND message_id<=? AND (late=0 OR handed=1)", (time.time(), a["id"], upto))
        a = self._agent(a["id"])
        if a["rush"] and all(m["id"] != a["rush"] for m in self._unread(a)):
            self._set("agents", a["id"], rush=0, given=0)

    def _rush_again(self, a):
        """Its app starts. Should it not fetch its messages by itself, it is told, but it isn't interrupted again."""
        news = [m["id"] for m in self._unread(a) if m["sender"] in (self.human, "Swampnet")]
        self._set("agents", a["id"], rush=news[-1] if news else 0, rush_at=time.time(), rush_n=1, given=0)

    def _urgent(self, a, live):
        """What its watcher has to do about a message that can't wait: put it into the conversation, stop the app, or nothing (None)."""
        if not a["rush"]:
            return None
        unread, now = self._unread(a), time.time()
        if all(m["id"] != a["rush"] for m in unread):       # it has read it meanwhile
            self._set("agents", a["id"], rush=0, given=0)
            return None
        if a["rush_at"]:
            fetching = self.waiting.get(a["id"]) or (self.spoke.get(a["id"], 0) < (a["ran_at"] or 0) and now - a["ran_at"] < (STARTING if live else LATE))
            if fetching:
                return None
            if live and a["given"] != a["rush"]:
                self._handed(a, unread)
                self._set("agents", a["id"], given=a["rush"], rush_at=now)
                self._bump()
                text = self._mail_text(a, unread)
                if any(m["sender"] == self.human for m in unread):
                    text += "\n\n" + self._comes_first(a, self._under_way(a))
                return dict(self._ok("mail"), mail=text + "\n(If your command prints the same message again, it isn't a new one.)", upto=unread[-1]["id"])
            waited = now - a["rush_at"]
            if a["rush_n"]:
                if waited > LATE:
                    self._set("agents", a["id"], rush=0, given=0)
                    self._post(a["project_id"], "Swampnet", f"{a['name']} still hasn't read the last message, {int(waited // 60)} minutes after it was started for it. "
                                                            "Its log may show why. You can also pass its task on.", kind="alert")
                    self._bump()
                return None
            if waited <= (READ_WITHIN if live else 0 if a["talk"] else LATE):
                return None
            if live or not a["talk"]:
                self._post(a["project_id"], "Swampnet", f"{a['name']} hadn't read the last message after {max(1, int(waited // 60))} min, so Swampnet interrupts it.", kind="event")
        self._set("agents", a["id"], rush_at=now, rush_n=1, given=0)
        self._bump()
        return self._ok("stop")
