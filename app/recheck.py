"""When finished work is checked again, or turns out to need a change.

A finished task is never reopened for building. A mistake in it becomes a task of its own that fixes it, so each
change keeps its own diff, review and undo. Until that is settled, tasks that build on it don't start and aren't
approved. Once the fix is approved, the agent that made it says what it means for the later tasks. Swampnet carries
that out. Only a change to the task list itself needs the human.
"""
import json
import time

from . import files
from .files import Oops

ANSWER_TIME = 900          # seconds the agent that made a fix gets to say what it affects
SHOWN = 8000               # characters of a fix shown with that question
MAX_REOPENED = 1           # times Swampnet has a finished task checked or changed again by itself, before the human decides
ANSWERS = ("fine", "check", "redo")
OVER = ("done", "dropped", "undone")

# followups: what a fix means for other tasks. task_num: the fix. root: the task it fixed. items: the tasks asked about.
# plan: changes to the task list that the agent proposes. status: open (being asked), human (the plan part waits), done.
SCHEMA = """
CREATE TABLE IF NOT EXISTS followups(
  id INTEGER PRIMARY KEY, project_id INTEGER, task_num INTEGER, root INTEGER, agent_id INTEGER, items TEXT DEFAULT '[]',
  plan TEXT DEFAULT '', note TEXT DEFAULT '', status TEXT DEFAULT 'open', at REAL);
"""
# fixes: the finished task that this one corrects. recheck: why a finished task is being checked again, as JSON, or "".
# since: what other tasks changed after it, for whoever checks it. early: an approval that counts once what it builds on is settled.
# reopened: how often Swampnet itself had it checked or changed again.
COLUMNS = [("tasks", "fixes", "INTEGER"), ("tasks", "recheck", "TEXT DEFAULT ''"), ("tasks", "since", "TEXT DEFAULT ''"),
           ("tasks", "early", "TEXT DEFAULT ''"), ("tasks", "reopened", "INTEGER DEFAULT 0")]


def _names(nums):
    return f"task{'s' if len(nums) > 1 else ''} {', '.join(str(n) for n in nums)}"


