"""Work that an agent, or the company behind its model, won't do.

An agent can decline a task itself (`refuse`). Its model's safety check can also stop it in the middle: the app then
reports an error, and its watcher sends `blocked`. Both end the same way: nobody sends the same request again, only that
piece of work stops, and the owner decides, or one other agent is asked first if the owner chose that (projects.ask_other).

Nothing here rewords a request to get it past a safety check.
"""
import json
import re
import time

COLUMNS = [("agents", "blocks", "INTEGER DEFAULT 0")]      # how often in a row its model's safety check stopped it
TOO_OFTEN = 3                                              # after that the agent is set aside

# What may cost the owner something always goes to the owner. It's better to ask once too often.
HARM = re.compile(r"\b(delet|eras|wip(e|ing)|destr[ou]|overwrit|truncat|uninstall|reformat|format(s|ting)? .{0,20}(disk|drive|partition|card)|factory.?reset|"
                  r"flash(es|ing)? |brick|corrupt|data loss|los(e|es|ing) .{0,20}(data|files|work)|drop(s|ping)? .{0,12}(table|database)|rm -|rmdir|"
                  r"(remov|damag|harm|break|mess)\w* .{0,40}(files?|folders?|data|disks?|drives?|system|pc|computer|machine))", re.I)


class Refusals:
    """Part of the Hub."""

    def _careful(self):
        return (f"CAREFUL: a refusal can be overcautious, or it can be right. Don't do any of this if it could delete, overwrite or damage {self.human}'s "
                f"files, settings or computer in any way. If you aren't sure, leave it to {self.human}.")

    def _declined(self, a, p, t, why, stopped=False):
        """The task stops. One other agent is asked about it, once, if the owner chose that. Otherwise, and after that, it is the owner's.
        `stopped`: its model's safety check did it, so agents of the same family aren't asked. Returns whether another one is."""
        before, no = json.loads(t["refusals"]), "was stopped on" if stopped else "won't do"
        said = f"{a['name']} {no} this. Refusal: {why}"
        self._save_after(p, t)
        self._set("agents", a["id"], sub_model=None, sub_job=None, sub_at=None)
        self._set("tasks", t["id"], refusals=json.dumps(before + [{"name": a["name"], "why": why}]))
        self._post(p["id"], a["name"], f"{a['name']} {no} task {t['num']}: {t['title']}\nRefusal: {why}", kind="event")
        harm, ranked = HARM.search(f"{why}\n{t['title']}\n{t['details']}"), []
        if p["ask_other"] and not before and not harm:
            others = [g for g in self._team(p) if g["id"] != a["id"] and self._model_ready(g) and not (stopped and g["family"] == a["family"])]
            ranked = self._rank(others, max(4, self._review_need(t)), a["family"], work=False)      # a judgement call, so a capable one
        if ranked:
            other = ranked[0][1]
            self._set("tasks", t["id"], status="refused", asked_id=other["id"], sent_at=time.time(), note=said)
            self._post(p["id"], "Swampnet", f"{other['name']} is asked whether it can take task {t['num']}, or whether {self.human} should look first.", kind="event")
            return True
        if p["ask_other"] and not before and harm:
            said += f"\n\nNo other agent was asked, because this may be about deleting or damaging something (\"{' '.join(harm.group(0).split())}\")."
        self._refusal_to_human(p, t, said)
        return False

    def _do_blocked(self, a, p, args):
        """Its model's safety check stopped it, and its app has been ended. args: the category, the explanation (both may be
        empty), and "resumed" if it was going on with an earlier conversation."""
        category, text, resumed = (args + ["", "", ""])[:3]
        why = f"Its model's safety check stopped it{f' ({category[:40]})' if category else ''}. " + (
            f"It said: {' '.join(text.split())[:400]}" if text.strip() else "It gave no reason, so why isn't known. This also happens with harmless work.")
        self._clock_off(owner=a["id"])
        blocks = a["blocks"] + 1
        self._set("agents", a["id"], talk="", blocks=blocks)        # that conversation would only be stopped again
        began = a["ran_at"] or 0
        if not resumed and self.spoke.get(a["id"], 0) < began and began > self.began:
            self._put_aside(p, a, f"{why} That was before it got any work, so it isn't about a task. The project's own instructions, such as CLAUDE.md, may be the cause.")
            return ""
        if not self._stop_work(a, p, why):
            self._put_aside(p, a, why)
        elif blocks >= TOO_OFTEN:
            self._put_aside(p, a, f"Its model's safety check stopped it {blocks} times in a row. Look at those tasks before you press Try again.")
        return ""

    def _stop_work(self, a, p, why):
        """Take what it was on out of its hands. False if that isn't possible, and it would be started on the same thing again."""
        if p["phase"] != "building" or self._open_question(a, p):
            return False
        f, r = self._followup_for(a, p), self._open_pass(p)
        if f:
            self._post(p["id"], "Swampnet", f"{a['name']} was stopped while it looked at what task {f['task_num']} changes. {why}", kind="alert")
            self._settle_followup(p, f, {i["num"]: "check" for i in json.loads(f["items"])}, "", None)
            return True
        if r and r["reviewer_id"] == a["id"] and r["status"] == "open":
            self._set("passes", r["id"], status="human", notes=f"{a['name']} was stopped while checking. {why}")
            self._post(p["id"], "Swampnet", f"{a['name']} was stopped on review {r['num']}, so {self.human} needs to look. {why}", kind="event")
            return True
        t = self._asked_about(a, p)
        if t:
            self._refusal_to_human(p, t, f"{t['note']}\n\n{a['name']} was asked too, but was stopped. {why}")
            return True
        t = min(self._reviews_for(a, p) + self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('changes','doing')", p["id"], a["id"]),
                key=lambda t: t["num"], default=None)
        if t and t["status"] == "review":
            self._set("tasks", t["id"], status="stuck", note=f"{a['name']} was stopped while checking this. {why}")
            self._post(p["id"], "Swampnet", f"{a['name']} was stopped while checking task {t['num']}, so {self.human} needs to check it. {why}", kind="event")
        elif t:
            self._declined(a, p, t, why, stopped=True)
        else:                              # a message that it has read, for example
            self._post(p["id"], "Swampnet", f"{a['name']} was stopped before it finished its answer. {why}", kind="alert")
        return True
