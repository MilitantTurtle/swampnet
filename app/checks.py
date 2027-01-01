"""Deciding when work is checked, and how each model's work turns out.

Tests run on every task, because they cost nothing. A review by another agent
uses credits, so finished tasks are collected and checked together now and then.
Work that is risky, or from a model without a good record yet, is still checked
straight away.
"""
import json
import time

from . import files, routing
from .files import Oops

TRUSTED_AFTER = 3          # reviewed tasks before a model's work can wait for the next pass
LAST_FEW = 5               # recent reviews that decide whether it keeps that trust
DIFF_LIMIT = 36000

SCHEMA = """
CREATE TABLE IF NOT EXISTS passes(
  id INTEGER PRIMARY KEY, project_id INTEGER, num INTEGER, reviewer_id INTEGER, why TEXT DEFAULT '',
  status TEXT DEFAULT 'open', notes TEXT DEFAULT '', at REAL, done_at REAL);
CREATE TABLE IF NOT EXISTS results(
  task_id INTEGER, model TEXT, family TEXT, tests_ok INTEGER, undone INTEGER DEFAULT 0, PRIMARY KEY(task_id, model));
"""


def model_of(agent):
    """The model that counts for its record: the one it really runs on, as far as that is known. See who.py."""
    said = (agent.get("model") or "").strip()
    return said if "/" in said or agent.get("runs_on") and said else agent.get("now_model") or said or agent["family"]