class Recheck:
    """Part of the Hub."""

    # ---- what has to wait ------------------------------------------------

    def _numbered(self, p, num):
        """A task by its number, also when it was dropped."""
        return self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], num)

    def _open_fixes(self, p):
        return self._all("SELECT * FROM tasks WHERE project_id=? AND fixes IS NOT NULL AND status NOT IN ('done','dropped','undone') ORDER BY num", p["id"])

    def _unsettled(self, p):
        """{task number: (why tasks that build on it wait, the task they wait for)}."""
        out = {}
        for f in self._all("SELECT * FROM followups WHERE project_id=? AND status='open'", p["id"]):
            out[f["root"]] = f"waiting to hear what task {f['task_num']} changes for it", None
        for t in self._open_fixes(p):
            out[t["fixes"]] = f"waiting for task {t['num']}, which corrects task {t['fixes']}", t
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND recheck<>'' AND status IN ('review','stuck')", p["id"]):
            out[t["num"]] = f"waiting for task {t['num']}, which is being checked again", t
        return out

    def _builds_on(self, p, t):
        """The numbers of all tasks that this one follows on from, however far back."""
        after = {r["num"]: json.loads(r["after"]) for r in self._all("SELECT num, after FROM tasks WHERE project_id=?", p["id"])}
        seen, todo = set(), json.loads(t["after"])
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo += after.get(n, [])
        return seen

    def _held(self, p, t):
        """(why, blocking task or None) while finished work that `t` builds on isn't settled, or None."""
        unsettled = self._unsettled(p)
        if not unsettled:
            return None
        for n in sorted(self._builds_on(p, t) & set(unsettled)):
            return unsettled[n]
        if t["recheck"]:                   # one check after the last change, not one after each
            for o in self._open_fixes(p):
                if o["num"] != t["num"] and files.scopes_overlap(json.loads(t["files"]), json.loads(o["files"])):
                    return f"waiting for task {o['num']}, which changes the same files", o
        return None

    def _being_fixed(self, p, t):
        """A fix that is under way in the files of a task whose review waits for it."""
        return next((o for o in self._open_fixes(p) if o["num"] != t["num"] and o["status"] != "todo"
                     and files.scopes_overlap(json.loads(t["files"]), json.loads(o["files"]))), None)

    def _list_waits(self, p, t):
        """Is its agent's proposal to change or drop this task still with the human?"""
        for f in self._all("SELECT plan FROM followups WHERE project_id=? AND status='human'", p["id"]):
            plan = json.loads(f["plan"])
            if t["num"] in plan["drop"] or any(c["num"] == t["num"] for c in plan["change"]):
                return True
        return False

    def _reviews_for(self, a, p):
        """The reviews this agent can do now."""
        return [t for t in self._all("SELECT * FROM tasks WHERE project_id=? AND reviewer_id=? AND status='review' ORDER BY sent_at", p["id"], a["id"])
                if not t["early"] and not self._held(p, t)]

    def _followup_open(self, p):
        return self._one("SELECT 1 FROM followups WHERE project_id=? AND status IN ('open','human')", p["id"])

    # ---- checking a finished task again ------------------------------------

    def _check_again(self, p, t, why, fix=None, reviewer=None):
        """`fix`: the task whose changes are the reason, if it isn't the human's wish."""
        again = dict(at=time.time(), why=why, fixes=[fix["num"]] if fix else [], avoid=[fix["owner_id"]] if fix else [])
        self._set("tasks", t["id"], status="review", recheck=json.dumps(again), early="", pass_id=None, check_why="", need_strength=0,
                  reviewer_id=reviewer["id"] if reviewer else None, review_why="chosen by you" if reviewer else "")

    def _asked_again(self, t):
        """When its review was asked for."""
        return max(t["sent_at"] or 0, json.loads(t["recheck"])["at"] if t["recheck"] else 0)

    def _recheck_text(self, a, p, t):
        n, author, again = t["num"], self._agent(t["owner_id"]), json.loads(t["recheck"])
        if again["fixes"]:
            diff = "".join(self._diff(r) for num in again["fixes"] for r in self._changed(self._numbered(p, num)))
            head = "WHAT THOSE TASKS CHANGED"
            job = "Only check whether this task's work is still right after those changes. Everything else was checked before."
        else:
            diff, head = t["diff"], "ITS CHANGES WHEN IT WAS HANDED IN. Later tasks may have changed these files since, so look at the files too"
            job = "Look for real mistakes in what this task did: wrong behaviour, missing parts, broken cases."
        diff = diff or "(no file changes to show)"
        if len(diff) > 24000:
            diff = diff[:24000] + "\n... cut here. Open the files to see the rest."
        return (f"CHECK TASK {n} AGAIN: {t['title']}\nIt was finished before, by {author['name'] if author else '?'}. {again['why']}\n{self._where(a, p)}\n\n"
                f"WHAT WAS ASKED\n{t['details']}\n\nWHAT THEY SAY THEY DID\n{t['summary']}\n" + self._since_text(t) + self._needs_review(t) + self._vision_hint(a, p)
                + "\nITS FILES\n" + "\n".join("- " + f for f in json.loads(t["files"])) + f"\n\n{head}\n{diff}\n\nWHAT TO DO\n{job} "
                "Ignore style. Do not edit the files yourself.\nIf it is right, run:\n" + self._cmd(a, f'approve {n} "what you checked"')
                + "\nIf it has mistakes, run:\n" + self._cmd(a, f'reject {n} "each mistake and where it is"')
                + "\nIf you cannot tell, run:\n" + self._cmd(a, f'unsure {n} "why"'))

    @staticmethod
    def _since_text(t):
        return f"\nCHANGED SINCE THEN\n{t['since']}\n" if t["since"] else ""

    def _correct(self, p, t, who, title, details, why, again=False):
        """A finished task needs work, which becomes a task of its own. Returns its number."""
        num = self._one("SELECT MAX(num)+1 n FROM tasks WHERE project_id=?", p["id"])["n"]
        author = self._agent(t["owner_id"])
        job = dict(title=f"{title}: {t['title']}"[:120], details=f"{details}\n\nWhat task {t['num']} was:\n{t['details']}",
                   files=json.loads(t["files"]), difficulty=t["difficulty"], risky=t["risky"], needs=json.loads(t["needs"]),
                   owner_id=author["id"] if author and author["joined_at"] and not self._is_out(author) else None)
        self._add_task(p, num, job, [], "todo", "it wrote the original")
        self.db.execute("UPDATE tasks SET check_now=1, fixes=? WHERE project_id=? AND num=?", (t["fixes"] or t["num"], p["id"], num))
        self._set("tasks", t["id"], status="done", fix_num=num, checked=1, recheck="", since="", early="")
        self._post(p["id"], who, why.format(num=num), kind="event")
        return num

    def _found_mistakes(self, p, t, who, notes):
        return self._correct(p, t, who, "Fix", f"A review found mistakes in task {t['num']}. Fix them:\n{notes}",
                             f"{who} found mistakes in task {t['num']}, so task {{num}} will fix them: " + notes.replace("{", "{{").replace("}", "}}"))

    def _approve_early(self, a, p, t, notes):
        """What it builds on is being checked or fixed. The approval is kept, and counts if nothing changes."""
        self._set("tasks", t["id"], early=json.dumps(dict(agent=a["id"], notes=notes)))
        return self._then_next(a, f"Saved. What task {t['num']} builds on isn't settled yet. Your approval counts if nothing changes there. "
                                  "Otherwise you are asked to look again.")

    # ---- after a fix --------------------------------------------------------

    def _affected(self, p, fix):
        """The later tasks that build on what was fixed or share a file that the fix changed."""
        root = self._numbered(p, fix["fixes"])
        changed = {r["path"] for r in self._changed(fix)}
        busy, out = {t["fixes"] for t in self._open_fixes(p)}, []
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND fixes IS NULL AND num<>? AND status NOT IN ('dropped','undone','planned') ORDER BY num",
                           p["id"], root["num"]):
            if t["num"] in busy:           # it is being corrected anyway, with the files as they are now
                continue
            shares = []
            if t["started_at"] and t["started_at"] > (root["started_at"] or 0):
                own = {r["path"] for x in [t, *self._all("SELECT * FROM tasks WHERE project_id=? AND fixes=?", p["id"], t["num"])] for r in self._changed(x)}
                scope = json.loads(t["files"])
                shares = sorted(f for f in changed if (f in own if own else any(files.matches(f, s) for s in scope)))
            builds = root["num"] in self._builds_on(p, t)
            if builds or shares:
                out.append(dict(num=t["num"], builds=builds, shares=shares))
        return out

    def _after_fix(self, p, fix):
        """A fix was approved. Ask the agent that made it what it means for the tasks after it."""
        changed = [r["path"] for r in self._changed(fix)]
        if not changed:
            return
        self._settle_baselines(p, changed)         # a task whose review waited for this didn't make these changes
        items = self._affected(p, fix)
        if not items:
            return
        self.db.execute("INSERT INTO followups(project_id,task_num,root,agent_id,items,at) VALUES(?,?,?,?,?,?)",
                        (p["id"], fix["num"], fix["fixes"], fix["owner_id"], json.dumps(items), time.time()))
        who = self._agent(fix["owner_id"])
        self._post(p["id"], "Swampnet", f"{who['name'] if who else 'Its agent'} is asked what task {fix['num']} changes for {_names([i['num'] for i in items])}.", kind="event")

    def _followup_for(self, a, p):
        return self._one("SELECT * FROM followups WHERE project_id=? AND agent_id=? AND status='open' ORDER BY id", p["id"], a["id"])

    def _followup_text(self, a, p, f):
        n, fix, items = f["task_num"], self._numbered(p, f["task_num"]), json.loads(f["items"])
        diff = "".join(self._diff(r) for r in self._changed(fix))
        if len(diff) > SHOWN:
            diff = diff[:SHOWN] + "\n... cut here. Open the files to see the rest."
        rows = []
        for i in items:
            t = self._numbered(p, i["num"])
            if t["status"] in OVER[1:]:
                continue
            why = ([f"builds on task {f['root']}"] if i["builds"] else []) + ([f"also changed {', '.join(i['shares'][:5])}"] if i["shares"] else [])
            state = "finished" if t["status"] == "done" or t["recheck"] else "not started" if t["status"] == "todo" else "being worked on"
            rows.append(f"TASK {t['num']}: {t['title']} ({state}, {' and '.join(why)})\nAsked: {t['details'][:500]}" + (f"\nDone: {t['summary'][:300]}" if t["summary"] else ""))
        answers = " ".join(f"{n}=ANSWER" for n in self._asked_nums(p, f))
        example = json.dumps({"drop": [7], "change": [{"num": 8, "details": "all it should do now"}],
                              "add": [{"title": "...", "details": "...", "files": ["src/app.py"], "difficulty": "easy", "after": [8]}]})
        return (f"WHAT DOES YOUR FIX CHANGE FOR THE OTHER TASKS?\nYou corrected task {f['root']} in task {n}: {fix['summary']}\n{self._where(a, p)}\n\n"
                f"YOUR CHANGES\n{diff}\n\nTASKS IT MAY AFFECT\n" + "\n\n".join(rows) + "\n\n"
                "WHAT TO DO\nWork out for each of these tasks whether your fix affects it. Look at the files if you need to. Don't change any files.\n"
                "Replace each ANSWER with one word:\n- fine: it is still right as it is\n- check: it may be affected, so somebody should look\n"
                "- redo: it has to change because of your fix\n"
                "Put in the quotes what whoever works on them has to know about your fix. Then run this once:\n" + self._cmd(a, f'affects {n} {answers} "what they need to know"')
                + f"\n\nOnly if the task list itself is now wrong, run another command before that one. {self.human} then decides about it. "
                "Save a file outside the project folder with the tasks that haven't started and should be dropped or changed, and tasks to add. Leave out what you don't need:\n"
                f"{example}\nThen run:\n" + self._cmd(a, f"replan {n} PATH-TO-FILE"))

    def _asked_nums(self, p, f):
        nums = [i["num"] for i in json.loads(f["items"])]
        return [n for n in nums if self._numbered(p, n)["status"] not in OVER[1:]]

    def _my_followup(self, a, p, args):
        word = args[0].lstrip("#") if args else ""
        f = self._followup_for(a, p)
        if not f or word != str(f["task_num"]):
            raise Oops(f"You are not being asked about that task. Run: {self._cmd(a, 'next')}")
        return f

    def _do_affects(self, a, p, args):
        f = self._my_followup(a, p, args)
        said, words = {}, []
        for x in args[1:]:
            num, eq, answer = x.strip().strip(",").lstrip("#").partition("=")
            if eq and num.isdecimal() and not words:
                said[int(num)] = answer.strip().lower()
            else:
                words.append(x)
        nums = self._asked_nums(p, f)
        wrong = [n for n in nums if said.get(n) not in ANSWERS]
        if wrong:
            raise Oops(f"Say fine, check or redo for {_names(wrong)}. For example: " + self._cmd(a, f"affects {f['task_num']} "
                       + " ".join(f"{n}={said[n] if said.get(n) in ANSWERS else 'check'}" for n in nums) + ' "what they need to know"'))
        note = " ".join(words).strip()
        if not note and any(said[n] != "fine" for n in nums):
            raise Oops("Add in quotes what whoever works on those tasks has to know about your fix.")
        self._settle_followup(p, f, said, note, a["name"])
        return self._then_next(a, "Saved." + (f" {self.human} decides about the task list." if f["plan"] else ""))

    def _do_replan(self, a, p, args):
        f = self._my_followup(a, p, args)
        try:
            raw = json.loads(args[1] if args[1:] else "")
        except ValueError as e:
            raise Oops(f"The file is not valid JSON: {e}. Fix it and run the same command again.")
        if not isinstance(raw, dict) or not all(isinstance(raw.get(k) or [], list) for k in ("drop", "change", "add")):
            raise Oops('The file must be like {"drop": [7], "change": [...], "add": [...]}.')
        waiting = {t["num"]: t for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='todo'", p["id"])}
        every = {t["num"] for t in self._tasks(p)}

        def not_started(n):
            if type(n) is not int or n not in waiting:
                raise Oops(f"Task {n} can't be dropped or changed, because it has started or doesn't exist. Use the affects command for those.")
            return n

        plan = dict(drop=[not_started(n) for n in raw.get("drop") or []], change=[], add=[])
        for c in raw.get("change") or []:
            if not isinstance(c, dict):
                raise Oops('"change" must be a list like [{"num": 8, "details": "..."}].')
            old = waiting[not_started(c.get("num"))]
            new = dict(title=old["title"], details=old["details"], files=json.loads(old["files"]), difficulty=old["difficulty"])
            new.update({k: c[k] for k in new if c.get(k)})
            new = self._valid_task(new, open_ok=True)
            plan["change"].append(dict(num=old["num"], was=old["details"], **{k: new[k] for k in ("title", "details", "files", "difficulty")}))
        for c in raw.get("add") or []:
            if not isinstance(c, dict):
                raise Oops('"add" must be a list of tasks.')
            after = c.get("after") or []
            if not isinstance(after, list) or not all(type(n) is int and n in every for n in after):
                raise Oops('"after" must be a list of numbers of existing tasks.')
            plan["add"].append(dict(self._check_needs(p, self._valid_task(c)), after=after))
        if not any(plan.values()):
            raise Oops("That file changes nothing. If the task list is fine, leave this step out.")
        self._set("followups", f["id"], plan=json.dumps(plan))
        nums = self._asked_nums(p, f)
        return (f"Saved. {self.human} will decide about it. Now answer for the tasks themselves:\n"
                + self._cmd(a, f"affects {f['task_num']} " + " ".join(f"{n}=ANSWER" for n in nums) + ' "what they need to know"'))

    def _settle_followup(self, p, f, said, note, who):
        """Carry out what the agent said. `who` is None when it didn't answer."""
        fix, done = self._numbered(p, f["task_num"]), {}
        self._set("followups", f["id"], status="human" if f["plan"] else "done", note=note, at=time.time())
        changed = [r["path"] for r in self._changed(fix)]
        line = (f"Task {fix['num']} corrected task {f['root']} and changed {', '.join(changed[:8])}{' and more' if len(changed) > 8 else ''}: {fix['summary']}"
                + (f"\n{who} says: {note}" if who and note else ""))
        busy = {t["fixes"] for t in self._open_fixes(p)}
        for i in json.loads(f["items"]):
            t, answer = self._numbered(p, i["num"]), said.get(i["num"], "check")
            if t["status"] in ("dropped", "undone", "planned") or t["num"] in busy:
                continue
            finished = t["status"] == "done" or bool(t["recheck"])
            if answer == "fine" and i["shares"] and (finished or t["early"]):
                answer = "check"           # an agent can overlook something, and it changed the same file
            if answer != "fine":
                answer = self._carry_out(p, t, answer, fix, line, finished)
            done.setdefault(answer, []).append(t["num"])
        words = [(k, text) for k, text in (("redo", "Has to change"), ("check", "Checked again"), ("told", "Gets a note about it"), ("human", f"Waits for {self.human}"), ("fine", "Still fine")) if done.get(k)]
        if words:
            self._post(p["id"], who or "Swampnet", (f"{who} looked at what task {fix['num']} changes." if who else f"Nobody said what task {fix['num']} changes, so the tasks it may affect are checked.")
                       + "".join(f"\n{text}: {_names(done[k])}." for k, text in words) + (f"\n{note}" if note and who else ""), kind="event")
        if f["plan"]:
            self._post(p["id"], "Swampnet", f"{who or 'Its agent'} thinks the task list has to change after task {fix['num']}, so {self.human} needs to decide.", kind="event")
        self._assign_reviews(p)
        self._check_finished(p)
        self._bump()

    def _carry_out(self, p, t, answer, fix, line, finished):
        """Act on "check" or "redo" for one task. Returns what was done."""
        since = (t["since"] + "\n" if t["since"] else "") + line
        owner = self._agent(t["owner_id"])
        if not finished:
            if t["status"] == "review":
                self._set("tasks", t["id"], since=since, early="")
                if answer == "redo":
                    self._set("tasks", t["id"], status="changes", check_now=1, note=f"Something it builds on or shares was changed. Bring your work in line with that.\n{line}")
                    return "redo"
                return "check"
            if t["status"] in ("doing", "changes", "testing"):
                self._set("tasks", t["id"], since=since)
                if owner:
                    self._post(p["id"], "Swampnet", f"This matters for your task {t['num']}. {line}", owner["name"])
            elif t["status"] == "todo":
                self._set("tasks", t["id"], details=f"{t['details']}\n\nChanged since this was planned:\n{line}")
            else:
                self._set("tasks", t["id"], since=since, note=f"{t['note']}\n\n{line}")
            return "told"
        if answer == "check" and t["status"] == "done" and not t["checked"]:
            self._set("tasks", t["id"], since=since, pass_id=None)       # the next review covers it, and says this
            return "check"
        if t["recheck"] and t["status"] == "review" and answer == "check":
            again = json.loads(t["recheck"])
            if again["fixes"]:
                again["fixes"].append(fix["num"])
            again["avoid"].append(fix["owner_id"])
            self._set("tasks", t["id"], recheck=json.dumps(again), since=since, early="")
            return "check"
        if t["recheck"] and t["status"] == "stuck":
            self._set("tasks", t["id"], since=since, note=f"{t['note']}\n\n{line}")
            return "human"
        if not t["recheck"]:               # else this was counted when its check began
            if t["reopened"] >= MAX_REOPENED:
                self._check_again(p, t, "Another change may affect it.", fix)
                self._set("tasks", t["id"], status="stuck", since=since, note=(
                    f"This finished task was opened again before, and now {'has to change' if answer == 'redo' else 'may be affected'} once more. "
                    f"Approve it if it is fine, or send it back with what to change.\n\n{line}"))
                return "human"
            self._set("tasks", t["id"], reopened=t["reopened"] + 1)
        if answer == "redo":
            self._set("tasks", t["id"], pass_id=None)
            self._correct(p, t, "Swampnet", "Update", f"Task {t['num']} was finished, but something it builds on or shares was changed after that. Bring it in line:\n{since}",
                          f"Task {{num}} will bring task {t['num']} in line with task {fix['num']}.")
            return "redo"
        self._check_again(p, t, "Another task then changed something it builds on or shares.", fix)
        self._set("tasks", t["id"], since=since)
        return "check"

    def _settle_again(self, p):
        """What can change by itself: agents that don't answer, and approvals that were waiting."""
        if p["paused"]:
            return
        for f in self._all("SELECT * FROM followups WHERE project_id=? AND status='open'", p["id"]):
            fix, g = self._numbered(p, f["task_num"]), self._agent(f["agent_id"])
            if fix["status"] != "done":                  # it was undone, so there is nothing to ask
                self._set("followups", f["id"], status="done")
                self._check_finished(p)
            elif (not g or self._is_out(g) or g["hold"] != "now" and time.time() - max(f["at"], self.began) > ANSWER_TIME
                  and (self.polling.get(g["id"]) or not self._awake(g))):      # a paused one can't answer; _release gives it the full time again
                self._settle_followup(p, f, {i["num"]: "check" for i in json.loads(f["items"])}, "", None)
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='review' AND early<>''", p["id"]):
            if self._held(p, t):
                continue
            early = json.loads(t["early"])
            g = self._agent(early["agent"])
            self._set("tasks", t["id"], early="")
            if g and g["id"] != t["owner_id"]:
                self._record(p, t, g["name"], g["family"], "approve", early["notes"], g)
                self._finish(p, dict(t, early=""), g["name"], early["notes"])
            self._bump()

    # ---- what the human can do ------------------------------------------------

    def gui_recheck(self, d):
        """Have a finished task checked again, by the agent they pick or the best one."""
        t, p = self._task_by_id(d)
        if t["status"] != "done":
            raise Oops("Only a finished task can be checked again.")
        fix = next((f for f in self._open_fixes(p) if f["fixes"] == (t["fixes"] or t["num"])), None)
        if fix:
            raise Oops(f"Task {fix['num']} is correcting this already. Wait until that is finished.")
        g = self._agent(d["agent"]) if d.get("agent") else None
        if d.get("agent") and (not g or g["project_id"] != p["id"] or not g["joined_at"]):
            raise Oops("Pick an agent from this project.")
        if g and g["id"] == t["owner_id"]:
            raise Oops("Pick a different agent from the one who did the work.")
        note = str(d.get("note") or "").strip()
        self._set("projects", p["id"], phase="building")
        self._check_again(p, t, f"{self.human} wants it checked again" + (f": {note}" if note else "."), reviewer=g)
        self._set("tasks", t["id"], reopened=0)
        self._post(p["id"], self.human, f"{self.human} wants task {t['num']} checked again{' by ' + g['name'] if g else ''}: {t['title']}" + (f"\n{note}" if note else ""), kind="event")
        self._assign_reviews(self._project(p["id"]))

    def gui_followup(self, d):
        """Accept or turn down the changes to the task list that came out of a fix."""
        f = self._one("SELECT * FROM followups WHERE id=? AND status='human'", d["id"])
        if not f:
            raise Oops("That is settled already.")
        p, plan, left, skipped = self._project(f["project_id"]), json.loads(f["plan"]), [], []
        self._set("followups", f["id"], status="done")
        if d.get("ok"):
            waiting = {t["num"]: t for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='todo'", p["id"])}
            for n in plan["drop"]:
                if n in waiting:
                    self._set("tasks", waiting[n]["id"], status="dropped", asked_id=None, done_at=time.time(), baseline="{}")
                    left.append(f"dropped task {n}")
                else:
                    skipped.append(n)
            for c in plan["change"]:
                if c["num"] in waiting and c["num"] not in plan["drop"]:
                    self._set("tasks", waiting[c["num"]]["id"], title=c["title"], details=c["details"], files=json.dumps(c["files"]), difficulty=c["difficulty"])
                    left.append(f"changed task {c['num']}")
                elif c["num"] not in plan["drop"]:
                    skipped.append(c["num"])
            for c in plan["add"]:
                num = self._one("SELECT MAX(num)+1 n FROM tasks WHERE project_id=?", p["id"])["n"]
                self._add_task(p, num, c, c["after"], "todo")
                left.append(f"added task {num}")
            self._post(p["id"], self.human, f"{self.human} {', '.join(left) or 'changed nothing'}." + (f" {_names(skipped).capitalize()} had started already, so nothing changed there." if skipped else ""), kind="event")
        else:
            self._post(p["id"], self.human, f"{self.human} left the task list as it is.", kind="event")
        self._check_finished(p)

    def _followups(self, pid):
        """For the page: those being asked, and those that wait for the human."""
        return [dict(f, items=json.loads(f["items"]), plan=json.loads(f["plan"]) if f["plan"] else None)
                for f in self._all("SELECT * FROM followups WHERE project_id=? AND status IN ('open','human') ORDER BY id", pid)]
