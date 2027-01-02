"""Pausing agents, letting them go on, and getting a message to a busy one at once.

Each of these is one plain action, for the page now and for a coordinator later:

    hold      pause agents: now, after the task each is on, or when a chosen agent finishes what it's doing
    release   let them go on
    send_now  interrupt a busy agent, so that it reads a message now

A paused agent keeps its tasks. Pausing the whole project is still gui_pause in core.py, which also closes the watchers.

Where the app allows it, an agent goes on in the conversation it was in. Its watcher tells us which one that is
(agents.talk) and forgets it when a run ends by itself, so what is kept here was cut off. See CARRY_ON in swamp.py.
"""
import json
import time

from .files import Oops

# hold: '', 'after' (when `hold_job` is over) or 'now'. hold_until: the work after which it goes on by itself, or ''.
# talk: the conversation its app is in. rush: the message it is being interrupted for.
COLUMNS = [("agents", "hold", "TEXT DEFAULT ''"), ("agents", "hold_job", "TEXT DEFAULT ''"), ("agents", "hold_until", "TEXT DEFAULT ''"),
           ("agents", "talk", "TEXT DEFAULT ''"), ("agents", "rush", "INTEGER DEFAULT 0"),
           # then_hold: {job, agents}: who is paused when that work is over
           ("projects", "then_hold", "TEXT DEFAULT ''")]


def _and(names):
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


