"""Which model really did the work, how hard it was set to think, and which helpers (subagents) it used.

What an app reports by itself counts as known. Otherwise the agent says it, and the page shows it as that, because a model
can be wrong about itself. The owner can correct it for each task.
"""
import re
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS helpers(
  id INTEGER PRIMARY KEY, project_id INTEGER, agent_id INTEGER, agent TEXT, task_id INTEGER, ref TEXT DEFAULT '',
  model TEXT DEFAULT '', effort TEXT DEFAULT '', job TEXT DEFAULT '', told INTEGER DEFAULT 0, seen INTEGER DEFAULT 0, at REAL, ended REAL);
"""
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
UNKNOWN = ("", "unknown", "none", "n/a", "default", "auto", "inherit")
SAME = 900                # seconds between saying that a helper starts and its app showing it


def plain(name):
    """One name for a model, however it is written: "claude-opus-5-6-20260101" and "Opus 5.6" are both "Opus 5.6"."""
    name = " ".join(str(name or "").replace("`", "").split())[:80]
    if name.lower() in UNKNOWN:
        return ""
    if "/" in name:                          # the way OpenRouter and OpenCode write them is exact already
        return name
    name = re.sub(r"\s*[\[(].*$", "", name)
    words = [w for w in re.split(r"[-_\s]+", name) if not re.fullmatch(r"\d{6,8}|latest|preview", w, re.I)]
    kind = next((w for w in words if w.lower() in ("opus", "sonnet", "haiku", "fable")), None)
    version = [w for w in words if re.fullmatch(r"v?\d+(\.\d+)*", w)]
    if kind:
        return " ".join([kind.capitalize()] + ([".".join(version)] if version else []))
    if words and words[0].lower() in ("gemini", "gpt", "glm"):
        rest = [w.capitalize() for w in words[1:] if w not in version and w.lower() not in EFFORTS]
        first = "Gemini" if words[0].lower() == "gemini" else words[0].upper()
        return " ".join([first] + ([".".join(version)] if version else []) + rest)
    return name


def effort_in(text):
    """An effort level, also from a model name like "Gemini 3.5 Pro (High)"."""
    text = str(text or "").lower()
    return next((w for w in re.split(r"[^a-z]+", text) if w in EFFORTS), "")


class Who:
    """Part of the Hub."""

    def _is_now(self, a, model, effort, by):
        """What an agent runs on. What it says about itself never replaces what its app reported while a watcher starts it."""
        cols = {}
        for k, v in (("model", plain(model)), ("effort", effort_in(effort))):
            if v and not (by == "says" and a[f"now_{k}_by"] == "app" and (a["wake"] == "watcher" or k == "effort" and a["family"] == "claude")):
                cols.update({f"now_{k}": v, f"now_{k}_by": by})
        if cols:
            self._set("agents", a["id"], **cols)

    def _do_ran(self, a, p, args):
        """Its watcher read this from the app's own report."""
        self._is_now(a, *(args + ["", ""])[:2], "app")
        return ""

    def _says_who(self, a, args):
        """Takes --model and --effort out of a command."""
        said, rest, it = {}, [], iter(args)
        for x in it:
            m = re.fullmatch(r"--(model|effort)(?:=(.*))?", x, re.S)
            if m:
                said[m[1]] = m[2] if m[2] is not None else next(it, "")
            else:
                rest.append(x)
        if said:
            self._is_now(a, said.get("model"), said.get("effort") or effort_in(said.get("model")), "says")
        return rest

    @staticmethod
    def _knows_itself(a):
        """Does Swampnet know the model without asking?"""
        return "/" in (a["model"] or "") or bool(a["runs_on"]) or a["now_model_by"] == "app" and a["wake"] == "watcher"

    def _who_flags(self, a):
        return "" if self._knows_itself(a) else " --model MODEL --effort LEVEL"

    def _who_hint(self, a):
        return ("" if self._knows_itself(a) else "\nMODEL and LEVEL are what this conversation runs on now, such as \"Opus 5.6\" and high, as far as "
                "your app tells you. Write unknown rather than guess.")

    def _who_did(self, a):
        """The columns of a task that keep who did it."""
        a = self._agent(a["id"])
        exact = "/" in (a["model"] or "") or a["runs_on"]
        model, by = (a["model"], "app") if exact else (a["now_model"], a["now_model_by"])
        effort, how = (a["effort"], "app") if exact and a["effort"] else (a["now_effort"], a["now_effort_by"])
        return dict(did_model=model or "", did_by=by if model else "", did_effort=effort or "", did_effort_by=how if effort else "")

    # ---- helpers

    def _helper_task(self, a):
        t = self._one("SELECT id FROM tasks WHERE owner_id=? AND status IN ('doing','changes') ORDER BY status LIMIT 1", a["id"]) or self._one(
            "SELECT id FROM tasks WHERE reviewer_id=? AND status='review' LIMIT 1", a["id"])
        return t["id"] if t else None

    def _helper_told(self, a, model, effort, job):
        self.db.execute("INSERT INTO helpers(project_id,agent_id,agent,task_id,model,effort,job,told,at) VALUES(?,?,?,?,?,?,?,1,?)",
                        (a["project_id"], a["id"], a["name"], self._helper_task(a), plain(model), effort_in(effort) or effort_in(model), job, time.time()))

    def _helpers_end(self, a):
        self.db.execute("UPDATE helpers SET ended=? WHERE agent_id=? AND ended IS NULL", (time.time(), a["id"]))

    def _do_helper(self, a, p, args):
        """Its app showed a helper: an id, and what is known of its model, effort and job. Comes again when more is known."""
        ref, model, effort, job = (args + [""] * 4)[:4]
        h = self._one("SELECT * FROM helpers WHERE agent_id=? AND ref=?", a["id"], ref) or self._one(
            "SELECT * FROM helpers WHERE agent_id=? AND ref='' AND told=1 AND at>? ORDER BY id", a["id"], time.time() - SAME)
        if not h:
            self.db.execute("INSERT INTO helpers(project_id,agent_id,agent,task_id,ref,job,at) VALUES(?,?,?,?,?,?,?)",
                            (p["id"], a["id"], a["name"], self._helper_task(a), ref, job[:300], time.time()))
            h = self._one("SELECT * FROM helpers WHERE agent_id=? AND ref=?", a["id"], ref)
            self._post(p["id"], a["name"], f"{a['name']} started a helper without saying so: {job[:300] or 'its job is not known'}", kind="event")
        self._set("helpers", h["id"], ref=ref, seen=1, model=plain(model) or h["model"], effort=effort_in(effort) or h["effort"])
        return ""