class Checks:
    """Part of the Hub."""

    # ---- the record ------------------------------------------------------

    def _result(self, t, a, **cols):
        """Remember how a task went. Only the first test run counts."""
        model = self._one("SELECT did_model FROM tasks WHERE id=?", t["id"])["did_model"] or model_of(a)
        self.db.execute("INSERT OR IGNORE INTO results(task_id,model,family) VALUES(?,?,?)", (t["id"], model, a["family"]))
        for k, v in cols.items():
            keep = f" AND {k} IS NULL" if k in ("tests_ok", "seconds", "size") and v is not None else ""
            self.db.execute(f"UPDATE results SET {k}=? WHERE task_id=? AND model=?{keep}", (v, t["id"], model))

    def _records(self):
        """{model: {tasks: {id: [tests ok, first review ok]}, ...}}, across all projects."""
        out = {}

        def entry(model, family):
            return out.setdefault(model.lower(), {"model": model, "family": family, "tasks": {}, "undone": 0, "reviews": []})

        for r in self._all("SELECT * FROM results"):
            e = entry(r["model"], r["family"])
            e["tasks"].setdefault(r["task_id"], [None, None])[0] = r["tests_ok"]
            e["undone"] += r["undone"]
        for r in self._all("SELECT * FROM reviews WHERE verdict<>'unsure' AND overruled=0 ORDER BY id"):
            e = entry(r["author_model"] or r["author_family"], r["author_family"])
            seen = e["tasks"].setdefault(r["task_id"], [None, None])
            if seen[1] is None:
                seen[1] = int(r["verdict"] == "approve")
                e["reviews"].append(seen[1])
        return out

    @staticmethod
    def _tally(e):
        """(went well first time, how many we know about)."""
        known = [[x for x in seen if x is not None] for seen in e["tasks"].values()]
        known = [k for k in known if k]
        return sum(all(k) for k in known), len(known)

    def scoreboard(self):
        authors, speeds = [], self._speeds()
        for e in self._records().values():
            good, n = self._tally(e)
            if not n and not e["undone"]:
                continue
            tests = [s[0] for s in e["tasks"].values() if s[0] is not None]
            authors.append({"model": e["model"], "family": e["family"], "good": good, "n": n, "tests": [sum(tests), len(tests)],
                            "reviews": [sum(e["reviews"]), len(e["reviews"])], "undone": e["undone"], "trusted": self._trusted(e)[0], "speed": speeds.get(e["model"].lower())})
        authors.sort(key=lambda x: (-x["n"], x["model"].lower()))
        reviewers = self._all("SELECT COALESCE(NULLIF(reviewer_model,''),reviewer_family) model, reviewer_family family, COUNT(*) total, "
                              "SUM(verdict='reject') found, SUM(overruled) overruled, SUM(verdict='unsure') unsure "
                              "FROM reviews WHERE reviewer_family<>'you' GROUP BY LOWER(COALESCE(NULLIF(reviewer_model,''),reviewer_family)) "
                              "ORDER BY total DESC")
        return {"authors": authors, "reviewers": reviewers}

    @staticmethod
    def _trusted(e):
        """(True, '') or (False, why its work is checked straight away)."""
        recent = (e["reviews"] if e else [])[-LAST_FEW:]
        if len(recent) < TRUSTED_AFTER:
            return False, f"only {len(recent)} of this model's tasks have been checked so far"
        if recent.count(0) > 1:
            return False, f"{recent.count(0)} of this model's last {len(recent)} checked tasks were sent back"
        return True, ""

    # ---- now, or in the next pass? ----------------------------------------

    def _check_now(self, p, t, a):
        """Why this task should be checked straight away, or '' if it can wait."""
        if p["review_every"] == 1:
            return "every task is checked in this project"
        if t["rejections"]:
            return "it was sent back before"
        if t["check_now"]:
            return "it is a second try"
        if t["risky"]:
            return "it is marked risky"
        if t["tests"] and not t["tests_ok"]:
            return "its tests failed"
        return self._trusted(self._records().get(model_of(a).lower()))[1]

    def _submitted(self, p, t, a, cols):
        """A task is finished, and its tests have run."""
        self._set("tasks", t["id"], **cols)
        t = self._one("SELECT * FROM tasks WHERE id=?", t["id"])
        why = self._check_now(p, t, a)
        text = f"{a['name']} finished task {t['num']}: {t['summary']}"
        if why:
            self._set("tasks", t["id"], status="review", check_why=why)
            self._post(p["id"], a["name"], text, kind="event")
            self._assign_reviews(p)
        else:
            self._set("tasks", t["id"], status="done", done_at=time.time(), baseline="{}", checked=0, check_why="", reviewer_id=None)
            self._post(p["id"], a["name"], text + "\nIt will be checked in the next review.", kind="event")
            self._check_finished(p)
        return why

    # ---- a review of several tasks at once ---------------------------------

    def _open_pass(self, p):
        return self._one("SELECT * FROM passes WHERE project_id=? AND status IN ('open','human')", p["id"])

    def _pass_tasks(self, r):
        return self._all("SELECT * FROM tasks WHERE pass_id=? AND status='done' ORDER BY sent_at, num", r["id"])

    def _maybe_pass(self, p):
        """Start a review pass when enough work has piled up, or nothing else is left."""
        r = self._open_pass(p)
        if r and not self._pass_tasks(r):          # everything in it was undone
            self._set("passes", r["id"], status="done", done_at=time.time())
            r = None
        if r or p["phase"] != "building":
            return
        waiting = self._all("SELECT id FROM tasks WHERE project_id=? AND status='done' AND checked=0 AND pass_id IS NULL", p["id"])
        busy = self._one("SELECT 1 FROM tasks WHERE project_id=? AND status NOT IN ('done','dropped','planned','undone')", p["id"])
        if not waiting or (busy and (not p["review_every"] or len(waiting) < p["review_every"])):
            return
        num = self._one("SELECT COALESCE(MAX(num),0)+1 n FROM passes WHERE project_id=?", p["id"])["n"]
        r = self.db.execute("INSERT INTO passes(project_id,num,at) VALUES(?,?,?)", (p["id"], num, time.time())).lastrowid
        for t in waiting:
            self._set("tasks", t["id"], pass_id=r)
        self._post(p["id"], "Swampnet", f"Review {num} has started. It covers {len(waiting)} finished task{'s' if len(waiting) > 1 else ''}.", kind="event")
        self._assign_pass(p)

    def _assign_pass(self, p, grace=120):
        r = self._open_pass(p)
        if not r or r["status"] != "open":
            return
        current, waited = self._agent(r["reviewer_id"]), time.time() - r["at"] > grace
        tasks = self._pass_tasks(r)
        owners = [t["owner_id"] for t in tasks]
        if (current and owners.count(current["id"]) < len(owners)
                and not self._is_out(current) and (self._awake(current) or not waited)):
            return
        authors = [a for a in map(self._agent, owners) if a]
        families = [a["family"] for a in authors]
        need = max([self._review_need(t) for t in tasks], default=3)
        # Someone who wrote none of it is best; whoever wrote all of it can't check it.
        able = [a for a in self._agents(p["id"], joined=True) if owners.count(a["id"]) < len(owners) and not self._is_out(a)]
        able = [a for a in able if a["strength"] >= need] or able     # it covers a lot, so not a weak model
        ranked = self._rank(able, need, max(set(families), key=families.count) if families else None, work=False)
        ranked.sort(key=lambda x: owners.count(x[1]["id"]))
        awake = [x for x in ranked if self._awake(x[1])]
        pick = (awake if waited and awake else ranked)[:1]
        new = pick[0][1]["id"] if pick else None
        if new != r["reviewer_id"]:
            self._set("passes", r["id"], reviewer_id=new, why=", ".join(pick[0][2]) if pick else "")
            self._bump()

    def _pass_diff(self, p, tasks):
        """What the tasks changed together: each file before the first and after the last."""
        spans = {}
        for t in tasks:
            for r in self._changed(t):
                spans[r["path"]] = (spans.get(r["path"], (r["before"],))[0], r["after"])
        return "".join(files.diff_texts(path, self._old_text(a), self._old_text(b), a is not None, b is not None)
                       for path, (a, b) in sorted(spans.items()) if a != b)

    def _pass_text(self, a, p, r):
        every = self._pass_tasks(r)
        tasks = [t for t in every if t["owner_id"] != a["id"]]
        own = [str(t["num"]) for t in every if t["owner_id"] == a["id"]]
        rows = []
        for t in tasks:
            author = self._agent(t["owner_id"])
            rows.append(f"TASK {t['num']}: {t['title']} (by {author['name'] if author else '?'})\nAsked: {t['details'][:700]}\nDone: {t['summary'][:400]}"
                        + (f"\nReported already: see task {t['fix_num']}" if t["fix_num"] else ""))
        diff = self._pass_diff(p, tasks) or "(no file changes)"
        if len(diff) > DIFF_LIMIT:
            diff = diff[:DIFF_LIMIT] + "\n... cut here. Open the files to see the rest."
        return (f"REVIEW R{r['num']}: {len(tasks)} finished tasks, checked together\n{self._where(a, p)}\n\n" + "\n\n".join(rows)
                + (f"\n\nNOT IN THIS REVIEW: you did task {' and '.join(own)} yourself, so someone else checks that." if own else "")
                + f"\n\nALL THEIR CHANGES TOGETHER\n{diff}\n\n"
                "WHAT TO DO\nLook for real mistakes: wrong behaviour, missing parts, broken cases, tasks that don't fit together. "
                "Ignore style. Do not edit the files yourself.\nFor each task that has mistakes, run this once with that task's number:\n"
                + self._cmd(a, 'reject NUMBER "each mistake and where it is"')
                + "\nWhen you have reported them all, or if there are none, run:\n" + self._cmd(a, f'approve R{r["num"]} "what you checked"')
                + "\nIf you cannot tell, run:\n" + self._cmd(a, f'unsure R{r["num"]} "why"'))

    def _my_pass(self, a, p, args, by_task=False):
        """The open pass this agent is checking, if that is what it means."""
        r = self._open_pass(p)
        if not r or r["reviewer_id"] != a["id"] or r["status"] != "open" or not args:
            return None
        word = args[0].lower().lstrip("#")
        if by_task:
            return next(((r, t) for t in self._pass_tasks(r) if word == str(t["num"])), None)
        return r if word == f"r{r['num']}" else None

    def _pass_reject(self, a, p, r, t, notes):
        fix = self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], t["fix_num"]) if t["fix_num"] else None
        if fix and fix["status"] != "todo":
            raise Oops(f"You already reported task {t['num']}, and it is being fixed as task {fix['num']}.")
        if fix:
            self._set("tasks", fix["id"], details=fix["details"] + f"\nAlso: {notes}")
        else:
            self._record(p, t, a["name"], a["family"], "reject", notes, a)
            num = self._one("SELECT MAX(num)+1 n FROM tasks WHERE project_id=?", p["id"])["n"]
            author = self._agent(t["owner_id"])
            job = dict(title=f"Fix: {t['title']}"[:120], details=f"A review found mistakes in task {t['num']}. Fix them:\n{notes}\n\nWhat task {t['num']} was:\n{t['details']}",
                       files=json.loads(t["files"]), difficulty=t["difficulty"], risky=t["risky"], needs=json.loads(t["needs"]),
                       owner_id=author["id"] if author and author["joined_at"] and not self._is_out(author) else None)
            self._add_task(p, num, job, [], "todo", "it wrote the original")
            self.db.execute("UPDATE tasks SET check_now=1 WHERE project_id=? AND num=?", (p["id"], num))
            self._set("tasks", t["id"], fix_num=num, checked=1)
            self._post(p["id"], a["name"], f"{a['name']} found mistakes in task {t['num']}, so task {num} will fix them: {notes}", kind="event")
        return (f"Noted. Report any other task that has mistakes the same way. When you are finished, run:\n"
                + self._cmd(a, f'approve R{r["num"]} "what you checked"'))

    def _close_pass(self, p, r, who, family, notes, agent=None, record=True):
        tasks = self._pass_tasks(r)
        own = [t for t in tasks if agent and t["owner_id"] == agent["id"]]
        if own and len(own) == len(tasks):
            raise Oops(f"You did all of this work yourself, so someone else checks it. Run: {self._cmd(agent, 'next')}")
        own = [t for t in own if not t["checked"]]
        left = [t for t in tasks if not t["checked"] and t not in own]
        for t in own:                              # nobody approves its own work, so this waits for the next review
            self._set("tasks", t["id"], pass_id=None)
        for t in left:
            if record:
                self._record(p, t, who, family, "approve", notes, agent)
            self._set("tasks", t["id"], checked=1)
        self._set("passes", r["id"], status="done", notes=notes, done_at=time.time())
        done = f"approved {', '.join('task ' + str(t['num']) for t in left)}" if left else "found mistakes in every task" + (" it checked" if own else "")
        self._post(p["id"], who, f"{who} {'finished review' if record else 'skipped review'} {r['num']}" + (f" and {done}." if record else ".")
                   + (f"\n{who} did task {' and '.join(str(t['num']) for t in own)} itself, so someone else checks that." if own else "")
                   + (f"\n{notes}" if notes else ""), kind="event")
        self._check_finished(p)

    def gui_pass(self, d):
        r = self._one("SELECT * FROM passes WHERE id=? AND status IN ('open','human')", d["id"])
        if not r:
            raise Oops("That review is already finished.")
        p, do = self._project(r["project_id"]), d["do"]
        if do == "reviewer":
            g = self._agent(d.get("agent"))
            if not g or g["project_id"] != p["id"]:
                raise Oops("Pick an agent from this project.")
            if all(t["owner_id"] == g["id"] for t in self._pass_tasks(r)):
                raise Oops("Pick a different agent from the one who did the work.")
            self._set("passes", r["id"], reviewer_id=g["id"], why="chosen by you", status="open", at=time.time())
        elif do in ("approve", "skip"):
            self._close_pass(p, r, self.human, "you", "", record=do == "approve")
        else:
            raise Oops("Unknown action.")
