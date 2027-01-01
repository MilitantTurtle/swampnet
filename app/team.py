"""The owner's team: agents that are set up once and then picked for each project.

A member is a row in `agents` without a project. Picking one for a project copies it, and `member_id` says where the
copy came from. The copy has its own badge, tasks and progress.
"""
import time

from .files import Oops

TEAM = 0                         # agents.project_id of a member
ELSEWHERE = "another computer"   # agents.machine until it is set up there
SETUP = ("family", "model", "strength", "cost", "account_id", "wake", "wake_mode", "context", "effort", "card", "profile", "runs_on", "skills", "own_account")
CONNECTED = 40                   # another computer asks for its projects every 10 seconds


class Team:
    def _first_team(self):
        """For projects from before there was a team: everyone who is on one of them, set up as they were last."""
        for a in self._all("SELECT * FROM agents WHERE project_id<>? ORDER BY id DESC", TEAM):
            m = self._one("SELECT * FROM agents WHERE project_id=? AND name=?", TEAM, a["name"])
            if not m:
                m = self._copy(a, TEAM, "watcher")
            if m["family"] == a["family"]:
                self._set("agents", a["id"], member_id=m["id"])

    def _copy(self, a, pid, wake):
        new = self._add_agent(pid, a["name"], a["family"], a["strength"], a["cost"], wake, a["model"], a["account_id"], a["context"])
        self._set("agents", new["id"], wake_mode=a.get("wake_mode") or "", effort=a["effort"], skills=a["skills"], card=a["card"], profile=a["profile"], runs_on=a["runs_on"], own_account=a["own_account"], machine=ELSEWHERE if a["machine"] else None)
        return self._agent(new["id"])

    def _member(self, mid):
        m = self._agent(mid)
        if not m or m["project_id"] != TEAM:
            raise Oops("That agent isn't on your team any more.")
        return m

    def team(self):
        out = self._agents(TEAM)
        for m in out:
            m["connected"] = bool(m["machine"]) and time.time() - (m["last_seen"] or 0) < CONNECTED
            m["watch"] = self._watch_app(m)
            m["usual"] = self._usual(m)
        return out

    def gui_pick(self, d):
        """Put members on a project."""
        p = self._project(d["project"])
        for mid in d["members"]:
            m = self._member(mid)
            if self._one("SELECT id FROM agents WHERE project_id=? AND name=?", p["id"], m["name"]):
                raise Oops(f"{m['name']} is on this project already.")
            a = self._copy(m, p["id"], self._wake_in(p, m))
            self._set("agents", a["id"], member_id=m["id"], want_folder=str((d.get("folders") or {}).get(str(m["id"])) or "").strip())

    def gui_there(self, d):
        """Use a copy of the project that is on the other computer already."""
        a = self._agent(d["id"])
        if not a or not a["machine"]:
            raise Oops("That agent isn't on another computer.")
        self._set("agents", a["id"], want_folder=str(d["folder"]).strip())

    def _resolve_wake(self, p, m, mode):
        """Effective wake ('watcher' or 'self') for an agent given its wake_mode."""
        if mode in ("watcher", "self"):
            return mode
        if p and p["auto"] or m.get("machine") or m.get("runs_on") or "/" in (m.get("model") or ""):
            return "watcher"
        return "self"

    def _wake_in(self, p, m):
        """Resolve how a team member starts inside project `p`."""
        mode = m.get("wake_mode") or ""
        if mode == "follow":
            return self._resolve_wake(p, m, "follow")
        return m["wake"] if p["auto"] or m["machine"] or m["runs_on"] or "/" in (m["model"] or "") else self._family(m)["wake"]

    def _update_member(self, m, new):
        """What was changed on the team counts in its projects too. What was changed for one project only stays."""
        changed = {k: v for k, v in new.items() if k in SETUP and v != m[k]}
        for a in self._all("SELECT * FROM agents WHERE member_id=?", m["id"]) if changed else ():
            cols = dict(changed)
            if "wake" in cols or "wake_mode" in cols:
                merged = dict(m, **new)
                cols["wake"] = self._wake_in(self._project(a["project_id"]), merged)
                cols["wake_mode"] = merged.get("wake_mode") or ""
            self._set("agents", a["id"], **cols)

    def _team_call(self, m, cmd, args):
        """Another computer asks which projects this member is on, to work on them all."""
        if cmd == "about":
            return {"team": True, "name": m["name"], "project": ""}
        if cmd != "jobs":
            raise Oops("Use this badge only with the setup command.")
        new = not m["last_seen"] or time.time() - m["last_seen"] > CONNECTED
        self._set("agents", m["id"], machine=args[0][:60], last_seen=time.time())
        if new:
            self._bump()
        jobs = self._all("SELECT a.badge, a.want_folder FROM agents a JOIN projects p ON p.id=a.project_id WHERE a.member_id=? "
                         "AND a.wake='watcher' AND a.machine IS NOT NULL AND p.phase<>'finished' AND p.archived=0 ORDER BY a.id", m["id"])
        return {"jobs": [a["badge"] for a in jobs], "folders": {a["badge"]: a["want_folder"] for a in jobs if a["want_folder"]}}