class Pause:
    """Part of the Hub."""

    def _job_of(self, a, p):
        """What this agent is in the middle of: {agent, kind, id, text}, or None."""
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('doing','changes','testing') ORDER BY status='changes', num", p["id"], a["id"])
        kind, text = "task", t and f"task {t['num']}"
        if not t:
            t = next(iter(self._reviews_for(a, p)), None)
            kind, text = "review", t and f"checking task {t['num']}"
        if not t:
            t = self._one("SELECT * FROM passes WHERE project_id=? AND reviewer_id=? AND status='open'", p["id"], a["id"])
            kind, text = "pass", t and f"review {t['num']}"
        return dict(agent=a["name"], kind=kind, id=t["id"], text=text) if t else None

    def _job_over(self, job):
        """A task counts as finished when it's handed in, also if someone else took it over meanwhile."""
        if job["kind"] == "note":
            return self._note_over(job)
        if job["kind"] == "pass":
            r = self._one("SELECT status FROM passes WHERE id=?", job["id"])
            return not r or r["status"] != "open"
        t = self._one("SELECT status, early FROM tasks WHERE id=?", job["id"])
        if not t:
            return True
        return t["status"] in ("review", "done", "dropped", "undone") if job["kind"] == "task" else t["status"] != "review" or bool(t["early"])

    def _not_held(self, agents):
        """New work goes to agents that aren't paused, unless all of them are."""
        return [a for a in agents if a["hold"] != "now"] or agents

    def _hold(self, p, agents, until=""):
        for a in agents:
            self._clock_off(owner=a["id"])
            self._set("agents", a["id"], hold="now", hold_job="", hold_until=until, rush=0)

    def _release(self, agents):
        for a in agents:
            if self._owes_note(a):
                self._drop_request(json.loads(a["hold_job"]))
            self._set("agents", a["id"], hold="", hold_job="", hold_until="")
            self.db.execute("UPDATE followups SET at=? WHERE agent_id=? AND status='open'", (time.time(), a["id"]))     # it couldn't answer meanwhile

    def _settle_pauses(self, p):
        """Pause or free whoever was waiting for some work to be over."""
        plan = json.loads(p["then_hold"]) if p["then_hold"] else None
        if plan and self._job_over(plan["job"]):
            who = [a for a in self._agents(p["id"]) if a["id"] in plan["agents"] and a["hold"] != "now"]
            self._set("projects", p["id"], then_hold="")
            p["then_hold"] = ""
            self._hold(p, who)
            if who:
                self._post(p["id"], "Swampnet", f"{plan['job']['agent']} finished {plan['job']['text']}, so {_and([a['name'] for a in who])} "
                                                f"{'are' if len(who) > 1 else 'is'} paused until {self.human} presses Resume.", kind="event")
            self._bump()
        for a in self._agents(p["id"]):
            if a["hold"] == "after" and self._job_over(json.loads(a["hold_job"])):
                job, said = json.loads(a["hold_job"]), f"{a['name']} finished {json.loads(a['hold_job'])['text']} and is paused now."
                if job["kind"] == "note":
                    self._drop_request(job)
                    said = f"{a['name']} {'saved a note for the handover' if self._note_came(job) else 'finished ' + job['job']['text']} and is paused now."
                    if not self._note_came(job) and not self._job_over(job["job"]):
                        said = f"{a['name']} sent no note for the handover in time, so it's paused without one."
                        self._add_note(a, p, f"(Swampnet) It was paused while on {job['job']['text']} and sent no note, so check what is half finished.")
                self._hold(p, [a], a["hold_until"])
                self._handover_soon(p, 0)
                self._post(p["id"], "Swampnet", said, kind="event")
                self._bump()
        free = [a for a in self._agents(p["id"]) if a["hold_until"] and self._job_over(json.loads(a["hold_until"]))]
        if free:
            job = json.loads(free[0]["hold_until"])
            self._release(free)
            self._post(p["id"], "Swampnet", f"{job['agent']} finished {job['text']}, so {_and([a['name'] for a in free])} can go on.", kind="event")
            self._bump()

    # ---- the actions

    def _chosen(self, p, ids):
        agents = self._agents(p["id"])
        if ids is None:
            return agents
        ids = {int(i) for i in ids}
        if not ids or ids - {a["id"] for a in agents}:
            raise Oops("Pick agents from this project.")
        return [a for a in agents if a["id"] in ids]

    def _work_of(self, p, aid):
        a = self._agent(aid)
        if not a or a["project_id"] != p["id"]:
            raise Oops("Pick an agent from this project.")
        job = self._job_of(a, p)
        if not job:
            raise Oops(f"{a['name']} isn't working on a task or review now, so there is nothing to wait for.")
        return job

    def gui_hold(self, d):
        """Pause `agents` (ids; everyone when left out).
        `when`: "now", "task" (each after what it is on), or the id of the agent whose work has to be over first.
        `until`: the id of the agent whose work has to be over before they go on by themselves. Otherwise they wait for release.
        `note`, with "now": those in the middle of something first send a note for the handover, which is written once all are paused."""
        p, when = self._project(d["project"]), d.get("when") or "now"
        who, waits_for = self._chosen(p, d.get("agents")), d.get("until")
        if when not in ("now", "task"):
            if waits_for:
                raise Oops("Pick one agent to wait for: to pause after it, or to go on after it.")
            job = self._work_of(p, when)
            if d.get("agents") is None:
                who = [a for a in who if a["id"] != int(when)]
            if not who:
                raise Oops("Pick who has to wait.")
            self._set("projects", p["id"], then_hold=json.dumps(dict(job=job, agents=[a["id"] for a in who])))
            self._post(p["id"], self.human, f"When {job['agent']} finishes {job['text']}, {_and([a['name'] for a in who])} will be paused.", kind="event")
            return
        until = ""
        if waits_for:
            until = json.dumps(self._work_of(p, waits_for))
            who = [a for a in who if a["id"] != int(waits_for)]
            if not who:
                raise Oops("An agent can't wait for itself. Pick who has to wait.")
            if self._agent(waits_for)["hold"] == "now":
                raise Oops(f"{self._agent(waits_for)['name']} is paused itself, so they would wait forever.")
        later, asked = [], []
        for a in who:
            if self._owes_note(a):           # pressed again, so it isn't waited for
                self._drop_request(json.loads(a["hold_job"]))
            first = when == "now" and d.get("note") and p["handover"] and not p["paused"] and not self._owes_note(a) and a["hold"] != "now" and self._awake(a)
            job = self._job_of(a, p) if (when == "task" or first) and a["hold"] != "now" else None
            if job and first:
                asked.append(a)
                self._ask_note(p, a, job, until)
            elif job:
                later.append(a)
                self._set("agents", a["id"], hold="after", hold_job=json.dumps(job), hold_until=until)
            else:
                self._hold(p, [a], until)
        now = [a["name"] for a in who if a not in later and a not in asked]
        self._handover_soon(p, 0)
        said = ([f"paused {_and(now)}"] if now else []) + ([f"will pause {_and([a['name'] for a in later])} after the work they're on"] if later else []) \
            + ([f"will pause {_and([a['name'] for a in asked])} after a note for the handover"] if asked else [])
        self._post(p["id"], self.human, f"{self.human} {' and '.join(said)}" + (f", until {json.loads(until)['agent']} finishes {json.loads(until)['text']}" if until else "") + ".", kind="event")

    def gui_release(self, d):
        """Let `agents` go on (ids; everyone when left out, which also cancels a pause that was still to come)."""
        p = self._project(d["project"])
        who = [a for a in self._chosen(p, d.get("agents")) if a["hold"]]
        self._release(who)
        if d.get("agents") is None:
            self._set("projects", p["id"], then_hold="")
        if who:
            self._post(p["id"], self.human, f"{self.human} let {_and([a['name'] for a in who])} go on.", kind="event")

    def gui_send_now(self, d):
        """Have `to` (a name, or "all") read the human's messages now instead of at its next step. With `body`, that is sent first.
        Its app is stopped and started again, in the same conversation where it can."""
        p, to = self._project(d["project"]), d.get("to") or "all"
        if str(d.get("body") or "").strip():
            self.gui_say(dict(d, to=to))
        who = [a for a in self._agents(p["id"], joined=True) if to in ("all", a["name"])]
        if not who:
            raise Oops("Pick who the message is for.")
        now, soon, fresh, cannot, held = [], [], [], [], []
        for a in who:
            waited = self.db.execute("UPDATE mail SET job='' WHERE agent_id=? AND job<>''", (a["id"],)).rowcount      # those left for after its work
            mail = [m for m in self._unread(a) if m["sender"] == self.human]
            if mail and (p["paused"] or a["hold"] == "now"):       # also when it waits: its wait goes on until Resume
                held.append(a["name"])
            elif not mail or self.polling.get(a["id"]):      # it has read them, or is waiting and starts by itself
                continue
            elif a["wake"] != "watcher":
                cannot.append(a["name"])
            elif self._awake(a):
                if waited:
                    self._press(p, a, mail[-1]["id"])
                    soon.append(a["name"])
                    continue
                self._set("agents", a["id"], rush=mail[-1]["id"], rush_at=0, rush_n=0)
                (now if a["talk"] else fresh).append(a["name"])
        said = ([f"{_and(now)} will read it in a few seconds, and carry on in the same conversation."] if now else []) \
            + ([f"{_and(soon)} gets it now."] if soon else []) \
            + ([f"{_and(fresh)} will read it in a few seconds, and start again from the saved notes."] if fresh else []) \
            + ([f"{_and(held)} will read it after you press Resume."] if held else []) \
            + ([f"{_and(cannot)} can't be interrupted from here, because you started it in its app yourself. It reads this at its next step."] if cannot else [])
        return {"said": " ".join(said) or "It has been read already, or will be in a moment."}

    # ---- what the watcher says and asks

    def _do_talk(self, a, p, args):
        """The conversation that its app is in, or nothing when a run ended by itself. One that we just told to stop may end that
        way too, and can still be carried on. With a second argument it can't: its app doesn't have that conversation any more."""
        talk = args[0][:200] if args else ""
        if talk or args[1:] or not (p["paused"] or a["hold"] == "now"):
            self._set("agents", a["id"], talk=talk)
        return ""

    def _unfinished_talk(self, a, p, what):
        """The conversation to go on with when its app is started for `what`. Without work in hand a new one is cheaper."""
        return a["talk"] if a["talk"] and (what.startswith("message") or p["phase"] != "building" or self._job_of(a, p)) else ""
