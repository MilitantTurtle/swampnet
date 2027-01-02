"""One handover for each project, with one writer. Agents never change it: they send notes, and Swampnet writes.

Swampnet keeps its facts and the notes in one marked section of the project's HANDOVER.md. Everything outside that section is
the owner's, and stays as it is. handover.py has the text and the file, this has the notes and the moments to write.
"""
import json
import os
import time

from . import handover
from .files import Oops

MOST = 1500               # characters in a note
SOON = 20                 # seconds to wait for more, so that several notes make one update
NOTE_TIME = 180           # seconds an agent gets to send its note before it's paused
SHOWN = 5                 # notes from the others that an agent gets with its task

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes(
  id INTEGER PRIMARY KEY, project_id INTEGER, agent TEXT, task_num INTEGER, body TEXT, at REAL);
"""
# handover_mine: the owner wants their own HANDOVER.md left alone. handover_due: when it has to be written again, or NULL.
# notes_upto: the last note that an agent knows about, or NULL before its first task. notes_seen: the same once its task is done.
COLUMNS = [("projects", "handover_mine", "INTEGER DEFAULT 0"), ("projects", "handover_due", "REAL"),
           ("agents", "notes_upto", "INTEGER"), ("agents", "notes_seen", "INTEGER")]


class Notes:
    """Part of the Hub."""

    def _add_note(self, a, p, body):
        t = self._under_way(a)
        self.db.execute("INSERT INTO notes(project_id,agent,task_num,body,at) VALUES(?,?,?,?,?)", (p["id"], a["name"], t["num"] if t else None, body, time.time()))
        self._handover_soon(p)

    def _last_note(self, pid):
        return self._one("SELECT COALESCE(MAX(id),0) m FROM notes WHERE project_id=?", pid)["m"]

    def _do_tell(self, a, p, args):
        """A note for the handover. It wakes nobody."""
        body = self._text(args, "what whoever goes on with this has to know", MOST)
        self._add_note(a, p, body)
        self._post(p["id"], a["name"], f"Note for the handover: {body}", self.human, kind="event")
        if self._owes_note(a):
            self._settle_pauses(p)
            return self._idle(a, f"Saved. {self.human} has paused you. What you were working on stays yours.")["text"]
        return "Saved for the handover. Carry on." if self._under_way(a) else self._then_next(a, "Saved for the handover.")

    def _tell_hint(self, a, p):
        return (f"\nSwampnet writes HANDOVER.md, so don't change it. If whoever goes on with this has to know something that the files don't show, "
                f"such as a decision or a trap, run:\n{self._cmd(a, 'tell')} \"one or two sentences\"") if p["handover"] else ""

    def _catch_up(self, a, p):
        """The handover when an agent starts a task in a fresh conversation (its first task, or a new one after its old
        conversation ended, including a different model taking over), and after that only the notes the others have sent since.
        `_peek` clears notes_upto when it hands work to a fresh conversation, so the agent is greeted again."""
        self._set("agents", a["id"], notes_seen=self._last_note(p["id"]))
        if a["notes_upto"] is None:
            names = [n for n, _, _ in self._guides(p) if n in handover.NAMES]
            if names and not 0 < (a["context"] or 0) < 64000:
                return f"\n\nREAD FIRST: {' and '.join(names)} in the project folder, once. More about this project is in there. The task below is what counts where they differ."
            return self._read_if_needed(p)
        new = self._all("SELECT * FROM notes WHERE project_id=? AND id>? AND agent<>? ORDER BY id DESC LIMIT ?", p["id"], a["notes_upto"], a["name"], SHOWN)
        return self._read_if_needed(p) + ("\n\nNEW NOTES FROM THE OTHERS\n" + "\n".join(f"- {n['agent']}: {handover.short(n['body'], 300)}" for n in new[::-1]) if new else "")

    # ---- a note before a pause

    @staticmethod
    def _owes_note(a):
        return a["hold"] == "after" and json.loads(a["hold_job"])["kind"] == "note"

    def _note_request(self, a):
        return (f"{self.human} is pausing you. First save a short note for whoever goes on with this. Don't change anything more. Say what is done, what is half "
                f"finished, what you decided and why, and what comes next. Run:\n{self._cmd(a, 'tell')} \"your note\"\nThen end your turn.")

    def _ask_note(self, p, a, job, until):
        """Pause this agent as soon as it has sent a note, or didn't in time."""
        mid = self._post(p["id"], "Swampnet", self._note_request(a), a["name"], kind="ask")
        self.db.execute("INSERT INTO mail(message_id,agent_id,late) VALUES(?,?,1)", (mid, a["id"]))      # late: read apart from the others
        about = dict(agent=a["name"], kind="note", id=a["id"], text="its handover note", at=time.time(), since=self._last_note(p["id"]), mail=mid, job=job)
        self._set("agents", a["id"], hold="after", hold_job=json.dumps(about), hold_until=until)
        self._press(p, self._agent(a["id"]), mid)

    def _note_came(self, job):
        return bool(self._one("SELECT 1 FROM notes n JOIN agents a ON a.name=n.agent AND a.project_id=n.project_id WHERE a.id=? AND n.id>?", job["id"], job["since"]))

    def _note_over(self, job):
        return self._note_came(job) or self._job_over(job["job"]) or time.time() - job["at"] > NOTE_TIME

    def _drop_request(self, job):
        """The request has been answered or isn't wanted any more, so it must not turn up later."""
        if job.get("mail"):
            self.db.execute("UPDATE mail SET read_at=? WHERE message_id=? AND read_at IS NULL", (time.time(), job["mail"]))
            self.db.execute("UPDATE agents SET rush=0, given=0 WHERE id=? AND rush=?", (job["id"], job["mail"]))

    # ---- writing it

    def _handover_soon(self, p, wait=SOON):
        """Before the work begins there is nothing to hand over, so then no file is made or changed."""
        if p["handover"] and p["phase"] in ("building", "finished") and not (p["handover_due"] and p["handover_due"] <= time.time() + wait):
            p["handover_due"] = time.time() + wait
            self._set("projects", p["id"], handover_due=p["handover_due"])

    def _handover_when_due(self, p):
        if p["handover_due"] and time.time() >= p["handover_due"] and not any(self._owes_note(a) for a in self._agents(p["id"])):
            self._write_handover(p, "", quiet=True)

    def _write_handover(self, p, why, asked=False, quiet=False):
        """Returns the file's name. Without `asked`, a problem is posted once. `quiet`: an ordinary update isn't news."""
        from .checks import model_of
        p["handover_due"] = None
        self._set("projects", p["id"], handover_due=None)
        if not p["handover"] and not asked:
            return ""
        agents = self._agents(p["id"])
        team = [f"- {a['name']}: {model_of(a)}" + (", set aside" if a["aside"] else ", waiting for its account to be signed in" if self._elsewhere(a) or self._lacks(a)
                                                   else ", at its usage limit" if self._is_out(a) else ", paused" if a["hold"] == "now" else "") for a in agents if a["joined_at"]]
        text = handover.build(p, why, self._tasks(p), {a["id"]: a["name"] for a in agents}, self._all("SELECT * FROM questions WHERE project_id=? ORDER BY num", p["id"]), team,
                              self._all("SELECT * FROM notes WHERE project_id=? ORDER BY id", p["id"]))
        try:
            name, copy = handover.write(p["folder"], p["name"], text, os.path.join(os.path.dirname(self.store), "handover", p["code"]), p["handover_mine"])
        except (OSError, ValueError) as e:
            said = f"Could not write the handover: {e}"
            if asked:
                raise Oops(said)
            if self.handover_trouble.get(p["id"]) != said:
                self._post(p["id"], "Swampnet", said, kind="alert")
            self.handover_trouble[p["id"]] = said
            self._handover_soon(p, 60)       # it may be open in an editor just now
            return ""
        self.handover_trouble.pop(p["id"], None)
        if copy:
            self._post(p["id"], "Swampnet", f"Added a section to your {name}. Your own text in it stays as it is, and an untouched copy is at {copy}. "
                                            "If Swampnet should leave your file alone, choose that under Handover in the project's settings.", kind="event")
        elif not quiet:
            self._post(p["id"], "Swampnet", f"Updated {name} in the project folder. A new agent can start from it.", kind="event")
        return name

    def gui_handover(self, d):
        p = self._project(d["project"])
        return {"name": self._write_handover(p, f"{self.human} asked for it.", asked=True)}
