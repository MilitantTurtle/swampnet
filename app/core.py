"""Swampnet's rules: projects, messages, planning, tasks and reviews.

One Hub owns the SQLite database. Every public method takes the lock, so agents
can call in at the same moment without overwriting each other. Agents only ever
see plain text telling them the one thing to do next.
"""
import difflib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time

from . import checks, direct, files, handover, notes, pause, points, recheck, refusals, routing, signin, skills, sync, undo, usage, who
from .checks import Checks, model_of
from .estimate import REVIEW, WRITING, Estimate
from .direct import Direct
from .files import Oops
from .notes import Notes
from .pause import Pause
from .places import Places
from .points import Points
from .projects import Projects
from .recheck import Recheck
from .refusals import Refusals
from .rules import MOST, Rules
from .signin import SignIn
from .speed import Speed
from .sync import Sync
from .team import ELSEWHERE, TEAM, Team
from .undo import Undo
from .usage import Usage

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE, left_pct REAL, resets_at REAL,
  policy TEXT DEFAULT 'normal', updated_at REAL);
CREATE TABLE IF NOT EXISTS projects(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, folder TEXT, brief TEXT DEFAULT '',
  phase TEXT DEFAULT 'gathering', round INTEGER DEFAULT 1, rev INTEGER DEFAULT 0,
  lead_id INTEGER, ask_me INTEGER DEFAULT 1, test_cmd TEXT DEFAULT '',
  paused INTEGER DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS agents(
  id INTEGER PRIMARY KEY, project_id INTEGER, name TEXT, badge TEXT UNIQUE, family TEXT,
  model TEXT DEFAULT '', strength INTEGER, cost TEXT, account_id INTEGER,
  wake TEXT DEFAULT 'self', joined_at REAL, last_seen REAL, asleep INTEGER DEFAULT 1,
  folder TEXT, command TEXT, machine TEXT,
  sub_model TEXT, sub_job TEXT, sub_at REAL,
  read_upto INTEGER DEFAULT 0, UNIQUE(project_id, name));
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, project_id INTEGER, sender TEXT, recipient TEXT, kind TEXT,
  body TEXT, at REAL);
CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY, project_id INTEGER, round INTEGER, rev INTEGER, agent_id INTEGER,
  kind TEXT, body TEXT, UNIQUE(project_id, round, rev, agent_id));
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, project_id INTEGER, round INTEGER, num INTEGER, title TEXT,
  details TEXT, files TEXT, difficulty TEXT, risky INTEGER DEFAULT 0, after TEXT DEFAULT '[]',
  owner_id INTEGER, reviewer_id INTEGER, why TEXT DEFAULT '', review_why TEXT DEFAULT '',
  status TEXT, summary TEXT DEFAULT '', note TEXT DEFAULT '', baseline TEXT DEFAULT '{}',
  diff TEXT DEFAULT '', strays TEXT DEFAULT '[]', tests TEXT DEFAULT '', tests_ok INTEGER,
  need_strength INTEGER DEFAULT 0, rejections INTEGER DEFAULT 0,
  progress TEXT DEFAULT '', progress_at REAL,
  started_at REAL, sent_at REAL, done_at REAL);
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, project_id INTEGER, num INTEGER, asker_id INTEGER, body TEXT,
  status TEXT DEFAULT 'open', turn INTEGER DEFAULT 1, setting INTEGER DEFAULT 0, votes TEXT DEFAULT '{}', decision TEXT DEFAULT '', at REAL);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY, project_id INTEGER, task_id INTEGER, reviewer TEXT, author TEXT,
  reviewer_family TEXT, author_family TEXT, verdict TEXT, notes TEXT, at REAL);
CREATE INDEX IF NOT EXISTS msg_project ON messages(project_id, id);
""" + undo.SCHEMA + checks.SCHEMA + sync.SCHEMA + who.SCHEMA + recheck.SCHEMA + direct.SCHEMA + notes.SCHEMA

# Added since the first version, so older databases get them too.
COLUMNS = [("agents", "folder", "TEXT"), ("agents", "command", "TEXT"), ("agents", "machine", "TEXT"), ("agents", "out", "INTEGER DEFAULT 0"),
           ("agents", "context", "INTEGER DEFAULT 0"), ("agents", "profile", "TEXT"), ("agents", "card", "TEXT"),
           ("agents", "runs_on", "TEXT DEFAULT ''"), ("agents", "wake_mode", "TEXT DEFAULT ''"), ("projects", "auto", "INTEGER DEFAULT 0"), ("projects", "share", "TEXT DEFAULT ''"), ("projects", "archived", "INTEGER DEFAULT 0"), ("projects", "ask_other", "INTEGER DEFAULT 1"),
           # refusals: who declined the task and why. asked_id: the agent that is giving a second opinion about it.
           ("tasks", "refusals", "TEXT DEFAULT '[]'"), ("tasks", "asked_id", "INTEGER"), ("projects", "commands", "INTEGER DEFAULT 1"), ("agents", "member_id", "INTEGER"), ("agents", "want_folder", "TEXT DEFAULT ''"), ("agents", "effort", "TEXT DEFAULT ''"), ("agents", "asked", "INTEGER DEFAULT 0"), ("agents", "ctx_used", "INTEGER"), ("agents", "ctx_full", "INTEGER"),
           # ran_at: when its watcher last started its app. heard_at: when that app last printed something, if the watcher can tell.
           # planners: ids of the agents the human picked to plan, or [] to let Swampnet choose. lead_by_you: the human picked the lead.
           ("projects", "planners", "TEXT DEFAULT '[]'"), ("projects", "lead_by_you", "INTEGER DEFAULT 0"),
           # trouble: why its app last failed, since when, and how often in a row. retry_at: when it is tried again.
           # aside: why nobody waits for it and it gets no work, or "".
           ("agents", "trouble", "TEXT DEFAULT ''"), ("agents", "trouble_at", "REAL"), ("agents", "fails", "INTEGER DEFAULT 0"),
           ("agents", "retry_at", "REAL"), ("agents", "aside", "TEXT DEFAULT ''"),
           # busy: seconds its agent has worked on it. tick_at: since when it is at it now. See speed.py.
           ("tasks", "busy", "REAL DEFAULT 0"), ("tasks", "tick_at", "REAL"),
           # skills, needs and simple: see skills.py
           ("agents", "skills", "TEXT DEFAULT ''"), ("accounts", "plan", "TEXT DEFAULT ''"), ("tasks", "needs", "TEXT DEFAULT '[]'"), ("tasks", "simple", "INTEGER DEFAULT 0"),
           # guess: its agent still has to judge how hard it is
           ("tasks", "guess", "INTEGER DEFAULT 0"),
           # now_: what it runs on, and who says so ("app" or "says"). did_: what a task was done with ("you" when its owner corrected it)
           *(("agents", f"now_{c}", "TEXT DEFAULT ''") for c in ("model", "model_by", "effort", "effort_by")),
           *(("tasks", f"did_{c}", "TEXT DEFAULT ''") for c in ("model", "by", "effort", "effort_by")),
           # made: Swampnet made its folder. rules: see rules.py
           ("projects", "made", "INTEGER DEFAULT 0"), ("projects", "rules", "TEXT DEFAULT ''"), ("projects", "rules_by_you", "INTEGER DEFAULT 0"),
           # see estimate.py
           *(("accounts", k + c, t) for k in ("", "short_") for c, t in (("read", "REAL"), ("spent", "REAL DEFAULT 0"), ("rate", "REAL"))), ("results", "seconds", "REAL"), ("results", "size", "REAL"),
           # prefer: what decides who gets a task: "balanced", "fast" or "value"
           ("projects", "prefer", "TEXT DEFAULT 'balanced'"),
           # go_on: minutes until planning goes on without an agent that failed or went silent, or 0 to always wait
           ("projects", "go_on", "INTEGER DEFAULT 5"), ("projects", "retry", "INTEGER DEFAULT 1"),
           ("agents", "ran_at", "REAL"), ("agents", "heard_at", "REAL"),
           ("agents", "ctx_short", "INTEGER DEFAULT 0"), ("projects", "ask_usage", "INTEGER DEFAULT 0"),
           # every: '', 'day', 'week' or 'month 31'; cycle_at: its next time. source: who gave the number (you, app, agent, reset).
           # was: what was left before a reset. unsure: the agent that was asked.
           ("accounts", "every", "TEXT DEFAULT ''"), ("accounts", "cycle_at", "REAL"), ("accounts", "source", "TEXT DEFAULT ''"),
           ("accounts", "was", "REAL"), ("accounts", "unsure", "TEXT"),
           # short_: the 5-hour limit that some plans have besides the weekly one, which the plain columns are about.
           ("accounts", "short_left", "REAL"), ("accounts", "short_resets", "REAL"), ("accounts", "short_stop", "REAL"), ("accounts", "soft_at", "REAL"),
           ("accounts", "short_at", "REAL"), ("accounts", "short_source", "TEXT DEFAULT ''"),
           ("accounts", "stop_at", "REAL"), ("projects", "review_every", "INTEGER DEFAULT 4"), ("projects", "handover", "INTEGER DEFAULT 1"),
           ("tasks", "checked", "INTEGER DEFAULT 1"), ("tasks", "check_now", "INTEGER DEFAULT 0"), ("tasks", "check_why", "TEXT DEFAULT ''"),
           ("tasks", "pass_id", "INTEGER"), ("tasks", "fix_num", "INTEGER"), ("tasks", "undone_at", "REAL"),
           ("reviews", "author_model", "TEXT DEFAULT ''"), ("reviews", "reviewer_model", "TEXT DEFAULT ''"), ("reviews", "overruled", "INTEGER DEFAULT 0"),
           *recheck.COLUMNS, *direct.COLUMNS, *notes.COLUMNS, *pause.COLUMNS, *points.COLUMNS, *signin.COLUMNS, *refusals.COLUMNS]

FAMILIES = {   # defaults offered when an agent is added; everything can be changed
    "claude": dict(strength=5, cost="high", wake="self"),
    "gemini": dict(strength=4, cost="medium", wake="self"),
    "qwen": dict(strength=2, cost="free", wake="watcher"),
    "gpt": dict(strength=4, cost="medium", wake="self"),
    "deepseek": dict(strength=3, cost="low", wake="watcher"),
    "glm": dict(strength=3, cost="low", wake="watcher"),
    "other": dict(strength=3, cost="medium", wake="self"),
}
ALIASES = {"antigravity": "gemini", "google": "gemini", "opus": "claude", "sonnet": "claude",
           "haiku": "claude", "codex": "gpt", "openai": "gpt", "quen": "qwen",
           "gemma": "gemini", "z-ai": "glm"}
WATCHER_APPS = {"claude": "claude", "gemini": "antigravity", "gpt": "codex"}    # what a watcher starts; OpenCode for the rest
OPENROUTER = "openrouter/"  # how the model of an agent from there starts; see openrouter.py
LAUNCHPAD = "launchpad/current"  # what OpenCode calls the model that Local Model Launchpad has loaded
LOCAL = "local/"          # the same for one from a server such as Ollama; see localmodels.py
LAUNCHPAD_RUN = "launchpad"     # agents.runs_on when Launchpad loads the model. Otherwise the address of its server, or ''
ACTIVE = ("doing", "testing", "review", "changes", "stuck", "refused")
OPINION_TIME = 900         # seconds an agent gets to answer whether it would take a task that another one declined
MAX_REJECTIONS = 2
MAX_TURNS = 2             # goes at agreeing on something before the human decides
MAX_PREFERENCES = 6000    # characters; every agent reads these, so length costs credits
MAX_MESSAGE = 20000
VOTE_TIME = 10 * 60       # how long a question waits for votes before going to the human
STALE_NOTE = 10 * 60      # a progress note older than this is worth asking about
REVIEWER_GRACE = 120      # seconds the best reviewer has to turn up before another steps in
QUIET = 5 * 60            # seconds an agent's app may be silent before the page points it out
PLANS = 4                 # strength from which agents plan. Weaker ones only build and check, unless there is nobody else.
SILENT = 15 * 60          # seconds without a sign from an agent whose app can't show each step, before it counts as gone
HUNG_AFTER = 60 * 60      # seconds of total silence (no tool call, thinking or message) during building before flagging as hung
FROM_WATCHER = {"watching", "context", "usage", "trouble", "failed", "gaveup", "running", "ran", "helper", "ended", "output", "talk", "signed", "blocked", "account", "noauto", "denied"}      # not sent by the agent itself
RETRY = (60, 180, 900, 3600)      # seconds until a failed agent is tried again, each time longer. From the third failure on it is aside meanwhile.
HOPELESS = {401, 402, 403, 404}   # refusals that a retry won't mend: no sign-in, no credit, no such model
RETRYABLE_404_RE = re.compile(r"can't read images|support image|image input|does not support images|doesn't support images|not multimodal|cannot (?:process|read|accept) images|no endpoints found that support|no provider endpoint supports", re.I)
DO_NOW, CARRY_ON = "Do the task now.", " Carry on with the task."     # both are left out when the human has just written
GAVE_UP = "It was started "
IDLE_END_SECS = 120             # close a watcher app that stays silent this long after next returned STOP
SEEN_RECENTLY = 20 * 60   # silence after which an agent counts as away...
SEEN_RECENTLY_LOCAL = 60 * 60   # ...and for free local models, which are slower
DIFF_LIMIT = 24000
TEST_TIMEOUT = 600


# Often the cheapest way to agree is not to choose.
SETTING_TIP = ("If both options could be a setting, or a question the program asks its user, without making the code much bigger, "
               "do that and pick a sensible default.")


# Badges are words because small models miscopy random letters.
WORDS = ("acorn amber apple arrow badger banjo barley beacon birch bison button cactus candle canoe cedar cherry clover comet "
         "copper coral cotton daisy dragon ember falcon feather fern ginger guitar hazel heron honey island ivory jacket jasmine "
         "kettle lantern lemon lily lizard mango maple marble meadow melon monkey nutmeg olive orange otter paddle panda pepper "
         "pigeon planet pocket pumpkin rabbit ribbon river rocket saddle salmon silver spider sunset tiger tulip turtle velvet "
         "violet walnut willow window winter yellow").split()


def from_openrouter(agent):
    return (agent["model"] or "").startswith(OPENROUTER)


def is_local(agent):
    """Does the model run on this computer, through Launchpad?"""
    return agent["runs_on"] == LAUNCHPAD_RUN and not agent["machine"]


def watcher_app(agent):
    if "/" in (agent["model"] or "") or agent["runs_on"]:      # one that OpenCode knows by its provider
        return "opencode"
    return WATCHER_APPS.get(agent["family"], "opencode")


def words(n):
    return "-".join(secrets.choice(WORDS) for _ in range(n))


def guess_family(text):
    t = text.lower()
    for key, fam in [*((f, f) for f in FAMILIES if f != "other"), *ALIASES.items()]:
        if key in t:
            return fam
    return "other"


def _mail(messages):
    return "MESSAGES\n" + "\n".join(
        f"- {m['sender']}{' (to you)' if m['recipient'] != 'all' else ''}: {m['body']}" for m in messages)


def _ago(at):
    mins = int((time.time() - at) / 60)
    return "just now" if mins < 1 else f"{mins} min ago" if mins < 90 else f"{mins // 60} h ago"


class Hub(Undo, Checks, Recheck, Refusals, Direct, Notes, Pause, Points, SignIn, Usage, Team, Sync, Projects, Speed, skills.Skills, Estimate, who.Who, Places, Rules):
    def __init__(self, db_path, command="python swamp.py", human="You", wait_seconds=30, preferences_path=None):
        self.command, self.human, self.wait_seconds = command, human, wait_seconds
        self.preferences_path = preferences_path
        self.start_model, self.agents_may_start = None, False     # set by the server; see launchpad.py
        self.openrouter_key = lambda: ""           # set by the server
        self.custom_apis = None                    # optional callable(slug) -> public info dict, set by the server
        self.ratings = None                        # optional ModelRatings cache, set by the server
        self.launchpad_models = None               # optional callable returning saved Launchpad model dicts, set by the server
        self.options = lambda: {}                  # choices for every project, set by the server: any_command, antigravity_usage
        self.read_usage = set()                    # agents that finished something since their usage was read; see signin.py
        self.loaded = None                         # the model Launchpad is running: {card, name, family, context, port, ready}
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.rev = 1
        self.spoke = {}                            # when each agent last ran a command itself
        self.no_auto = set()                      # agents whose app has no auto mode where it runs, as their watchers say
        self.denied = {}                          # by agent id: the command that its app refused, after which its work was still there
        self.waiting, self.polling = {}, {}        # agents in any waiting call; those in the free poller
        self.left, self.answered_at = {}, {}       # when an agent last ended such a call; when a project last got an answer about its plan
        self.began, self.goal_at = time.time(), {}  # when Swampnet started; when each project got its goal
        self.handed_at = {}                        # task_id -> when it last got another owner, or went back to its own
        self.held_at = {}                          # task_id -> when its review was last seen waiting for other tasks
        self.hung_warned = {}                      # (agent_id, task_id) -> last_active already warned about
        self.stopped_at = {}                       # agent_id -> time next() returned STOP to a watcher
        self.handover_trouble = {}                 # project_id -> why it couldn't be written, as last said
        self.no_vision = set()                     # agent ids that hit an image-input error at runtime
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA + signin.SCHEMA + points.SCHEMA)
        for table, column, kind in COLUMNS:
            if column not in {c["name"] for c in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                if column == "runs_on":            # before this, Launchpad's agents were told by their family
                    self.db.execute("UPDATE agents SET runs_on=? WHERE family IN ('qwen','dory') AND cost='free' AND model NOT LIKE ?",
                                    (LAUNCHPAD_RUN, OPENROUTER + "%"))
                    self.db.commit()
                if column == "fixes":              # fixes that are still open when this version is installed
                    self.db.execute("UPDATE tasks SET fixes=(SELECT MIN(o.num) FROM tasks o WHERE o.project_id=tasks.project_id AND o.fix_num=tasks.num)")
                    self.db.commit()
                if column == "member_id":
                    self._first_team()
                    self.db.commit()
        self._load_hashes()
        self.store = os.path.join(os.path.dirname(os.path.abspath(db_path)), "undo")      # big files; see undo.py
        self.saving, self.ready = set(), set()       # tasks whose files are being saved, or are
        self._forget_old_saves()
        self._points_ready()
        # a test run cannot survive a restart, so hand those tasks back
        self.db.execute("UPDATE tasks SET status='changes', note='Swampnet restarted during the tests. "
                        "Run done again.' WHERE status='testing'")
        self._nobody_automatic()
        self._clock_after_restart()
        self.db.commit()

    def rename_human(self, before):
        """The owner is called something else now. What was said and done under the old name stays theirs."""
        with self.lock:
            taken = {a["project_id"] for a in self._all("SELECT project_id FROM agents WHERE name=?", before)}
            old = re.compile(rf"^{re.escape(before)}\b|(?<=\bfor ){re.escape(before)}\b|(?<=\bso ){re.escape(before)}\b"
                             rf"|(?<=\bwhether ){re.escape(before)}\b|(?<=\bthinks ){re.escape(before)}\b|(?<=\. ){re.escape(before)}(?= needs)")
            for m in self._all("SELECT * FROM messages"):
                if m["project_id"] in taken:
                    continue
                new = {k: self.human for k in ("sender", "recipient") if m[k] == before}
                if m["kind"] in ("event", "alert") and old.search(m["body"]):          # Swampnet's own sentences
                    new["body"] = old.sub(lambda _: self.human, m["body"])
                if new:
                    self._set("messages", m["id"], **new)
            self.db.execute("UPDATE reviews SET reviewer=? WHERE reviewer=? AND reviewer_family='you'", (self.human, before))
            self.db.commit()

    # ---- small helpers -------------------------------------------------

    def _all(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def _one(self, sql, *args):
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def _set(self, table, id_, **cols):
        if table == "tasks" and ("owner_id" in cols or cols.get("status") == "changes"):
            self.handed_at[id_] = time.time()
        self.db.execute(f"UPDATE {table} SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                        (*cols.values(), id_))

    def _bump(self):
        self.rev += 1
        self.changed.notify_all()

    def agent_row(self, aid):
        with self.lock:
            a = self._agent(aid)
        if not a:
            raise Oops("That agent is gone.")
        return a

    def model_ready(self, agent):
        with self.lock:
            return self._model_ready(agent)

    def project_row(self, pid):
        with self.lock:
            return self._project(pid)

    def touch(self):
        """Make every open page refresh."""
        with self.lock:
            self._bump()

    def set_usage(self, name, left, resets):
        """Usage that Swampnet read itself. `left` is a percentage, or None when there is no limit."""
        with self.lock:
            acc = self._one("SELECT * FROM accounts WHERE name=?", name)
            if acc:
                left = None if left is None else round(left, 1)
                self._record_usage(acc, left, "app", resets_at=resets)
                self.db.commit()
                if (left, resets) != (acc["left_pct"], acc["resets_at"]):
                    self._bump()

    def uses(self, prefix):
        """Is an agent whose model starts like this at work now?"""
        with self.lock:
            return any(self._awake(a) for a in self._all("SELECT * FROM agents WHERE model LIKE ? AND joined_at IS NOT NULL", prefix + "%"))

    # ---- automatic mode; see autostart.py

    def automatic(self, manual=()):
        """Agents that Swampnet starts itself, and those in `manual`, which the owner started in a project without automatic mode.
        `wanted`: it should be running now."""
        with self.lock:
            out = []
            for a in self._all("SELECT a.*, p.paused, p.auto FROM agents a JOIN projects p ON p.id=a.project_id "
                               "WHERE p.archived=0 AND a.wake='watcher' AND a.machine IS NULL"):
                if not a["auto"] and a["id"] not in manual:
                    continue
                here = self.waiting.get(a["id"]) or self._awake(a)
                a["wanted"] = not a["paused"] and not here and (a["id"] in manual or not a["joined_at"] or self._look_again(a) or bool(self._pending(a, self._project(a["project_id"]))))
                out.append(a)
            return out

    def openrouter_agent(self, badge):
        """The agent with this badge if it runs on OpenRouter here, with the percentage its account has left."""
        with self.lock:
            a = self._one("SELECT * FROM agents WHERE badge=?", badge)
            if a and from_openrouter(a) and not a["machine"]:
                return dict(a, left=(self._account(a) or {}).get("left_pct"))

    def custom_api_agent(self, badge, slug):
        """The agent with this badge if it runs on this custom OpenAI-compatible provider locally."""
        with self.lock:
            a = self._one("SELECT * FROM agents WHERE badge=?", badge)
            if a and (a["runs_on"] or "") == f"custom:{slug}" and not a["machine"]:
                return dict(a)

    def set_runs_on(self, aid, runs_on):
        with self.lock:
            self._set("agents", aid, runs_on=runs_on)
            self.db.commit()
            self._bump()

    def fell_asleep(self, aid):
        with self.lock:
            self._clock_off(owner=aid)
            self._set("agents", aid, asleep=1)
            self.db.commit()
            self._bump()

    def new_talk(self, aid):
        """Its app starts a new conversation the next time."""
        with self.lock:
            self._set("agents", aid, talk="")
            self.db.commit()

    def all_asleep(self):
        with self.lock:
            self.db.execute("UPDATE agents SET asleep=1 WHERE wake='watcher' AND machine IS NULL AND project_id IN (SELECT id FROM projects WHERE auto=1)")
            self.db.commit()

    def busy(self):
        """Names of the agents that are at work now."""
        with self.lock:
            rows = self._all("SELECT DISTINCT a.* FROM agents a JOIN tasks t ON t.owner_id=a.id JOIN projects p ON p.id=t.project_id"
                             " WHERE t.status='doing' AND p.paused=0 AND a.hold<>'now'")
            going = ["Going back to a save point"] if any(not g.get("over") for g in self.going.values()) else []
            return going + [a["name"] for a in rows if self._awake(a)]

    def _post(self, project_id, sender, body, recipient="all", kind="chat"):
        return self.db.execute("INSERT INTO messages(project_id,sender,recipient,kind,body,at) VALUES(?,?,?,?,?,?)",
                               (project_id, sender, recipient, kind, body, time.time())).lastrowid

    def _project(self, pid):
        p = self._one("SELECT * FROM projects WHERE id=?", pid)
        if not p:
            raise Oops("That project does not exist.")
        return p

    def _agents(self, pid, joined=False):
        extra = " AND joined_at IS NOT NULL" if joined else ""
        return self._all(f"SELECT * FROM agents WHERE project_id=?{extra} ORDER BY id", pid)

    def _agent(self, aid):
        return self._one("SELECT * FROM agents WHERE id=?", aid) if aid else None

    def _task(self, pid, num):
        try:
            n = int(str(num).lstrip("#"))
        except ValueError:
            raise Oops(f'"{num}" is not a task number.')
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND num=? AND status NOT IN ('planned','dropped')", pid, n)
        if not t:
            raise Oops(f"There is no task {n}.")
        return t

    def _load(self, agent):
        return self._one("SELECT COUNT(*) n FROM tasks WHERE owner_id=? AND status IN "
                         "('planned','todo','doing','changes')", agent["id"])["n"]

    def _awake(self, a):
        if not a["joined_at"]:
            return False
        return bool(self.waiting.get(a["id"])) or (not a["asleep"] and time.time() - (a["last_seen"] or 0)
                                              < (SEEN_RECENTLY_LOCAL if a["cost"] == "free" or from_openrouter(a) else SEEN_RECENTLY))

    def _rank(self, agents, need, avoid_family=None, work=True, job=None):
        """`work`: it is for doing a task, so how its earlier tasks went counts. `job`: about that task; see _job."""
        needs = (job or {}).get("needs")
        if needs:                          # with nobody free who can do it, someone else makes a simple version
            agents = [a for a in agents if self._able(a, needs) and not self._is_out(a)] or agents
        agents = [a for a in agents if self._fits(a, need)]
        records, speeds = self._records() if work else {}, self._speeds() if job else {}
        for a in agents:
            seen = records.get(model_of(a).lower())
            a["record"] = self._tally(seen) if seen else None
            a["pace"] = (speeds.get(model_of(a).lower()) or {}).get("ratio")
        return routing.rank([(a, self._account(a), self._load(a)) for a in agents], need, avoid_family, job=job)

    def _is_out(self, a):
        return bool(a["aside"]) or self._elsewhere(a) or self._lacks(a) or routing.is_out(a, self._account(a))

    def _team(self, p):
        """Everyone who has joined and may use credits now."""
        return self._not_held([a for a in self._agents(p["id"], joined=True) if not self._is_out(a)])

    def _here(self, a):
        """Whether planning can count on this agent now, or should go on without it."""
        if self._is_out(a) or not self._model_ready(a):
            return False
        p = self._project(a["project_id"])
        gone = self._gone_since(a, p)
        return not gone or not p["go_on"] or time.time() - max(gone, self.answered_at.get(p["id"], 0)) < p["go_on"] * 60

    def _gone_since(self, a, p):
        """Since when an agent has failed or given no sign of life, or None. A slow one that is still busy isn't gone."""
        if a["trouble_at"]:
            return a["trouble_at"]
        if self.waiting.get(a["id"]):
            return None
        if self._awake(a):
            if a["heard_at"] and not is_local(a):
                return a["heard_at"]
            since = a["heard_at"] or (a["wake"] == "watcher" and a["ran_at"]) or a["last_seen"]
            return since if time.time() - since > SILENT else None
        # one that just stopped waiting, or that waited when Swampnet was closed, gets some time to come back
        return max(self.began, self.left.get(a["id"], 0), self.goal_at.get(p["id"], 0))

    def _planners(self, p):
        """Who makes the plan: the ones the human picked, or else the strong ones. With no strong one there, the strongest."""
        joined = self._agents(p["id"], joined=True)
        picked = [a for a in joined if a["id"] in json.loads(p["planners"]) and not self._is_out(a)]
        if picked:
            return [a for a in picked if self._here(a)] or picked
        there = [a for a in joined if self._here(a)] or [a for a in joined if not self._is_out(a)] or joined
        there = [a for a in there if self._fits(a, 3)] or there       # a small limit isn't spent on planning
        strong = [a for a in there if a["strength"] >= PLANS]
        if not strong and there:               # one is enough; the lead if it is as strong as any
            strong = [max(there, key=lambda a: (a["strength"], a["id"] == p["lead_id"], -a["id"]))]
        return strong + [a for a in there if p["lead_by_you"] and a["id"] == p["lead_id"] and a not in strong]

    def _rank_score(self, a):
        return self.ratings.rank_score(a["model"] or a["now_model"] or "") if self.ratings else 0

    def _best_lead(self, agents):
        """Strongest first (breaking ties with the ratings DB), then whoever is best ranked."""
        ranked = self._rank(agents, 6)
        if not ranked:
            return max(agents, key=lambda a: (a["strength"], self._rank_score(a)))
        best_str = max(x[1]["strength"] for x in ranked)
        top = [x for x in ranked if x[1]["strength"] == best_str]
        if len(top) > 1 and any(self._rank_score(x[1]) > 0 for x in top):
            return max(top, key=lambda x: (self._rank_score(x[1]), x[0]))[1]
        return ranked[0][1]

    def _left_out(self, p, rev):
        """", without NAME": the strong agents that this step didn't wait for."""
        got, planners = {x["agent_id"] for x in self._answers(p, rev)}, {a["id"] for a in self._planners(p)}
        names = [a["name"] for a in self._agents(p["id"], joined=True) if a["id"] not in got | {p["lead_id"]}
                 and (a["id"] in planners or (a["strength"] >= PLANS and not json.loads(p["planners"])))]
        return f", without {' and '.join(names)}" if names else ""

    def _keep_planning(self, p):
        """Planning doesn't stop because an agent went away."""
        lead = self._agent(p["lead_id"])
        if p["phase"] in ("proposing", "drafting") and lead and not self._here(lead):
            others = [a for a in self._planners(p) if a["id"] != lead["id"] and self._here(a)]
            if others:
                new = self._best_lead(others)
                self._set("projects", p["id"], lead_id=new["id"], lead_by_you=0)
                why = "was set aside." if lead["aside"] else "waits for another Antigravity account." if self._elsewhere(lead) or self._lacks(lead) else "reached its limit." if self._is_out(lead) else "isn't answering."
                self._post(p["id"], "Swampnet", f"{new['name']} now leads the plan, because {lead['name']} {why}", kind="event")
                p.update(self._project(p["id"]))
        if p["phase"] == "proposing":
            self._advance_proposals(p)
        elif p["phase"] == "agreeing":
            self._advance_agreement(p)
        p.update(self._project(p["id"]))

    def _cmd(self, agent, rest):
        return f"{agent['command'] or self.command} {agent['badge']} {rest}"

    # ---- what an agent can call ----------------------------------------

    def agent_call(self, badge, cmd, args, gone=None):
        """Returns {ok, text, ack?}. Never raises for an agent's mistake. `gone` says whether the caller has hung up."""
        try:
            args = [str(a) for a in args]
            if cmd == "join":
                return self._ok(self._join(badge, args))
            if cmd == "next":
                return self._next(badge)
            if cmd == "peek":
                return self._peek(badge, gone)
            if cmd == "running":
                return self._running(badge, args)
            if cmd == "startmodel":
                return self._ok(self._start_model(badge, args))
            with self.lock:
                a = self._badge(badge)
                if cmd == "ack":
                    self._has_read(a, int(args[0]))
                    self.db.commit()
                    self._bump()
                    return self._ok("")
                fn = getattr(self, "_do_" + cmd, None) if cmd.isalpha() else None
                if not fn:
                    raise Oops(f'There is no command called "{cmd}".\n' + self._help(a))
                try:
                    self._touch(a)
                    if cmd not in FROM_WATCHER:
                        self.spoke[a["id"]] = time.time()
                        self._clock_on(a)
                    if cmd not in FROM_WATCHER:          # it gets on with its work
                        self.denied.pop(a["id"], None)
                    if a["fails"] and cmd not in FROM_WATCHER:
                        self._set("agents", a["id"], fails=0)
                    text = fn(a, self._project(a["project_id"]), args)
                    out = self._ok(text)
                    if cmd in ("note", "grow") and self._project(a["project_id"])["paused"]:
                        out["text"] += "\n\n" + self._idle(a, f"{self.human} has stopped all work. Stop now, even if the task is not finished.")["text"]
                    elif cmd in ("note", "grow") and self._agent(a["id"])["hold"] == "now":
                        out["text"] += "\n\n" + self._idle(a, f"{self.human} has paused you. Stop now, even if the task is not finished. It stays yours.")["text"]
                    elif cmd in ("note", "grow"):   # the moments a busy agent looks up
                        mail = [m for m in self._unread(a) if self._wakes([m])]
                        if mail:
                            if any(m["sender"] == self.human for m in mail):
                                out["text"] = out["text"].replace(CARRY_ON, "") + "\n\n" + self._mail_text(a, mail) + "\n\n" + self._comes_first(a, self._under_way(a))
                            else:
                                out["text"] += "\n\n" + self._mail_text(a, mail)
                            self._has_read(a, mail[-1]["id"], mail)
                    self.db.commit()
                except BaseException:
                    self.db.rollback()
                    raise
                self._bump()
                return out
        except (Oops, ValueError) as e:
            return {"ok": False, "text": f"That did not work. {e}"}

    @staticmethod
    def _ok(text):
        return {"ok": True, "text": text}

    def _badge(self, badge):
        a = self._one("SELECT * FROM agents WHERE badge=?", badge)
        if not a:
            known = [g["badge"] for g in self._all("SELECT badge FROM agents")]
            close = difflib.get_close_matches(badge, known, 1, 0.8)
            if close:
                raise Oops(f"The badge was copied wrongly. Use this command:\n{self.command} {close[0]} next")
            raise Oops("That badge is not known. Ask the user to copy the start message from Swampnet again.")
        return a

    def _touch(self, a):
        now = time.time()
        first = not a["joined_at"]
        self._set("agents", a["id"], last_seen=now, asleep=0, joined_at=a["joined_at"] or now)
        if first:
            upto = self._one("SELECT COALESCE(MAX(id),0) m FROM messages WHERE project_id=?", a["project_id"])["m"]
            self._set("agents", a["id"], read_upto=upto)
            self._post(a["project_id"], a["name"], f"{a['name']} joined.", kind="event")
        return first

    def vision_for(self, a):
        """Cache-only vision capability lookup (True, False, or None) for Launchpad presets and external provider models."""
        if is_local(a):
            models = self.launchpad_models() if self.launchpad_models else ()
            card, prof = a["card"] or "", a["profile"] or ""
            for m in models:
                if card and m.get("card") != card:
                    continue
                for pr in m.get("presets") or ():
                    if prof and pr.get("id") == prof:
                        return bool(pr.get("vision") or "reads pictures" in (pr.get("about") or ""))
                if card and m.get("card") == card and not prof:
                    return any(pr.get("vision") or "reads pictures" in (pr.get("about") or "") for pr in m.get("presets") or ())
            return None
        model = a["model"] or ""
        if "/" in model and self.ratings:
            return self.ratings.has_vision(model)
        return None

    def _join(self, code, args):
        """The shared start message: the agent says who it is (and optionally its model and effort) and gets a badge."""
        app_word = (args[0] if args else "").strip().lower()
        if not app_word.replace("-", "").isalnum() or app_word == "all":
            raise Oops('Add your app\'s name after join, for example: join claude')
        raw_model, raw_effort = "", ""
        if len(args) >= 3:
            raw_model, raw_effort = args[1].strip(), args[2].strip()
        elif len(args) == 2:
            second = args[1].strip()
            if second.lower() in who.EFFORTS:
                raw_effort = second
            else:
                raw_model = second
                raw_effort = who.effort_in(second)
        if raw_model.lower() in who.UNKNOWN:
            raw_model = ""
        model_slug = re.sub(r"[^a-z0-9]+", "-", raw_model.lower()).strip("-")[:24].rstrip("-") if raw_model else ""
        name = f"{app_word}-{model_slug}" if model_slug else app_word
        with self.lock:
            p = self._one("SELECT * FROM projects WHERE code=?", code)
            if not p:
                raise Oops("That project code is not known.")
            a = self._one("SELECT * FROM agents WHERE project_id=? AND name=?", p["id"], name)
            if a and self._awake(a):
                raise Oops(f'Another agent is already using the name "{name}". Join with a different one, like {name}-2.')
            if not a:
                fam = guess_family(app_word)
                if fam == "other" and raw_model:
                    fam = guess_family(raw_model)
                a = self._add_agent(p["id"], name, fam, **dict(FAMILIES[fam], wake="self"))
            if raw_model or raw_effort:
                self._is_now(a, raw_model, raw_effort or who.effort_in(raw_model), "says")
                a = self._agent(a["id"])
            self._touch(a)
            self.db.commit()
            self._bump()
            return (f"You are {name}. Your badge is {a['badge']}. Use it in every command.\n\n"
                    f"NOW RUN:\n{self._cmd(a, 'next')}")

    def _start_model(self, badge, args):
        """An agent asking for a teammate's local model. Off unless the human allows it."""
        with self.lock:
            a = self._badge(badge)
            g = self._one("SELECT * FROM agents WHERE project_id=? AND name=?", a["project_id"], args[0].lower() if args else "")
        if not self.agents_may_start or not self.start_model:
            raise Oops(f"Only {self.human} may start local models, because they use the graphics card. Do not ask again.")
        if not g or g["cost"] != "free" or from_openrouter(g):
            raise Oops("Say which local teammate to start.")
        if self._awake(g):
            return self._then_next(a, f"{g['name']} is already running.")
        self.start_model(g)
        with self.lock:
            self._post(a["project_id"], a["name"], f"{a['name']} started the local model for {g['name']}.", kind="event")
            self.db.commit()
            self._bump()
        return self._then_next(a, f"{g['name']}'s model is loading. It joins in when it is ready.")

    def _next(self, badge):
        """Block until there is something for this agent, then say what it is."""
        deadline = time.time() + self.wait_seconds
        aid = None
        with self.lock:
            try:
                while True:
                    a = self._badge(badge)
                    if aid is None:
                        aid = a["id"]
                        self.waiting[aid] = self.waiting.get(aid, 0) + 1
                        self._touch(a)
                        self.spoke[aid] = time.time()
                        self._clock_on(a)
                        if a["trouble"] and not a["aside"]:    # its app got this far, but only real work clears the count
                            self._bring_back(a, a["fails"])
                        self.db.commit()
                        self._bump()
                        a = self._badge(badge)
                    p = self._project(a["project_id"])
                    if p["paused"]:
                        return self._idle(a, f"{self.human} has paused the project. Stop working.")
                    try:
                        self._tick(p)
                        if self._agent(a["id"])["hold"] == "now":
                            return self._idle(a, f"{self.human} has paused you. What you were working on stays yours.")
                        if self._owes_note(self._agent(a["id"])):
                            self.db.commit()
                            return self._ok(self._note_request(a))
                        question = self._asks_usage(a, p)
                        if question:
                            self.db.commit()
                            return self._ok(question)
                        out = self._is_out(a)
                        todo = self._last_task(a, p) if out else self._directive(a, p)
                        todo = todo and self._with_rules(p, todo)
                        if out and not todo:
                            return self._idle(a, f"Your account {self._why_out(a)}, so {self.human} wants you to stop here.")
                        self.db.commit()
                    except BaseException:
                        self.db.rollback()
                        raise
                    unread = self._unread(a)
                    # Group chatter waits for the next real job; only direct words wake an agent.
                    if todo or self._wakes(unread):
                        self._bump()
                        return self._deliver(a, unread, todo)
                    left = deadline - time.time()
                    if left <= 0:
                        return self._idle(a, "There is nothing for you right now." + self._holdup(a, p))
                    self.changed.wait(min(left, 5))
            finally:
                if aid is not None:
                    self.waiting[aid] -= 1
                    self.left[aid] = time.time()
                    self._bump()

    def _mail_text(self, a, messages):
        text = _mail(messages)
        if any(m["sender"] == self.human for m in messages):
            text += (f"\n(To reply so {self.human} sees it in Swampnet chat, run: "
                     + self._cmd(a, f'say {self.human} "your reply"')
                     + f". Text you print normally only goes to your log. If {self.human} asks you to pause, save a note first and run: "
                     + self._cmd(a, 'pause "why"') + ")")
        return text

    def _under_way(self, a):
        """The task this agent is in the middle of, if any."""
        return self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('doing','changes') ORDER BY status, num", a["project_id"], a["id"])

    def _comes_first(self, a, t=None):
        """Said after a message from the human to a busy agent, which would otherwise just go on with its work.
        `t` is its own task. Handing that back keeps it waiting: an agent that only ends its turn is started on it again."""
        wait = (f"don't go on with the work. Save a note of what is done and what is left, then run:\n"
                + self._cmd(a, f'stuck {t["num"]} "waiting, because {self.human} asked"') + f"\n{self.human} gives the task back when you may go on."
                if t else "don't do the job below. End your turn.")
        return (f"{self.human.upper()}'S MESSAGE COMES FIRST\nDo what it says before anything else. If it asks you to change something, do it that way. "
                f"If it asks you to wait or stop, {wait}\nIf it asks for none of that, carry on with your work.")

    def _deliver(self, a, unread, todo):
        self.stopped_at.pop(a["id"], None)
        parts = []
        if unread:
            parts.append(self._mail_text(a, unread))
        if todo and any(m["sender"] == self.human for m in unread):
            t = self._under_way(a)
            own = t and self._cmd(a, f"stuck {t['num']} ") in todo      # it may be asked to check something else first
            parts.append(self._comes_first(a, t if own else None))
            before, now, after = todo.rpartition(DO_NOW)
            if own and now:
                todo = f"{before}First do what {self.human}'s message at the top says. Go on with the task only if it doesn't ask you to wait or stop.{after}"
        if todo:
            parts.append(todo)
        else:
            parts.append("WHAT TO DO\nNo reply is needed unless a message asks you something. If it does, answer once:\n"
                         + self._cmd(a, 'say NAME "your answer"') + "\nThen run:\n" + self._cmd(a, "next"))
        out = self._ok("\n\n".join(parts))
        if unread:
            out["ack"] = unread[-1]["id"]
            self._handed(a, unread)
            self.db.commit()
        return out

    def _idle(self, a, why):
        """Send an agent off to wait in a way that uses no credits."""
        self._set("agents", a["id"], asleep=1)
        self.db.commit()
        if a["wake"] == "watcher":
            self.stopped_at[a["id"]] = time.time()
            return self._ok(f"STOP. {why} End your turn now. You will be started again when there is work.")
        return self._ok(f"{why}\n\nWHAT TO DO\nRun this command in the background, then end your turn:\n{self._cmd(a, 'wait')}\n"
                        "It finishes by itself when there is work for you. Do not check on it.")

    def _holdup(self, a, p):
        """Who this agent is waiting for, so it need not ask."""
        if p["phase"] in ("proposing", "agreeing"):
            return f"\nThe plan is being made by {', '.join(x['name'] for x in self._planners(p))}."
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status='todo' ORDER BY num", p["id"], a["id"]):
            held = self._blocked_by(p, t)
            if held:
                why, on = held
                if not on:
                    return f"\nYour task {t['num']} is {why}."
                text, owner = f"\nYour task {t['num']} is {why}. {self._latest(on, progress=False)}", self._agent(on["owner_id"])
                if self.agents_may_start and owner and owner["cost"] == "free" and not from_openrouter(owner) and owner["id"] != a["id"] and not self._awake(owner):
                    text += f"\n{owner['name']} is not running. You may start it with:\n{self._cmd(a, 'startmodel ' + owner['name'])}"
                return text
        return ""

    def _latest(self, t, progress=True):
        """How a task is going. Without its progress note for an agent that only waits, which could take what is left as its own work."""
        owner = self._agent(t["owner_id"])
        who = owner["name"] if owner else "Nobody"
        text = f"Task {t['num']} ({t['title']}) is with {who} and is {t['status']}."
        if progress and t["progress"]:
            text += f" Progress {_ago(t['progress_at'])}: {t['progress']}"
        if owner and owner["last_seen"]:
            text += f" {who} was last active {_ago(owner['last_seen'])}."
        return text

    def _unread(self, a):
        return self._all("SELECT m.* FROM messages m LEFT JOIN mail r ON r.message_id=m.id AND r.agent_id=? WHERE m.project_id=? AND m.sender<>? "
                         "AND m.kind IN ('chat','ask') AND m.recipient IN ('all',?) AND CASE WHEN r.late=1 THEN r.job='' AND r.read_at IS NULL "
                         "ELSE m.id>? END ORDER BY m.id", a["id"], a["project_id"], a["name"], a["name"], a["read_upto"])

    def _wakes(self, unread):
        return any(m["recipient"] != "all" or m["sender"] == self.human for m in unread)

    def _run_title(self, a, p):
        """What a conversation in the agent's app is called, so its owner can find it there. It ends up on a command line,
        so only plain characters."""
        due = re.search(r"task (\d+)", self._due(a, p) or "")
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], int(due[1])) if due else None
        title = f"Swampnet {a['name']}" + (f" {'checks ' if t['owner_id'] != a['id'] else ''}{t['num']}. {t['title']}" if t else "")
        return " ".join(re.sub(r"[^\w .,-]", " ", title).split())[:80]

    def _peek(self, badge, gone=None):
        """The free poller behind `wait` and `watch`. Holds the call for up to
        25 seconds; `text` names what is new, or is empty if nothing is."""
        deadline, aid = time.time() + 25, None
        with self.lock:
            try:
                while True:
                    a = self._badge(badge)
                    p = self._project(a["project_id"])
                    if aid is None:
                        aid = a["id"]
                        self.waiting[aid] = self.waiting.get(aid, 0) + 1
                        self.polling[aid] = self.polling.get(aid, 0) + 1
                        if not a["joined_at"]:
                            self._touch(a)
                        if self.waiting[aid] == 1:
                            self._bump()
                        a = self._badge(badge)
                    self._tick(p)
                    self.db.commit()
                    a = self._badge(badge)
                    what = "" if p["paused"] else self._pending(a, p)
                    look = not p["paused"] and self._look_again(a)
                    left = deadline - time.time()
                    if what or look or left <= 0:
                        resume = self._unfinished_talk(a, p, what) if what else ""
                        if what and not resume and p["handover"] and a["notes_upto"] is not None:
                            self._set("agents", a["id"], notes_upto=None)      # a fresh conversation, so it is greeted with the handover again
                            self.db.commit()
                        return dict(self._ok(what), look=look, model=a["model"] if self._watch_app(a) in ("antigravity", "claude", "codex") else "", effort=a["effort"],
                                    usage=self._reads_usage(a), any=bool(p["commands"] and self.options().get("any_command")), folder=p["folder"], title=self._run_title(a, p), resume=resume)
                    self.changed.wait(min(left, 2))
                    if gone and gone():      # its window was closed, or it was stopped
                        if self.waiting[aid] == 1:
                            self._set("agents", aid, asleep=1)
                            self.db.commit()
                        return self._ok("")
            finally:
                if aid is not None:
                    self.waiting[aid] -= 1
                    self.left[aid] = time.time()
                    self.polling[aid] -= 1
                    if gone and gone():
                        self._bump()

    def _running(self, badge, args=()):
        """A watcher asking whether the run it started may go on. It says how many seconds the app has been silent, if it can tell."""
        with self.lock:
            a = self._badge(badge)
            now = time.time()
            silent = now - a["heard_at"] > QUIET if a["heard_at"] else False
            self._clock_running(a)
            heard = now - max(0, int(args[0])) if args else a["heard_at"]
            self._set("agents", a["id"], last_seen=now, heard_at=heard)
            self.db.commit()
            if heard and (now - heard > QUIET) != silent:
                self._bump()
            if self._project(a["project_id"])["paused"] or a["hold"] == "now":
                return self._ok("stop")
            urgent = self._urgent(a, "live" in args[1:])
            if urgent:
                self.db.commit()
                return urgent
            if self.loaded and not self._model_ready(a):        # another model took its place: it must not answer for this one
                return self._ok("stop")
            # Close a watcher app (e.g. OpenCode stuck on an orphaned PTY child) that never exited after STOP
            silence = max(0, int(args[0])) if args else 0
            stopped = self.stopped_at.get(a["id"])
            if stopped and a["asleep"] and args and silence >= IDLE_END_SECS and now - stopped >= IDLE_END_SECS:
                self.stopped_at.pop(a["id"], None)
                self._set("agents", a["id"], talk="")
                self._post(a["project_id"], "Swampnet", f"{a['name']} stayed open after finishing its turn; closed its lingering app so it can pick up new work.", kind="event")
                return self._ok("stop")
            # OpenCode keeps trying for hours when a day's free requests are gone, so end that run
            if from_openrouter(a) and (self._account(a) or {}).get("left_pct") == 0 and self._is_out(a):
                return self._ok("stop")
            if a["id"] in self.read_usage:
                self.read_usage.discard(a["id"])
                return self._ok("usage")
            return self._ok("")

    # ---- limits ------------------------------------------------------------

    def _tick(self, p):
        """Everything that can change by itself. `p` is brought up to date."""
        self._settle_accounts()
        self._settle_mail(p)
        self._settle_pauses(p)
        self._handover_when_due(p)
        self._bring_back_due(p)
        self._check_limits(p)
        if p["phase"] in ("proposing", "drafting", "agreeing"):
            self._keep_planning(p)
        if p["phase"] == "building":
            self._find_owners(p)
            self._settle_questions(p)
            self._settle_again(p)
            self._assign_reviews(p)
            self._assign_pass(p)
            self._chase_opinions(p)
            self._check_hung(p)

    def _last_activity(self, a, p, t=None):
        """Last real sign of work from an agent (tool call, thinking, message, context or helper update).
        Deliberately ignores watcher heartbeats (last_seen) when ran_at/heard_at exist so a frozen app can't hide."""
        marks = [self.began]
        for col in ("heard_at", "ran_at", "sub_at"):
            if a[col]:
                marks.append(a[col])
        if t and t["started_at"]:
            marks.append(t["started_at"])
        if t and t["id"] in self.handed_at:        # it may have been quiet before, because this wasn't its work yet
            marks.append(self.handed_at[t["id"]])
        msg = self._one("SELECT MAX(at) t FROM messages WHERE project_id=? AND sender=? AND kind IN ('output','chat','ask','event')", p["id"], a["name"])
        if msg and msg["t"]:
            marks.append(msg["t"])
        if not a["heard_at"] and not a["ran_at"] and a["last_seen"]:
            marks.append(a["last_seen"])
        return max(marks)

    def _hung_info(self, a, p, now=None):
        """(last_active, task) if an awake agent on an active building task has had no real activity for HUNG_AFTER."""
        now = time.time() if now is None else now
        if p["phase"] != "building" or p["paused"] or a["hold"] == "now" or a["aside"] or a["trouble"] or self._is_out(a) or not self._awake(a):
            return None
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('doing','changes') ORDER BY status, num", p["id"], a["id"])
        if not t:
            return None
        last = self._last_activity(a, p, t)
        return (last, t) if now - last >= HUNG_AFTER else None

    def _check_hung(self, p):
        """Warn once in Conversation after 60 minutes of total silence — never interrupts automatically."""
        if p["paused"]:
            return
        now = time.time()
        for a in self._agents(p["id"], joined=True):
            info = self._hung_info(a, p, now)
            if not info:
                continue
            last, t = info
            key = (a["id"], t["id"])
            prev = self.hung_warned.get(key)
            if prev is not None and abs(last - prev) < 60:
                continue
            self.hung_warned[key] = last
            self._post(p["id"], "Swampnet", f"{a['name']} has had no log activity on task {t['num']} for over an hour. Stop & retry it, or pass the task on.", kind="event")

    def _last_task(self, a, p):
        """An agent at its limit may finish the task it is on, but gets nothing new."""
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('changes','doing') ORDER BY status, num", p["id"], a["id"])
        return self._task_text(a, p, t) if t else None

    def _check_limits(self, p):
        """Agents at their limit stop. Their work goes to others who are up to it."""
        news = []
        for a in self._agents(p["id"], joined=True):
            out = self._is_out(a)
            if out != bool(a["out"]):
                self._set("agents", a["id"], out=int(out))
                if out and not a["aside"]:
                    self._post(p["id"], "Swampnet", f"{a['name']} {self._why_out(a)}. It finishes the task it is on and gets nothing new until {'you switch back' if self._elsewhere(a) else 'you switch to one that does' if self._lacks(a) else 'it has usage again' + (', or you switch Antigravity to another account' if self._follows(a) and not a['aside'] else '')}.", kind="event")
                elif not out:
                    self._post(p["id"], "Swampnet", f"{a['name']} can work again.", kind="event")
                self._bump()
                news += [a["name"]] if out else []
            if not out:
                for t in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND why<>'chosen by you' AND refusals='[]' AND status='todo'",
                                   p["id"], a["id"]):
                    why = routing.wary(self._account(a), routing.STRENGTH_FOR[t["difficulty"]])
                    if why:
                        self._pass_on(p, t, a, why)
                continue
            if a["hold"] == "now":             # its tasks wait for it
                continue
            idle = self.polling.get(a["id"]) or not self._awake(a)
            for t in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND why<>'chosen by you' AND refusals='[]' AND status IN ('todo','doing','changes')",
                               p["id"], a["id"]):
                if t["status"] == "todo" or idle:
                    self._pass_on(p, t, a)
        if news:
            stopped = [a["name"] for a in self._agents(p["id"], joined=True) if a["name"] in news and routing.limited(self._account(a)) == "week"]
            if stopped:                        # a pause of a few hours needs no handover
                self._write_handover(p, f"{' and '.join(stopped)} reached a usage limit.")

    def _back_at(self, acc):
        """When what limits this account starts again, or None."""
        return acc["resets_at"] if routing.limited(acc) == "week" else acc["short_resets"] or acc["short_at"] + usage.SHORT

    def _why_out(self, a):
        if a["aside"]:
            return "is set aside"
        if self._elsewhere(a):
            return "waits, because Antigravity is signed in with another account"
        if self._lacks(a):
            return f"waits, because the account that Antigravity is signed in with doesn't have {a['model']}"
        acc = self._account(a)
        at = self._back_at(acc)
        if routing.limited(acc) == "week":
            return "has reached its usage limit" + (f", which resets {time.strftime('%A %H:%M', time.localtime(at))}" if at else "")
        return f"is close to its 5-hour limit, so it is paused until {time.strftime('%H:%M', time.localtime(at))}"

    def _recent_log(self, pid, sender, limit=4, each=300):
        rows = self._all("SELECT at, body FROM messages WHERE project_id=? AND sender=? AND kind='output' ORDER BY id DESC LIMIT ?",
                         pid, sender, limit)
        if not rows:
            return ""
        lines = []
        for r in reversed(rows):
            body = " ".join(str(r["body"] or "").split())
            if len(body) > each:
                body = body[:each - 1].rstrip() + "…"
            lines.append(f"[{time.strftime('%H:%M', time.localtime(r['at']))}] {body}")
        return "\n".join(lines)

    def _pass_on(self, p, t, a, why=""):
        """Give a task to someone else who is up to it. With `why`, only to someone who has room for it."""
        need = routing.STRENGTH_FOR[t["difficulty"]]
        ranked = self._rank([g for g in self._team(p) if g["strength"] >= need and g["id"] != a["id"]
                             and not (why and routing.wary(self._account(g), need))], need, job=self._job(p, t["num"]))
        if not ranked:
            return                         # nobody is up to it, so it waits for the reset or for the human
        _, g, good = ranked[0]
        cols = {}
        if t["status"] != "todo":
            recent = self._recent_log(p["id"], a["name"], limit=4, each=300)
            note = f"You are taking this over from {a['name']} part way through. Check what is already there."
            if recent:
                note += f"\n\nRECENT LOG FROM {a['name'].upper()}:\n{recent}"
            note += f"\n(For more output from {a['name']}, run: {self._cmd(g, 'logs ' + a['name'])})"
            old_note = re.sub(r"^You are taking this over from .*?(?=\n\n|\Z)", "", t["note"] or "", flags=re.S)
            old_note = re.sub(r"\n*RECENT LOG FROM [^\n]+:\n.*?(?=\n\n|\Z)", "", old_note, flags=re.S).strip()
            old_note = re.sub(r"^\(For more output from [^\n]+\)\s*", "", old_note).strip()
            if old_note:
                note += f"\n\n{old_note[:1200]}"
            cols = dict(status="changes", busy=None, tick_at=None, note=note)
        self._set("tasks", t["id"], owner_id=g["id"], why=", ".join([f"{a['name']} {why or self._why_out(a)}"] + good), **cols)
        self._post(p["id"], "Swampnet", f"{g['name']} takes over task {t['num']} from {a['name']}: {t['title']}", kind="event")
        self._bump()

    def _find_owners(self, p):
        """Nobody would ever start a task without an agent, for example because its agent was removed."""
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id IS NULL AND status IN ('planned','todo') ORDER BY num", p["id"]):
            ranked = self._rank(self._team(p), routing.STRENGTH_FOR[t["difficulty"]], job=self._job(p, t["num"]))
            if ranked:
                _, g, why = ranked[0]
                self._set("tasks", t["id"], owner_id=g["id"], why=", ".join(why))
                self._post(p["id"], "Swampnet", f"{g['name']} gets task {t['num']}, which had no agent: {t['title']}", kind="event")
                self._bump()

    def _model_ready(self, a):
        """Launchpad answers with whatever model it has loaded, so a local agent has to wait for its own."""
        now = self.loaded
        if not is_local(a):
            return True
        if a["card"]:
            return bool(now) and now["card"] == a["card"] and now["ready"]
        return not now or (now["ready"] and a["family"] in now["about"])      # nobody picked one here

    def set_local(self, aid, profile, card):
        """Remember which of Launchpad's models an agent is."""
        with self.lock:
            old = self._agent(aid)
            self._set("agents", aid, profile=profile, card=card)
            if old["project_id"] == TEAM:
                self._update_member(old, dict(profile=profile, card=card))
            if self._agent(aid)["member_id"]:        # so its next project starts with the same one
                self._set("agents", self._agent(aid)["member_id"], profile=profile, card=card)
            self.db.commit()
            self._bump()

    def add_local(self, pid, name, about, cols, **chosen):
        """Add an agent whose model runs on the owner's computer. When the same model is on a team already, the new
        agent starts out like that one, so what the owner changed and the model's record carry over, except for what
        was `chosen` just now."""
        with self.lock:
            if pid != TEAM:
                self._project(pid)
            old = [a for a in self._all("SELECT * FROM agents WHERE runs_on=? ORDER BY id DESC", cols["runs_on"]) if
                   (a["card"] == cols["card"] or (not a["card"] and a["family"] in about) if cols.get("card") else a["model"] == cols["model"])]
            if old:
                name, first = old[0]["name"], re.sub(r"-\d+$", "", old[0]["name"])     # "dory-2" may be the second "dory"
                name = first if first in {x["name"] for x in old} else name
                cols = dict(cols, **{k: old[0][k] for k in ("family", "model", "strength")}, profile=old[0]["profile"] or cols.get("profile"))
            cols.update(chosen)
            taken = {g["name"] for g in self._agents(pid)} | {"all", "swampnet", self.human.lower()}
            name = next(n for n in [name] + [f"{name}-{i}" for i in range(2, 100)] if n not in taken)
            a = self._add_agent(pid, name, cols["family"], cols["strength"], "free", "watcher", cols["model"], None, cols.get("context", 0))
            self._set("agents", a["id"], runs_on=cols["runs_on"], card=cols.get("card"), profile=cols.get("profile"))
            self.db.commit()
            self._bump()
        return {"name": name, "pad": cols["runs_on"] == LAUNCHPAD_RUN}

    def has_local(self):
        with self.lock:
            return any(is_local(a) for a in self._all("SELECT * FROM agents WHERE cost='free'"))

    def model_changed(self, now):
        with self.lock:
            if now != self.loaded:
                self.loaded = now
                self._bump()

    def _pending(self, a, p):
        """What would wake this agent now, or ''."""
        return self._due(a, p) if self._model_ready(a) else ""

    def _due(self, a, p):
        """A short label for what this agent would be given now, or ''. Changes nothing."""
        if a["hold"] == "now" or self._is_out(a) or (a["retry_at"] or 0) > time.time():
            return ""
        unread = self._unread(a)
        if self._wakes(unread):
            return f"message {unread[-1]['id']}"
        if p["phase"] != "building":
            return f"{p['phase']} {p['round']}.{p['rev']}" if self._directive(a, p) else ""
        q = self._open_question(a, p)
        if q:
            return f"question {q['num']} {q['status']} {q['turn']}"
        f = self._followup_for(a, p)
        if f:
            return f"effects of task {f['task_num']}"
        r = self._open_pass(p)
        if r and r["reviewer_id"] == a["id"] and r["status"] == "open":
            return f"review R{r['num']}"
        t = self._asked_about(a, p)
        if t:
            return f"declined task {t['num']}"
        t = min(self._reviews_for(a, p) + self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('changes','doing')",
                                                    p["id"], a["id"]), key=lambda t: t["num"], default=None)
        if not t:
            t = next((c for c in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status='todo' ORDER BY fixes IS NULL, num",
                                           p["id"], a["id"]) if not self._blocked_by(p, c) and self._saved_ahead(p, c)), None)
        return f"task {t['num']} {t['status']} {t['rejections']} {self._asked_again(t):.0f}" if t else ""

    def _do_watching(self, a, p, args):
        """A watcher opened, or (with a second argument) is about to start the agent's
        app. The agent must not wait by itself as well."""
        if a["wake"] != "watcher":
            if args and (args[0] == "agy" or args[1:]):    # Antigravity has to be chosen; the rest can be switched off
                raise Oops(f'Starting {a["name"]} from a watcher is off. In Swampnet, press Edit on {a["name"]} and set '
                           '"How it starts" to let a watcher start it.')
            self._set("agents", a["id"], wake="watcher")
        if not args[1:] and a["aside"]:    # the owner opened its watcher again
            self._bring_back(a)
        if args[1:]:                       # each start is a new conversation
            self.stopped_at.pop(a["id"], None)
            self._rush_again(a)
            self._set("agents", a["id"], ctx_used=None, ctx_full=None, ctx_short=0, ran_at=time.time(), heard_at=None)
        if args[1:] and from_openrouter(a):
            return json.dumps({"model": a["model"], "context": a["context"], "effort": a["effort"],
                               "via": a["badge"] if self.openrouter_key() and not a["machine"] else ""})
        if args[1:] and (a["runs_on"] or "").startswith("custom:") and not a["machine"]:
            slug = a["runs_on"].split(":", 1)[1]
            info = self.custom_apis(slug) if self.custom_apis else None
            return json.dumps({"model": a["model"], "context": a["context"], "effort": a["effort"],
                               "custom": slug, "custom_name": info["name"] if info else slug,
                               "via": a["badge"] if info and info.get("has_key") else ""})
        if args[1:] and (a["runs_on"] or "").startswith("http") and not a["machine"]:
            return json.dumps({"model": a["model"], "context": a["context"], "url": a["runs_on"]})
        if args[1:] and args[0] == "opencode" and re.fullmatch(r"[\w.-]+/\S+", a["model"] or "") and not a["runs_on"]:
            return json.dumps({"model": a["model"], "context": a["context"]})      # one that OpenCode knows, such as Z.AI's plan
        if args[1:] and is_local(a) and self.loaded and self._model_ready(a):
            return json.dumps({"model": LAUNCHPAD, "context": self.loaded["context"], "port": self.loaded["port"]})
        if args[1:] and args[0] in ("claude", "agy", "codex"):
            return "auto" if p["commands"] else ""
        if not args[1:] and not self._model_ready(a):
            return f"{a['name']}'s model isn't loaded, so this waits until you start it: press Start on its card in Swampnet."
        return ""

    def _do_trouble(self, a, p, args):
        """Its app met an error and is still trying by itself."""
        self._clock_off(owner=a["id"])
        if not a["trouble"]:
            self._set("agents", a["id"], trouble=self._reason(args), trouble_at=time.time())
        return ""

    def _vision_teammate(self, a, p):
        """Best non-aside, available teammate that can read images (prefers automatic watchers over paste)."""
        cands = [g for g in self._agents(p["id"], joined=True)
                 if g["id"] != a["id"] and not g["aside"] and not self._is_out(g)
                 and "read images" in {x.lower() for x in self._can_do(g)}]
        if not cands:
            return None
        cands.sort(key=lambda g: (0 if g["wake"] == "watcher" else 1, -(g["strength"] or 0), g["name"]))
        return cands[0]

    def _vision_hint(self, a, p):
        """Short prompt hint when this agent can't read images itself."""
        can_img = "read images" in {x.lower() for x in self._can_do(a)}
        if a["id"] not in self.no_vision and (can_img or self.vision_for(a) is not False):
            return ""
        mate = self._vision_teammate(a, p)
        if not mate:
            return "\n\nIMAGES: You can't read images directly. Do not open image files yourself."
        return (f"\n\nIMAGES: You can't read images directly. Do not open image files yourself; ask {mate['name']} instead:\n"
                + self._cmd(a, f'say {mate["name"]} "Please read path/to/image.png and describe what you see."'))

    def _do_failed(self, a, p, args):
        """Its app stopped with an error. It is tried again after a while, and set aside when that keeps failing."""
        self._clock_off(owner=a["id"])
        if self._hit_limit(a, " ".join(args)):         # it is not broken, so it only waits
            self._check_limits(p)
            return ""
        why, fails = self._reason(args), a["fails"] + 1
        code = int(args[1]) if (args[1:] or [""])[0].isdigit() else None
        is_image_err = bool(re.search(r"can't read images|support image|image input|does not support images|doesn't support images|not multimodal|cannot (?:process|read|accept) images", why, re.I))
        if is_image_err:
            self.no_vision.add(a["id"])
        hopeless = code in HOPELESS and not (code == 404 and RETRYABLE_404_RE.search(why))
        again = time.time() + RETRY[fails - 1] if p["retry"] and not hopeless and fails <= len(RETRY) else None
        self._set("agents", a["id"], trouble=why, trouble_at=a["trouble_at"] or time.time(), fails=fails, retry_at=again)
        if fails >= 3 or not again:
            self._put_aside(p, a, f"{why}" + (f" It failed {fails} times." if fails > 1 else ""))
        elif fails == 1:
            mate = self._vision_teammate(a, p) if is_image_err else None
            tip = f" It can ask {mate['name']} to read images instead." if mate else ""
            self._post(p["id"], "Swampnet", f"{a['name']} ran into a problem: {why}{tip} It is tried again by itself.", kind="alert")
        return ""

    @staticmethod
    def _reason(args):
        why = " ".join((args[0] if args else "").split())[:400] or "It didn't say why."
        return why if why[-1] in ".!?" else why + "."

    def _put_aside(self, p, a, why):
        self._clock_off(owner=a["id"])
        if not a["aside"]:
            self._post(p["id"], "Swampnet", f"{a['name']} is set aside, so nobody waits for it: {why}", kind="alert")
        self._set("agents", a["id"], aside=why, asleep=1)

    def _bring_back(self, a, fails=0):
        self._set("agents", a["id"], aside="", trouble="", trouble_at=None, retry_at=None, fails=fails, **({} if fails else {"blocks": 0}))

    def _bring_back_due(self, p):
        """Those whose next try has come count again, to see whether it works now."""
        for a in self._all("SELECT * FROM agents WHERE project_id=? AND aside<>'' AND retry_at<=?", p["id"], time.time()):
            self._bring_back(a, a["fails"])
            self._bump()

    def gui_bring_back(self, d):
        a = self.agent_row(d["id"])
        self._bring_back(a)
        self._tick(self._project(a["project_id"]))

    def gui_set_aside(self, d):
        a = self.agent_row(d["id"])
        self._set("agents", a["id"], retry_at=None, trouble="", trouble_at=None)
        self._put_aside(self._project(a["project_id"]), a, f"{self.human} chose that.")
        self._tick(self._project(a["project_id"]))

    def _do_noauto(self, a, p, args):
        """Its watcher says whether its app lacks an auto mode there. The page then asks the owner what it may do instead."""
        if (a["id"] in self.no_auto) != bool(args and args[0]):
            self.no_auto ^= {a["id"]}
            self._bump()
        return ""

    def _do_denied(self, a, p, args):
        """Its app refused a command, because nobody was there to allow it. That only matters while its work is still there."""
        if self._pending(a, p):
            self.denied[a["id"]] = {"command": args[0] if args else "", "at": time.time()}
            self._bump()
        return ""

    def commands_allowed(self):
        """The owner now lets agents run any command, so those that were set aside over one get another try."""
        with self.lock:
            for aid in list(self.denied):
                a = self._one("SELECT * FROM agents WHERE id=?", aid)
                p = a and self._project(a["project_id"])
                if p and not p["commands"]:
                    continue
                del self.denied[aid]
                if a and a["aside"].startswith(GAVE_UP):
                    self._bring_back(a)
            self.db.commit()
            self._bump()

    def _do_gaveup(self, a, p, args):
        """The watcher started the agent several times and the same work is still there."""
        no = self.denied.get(a["id"])
        self._put_aside(p, a, f"{GAVE_UP}{args[0] if args else 'several'} times but did none of its work."
                        + (f" Its app refused to run a command{': ' + no['command'] if no['command'] else ''}." if no else "")
                        + (f' It said: "{args[1]}"' if args[1:] and args[1] else ""))
        return ""

    def _do_ended(self, a, p, args):
        """Someone closed its app while it worked, for example in Task Manager. They want it stopped, so it isn't tried again."""
        self._set("agents", a["id"], retry_at=None)
        self._put_aside(p, a, "Its app was closed while it worked, for example in Task Manager, so Swampnet doesn't start it again. "
                              "Press Try again on its card when it may go on.")
        return ""

    def _do_output(self, a, p, args):
        """A text message printed by an agent's app, shown in the UI conversation for the human only."""
        text = str(args[0] if args else "").strip()
        if text:
            self._post(p["id"], a["name"], text[:4000], self.human, kind="output")
            self._set("agents", a["id"], heard_at=time.time())
            if a["trouble"] and not a["aside"]:    # its model answered again
                self._bring_back(a, a["fails"])
        return ""

    # ---- deciding what an agent does next ------------------------------

    def _directive(self, a, p):
        fn = getattr(self, "_when_" + p["phase"], None)
        return fn(a, p) if fn else None

    def _answers(self, p, kind_rev):
        return self._all("SELECT x.*, g.name FROM answers x JOIN agents g ON g.id=x.agent_id "
                         "WHERE x.project_id=? AND x.round=? AND x.rev=? ORDER BY x.id", p["id"], p["round"], kind_rev)

    def _goal(self, p, a):
        return f"PROJECT: {p['name']}\n{self._where(a, p)}\nGOAL: {p['brief']}"

    def preferences(self):
        """What was typed in Settings."""
        try:
            with open(self.preferences_path or "", encoding="utf-8-sig") as f:
                return f.read().strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def _prefers(self):
        """Read fresh each time, so another program can update the file."""
        text = self.preferences()[:MAX_PREFERENCES]
        return (f"\n\nWHAT {self.human.upper()} PREFERS\n{text}\nIf this already settles a question, follow it and do not debate it.") if text else ""

    def _when_proposing(self, a, p):
        if any(x["agent_id"] == a["id"] for x in self._answers(p, 0)) or all(x["id"] != a["id"] for x in self._planners(p)):
            return None
        return (f"{self._goal(p, a)}{self._prefers()}\n\n{self._read_first(p)}{self._known_text(p)}WHAT TO DO\nPropose how to do this. Do not write any code yet. You may read the folder.\n"
                "Say: the parts of the work, how they fit together, which part you should do, and anything that worries you. If your app can do something special that would help "
                "and isn't listed, say so. Use as many words as "
                "the size of the work needs: about 200 for something small, up to 1,500 for a big project. Leave out what everyone knows.\n"
                "You get one proposal. Send it with:\n" + self._cmd(a, 'propose "your proposal"' + self._who_flags(a)) + self._who_hint(a)
                + "\n(For long text, save it to a file outside the project and use: propose --file PATH)")

    def _when_drafting(self, a, p):
        if a["id"] != p["lead_id"]:
            return None
        said = "\n\n".join(f"{x['name']}: {x['body']}" for x in self._answers(p, 0)) or "(none)"
        objections = [x for x in self._answers(p, p["rev"]) if x["kind"] == "object"] if p["rev"] else []
        team, speeds, known = [], self._speeds(), self._known(p)
        for g in self._agents(p["id"], joined=True):
            if g["aside"]:
                continue
            acc = self._account(g)
            left = f", {acc['left_pct']:.0f}% usage left" if acc and acc["left_pct"] is not None else ""
            left += f", {acc['short_left']:.0f}% of its 5-hour limit left" if acc and acc["short_left"] is not None else ""
            left += "" if self._fits(g, 6) else f", ONLY for tasks up to {next(k for k, v in routing.STRENGTH_FOR.items() if v == acc['up_to'])}, because its limit is small"
            scores = self._rating_words(g)
            team.append(f"- {g['name']}: {g['model'] or g['family']}, strength {g['strength']} of 6, cost {g['cost']}{scores}{self._pace_words(g, speeds)}{left}")
        text = f"{self._goal(p, a)}{self._prefers()}\n\n{self._read_first(p)}TEAM\n" + "\n".join(team) + "\n\n" + self._known_text(p) + f"PROPOSALS\n{said}\n\n"
        if p["rev"]:
            text += "YOUR LAST PLAN (it needs changes)\n" + self._plan_text(p) + "\n\n"
        if objections:
            text += "OBJECTIONS TO FIX\n" + "\n".join(f"- {x['name']}: {x['body']}" for x in objections) + f"\n{SETTING_TIP}\n\n"
        example = json.dumps([{"title": "Short name", "details": "Exactly what to build and how to tell it works",
                               "files": ["src/thing.py", "tests/**"], "difficulty": "easy", "risky": False,
                               "owner": "auto", "after": [], "needs": []}], indent=1)
        return (text + "WHAT TO DO\nYou are the lead. Split the work into tasks and save them as a JSON file outside the "
                f"project folder, like this:\n{example}\n\n"
                "- files: every file or folder the task may change. Tasks that share files cannot run at the same time.\n"
                "- difficulty: basic, easy, medium, hard, very_hard or extreme. Reserve very_hard and extreme for the hardest tasks that need top-tier models. Give weak agents basic or easy tasks with exact details.\n"
                "- risky: true if a mistake would be costly. A strong agent will review it.\n"
                "- owner: \"auto\" lets Swampnet choose by ability, cost and remaining usage. Name an agent only for a good reason.\n"
                "- after: numbers of tasks in this list that must finish first, counting from 1.\n"
                + ("- needs: what from the list of special abilities the task can't do without, such as [\"" + next(iter(known)) + "\"], or []. It then goes to an agent "
                   "that can. Such a thing can fail, so put it in a small task of its own, and say what a simple version would be.\n" if known else "")
                + self._pick_rules_text(p) + routing.PLAN_FOR[p["prefer"]].format(human=self.human) +
                "Do not write any code yet. Send the plan with:\n" + self._cmd(a, "plan PATH-TO-FILE"))

    def _rating_words(self, a):
        if not self.ratings:
            return ""
        text = self.ratings.summary_for(a["model"] or a["now_model"] or "")
        return f", {text}" if text else ""

    def _when_agreeing(self, a, p):
        if (a["id"] == p["lead_id"] or any(x["agent_id"] == a["id"] for x in self._answers(p, p["rev"]))
                or all(x["id"] != a["id"] for x in self._planners(p))):
            return None
        return (f"{self._goal(p, a)}{self._prefers()}\n\nPLAN\n{self._plan_text(p)}\n\nWHAT TO DO\nCheck your tasks and their files. "
                "Do not write any code yet.\nIf the plan is good enough, run:\n" + self._cmd(a, "agree")
                + "\nIf something would go wrong, run:\n" + self._cmd(a, 'object "what is wrong and how to fix it"'))

    def _when_building(self, a, p):
        q = self._open_question(a, p)
        if q:
            return self._question_text(a, q)
        f = self._followup_for(a, p)
        if f:
            return self._followup_text(a, p, f)
        r = next(iter(self._reviews_for(a, p)), None)
        if r:
            return self._recheck_text(a, p, r) if r["recheck"] else self._review_text(a, p, r)
        r = self._open_pass(p)
        if r and r["reviewer_id"] == a["id"] and r["status"] == "open":
            return self._pass_text(a, p, r)
        t = self._asked_about(a, p)
        if t:
            return self._opinion_text(a, t)
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status IN ('changes','doing') "
                      "ORDER BY status, num", p["id"], a["id"])
        if not t:
            # other tasks wait for fixes, so those go first
            for c in self._all("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status='todo' ORDER BY fixes IS NULL, num", p["id"], a["id"]):
                if not self._blocked_by(p, c) and self._saved_ahead(p, c):
                    t = self._start(a, p, c)
                    break
        return self._task_text(a, p, t) if t else None

    def _blocked_by(self, p, t):
        """(reason, blocking task or None) while a task can't start yet, or None when it can."""
        if t["id"] in self.saving:
            return "waiting until its big files are saved, so it can be undone", None
        if t["id"] in self.point_waits:
            return "waiting until a save point of the project is made", None
        held = self._held(p, t)
        if held:
            return held
        for n in json.loads(t["after"]):
            d = self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], n)
            if d and d["status"] not in ("done", "dropped"):
                return f"waiting for task {n}" + (", which was undone" if d["status"] == "undone" else ""), d
        if self._list_waits(p, t):
            return f"waiting until {self.human} decides about the task list", None
        mine = json.loads(t["files"])
        for o in self._all(f"SELECT * FROM tasks WHERE project_id=? AND id<>? AND status IN ({','.join('?' * len(ACTIVE))})",
                           p["id"], t["id"], *ACTIVE):
            if files.scopes_overlap(mine, json.loads(o["files"])):
                if t["fixes"] and o["status"] == "review" and self._held(p, o):
                    continue               # that review waits for fixes, so each would wait for the other
                return f"waiting for task {o['num']}, which uses the same files", o
        return None

    def _start(self, a, p, t):
        manifest = self._walk(p)
        for path in files.in_scope(manifest, json.loads(t["files"])):
            self._save_before(p, t, path)
        self.ready.discard(t["id"])
        self.point_ready.pop(t["id"], None)
        self._set("tasks", t["id"], status="doing", started_at=time.time(), baseline=json.dumps(manifest), busy=0, tick_at=time.time())
        self._save_start(p, t, manifest)
        self._post(p["id"], a["name"], f"{a['name']} {'is working out what' if self._unclear(t) else 'started'} task {t['num']}{' needs' if self._unclear(t) else ''}: {t['title']}", kind="event")
        self._bump()
        return self._one("SELECT * FROM tasks WHERE id=?", t["id"])

    @staticmethod
    def _unclear(t):
        """Does its agent have to say first which files it needs, or how hard it is?"""
        return t["files"] == "[]" or bool(t["guess"])

    def _first_look(self, a, p, t):
        n, scope = t["num"], json.loads(t["files"])
        ask = ([] if scope else ["which files it has to change, also new ones"]) + (["how hard it is"] if t["guess"] else [])
        text = f"TASK {n}: {t['title']}\n{t['details']}\n\n{self._where(a, p)}\n"
        if scope:
            text += "FILES IT MAY CHANGE:\n" + "\n".join("- " + f for f in scope) + "\n"
        if t["note"]:
            text += f"\nNOTE:\n{t['note']}\n"
        return (text + f"\nWHAT TO DO\nDon't change anything yet. Look at the project and work out {' and '.join(ask)}. Then run:\n"
                + self._cmd(a, f"needs {n}" + ("" if scope else " src/app.py src/new.py") + (" --easy (or --medium or --hard)" if t["guess"] else ""))
                + ("" if scope else "\nName only what you need, because others can't change those files meanwhile. You can ask for more later. "
                   "A folder is written like src/**.")
                + "\nAfter that you get the task itself, or other work when somebody is using those files."
                + "\nIf something stops you, run:\n" + self._cmd(a, f'stuck {n} "why"')
                + "\nIf you won't do it because you think it's wrong or unsafe, run:\n" + self._cmd(a, f'refuse {n} "why"'))

    def _do_needs(self, a, p, args):
        """The answer to _first_look. The task then starts for real, or waits while someone else uses those files."""
        flags = [x[2:] for x in args if x.startswith("--")]
        args = [x for x in args if not x.startswith("--")]
        t = self._mine(a, p, args, ("doing", "changes"))
        n = t["num"]
        if not self._unclear(t):
            raise Oops(f"Task {n} has its files already. For one more, run: {self._cmd(a, f'grow {n} path/to/file')}")
        scope = json.loads(t["files"]) or list(dict.fromkeys(files.clean_scope(f) for x in args[1:] for f in x.split(",") if f.strip()))
        if not scope:
            raise Oops(f"Add the files you need, for example: {self._cmd(a, f'needs {n} src/app.py src/new.py')}")
        cols, hard = {}, next((x for x in flags if x in routing.STRENGTH_FOR), "")
        if t["guess"]:
            if not hard:
                raise Oops("Add how hard it is: --basic, --easy, --medium, --hard, --very_hard or --extreme.")
            cols["difficulty"] = hard
        self.db.execute("DELETE FROM at_start WHERE task_id=?", (t["id"],))
        self._set("tasks", t["id"], files=json.dumps(scope), guess=0, status="todo", started_at=None, baseline="{}", tick_at=None, busy=0,
                  note="" if t["note"].startswith("You are taking this over") else t["note"], **cols)
        t = self._one("SELECT * FROM tasks WHERE id=?", t["id"])
        self._post(p["id"], a["name"], f"Task {n} needs {', '.join(scope[:8])}{' and more' if len(scope) > 8 else ''}{', and is ' + hard if cols else ''}.", kind="event")
        if cols and (routing.STRENGTH_FOR[hard] > a["strength"] or not self._fits(a, routing.STRENGTH_FOR[hard])) and t["why"] != "chosen by you":
            self._pass_on(p, t, a, f"found it {hard}")
        return self._then_next(a, "Saved.")

    def _prereq_results(self, a, p, t):
        """What the finished tasks this one depends on found, so the agent has the earlier work in hand. Plain facts, labelled
        with who found them; the agent can still judge them for itself."""
        out = []
        for n in json.loads(t["after"]):
            d = self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], n)
            if not d or d["status"] != "done" or not (d["summary"] or "").strip():
                continue
            g = self._agent(d["owner_id"])
            by = "you" if g and g["id"] == a["id"] else g["name"] if g else "another agent"
            out.append(f"- Task {d['num']} ({d['title']}), finished by {by}:\n  {handover.short(d['summary'], 1500)}")
        if not out:
            return ""
        return ("\n\nWHAT EARLIER TASKS FOUND\nThis task builds on work already finished. These are findings, not orders, so "
                "weigh them yourself and say so if you disagree.\n" + "\n".join(out))

    def _task_text(self, a, p, t):
        if self._unclear(t):
            return self._first_look(a, p, t)
        n = t["num"]
        text = (f"YOUR TASK: {n}. {t['title']}\n{t['details']}\n\n{self._where(a, p)}\n"
                "ONLY CHANGE THESE FILES:\n" + "\n".join("- " + f for f in json.loads(t["files"])))
        if t["status"] == "changes":
            text += f"\n\nIT CAME BACK. FIX THIS:\n{t['note']}"
        elif t["note"]:
            text += f"\n\nNOTE FROM {self.human.upper()}:\n{t['note']}"
        if t["progress"]:
            text += f"\n\nYOUR LAST PROGRESS NOTE ({_ago(t['progress_at'])}):\n{t['progress']}"
        text += self._prereq_results(a, p, t) + self._catch_up(a, p) + self._needs_text(a, t) + self._vision_hint(a, p)
        return (text + f"\n\nWHAT TO DO\n{DO_NOW} Check in every 4-5 steps with a short note so you pick up "
                f"urgent messages from {self.human} and don't lose progress:\n"
                + self._cmd(a, f'note {n} "what is done and what is left"') + "\nWhen it is finished, run:\n"
                + self._cmd(a, f'done {n} "what you changed"' + self._who_flags(a)) + self._who_hint(a)
                + self._tell_hint(a, p) + "\nIf you need another file, run:\n" + self._cmd(a, f"grow {n} path/to/file")
                + "\nTo read recent log output from an agent or task in this project, run:\n" + self._cmd(a, "logs [agent|task]")
                + "\nIf a design choice affects the others, run:\n" + self._cmd(a, 'suggest "what you want to do and why"')
                + "\nIf something stops you, run:\n" + self._cmd(a, f'stuck {n} "why"')
                + "\nIf you won't do it because you think it's wrong or unsafe, run:\n" + self._cmd(a, f'refuse {n} "why"'))

    # ---- refusals ------------------------------------------------------

    def _asked_about(self, a, p):
        return self._one("SELECT * FROM tasks WHERE project_id=? AND asked_id=? AND status='refused' ORDER BY num", p["id"], a["id"])

    def _do_refuse(self, a, p, args):
        """An agent won't do its task."""
        t = self._mine(a, p, args, ("doing", "changes"))
        if self._declined(a, p, t, self._text(args[1:], "why")):
            return self._then_next(a, "Noted. Another agent will look at your reason. Leave that task alone.")
        return self._then_next(a, f"{self.human} has been told. Leave that task alone.")

    def _refusal_to_human(self, p, t, note):
        self._set("tasks", t["id"], status="stuck", asked_id=None, note=note)
        self._post(p["id"], "Swampnet", f"Task {t['num']} was declined, so {self.human} needs to decide.", kind="event")

    def _chase_opinions(self, p):
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='refused'", p["id"]):
            g = self._agent(t["asked_id"])
            if not g or self._is_out(g) or (time.time() - t["sent_at"] > OPINION_TIME and (self.polling.get(g["id"]) or not self._awake(g))):
                self._refusal_to_human(p, t, f"{t['note']}\n\n{g['name'] if g else 'The other agent'} was asked about it but didn't answer.")
                self._bump()

    def _opinion_text(self, a, t):
        n, no = t["num"], json.loads(t["refusals"])[-1]
        return (f"A TEAMMATE DECLINED TASK {n}: {t['title']}\n\nWHAT IT ASKS\n{t['details']}\n\nFILES\n"
                + "\n".join("- " + f for f in json.loads(t["files"]) or ["not worked out yet"]) + f"\n\nWHY {no['name'].upper()} DECLINED\n{no['why']}\n\n"
                f"WHAT TO DO\nJudge for yourself whether that reason is right. Nobody expects you to say yes. Do not start the task yet.\n{self._careful()}\n"
                "If the reason does not hold and you would do this task yourself, run:\n" + self._cmd(a, f'take {n} "why it is fine"')
                + f"\nIf the concern is valid, you would not do it either, or you are not sure, {self.human} decides. Run:\n"
                + self._cmd(a, f'concern {n} "what {self.human} should know"'))

    def _opinion_on(self, a, p, args):
        t = self._task(p["id"], args[0]) if args else None
        if not t or t["status"] != "refused" or t["asked_id"] != a["id"]:
            raise Oops(f"You are not being asked about that task. Run: {self._cmd(a, 'next')}")
        return t, self._text(args[1:], "why"), json.loads(t["refusals"])[-1]

    def _do_take(self, a, p, args):
        t, why, no = self._opinion_on(a, p, args)
        self._set("tasks", t["id"], status="changes", owner_id=a["id"], asked_id=None, why=f"took it over after {no['name']} declined it",
                  note=f"{no['name']} declined this task and you took it over. Check the files first, because it may have been started.\n\nWhy it was declined: {no['why']}\n\n{self._careful()}")
        self._post(p["id"], a["name"], f"{a['name']} takes over task {t['num']}, which {no['name']} declined: {why}", kind="event")
        return self._then_next(a, "The task is yours.")

    def _do_concern(self, a, p, args):
        t, why, no = self._opinion_on(a, p, args)
        self._set("tasks", t["id"], refusals=json.dumps(json.loads(t["refusals"]) + [{"name": a["name"], "why": why}]))
        self._post(p["id"], a["name"], f"{a['name']} thinks {self.human} should look at task {t['num']} first: {why}", kind="event")
        self._refusal_to_human(p, t, f"{t['note']}\n\n{a['name']} was asked too, and says: {why}")
        return self._then_next(a, f"{self.human} has been told.")

    # ---- reviews -------------------------------------------------------

    def _assign_reviews(self, p):
        agents = self._agents(p["id"], joined=True)
        by_id = {a["id"]: a for a in agents}
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='review'", p["id"]):
            current = by_id.get(t["reviewer_id"])
            if self._held(p, t):
                self.held_at[t["id"]] = time.time()
            waited = time.time() - max(self._asked_again(t), self.held_at.get(t["id"], 0)) > REVIEWER_GRACE
            if (current and current["id"] != t["owner_id"]           # it may have taken the task over since it last checked it
                    and not self._is_out(current) and (self._awake(current) or not waited)):
                continue
            author = self._agent(t["owner_id"])
            others = self._not_held([a for a in agents if a["id"] != t["owner_id"] and not self._is_out(a)])
            ranked = self._rank(others, self._review_need(t), author["family"] if author else None, work=False)
            if not ranked:
                if current:
                    self._set("tasks", t["id"], reviewer_id=None, review_why="")
                continue
            if t["recheck"]:               # better not whoever made the change that it is checked for
                avoid = json.loads(t["recheck"])["avoid"]
                ranked.sort(key=lambda r: r[1]["id"] in avoid)
            awake = [r for r in ranked if self._awake(r[1])]
            pick = awake[0] if waited and awake else ranked[0]
            if pick[1]["id"] != t["reviewer_id"]:
                self._set("tasks", t["id"], reviewer_id=pick[1]["id"], review_why=", ".join(pick[2]))
                self._bump()

    def _review_need(self, t):
        need = routing.REVIEW_STRENGTH_FOR[t["difficulty"]]
        return max(need, 4 if t["risky"] else 0, t["need_strength"])

    def _review_text(self, a, p, t):
        n, author = t["num"], self._agent(t["owner_id"])
        diff = t["diff"] or "(no file changes)"
        if len(diff) > DIFF_LIMIT:
            diff = diff[:DIFF_LIMIT] + "\n... cut here. Open the files to see the rest."
        text = (f"REVIEW TASK {n}: {t['title']}\nDone by {author['name'] if author else '?'}.\n{self._where(a, p)}\n\nWHAT WAS ASKED\n{t['details']}\n\n"
                f"WHAT THEY SAY THEY DID\n{t['summary']}\n")
        if t["tests"]:
            text += f"\nTESTS: {'passed' if t['tests_ok'] else 'FAILED, and the author says it is not their fault'}\n"
            if not t["tests_ok"]:
                text += t["tests"][-1500:] + "\n"
        text += self._since_text(t) + self._needs_review(t)
        strays = json.loads(t["strays"])
        if strays:
            text += "\nCHANGED OUTSIDE THE TASK'S FILES (may be someone else):\n" + "\n".join("- " + s for s in strays[:20]) + "\n"
        text += self._vision_hint(a, p)
        return (text + f"\nCHANGES\n{diff}\n\nWHAT TO DO\nLook for real mistakes: wrong behaviour, missing parts, broken cases. "
                "Ignore style. Do not edit the files yourself.\nIf it is right, run:\n" + self._cmd(a, f'approve {n} "what you checked"')
                + "\nIf it has mistakes, run:\n" + self._cmd(a, f'reject {n} "each mistake and where it is"')
                + "\nIf you cannot tell, run:\n" + self._cmd(a, f'unsure {n} "why"'))

    def _reviewing(self, a, p, args):
        if not args:
            raise Oops("Add the task number.")
        t = self._task(p["id"], args[0])
        if t["status"] == "review" and t["owner_id"] == a["id"]:
            raise Oops(f"You did task {t['num']} yourself, so someone else checks it. Run: {self._cmd(a, 'next')}")
        if t["status"] != "review" or t["reviewer_id"] != a["id"]:
            raise Oops(f"Task {t['num']} is not waiting for your review. Run: {self._cmd(a, 'next')}")
        self._spend(a, REVIEW)
        return t, " ".join(args[1:]).strip()

    def _record(self, p, t, reviewer, family, verdict, notes, agent=None):
        author = self._agent(t["owner_id"]) or {"name": "?", "family": "other"}
        self.db.execute("INSERT INTO reviews(project_id,task_id,reviewer,author,reviewer_family,author_family,verdict,notes,at,"
                        "author_model,reviewer_model) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (p["id"], t["id"], reviewer, author["name"], family, author["family"], verdict, notes, time.time(),
                         t.get("did_model") or model_of(author), model_of(agent) if agent else ""))

    def _finish(self, p, t, who, notes):
        if t["status"] != "review":            # the human accepted it as it is now
            self._save_after(p, t)
        again = t["recheck"]
        self._set("tasks", t["id"], status="done", done_at=(again and t["done_at"]) or time.time(), note=notes, baseline="{}", checked=1, recheck="", since="", early="")
        self.db.execute("DELETE FROM saved WHERE task_id=? AND before IS after", (t["id"],))
        self.db.execute("DELETE FROM at_start WHERE task_id=?", (t["id"],))
        self._post(p["id"], who, f"{who} {'checked' if again else 'approved'} task {t['num']}{' again, and it is right' if again else ''}: {t['title']}" + (f"\n{notes}" if notes else ""), kind="event")
        if not again:
            self._point_after(p, t)
        self._handover_soon(p)
        if t["fixes"] and not again:
            self._after_fix(p, t)
        self._check_finished(p)

    def _check_finished(self, p):
        self._maybe_pass(p)
        if p["phase"] == "building" and not self._open_pass(p) and not self._followup_open(p) and not self._one(
                "SELECT 1 FROM tasks WHERE project_id=? AND status NOT IN ('done','dropped','planned','undone')", p["id"]):
            self._set("projects", p["id"], phase="finished")
            self._post(p["id"], "Swampnet", "Every task is finished and checked.", kind="event")
            self._write_handover(self._project(p["id"]), "Every task is finished.")

    def _send_back(self, p, t, who, notes):
        self._set("tasks", t["id"], status="changes", note=notes, reviewer_id=t["reviewer_id"])
        self._post(p["id"], who, f"{who} sent task {t['num']} back: {notes}", kind="event")

    # ---- agent commands ------------------------------------------------

    def _then_next(self, a, text):
        return f"{text}\n\nNOW RUN:\n{self._cmd(a, 'next')}"

    def _text(self, args, what, limit=MAX_MESSAGE):
        s = " ".join(args).strip()
        if not s:
            raise Oops(f"Add {what} in quotes.")
        if len(s) > limit:
            raise Oops(f"That is too long ({len(s)} characters). Keep it under {limit}.")
        return s

    def _help(self, a):
        return "Run this and it will tell you what to do:\n" + self._cmd(a, "next")

    def _do_help(self, a, p, args):
        return (self._help(a) + "\n\nTo message everyone:\n" + self._cmd(a, 'say all "message"')
                + "\nTo message one teammate:\n" + self._cmd(a, 'say NAME "message"')
                + "\nTo settle a scope or design question (two rounds of yes or no, then " + self.human + " decides):\n"
                + self._cmd(a, 'suggest "what you want to do and why"')
                + f"\n{SETTING_TIP} If you do, put --setting before the text, so {self.human} can find it later."
                + "\nTo see how a teammate is getting on:\n" + self._cmd(a, "ask NAME")
                + "\nTo see everything:\n" + self._cmd(a, "status")
                + "\nTo add something to the project's handover:\n" + self._cmd(a, 'tell "what whoever goes on with this has to know"')
                + "\nTo pause this project when " + self.human + " asks:\n" + self._cmd(a, 'pause "why"'))

    def _do_pause(self, a, p, args):
        why = " ".join(args).strip()[:300]
        if not why:
            raise Oops(f"This stops everyone in the project, so only do it when {self.human} asks. Add the reason in quotes: {self._cmd(a, 'pause')} \"why\"")
        self._set("projects", p["id"], paused=1)
        self._clock_off(project=p["id"])
        self._post(p["id"], a["name"], f"{a['name']} paused the project: {why}", kind="event")
        return self._idle(a, "The project is paused.")["text"]

    def _do_say(self, a, p, args):
        names = {g["name"].lower(): g["name"] for g in self._agents(p["id"])}
        names.update({"all": "all", self.human.lower(): self.human})
        to = names.get(args[0].lower().lstrip("@")) if args else None
        if not to or len(args) < 2:
            raise Oops(f'Say who it is for, then the message: say NAME "message". Names: {", ".join(sorted(names))}')
        body = self._text(args[1:], "the message")
        if to != self.human and self._had_turn(a, p, to):
            # Two agents could keep each other awake all day, so after two turns it is the human's.
            if self._waiting_question(a):
                raise Oops(f"You have had your turns, and {self.human} already has a question from you. Do not send this again. "
                           f"Carry on with other work: {self._cmd(a, 'next')}")
            self._ask_team(a, p, f"(to {to}) {body}", "human")
            return self._then_next(a, f"You have already had your two turns on this, so {self.human} will decide. {to} has not been "
                                      "sent this. Do not write about it again. Carry on with other work.")
        self._post(p["id"], a["name"], body, to)
        return self._then_next(a, "Sent.")

    # ---- questions: two turns each, then the human decides ----------------

    def _had_turn(self, a, p, to):
        """Has this agent used its turns with `to` since the last time the human
        spoke or either of them started or finished something?"""
        pair = [a["name"], to]
        since = self._one("SELECT COALESCE(MAX(id),0) m FROM messages WHERE project_id=? AND ((sender=? AND kind IN ('chat','brief')) OR "
                          "(kind='event' AND sender IN (?,?) AND body LIKE '% task %'))", p["id"], self.human, *pair)["m"]
        return self._one("SELECT COUNT(*) n FROM messages WHERE project_id=? AND id>? AND sender=? AND recipient=? AND kind='chat'",
                         p["id"], since, *pair)["n"] >= MAX_TURNS

    def _waiting_question(self, a):
        return self._one("SELECT * FROM questions WHERE asker_id=? AND status IN ('open','revise','human')", a["id"])

    def _ask_team(self, a, p, body, status, setting=False):
        num = self._one("SELECT COALESCE(MAX(num),0)+1 n FROM questions WHERE project_id=?", p["id"])["n"]
        self.db.execute("INSERT INTO questions(project_id,num,asker_id,body,status,setting,at) VALUES(?,?,?,?,?,?,?)",
                        (p["id"], num, a["id"], body, status, int(setting), time.time()))
        self._post(p["id"], a["name"], body, kind="question")

    def _do_suggest(self, a, p, args):
        setting = "--setting" in args
        body = self._text([x for x in args if x != "--setting"], "your suggestion")
        if p["phase"] != "building":
            raise Oops(f"Suggestions are for once building has started. Run: {self._cmd(a, 'next')}")
        if self._waiting_question(a):
            raise Oops(f"You already have a question waiting. Carry on with other work: {self._cmd(a, 'next')}")
        self._ask_team(a, p, body, "open", setting)
        self._settle_questions(p)
        return self._then_next(a, "The team will answer once each. Do not ask again. Carry on with work that does not depend on it.")

    def _open_question(self, a, p):
        """The oldest question that needs this agent: to vote on, or to improve if it asked."""
        return next((q for q in self._all("SELECT * FROM questions WHERE project_id=? AND status IN ('open','revise') ORDER BY num", p["id"])
                     if (q["asker_id"] == a["id"]) == (q["status"] == "revise") and str(a["id"]) not in json.loads(q["votes"])), None)

    def _question_text(self, a, q):
        n, asker = q["num"], self._agent(q["asker_id"])
        if q["status"] == "revise":
            said = "\n".join(f"- {v['name']} said {v['vote']}" + (f": {v['why']}" if v["why"] else "") for v in json.loads(q["votes"]).values())
            return (f"YOUR QUESTION {n}: {q['body']}\n\nANSWERS\n{said}{self._prefers()}\n\nWHAT TO DO\nChange your suggestion so everyone can accept it. "
                    f"This is the last try before {self.human} decides.\n{SETTING_TIP} Then run:\n"
                    + self._cmd(a, f'revise {n} --setting "what the setting does and its default"')
                    + "\nIf that does not fit, run:\n" + self._cmd(a, f'revise {n} "your new suggestion"'))
        return (f"QUESTION {n} from {asker['name'] if asker else 'a teammate'}"
                f"{' (changed after the first answers)' if q['turn'] > 1 else ''}:\n{q['body']}{self._prefers()}\n\nWHAT TO DO\nAnswer once.\n"
                + ("This makes it a setting instead of choosing. Say yes unless it would not work or would make the code much bigger.\n" if q["setting"] else "") +
                "If you are happy with it, run:\n" + self._cmd(a, f"yes {q['num']}")
                + "\nIf not, run:\n" + self._cmd(a, f'no {q["num"]} "why, and what you would do instead"'))

    def _do_revise(self, a, p, args):
        q = self._one("SELECT * FROM questions WHERE project_id=? AND asker_id=? AND status='revise'", p["id"], a["id"])
        if not q or not args or args[0].lstrip("#") != str(q["num"]):
            raise Oops(f"You have no question to change. Run: {self._cmd(a, 'next')}")
        body = self._text([x for x in args[1:] if x != "--setting"], "your new suggestion")
        self._set("questions", q["id"], body=body, setting=int("--setting" in args), votes="{}", turn=q["turn"] + 1, status="open", at=time.time())
        self._post(p["id"], a["name"], body, kind="question")
        return self._then_next(a, "The team will answer once more. Carry on with work that does not depend on it.")

    def _do_yes(self, a, p, args):
        return self._answer_question(a, p, args, "yes")

    def _do_no(self, a, p, args):
        return self._answer_question(a, p, args, "no")

    def _answer_question(self, a, p, args, vote):
        num = args[0].lstrip("#") if args else ""
        q = self._one("SELECT * FROM questions WHERE project_id=? AND num=?", p["id"], int(num)) if num.isdecimal() else None
        if not q:
            raise Oops(f"Add the question's number. Run: {self._cmd(a, 'next')}")
        votes = json.loads(q["votes"])
        if q["status"] != "open" or str(a["id"]) in votes or q["asker_id"] == a["id"]:
            raise Oops(f"Question {q['num']} is closed to you. {self.human} decides from here if needed. Run: {self._cmd(a, 'next')}")
        why = self._text(args[1:], "why") if vote == "no" else " ".join(args[1:])
        votes[a["id"]] = {"name": a["name"], "vote": vote, "why": why}
        self._set("questions", q["id"], votes=json.dumps(votes))
        self._post(p["id"], a["name"], f"{a['name']} says {vote} to question {q['num']}" + (f": {why}" if why else "."), kind="event")
        self._settle_questions(p)
        return self._then_next(a, "Answer saved. You do not need to say anything more about it.")

    def _settle_questions(self, p):
        """All yes settles it. A no gives the asker one chance to improve it. After
        that, or on silence, it waits for the human: no agent is woken for it and
        nobody can add to it."""
        for q in self._all("SELECT * FROM questions WHERE project_id=? AND status IN ('open','revise')", p["id"]):
            votes = json.loads(q["votes"])
            missing = [g for g in self._team(p) if g["id"] != q["asker_id"] and str(g["id"]) not in votes]
            asker, late = self._agent(q["asker_id"]), time.time() - q["at"] > VOTE_TIME
            no = any(v["vote"] == "no" for v in votes.values())
            if q["status"] == "revise":
                to = "human" if late or not asker else None
            elif votes and not missing and not no:
                to = "settled"
            elif not missing or late:
                to = "revise" if no and asker and q["turn"] < MAX_TURNS else "human"
            else:
                to = None
            if not to:
                continue
            self._set("questions", q["id"], status=to, at=time.time())
            if to == "human":
                self._post(p["id"], "Swampnet", f"Question {q['num']} is waiting for {self.human}.", kind="event")
            elif to == "settled":
                self._set("questions", q["id"], decision="Made it a setting" if q["setting"] else "Everyone agreed")
                if asker:
                    self._post(p["id"], "Swampnet", f"Everyone agreed with question {q['num']}. Go ahead: {q['body']}", asker["name"])
            self._bump()

    def gui_question(self, d):
        q = self._one("SELECT * FROM questions WHERE id=?", d["id"])
        if not q or q["status"] == "settled":
            raise Oops("That question is already settled.")
        note, asker = str(d.get("note", "")).strip(), self._agent(q["asker_id"])
        if not d.get("ok"):
            self._text([note], "your answer")
        decision = "Yes, go with that." + (f" {note}" if note else "") if d.get("ok") else note
        self._set("questions", q["id"], status="settled", decision=decision)
        self._post(q["project_id"], self.human, f"About question {q['num']} from {asker['name'] if asker else 'an agent'} "
                   f"({q['body'][:300]}): {decision} This is settled, so there is no need to reply.")

    def _do_status(self, a, p, args):
        rows = [f"{self._goal(p, a)}\nSTAGE: {p['phase']}", "\nTEAM"]
        rows += [f"- {g['name']} ({'awake' if self._awake(g) else 'away'})" for g in self._agents(p["id"])]
        rows.append("\nTASKS")
        for t in self._tasks(p):
            o = self._agent(t["owner_id"])
            rows.append(f"- {t['num']}. {t['title']} [{t['status']}] {o['name'] if o else 'nobody'}: {', '.join(json.loads(t['files']))}")
        return self._then_next(a, "\n".join(rows))

    def _do_logs(self, a, p, args):
        """Read-only view of recent log output (kind='output') strictly inside the caller's project."""
        target = (args[0] if args else "").strip()
        label = "this project"
        if not target:
            rows = self._all("SELECT sender, at, body FROM messages WHERE project_id=? AND kind='output' ORDER BY id DESC LIMIT 20", p["id"])
        elif target.isdigit():
            t = self._one("SELECT * FROM tasks WHERE project_id=? AND num=?", p["id"], int(target))
            if not t:
                raise Oops(f"There is no task {target} in this project.")
            owner = self._agent(t["owner_id"])
            if not owner:
                return self._then_next(a, f"Task {t['num']} has no agent assigned yet, so there are no logs for it.")
            if not t["started_at"]:
                return self._then_next(a, f"Task {t['num']} has not started yet, so there are no logs for it.")
            label = f"task {t['num']} ({owner['name']})"
            if t["done_at"]:
                rows = self._all("SELECT sender, at, body FROM messages WHERE project_id=? AND sender=? AND kind='output' AND at>=? AND at<=? ORDER BY id DESC LIMIT 20",
                                 p["id"], owner["name"], t["started_at"], t["done_at"] + 60)
            else:
                rows = self._all("SELECT sender, at, body FROM messages WHERE project_id=? AND sender=? AND kind='output' AND at>=? ORDER BY id DESC LIMIT 20",
                                 p["id"], owner["name"], t["started_at"])
        else:
            g = self._one("SELECT * FROM agents WHERE project_id=? AND LOWER(name)=LOWER(?)", p["id"], target)
            if not g:
                raise Oops(f'There is no agent called "{target}" in this project.')
            label = g["name"]
            rows = self._all("SELECT sender, at, body FROM messages WHERE project_id=? AND sender=? AND kind='output' ORDER BY id DESC LIMIT 20",
                             p["id"], g["name"])
        if not rows:
            return self._then_next(a, f"No log output for {label} yet.")
        lines = []
        for r in reversed(rows):
            body = " ".join(str(r["body"] or "").split())
            if len(body) > 600:
                body = body[:599].rstrip() + "…"
            lines.append(f"[{time.strftime('%H:%M', time.localtime(r['at']))}] {r['sender']}: {body}")
        while len(lines) > 1 and sum(len(x) + 1 for x in lines) > 8000:
            lines.pop(0)
        return self._then_next(a, f"LOG OUTPUT ({label}, newest last)\n" + "\n".join(lines))

    def _do_propose(self, a, p, args):
        if p["phase"] != "proposing":
            return self._then_next(a, "Planning went on without your proposal. That is fine, nothing went wrong.")
        args = self._says_who(a, args)
        self._answer(p, 0, a, "propose", self._text(args, "your proposal"))
        self._post(p["id"], a["name"], " ".join(args), kind="proposal")
        self._spend(a, WRITING)
        self._advance_proposals(p)
        return self._then_next(a, "Proposal saved.")

    def _answer(self, p, rev, a, kind, body):
        try:
            self.db.execute("INSERT INTO answers(project_id,round,rev,agent_id,kind,body) VALUES(?,?,?,?,?,?)",
                            (p["id"], p["round"], rev, a["id"], kind, body))
            self.answered_at[p["id"]] = time.time()
        except sqlite3.IntegrityError:
            raise Oops(f"You already answered. Run: {self._cmd(a, 'next')}")

    def _advance_proposals(self, p, force=False):
        planners = {a["id"] for a in self._planners(p)}
        got = {x["agent_id"] for x in self._answers(p, 0)}
        if planners and planners <= got or force:
            self._set("projects", p["id"], phase="drafting")
            lead = self._agent(p["lead_id"])
            self._post(p["id"], "Swampnet", f"Proposals are in{self._left_out(p, 0)}. {lead['name']} is writing the plan.", kind="event")

    def _do_plan(self, a, p, args):
        if a["id"] != p["lead_id"]:
            raise Oops(f"Only the lead writes the plan. Run: {self._cmd(a, 'next')}")
        if p["phase"] != "drafting":
            raise Oops(f"The plan is not open for changes. Run: {self._cmd(a, 'next')}")
        tasks = self._parse_plan(p, args[0] if args else "")
        self._keep_rules(p, args[0])
        self.db.execute("DELETE FROM tasks WHERE project_id=? AND status='planned'", (p["id"],))
        base = self._one("SELECT COALESCE(MAX(num),0) m FROM tasks WHERE project_id=?", p["id"])["m"]
        for i, t in enumerate(tasks, 1):
            self._add_task(p, base + i, t, [base + n for n in t["after"]], "planned", awaited=any(i in x["after"] for x in tasks))
        self._spend(a, WRITING)
        rev = p["rev"] + 1
        self._set("projects", p["id"], rev=rev, phase="agreeing")
        self._post(p["id"], a["name"], f"{a['name']} wrote plan {rev} with {len(tasks)} task{'s' if len(tasks) != 1 else ''}.", kind="event")
        self._advance_agreement(self._project(p["id"]))
        return self._then_next(a, "Plan saved. The team is checking it.")

    def _keep_rules(self, p, raw):
        """What the lead picked out of the project's documents. The owner sees it with the plan and can change it."""
        data = json.loads(raw)
        said = data.get("rules") if isinstance(data, dict) else None
        if said is None or p["rules_by_you"]:
            return
        text = "\n".join(f"- {' '.join(str(x).split())}" for x in (said if isinstance(said, list) else [said]) if str(x).strip())
        if len(text) > MOST:
            raise Oops(f"The rules have {len(text)} characters. Keep them under {MOST}: only what everybody must follow.")
        self._set("projects", p["id"], rules=text)

    def _parse_plan(self, p, raw):
        try:
            data = json.loads(raw)
        except ValueError as e:
            raise Oops(f"The plan file is not valid JSON: {e}. Fix it and run the same command again.")
        if isinstance(data, dict):
            data = data.get("tasks")
        if not isinstance(data, list) or not data or not all(isinstance(t, dict) for t in data):
            raise Oops("The plan must be a JSON list of tasks.")
        names = {g["name"].lower(): g["id"] for g in self._agents(p["id"], joined=True)}
        out = []
        for i, t in enumerate(data, 1):
            where = f"Task {i}: "
            owner = str(t.get("owner") or "auto").lower()
            if owner != "auto" and owner not in names:
                raise Oops(where + f'owner "{owner}" is not in the team. Use auto or one of: {", ".join(names)}')
            after = t.get("after") or []
            if not isinstance(after, list) or not all(type(n) is int and 1 <= n < i for n in after):
                raise Oops(where + '"after" must be a list of earlier task numbers.')
            try:
                out.append(self._check_needs(p, dict(self._valid_task(t), owner_id=names.get(owner), after=after)))
                if p["handover"] and set(out[-1]["files"]) & set(handover.NAMES):
                    raise Oops("Swampnet writes HANDOVER.md, so leave it out of the files.")
            except (Oops, ValueError) as e:
                raise Oops(where + str(e))
        return out

    @staticmethod
    def _valid_task(t, open_ok=False):
        """`open_ok`: the files and the difficulty may be left out, for the agent to work out first."""
        title, details = str(t.get("title") or "").strip(), str(t.get("details") or "").strip()
        if not title or not details:
            raise Oops("a title and details are both needed.")
        scope = t.get("files")
        if isinstance(scope, str):
            scope = [scope]
        if not isinstance(scope, list) or not scope and not open_ok:
            raise Oops('"files" must list the files or folders the task may change.')
        difficulty = str(t.get("difficulty") or "medium").lower()
        if difficulty not in routing.STRENGTH_FOR:
            raise Oops("difficulty must be basic, easy, medium, hard, very_hard or extreme.")
        return dict(title=title[:120], details=details, files=[files.clean_scope(f) for f in scope],
                    difficulty=difficulty, risky=int(t.get("risky") is True),
                    needs=skills._split(t.get("needs") if not isinstance(t.get("needs"), list) else ",".join(map(str, t["needs"]))))

    def _add_task(self, p, num, t, after, status, why="chosen by the lead", awaited=False):
        owner_id, why = t.get("owner_id"), why if t.get("owner_id") else ""
        if owner_id and why == "chosen by the lead" and not self._fits(self._agent(owner_id), routing.STRENGTH_FOR[t["difficulty"]]):
            owner_id, why = None, ""
        if not owner_id:
            ranked = self._rank(self._agents(p["id"], joined=True), routing.STRENGTH_FOR[t["difficulty"]], job={"prefer": p["prefer"], "awaited": awaited, "needs": t.get("needs")})
            if ranked:
                owner_id, why = ranked[0][1]["id"], ", ".join(ranked[0][2])
        self.db.execute("INSERT INTO tasks(project_id,round,num,title,details,files,difficulty,risky,after,owner_id,why,status,needs)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (p["id"], p["round"], num, t["title"], t["details"], json.dumps(t["files"]), t["difficulty"],
                         t["risky"], json.dumps(after), owner_id, why, status, json.dumps(t.get("needs") or [])))

    def _tasks(self, p):
        return self._all("SELECT * FROM tasks WHERE project_id=? AND status<>'dropped' ORDER BY num", p["id"])

    def _plan_text(self, p):
        rows = []
        for t in self._all("SELECT * FROM tasks WHERE project_id=? AND status='planned' ORDER BY num", p["id"]):
            o = self._agent(t["owner_id"])
            after = json.loads(t["after"])
            rows.append(f"{t['num']}. {t['title']} ({t['difficulty']}{', risky' if t['risky'] else ''}) for {o['name'] if o else 'nobody yet'}\n"
                        f"   {t['details']}\n   Files: {', '.join(json.loads(t['files']))}"
                        + (f"\n   Needs: {', '.join(json.loads(t['needs']))}" if t["needs"] != "[]" else "") + (f"\n   After: {', '.join(map(str, after))}" if after else ""))
        return "\n".join(rows)

    def _do_agree(self, a, p, args):
        return self._vote(a, p, "agree", " ".join(args))

    def _do_object(self, a, p, args):
        return self._vote(a, p, "object", self._text(args, "what is wrong"))

    def _vote(self, a, p, kind, body):
        if p["phase"] != "agreeing" or a["id"] == p["lead_id"]:
            return self._then_next(a, "The plan was settled without your answer. That is fine, nothing went wrong.")
        self._answer(p, p["rev"], a, kind, body)
        if kind == "agree":
            self._post(p["id"], a["name"], f"{a['name']} agrees with the plan.", kind="event")
        else:
            self._post(p["id"], a["name"], body, kind="objection")
        self._advance_agreement(p)
        return self._then_next(a, "Answer saved.")

    def _advance_agreement(self, p, force=False):
        voters = {a["id"] for a in self._planners(p)} - {p["lead_id"]}
        votes = self._answers(p, p["rev"])
        if not voters <= {v["agent_id"] for v in votes} and not force:
            return
        objected, without = any(v["kind"] == "object" for v in votes), self._left_out(p, p["rev"])
        if objected and p["rev"] < MAX_TURNS and not force:
            self._set("projects", p["id"], phase="drafting")
        elif objected or p["ask_me"] or force or (without and not votes):
            self._set("projects", p["id"], phase="approval")
            self._post(p["id"], "Swampnet", f"{'The agents do not all agree, so the plan is' if objected else f'The plan is ready{without} and'} waiting for {self.human}.", kind="event")
        else:
            self._begin(p)

    def _begin(self, p):
        self.db.execute("UPDATE tasks SET status='todo' WHERE project_id=? AND status='planned'", (p["id"],))
        self._set("projects", p["id"], phase="building")
        self._post(p["id"], "Swampnet", "Scope agreed. Building has started.", kind="event")

    def _mine(self, a, p, args, states):
        if not args:
            raise Oops("Add the task number.")
        t = self._task(p["id"], args[0])
        if t["owner_id"] != a["id"]:
            raise Oops(f"Task {t['num']} is not yours. Run: {self._cmd(a, 'next')}")
        if t["status"] not in states:
            raise Oops(f"Task {t['num']} is not in progress (it is {t['status']}). Run: {self._cmd(a, 'next')}")
        return t

    def _do_done(self, a, p, args):
        args = self._says_who(a, args)
        flags = {x for x in args if x in ("--no-change", "--not-my-tests", "--simple")}
        args = [x for x in args if x not in flags]
        t = self._mine(a, p, args, ("doing", "changes"))
        if self._unclear(t):
            raise Oops(f"First say what task {t['num']} needs. Run: {self._cmd(a, 'next')}")
        n, summary = t["num"], self._text(args[1:], "what you changed")
        scope, before, now = json.loads(t["files"]), json.loads(t["baseline"]), self._walk(p)
        touched = [f for f in files.compare(before, now) if not (f in handover.NAMES and handover.ours(p["folder"], f))]
        mine = [f for f in touched if any(files.matches(f, s) for s in scope)]
        self._save_after(p, t)
        diff = "".join(self._diff(r) for r in self._changed(t))
        others = [s for o in self._all("SELECT files FROM tasks WHERE project_id=? AND id<>? AND started_at IS NOT NULL "
                                       "AND (done_at IS NULL OR done_at>=?)", p["id"], t["id"], t["started_at"])
                  for s in json.loads(o["files"])]
        strays = [f for f in touched if f not in mine and not any(files.matches(f, s) for s in others)]
        if not diff and "--no-change" not in flags:
            msg = f"None of the task's files have changed: {', '.join(scope)}."
            if strays:
                msg += f" These changed instead: {', '.join(strays[:10])}."
            raise Oops(msg + f" Do the work in the task's files, then run done again. If no change is needed, run: "
                       + self._cmd(a, f'done {n} "why" --no-change'))
        self._set("tasks", t["id"], **self._who_did(a))
        self._record_speed(t, a, diff)
        self._spend_on_task(a, t, diff)
        self._set("agents", a["id"], sub_model=None, sub_job=None, sub_at=None, blocks=0, notes_upto=a["notes_seen"] or 0)
        cols = dict(summary=summary, diff=diff, strays=json.dumps(strays), sent_at=time.time(), note="", simple=int("--simple" in flags and t["needs"] != "[]"))
        if cols["simple"] and not t["simple"]:
            self._post(p["id"], a["name"], f"{a['name']} couldn't {' and '.join(json.loads(t['needs']))} for task {n}, so it made a simple version: {summary}", kind="event")
        if p["test_cmd"] and "--not-my-tests" not in flags:
            self._set("tasks", t["id"], status="testing", **cols)
            threading.Thread(target=self._run_tests, args=(p["id"], t["id"], a["id"]), daemon=True).start()
            return self._then_next(a, "Saved. The tests are running.")
        if "--not-my-tests" in flags:
            self._result(t, a, tests_ok=None)       # don't hold someone else's failure against it
        now = self._submitted(p, t, a, cols)
        return self._then_next(a, "Saved. It will be reviewed." if now else "Saved.")

    def _run_tests(self, pid, tid, aid):
        with self.lock:
            p = self._project(pid)
        ok, out = run_command(p["test_cmd"], p["folder"], TEST_TIMEOUT)
        with self.lock:
            t, a = self._one("SELECT * FROM tasks WHERE id=?", tid), self._agent(aid)
            if t["status"] != "testing" or t["owner_id"] != aid:
                return                       # the human moved it on while the tests ran
            self._set("tasks", tid, tests=out, tests_ok=int(ok))
            self._result(t, a, tests_ok=int(ok))
            if ok:
                self._submitted(p, t, a, dict(sent_at=time.time()))
            else:
                n = t["num"]
                self._set("tasks", tid, status="changes", note=(
                    f"The tests failed ({p['test_cmd']}):\n{out[-3000:]}\n\nFix it and run done again. If the failure is from "
                    "someone else's work, run: " + self._cmd(a, f'done {n} "why it is not yours" --not-my-tests')))
                self._post(pid, "Swampnet", f"Tests failed for task {n}. {a['name']} is fixing it.", kind="event")
            self.db.commit()
            self._bump()

    def _do_note(self, a, p, args):
        t = self._mine(a, p, args, ("doing", "changes"))
        note = self._text(args[1:], "what is done and what is left", 2000)
        self._set("tasks", t["id"], progress=note, progress_at=time.time())
        self._post(p["id"], a["name"], f"Note on task {t['num']}: {note}", self.human, kind="event")
        return "Note saved." + CARRY_ON

    def _do_ask(self, a, p, args):
        """Answer "how is it going?" from what is already known. The other agent
        is only sent a message when its news is old."""
        name = args[0].lower().lstrip("@") if args else ""
        g = self._one("SELECT * FROM agents WHERE project_id=? AND name=?", p["id"], name)
        if not g or g["id"] == a["id"]:
            raise Oops("Say which teammate, for example: ask " + next((x["name"] for x in self._agents(p["id"]) if x["id"] != a["id"]), "NAME"))
        t = self._one("SELECT * FROM tasks WHERE project_id=? AND owner_id=? AND status NOT IN ('planned','todo','done','dropped') "
                      "ORDER BY started_at DESC", p["id"], g["id"])
        text = self._latest(t) if t else f"{name} has no task in progress."
        if t and t["status"] in ("doing", "changes") and time.time() - max(t["progress_at"] or 0, t["started_at"] or 0) > STALE_NOTE:
            body = f"How is task {t['num']} going? Please save a progress note."
            if not any(m["body"] == body for m in self._unread(g)):
                self._post(p["id"], a["name"], body, name, kind="ask")
            text += f" That is old news, so {name} has been asked for an update."
        return self._then_next(a, text)

    def _do_sub(self, a, p, args):
        """One subagent at a time. Swampnet can't see inside an agent's app, so
        this relies on the agent asking first."""
        if args and args[0].lower() == "done":
            if a["sub_at"]:
                self._post(p["id"], a["name"], f"{a['name']}'s helper ({a['sub_model']}) finished: {a['sub_job']}", kind="event")
            self._helpers_end(a)
            self._set("agents", a["id"], sub_model=None, sub_job=None, sub_at=None)
            return "Noted. You may start another helper when you need one."
        if len(args) < 3 or args[0].lower() != "start":
            raise Oops("Use: " + self._cmd(a, 'sub start MODEL EFFORT "the job"') + "\nWhen it finishes: " + self._cmd(a, "sub done"))
        if a["sub_at"]:
            raise Oops(f"You already have a helper running ({a['sub_model']}: {a['sub_job']}). Only one is allowed at a time. "
                       f"Do not start another. When that one finishes, run: {self._cmd(a, 'sub done')}")
        effort = args[2].lower() if len(args) > 3 and args[2].lower() in (*who.EFFORTS, "unknown") else ""
        job = self._text(args[3 if effort else 2:], "the job", 300)
        self._helper_told(a, args[1], effort, job)
        self._set("agents", a["id"], sub_model=args[1][:60], sub_job=job, sub_at=time.time())
        self._post(p["id"], a["name"], f"{a['name']} started a helper ({args[1][:60]}): {job}", kind="event")
        return f"Go ahead and start that one helper now. When it finishes, run: {self._cmd(a, 'sub done')}"

    def _do_grow(self, a, p, args):
        t = self._mine(a, p, args, ("doing", "changes"))
        if len(args) < 2:
            raise Oops("Add the file you need.")
        if self._unclear(t):
            raise Oops(f"First say what task {t['num']} needs. Run: {self._cmd(a, 'next')}")
        new = files.clean_scope(args[1])
        if p["handover"] and new in handover.NAMES:
            raise Oops(f"Swampnet writes that file. To add something to it, run: {self._cmd(a, 'tell')} \"what to add\"")
        for o in self._all(f"SELECT num, files FROM tasks WHERE project_id=? AND id<>? AND status IN ({','.join('?' * len(ACTIVE))})",
                           p["id"], t["id"], *ACTIVE):
            if files.scopes_overlap([new], json.loads(o["files"])):
                raise Oops(f"Task {o['num']} is using {new}. Work around it, or run: " + self._cmd(a, f'stuck {t["num"]} "I need {new}"'))
        self._add_file(p, t, new)
        self._set("tasks", t["id"], files=json.dumps(json.loads(t["files"]) + [new]))
        self._post(p["id"], a["name"], f"{a['name']} added {new} to task {t['num']}.", kind="event")
        return f"You may now change {new}." + CARRY_ON

    def _do_stuck(self, a, p, args):
        t = self._mine(a, p, args, ("doing", "changes"))
        why = self._text(args[1:], "why")
        self._save_after(p, t)
        self._set("tasks", t["id"], status="stuck", note=why)
        self._post(p["id"], a["name"], f"{a['name']} is stuck on task {t['num']}: {why}", kind="event")
        return self._then_next(a, f"{self.human} has been told. Leave that task alone.")

    def _do_approve(self, a, p, args):
        r = self._my_pass(a, p, args)
        if r:
            self._close_pass(p, r, a["name"], a["family"], " ".join(args[1:]).strip(), a)
            return self._then_next(a, "Review finished.")
        t, notes = self._reviewing(a, p, args)
        if self._held(p, t):
            return self._approve_early(a, p, t, notes)
        self._record(p, t, a["name"], a["family"], "approve", notes, a)
        self._finish(p, t, a["name"], notes)
        return self._then_next(a, "Approved.")

    def _do_reject(self, a, p, args):
        if self._my_pass(a, p, args):
            raise Oops("Use the number of the task that has the mistake: " + self._cmd(a, 'reject NUMBER "each mistake and where it is"'))
        found = self._my_pass(a, p, args, by_task=True)
        if found:
            return self._pass_reject(a, p, *found, self._text(args[1:], "each mistake and where it is"))
        t, notes = self._reviewing(a, p, args)
        notes = self._text([notes], "each mistake and where it is")
        fix = None if t["recheck"] else self._being_fixed(p, t)
        if fix:                            # its author can't work on them at the same time
            self._set("tasks", t["id"], since=(t["since"] + "\n" if t["since"] else "") + f"{a['name']} found mistakes in it before that: {notes}")
            return self._then_next(a, f"Saved. Task {fix['num']} is changing the same files now. After that, task {t['num']} is checked again with your notes.")
        self._record(p, t, a["name"], a["family"], "reject", notes, a)
        if t["recheck"]:
            self._found_mistakes(p, t, a["name"], notes)
            return self._then_next(a, "Saved. It will be fixed.")
        times = t["rejections"] + 1
        self._set("tasks", t["id"], rejections=times)
        if times >= MAX_REJECTIONS:
            self._set("tasks", t["id"], status="stuck", note=f"{a['name']} has sent this back {times} times. Latest: {notes}")
            self._post(p["id"], "Swampnet", f"Task {t['num']} was sent back {times} times, so {self.human} needs to decide.", kind="event")
        else:
            self._send_back(p, t, a["name"], notes)
        return self._then_next(a, "Sent back.")

    def _do_unsure(self, a, p, args):
        r = self._my_pass(a, p, args)
        if r:
            notes = " ".join(args[1:]).strip()
            self._set("passes", r["id"], status="human", notes=f"{a['name']} could not tell. {notes}")
            self._post(p["id"], a["name"], f"{a['name']} was not sure about review {r['num']}. {self.human} needs to look. {notes}", kind="event")
            return self._then_next(a, "Passed on.")
        t, notes = self._reviewing(a, p, args)
        self._record(p, t, a["name"], a["family"], "unsure", notes, a)
        stronger = [g for g in self._agents(p["id"], joined=True)
                    if g["id"] not in (a["id"], t["owner_id"]) and g["strength"] > a["strength"] and not self._is_out(g)]
        author = self._agent(t["owner_id"])
        ranked = self._rank(stronger, a["strength"] + 1, author["family"] if author else None, work=False)
        if ranked:
            _, pick, why = ranked[0]
            self._set("tasks", t["id"], reviewer_id=pick["id"], need_strength=a["strength"] + 1, sent_at=time.time(),
                      review_why=", ".join([f"{a['name']} was not sure"] + why))
            self._post(p["id"], a["name"], f"{a['name']} was not sure about task {t['num']}, so {pick['name']} will check it.", kind="event")
        else:
            self._set("tasks", t["id"], status="stuck", note=f"{a['name']} could not tell if this is right: {notes}")
            self._post(p["id"], a["name"], f"{a['name']} was not sure about task {t['num']}. {self.human} needs to check it.", kind="event")
        return self._then_next(a, "Passed on.")

    # ---- what the GUI can call -----------------------------------------

    def human_call(self, action, data):
        with self.lock:
            fn = getattr(self, "gui_" + action, None) if action.isidentifier() else None
            if not fn:
                raise Oops("Unknown action.")
            try:
                out = fn(data) or {}
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            self._bump()
            return out

    def gui_create_project(self, d):
        name, folder = d.get("name", "").strip(), os.path.abspath(os.path.expanduser(d.get("folder", "").strip().strip('"')))
        if not name:
            raise Oops("Give the project a name.")
        if not d.get("folder", "").strip() or not os.path.isdir(folder):
            raise Oops("That folder does not exist. Create it first, or pick another.")
        if files.ours(folder):
            raise Oops("Swampnet keeps its own data in that folder. Pick another.")
        cur = self.db.execute("INSERT INTO projects(code,name,folder,brief,ask_me,ask_usage,test_cmd,created_at) VALUES(?,?,?,?,?,?,?,?)",
                              ("team-" + words(3), name, folder, d.get("brief", "").strip(),
                               int(d.get("ask_me", True)), int(bool(d.get("ask_usage"))), d.get("test_cmd", "").strip(), time.time()))
        self._set("projects", cur.lastrowid, auto=int(bool(d.get("auto"))), made=int(d.get("made") is True), ask_other=0)      # a declined task comes to the human
        for g in d.get("agents", []):
            self.gui_add_agent(dict(g, project=cur.lastrowid, **({"wake": "watcher"} if d.get("auto") else {})))
        self.gui_pick(dict(project=cur.lastrowid, members=d.get("members", []), folders=d.get("folders")))
        self._nobody_automatic()
        return {"id": cur.lastrowid}

    def gui_update_project(self, d):
        p = self._project(d["project"])
        cols = {k: str(d[k]).strip() for k in ("name", "brief", "test_cmd") if k in d}
        cols.update({k: int(bool(d[k])) for k in ("ask_me", "ask_usage", "handover", "handover_mine", "commands", "ask_other", "retry") if k in d})
        if str(d.get("go_on", "")).strip():
            cols["go_on"] = min(1440, max(0, int(float(d["go_on"]))))
        if "rules" in d and str(d["rules"]).strip() != p["rules"]:
            cols.update(rules=str(d["rules"]).strip()[:MOST], rules_by_you=1)
        if d.get("points") in points.MODES and d["points"] != p["points"]:
            if d["points"] == "git" and not points.find_git():
                raise Oops("Git isn't installed on this computer. Install it first, or let Swampnet keep the save points.")
            cols["points"] = d["points"]
            self.point_trouble.pop(p["id"], None)
        if d.get("prefer") in routing.PREFER:
            cols["prefer"] = d["prefer"]
        if "share" in d:
            cols["share"] = " ".join(x for x in sync.SHARE if x in d["share"])
        if "auto" in d and bool(d["auto"]) != bool(p["auto"]):
            cols["auto"] = int(bool(d["auto"]))
            np = dict(p, auto=d["auto"])
            for a in self._agents(p["id"]):
                if not a["machine"]:
                    mode = a["wake_mode"] or (self._agent(a["member_id"]) or {}).get("wake_mode") or ""
                    if mode == "follow":
                        self._set("agents", a["id"], wake=self._resolve_wake(np, a, "follow"))
                    elif mode in ("watcher", "self"):
                        self._set("agents", a["id"], wake=mode)
                    else:
                        m = self._agent(a["member_id"]) or dict(a, wake="watcher")      # someone set to pasting on the team stays that way
                        self._set("agents", a["id"], wake=self._wake_in(np, dict(a, wake=m["wake"])))
            here = [a for a in self._agents(p["id"]) if not a["machine"]]
            if d["auto"] and all(a["wake"] == "self" for a in here):         # then it is meant for all of them
                for a in here:
                    self._set("agents", a["id"], wake="watcher")
        if "review_every" in d:
            cols["review_every"] = min(50, max(0, int(d["review_every"])))      # 0: only at the end
        if d.get("lead_id"):
            g = self._agent(d["lead_id"])
            if not g or g["project_id"] != p["id"]:
                raise Oops("Pick a lead from this project.")
            if g["id"] != p["lead_id"]:
                cols.update(lead_id=g["id"], lead_by_you=1)
        elif "lead_id" in d:
            cols["lead_by_you"] = 0
        if "planners" in d:
            mine = {a["id"] for a in self._agents(p["id"])}
            cols["planners"] = json.dumps([i for i in map(int, d["planners"]) if i in mine])
        if cols:
            self._set("projects", p["id"], **cols)
        if cols.get("prefer", p["prefer"]) != p["prefer"]:
            self._share_again(self._project(p["id"]))
        if "planners" in d:
            p = self._project(p["id"])
            planners = self._planners(p)
            if p["phase"] in ("gathering", "proposing", "finished") and planners and p["lead_id"] not in {a["id"] for a in planners}:
                self._set("projects", p["id"], lead_id=self._best_lead(planners)["id"], lead_by_you=0)
            self._tick(self._project(p["id"]))

    def _add_agent(self, pid, name, family, strength, cost, wake, model="", account_id=None, context=0, effort="", skills=""):
        try:
            cur = self.db.execute("INSERT INTO agents(project_id,name,badge,family,model,strength,cost,wake,account_id,context,effort,skills) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (pid, name, f"{name}-{words(3)}", family, model, strength, cost, wake, account_id, context, effort, skills))
        except sqlite3.IntegrityError:
            raise Oops(f'There is already an agent called "{name}".')
        return self._agent(cur.lastrowid)

    def _agent_fields(self, d, now=None):
        """`now`: the family it has. Local models can have one that isn't on the list."""
        family = d["family"] if d.get("family") and d["family"] in (*FAMILIES, now) else guess_family(d.get("name", ""))
        base = FAMILIES.get(family, FAMILIES["other"])
        strength = min(6, max(1, int(d.get("strength") or base["strength"])))
        cost = d.get("cost") if d.get("cost") in routing.COST else base["cost"]
        account = str(d.get("account") or "").strip()
        aid = None
        if account:
            aid = self._account_called(account)["id"]
        wake_raw = d.get("wake")
        if wake_raw == "follow":
            wake_mode = "follow"
            wake = base["wake"]
        elif wake_raw in ("self", "watcher"):
            wake_mode = wake_raw
            wake = wake_raw
        else:
            wake_mode = ""
            wake = base["wake"]
        out = dict(family=family, strength=strength, cost=cost, wake=wake, wake_mode=wake_mode, model=str(d.get("model") or "").strip(), account_id=aid)
        if "effort" in d:
            out["effort"] = str(d["effort"] or "")[:20]
        if "skills" in d:
            out["skills"] = ", ".join(skills._split(d["skills"]))
        if "own_account" in d:
            out["own_account"] = int(bool(d["own_account"]))
        return dict(out, context=int(d["context"])) if d.get("context") else out

    def _account_called(self, name):
        """The account with this name, however it is typed: "google 2" and "Google  2" are one."""
        plain = lambda x: "".join(x.split()).casefold()  # noqa: E731
        name = " ".join(name.split())
        found = next((x for x in self._all("SELECT * FROM accounts ORDER BY id") if plain(x["name"]) == plain(name)), None)
        if not found:
            self.db.execute("INSERT INTO accounts(name) VALUES(?)", (name,))
            found = self._one("SELECT * FROM accounts WHERE name=?", name)
        return found

    def gui_add_agent(self, d):
        name = str(d.get("name", "")).strip().lower().replace(" ", "-")
        if not name.replace("-", "").isalnum() or not name.isascii() or name in ("all", "swampnet", self.human.lower()):
            raise Oops("Agent names use letters, numbers and dashes, like claude or qwen-2.")
        p = self._project(d["project"]) if d["project"] != TEAM else None
        fields = self._agent_fields(d)
        mode, own = fields.pop("wake_mode"), fields.pop("own_account", 0)
        if p and mode == "follow":
            fields["wake"] = self._resolve_wake(p, fields, "follow")
        a = self._add_agent(d["project"], name, **fields)
        if mode:
            self._set("agents", a["id"], wake_mode=mode)
        if own:
            self._set("agents", a["id"], own_account=1)
        if d.get("elsewhere"):
            self._set("agents", a["id"], machine=ELSEWHERE)
        return {"id": a["id"], "name": name}

    def gui_update_agent(self, d):
        a = self.agent_row(d["id"])
        new = self._agent_fields(d, a["family"])
        if not d.get("wake"):
            new["wake_mode"] = a["wake_mode"]
        if a["project_id"] == TEAM:
            self._update_member(a, new)
            if "elsewhere" in d and bool(d["elsewhere"]) != bool(a["machine"]):
                new["machine"] = ELSEWHERE if d["elsewhere"] else None
        elif new["wake_mode"] == "follow":
            new["wake"] = self._resolve_wake(self._project(a["project_id"]), dict(a, **new), "follow")
        if new["model"] != a["model"]:
            new.update(now_model="", now_model_by="")
        self._set("agents", d["id"], **new)
        if new["model"] != a["model"] and (a["trouble"] or a["aside"]):      # another model may well work
            self._bring_back(a)
        self._nobody_automatic()

    def gui_set_wake(self, d):
        if d["wake"] not in ("follow", "self", "watcher"):
            raise Oops("Pick how it starts.")
        a = self.agent_row(d["id"])
        wake = self._resolve_wake(self._project(a["project_id"]), a, d["wake"]) if a["project_id"] != TEAM else (a["wake"] if d["wake"] == "follow" else d["wake"])
        self._set("agents", a["id"], wake=wake, wake_mode=d["wake"])
        self._nobody_automatic()

    def _nobody_automatic(self):
        """A project where every agent is set to pasting isn't automatic, so it doesn't say that it is."""
        self.db.execute("UPDATE projects SET auto=0 WHERE auto=1 AND EXISTS (SELECT 1 FROM agents WHERE project_id=projects.id AND machine IS NULL) "
                        "AND NOT EXISTS (SELECT 1 FROM agents WHERE project_id=projects.id AND machine IS NULL AND wake='watcher')")

    @staticmethod
    def _family(a):
        return FAMILIES.get(a["family"], FAMILIES["other"])

    @staticmethod
    def _watch_app(a):
        return watcher_app(a)

    def names(self, pid):
        with self.lock:
            return {a["name"] for a in self._agents(pid)}

    def gui_remove_agent(self, d):
        a = self._agent(d["id"])
        if not a:
            return
        if a["project_id"] == TEAM:                 # its copies carry on in their projects
            self.db.execute("DELETE FROM agents WHERE id=?", (a["id"],))
            self.db.execute("UPDATE agents SET member_id=NULL WHERE member_id=?", (a["id"],))
            return
        p = self._project(a["project_id"])
        busy = self._one("SELECT num FROM tasks WHERE owner_id=? AND status IN ('doing','testing','review','changes','stuck','refused')", a["id"])
        if busy:
            raise Oops(f"{a['name']} still has task {busy['num']}. Give that task to someone else first.")
        if p["lead_id"] == a["id"] and p["phase"] in ("proposing", "drafting", "agreeing", "approval"):
            raise Oops(f"{a['name']} is leading the plan. Choose another lead first.")
        self.db.execute("DELETE FROM agents WHERE id=?", (a["id"],))
        self.db.execute("UPDATE tasks SET owner_id=NULL, why='' WHERE owner_id=? AND status IN ('planned','todo')", (a["id"],))
        self._find_owners(p)
        self.db.execute("UPDATE tasks SET reviewer_id=NULL WHERE reviewer_id=? AND status='review'", (a["id"],))
        self._post(p["id"], "Swampnet", f"{a['name']} was removed.", kind="event")
        if self._agents(p["id"], joined=True):
            if p["phase"] == "proposing":
                self._advance_proposals(p)
            elif p["phase"] == "agreeing":
                self._advance_agreement(p)

    def gui_preferences(self, d):
        text = str(d.get("text", "")).strip()
        if len(text) > MAX_PREFERENCES:
            raise Oops(f"Keep this under {MAX_PREFERENCES} characters, because every agent reads it. It is {len(text)} now.")
        with open(self.preferences_path, "w", encoding="utf-8") as f:
            f.write(text + "\n")

    def gui_say(self, d):
        """`when`: "now", into the conversation of whoever it is for, or "task": after the work each of them is on."""
        p = self._project(d["project"])
        names = {g["name"] for g in self._agents(p["id"])} | {"all"}
        if d.get("to", "all") not in names:
            raise Oops("Pick who the message is for.")
        to = d.get("to", "all")
        mid = self._post(p["id"], self.human, self._text([d.get("body", "")], "a message"), to)
        self._address(p, mid, [a for a in self._agents(p["id"], joined=True) if to in ("all", a["name"])], d.get("when") == "task")

    def gui_start_planning(self, d):
        p = self._project(d["project"])
        if p["phase"] not in ("gathering", "finished"):
            raise Oops("Planning has already started.")
        brief = str(d.get("brief", p["brief"])).strip()
        if not brief:
            raise Oops("Write what you want built first.")
        joined = self._agents(p["id"], joined=True)
        if not joined:
            raise Oops("No agents have joined yet. If you start them yourself, paste the start message into at least one.")
        self.goal_at[p["id"]] = time.time()
        planners = self._planners(p)
        lead = next((a for a in planners if a["id"] == p["lead_id"]), None) or self._best_lead(planners)
        rnd = p["round"] + (1 if p["phase"] == "finished" else 0)
        self._set("projects", p["id"], phase="proposing", brief=brief, lead_id=lead["id"], round=rnd, rev=0,
                  paused=0 if p["phase"] == "finished" else p["paused"])
        self._post(p["id"], self.human, brief, kind="brief")
        if len(planners) == 1:             # it needs no suggestion from itself
            self._set("projects", p["id"], phase="drafting")
            self._post(p["id"], "Swampnet", f"{lead['name']} is writing the plan.", kind="event")

    def gui_skip_wait(self, d):
        """Move planning on without the agents that have not answered."""
        p = self._project(d["project"])
        if p["phase"] == "proposing":
            self._advance_proposals(p, force=True)
        elif p["phase"] == "agreeing":
            self._advance_agreement(p, force=True)

    def gui_decide_plan(self, d):
        p = self._project(d["project"])
        if p["phase"] != "approval":
            raise Oops("There is no plan waiting for you.")
        if d.get("ok"):
            if self._one("SELECT 1 FROM tasks WHERE project_id=? AND status='planned' AND owner_id IS NULL", p["id"]):
                raise Oops("Some tasks have nobody on them. Pick an agent for each one.")
            return self._begin(p)
        objected = any(x["kind"] == "object" for x in self._answers(p, p["rev"]))
        note = str(d.get("note", "")).strip() or ("Please fix the objections." if objected else "")
        lead = self._agent(p["lead_id"])
        self._post(p["id"], self.human, self._text([note], "what to change"), lead["name"])
        self._set("projects", p["id"], phase="drafting")

    def gui_pause(self, d):
        """Stop all projects, pause just this one (when `one` is true), or resume this one."""
        if not d["paused"]:
            self._not_going(self._project(d["project"]))
            self._set("projects", self._project(d["project"])["id"], archived=0, then_hold="")
            self._release([a for a in self._agents(d["project"]) if a["hold"]])
        targets = [self._project(d["project"])] if not d["paused"] or d.get("one") else self._all("SELECT id FROM projects WHERE paused=0")
        msg = "Resumed the project." if not d["paused"] else "Paused this project." if d.get("one") else "Stopped all work."
        for p in targets:
            self._set("projects", p["id"], paused=int(bool(d["paused"])))
            self._clock_off(project=p["id"])
            self.db.execute("UPDATE followups SET at=? WHERE project_id=? AND status='open'", (time.time(), p["id"]))    # nobody could answer meanwhile
            self._post(p["id"], self.human, msg, kind="event")
            if d["paused"] and self._project(p["id"])["phase"] == "building":
                self._handover_soon(self._project(p["id"]), 0)
                self._handover_when_due(self._project(p["id"]))

    def gui_add_task(self, d):
        p = self._project(d["project"])
        if p["phase"] not in ("building", "finished"):
            raise Oops("Tasks can be added once building has started.")
        t = self._valid_task(d, open_ok=True)
        t["owner_id"] = d.get("owner_id") or None
        self._check_needs(p, t)
        num = self._one("SELECT COALESCE(MAX(num),0)+1 n FROM tasks WHERE project_id=?", p["id"])["n"]
        self._add_task(p, num, t, [], "todo", *(["chosen by you"] if t["owner_id"] else []))
        if d.get("difficulty") == "":
            self.db.execute("UPDATE tasks SET guess=1 WHERE project_id=? AND num=?", (p["id"], num))
        if t["owner_id"]:
            self.db.execute("UPDATE tasks SET why='chosen by you' WHERE project_id=? AND num=?", (p["id"], num))
        self._set("projects", p["id"], phase="building")
        self._post(p["id"], self.human, f"{self.human} added task {num}: {t['title']}", kind="event")

    def gui_task(self, d):
        """The human's decisions on one task: owner, approve, back, drop, reviewer."""
        t = self._one("SELECT * FROM tasks WHERE id=?", d["id"])
        if not t:
            raise Oops("That task is gone.")
        p, do, note = self._project(t["project_id"]), d["do"], str(d.get("note", "")).strip()
        if t["recheck"] and do in ("owner", "edit", "pass", "drop"):
            raise Oops("That task is finished and only being checked again. Approve it, or send it back with what to fix.")
        if do == "owner":
            g = self._agent(d.get("agent"))
            if not g or g["project_id"] != p["id"]:
                raise Oops("Pick an agent from this project.")
            if t["status"] not in ("planned", "todo", "doing", "changes", "stuck", "refused"):
                raise Oops("Wait for the review to finish first.")
            status, no = "changes" if t["status"] in ("doing", "stuck", "refused") else t["status"], json.loads(t["refusals"])
            if no and t["status"] in ("stuck", "refused"):
                t["note"] = (f"{' and '.join(dict.fromkeys(x['name'] for x in no))} had concerns: {' / '.join(x['why'] for x in no)}\n"
                             f"{self.human} read that and gives this task to you. Check the files first, because it may have been started.")
            self._set("tasks", t["id"], owner_id=g["id"], why="chosen by you", status=status, rejections=0, asked_id=None, tick_at=None, busy=None if status == "changes" else 0,
                      note=t["note"] if status != "changes" or t["note"] else "You are taking this over part way through. Check what is already there.")
            self._post(p["id"], self.human, f"{self.human} gave task {t['num']} to {g['name']}.", kind="event")
        elif do == "reviewer":
            g = self._agent(d.get("agent"))
            if not g or g["project_id"] != p["id"] or g["id"] == t["owner_id"] or t["status"] != "review":
                raise Oops("Pick a different agent from the one who did the work.")
            self._set("tasks", t["id"], reviewer_id=g["id"], review_why="chosen by you", sent_at=time.time())
        elif do == "approve":
            if t["status"] not in ("review", "stuck", "changes"):
                raise Oops("There is nothing to approve yet.")
            last = self._one("SELECT * FROM reviews WHERE task_id=? ORDER BY id DESC", t["id"])
            if last and last["verdict"] == "reject" and last["at"] > self._asked_again(t):     # nothing was changed since
                self.db.execute("UPDATE reviews SET overruled=1 WHERE id=?", (last["id"],))
            self._record(p, t, self.human, "you", "approve", note)
            self._set("tasks", t["id"], reopened=0)
            self._finish(p, t, self.human, note)
        elif do == "back":
            if t["status"] not in ("review", "stuck"):
                raise Oops("That task is not waiting for you.")
            if not t["owner_id"] or not self._agent(t["owner_id"]):
                raise Oops("Pick an agent for it first.")
            note = self._text([note], "what to fix")
            if t["status"] == "review":
                self._record(p, t, self.human, "you", "reject", note)
            if t["recheck"]:
                self._set("tasks", t["id"], reopened=0)
                self._found_mistakes(p, t, self.human, note)
                return
            fix = self._being_fixed(p, t)
            if fix:
                raise Oops(f"Task {fix['num']} is changing the same files now. Wait until it is finished.")
            self._set("tasks", t["id"], rejections=0)
            self._send_back(p, t, self.human, note)
        elif do == "edit":
            if t["status"] != "stuck" or not self._agent(t["owner_id"]):
                raise Oops("That task is not waiting for you.")
            no = json.loads(t["refusals"])
            past = (f"{' and '.join(dict.fromkeys(x['name'] for x in no))} wouldn't do this task before. Why: {' / '.join(x['why'] for x in no)}\n"
                    f"{self.human} read that and changed the task. Weigh that reason yourself; if it still holds, refuse again.\n\n") if no else ""
            self._set("tasks", t["id"], details=self._text([str(d.get("details", ""))], "what to do"), status="changes", refusals="[]", rejections=0,
                      note=f"{past}{self.human} changed what this task asks. Check the files first, in case it was already started.")
            self._post(p["id"], self.human, f"{self.human} changed task {t['num']}: {t['title']}", kind="event")
        elif do == "model":                    # the agent was wrong about itself, or didn't say
            old, new = t["did_model"], who.plain(d.get("model"))
            if not new or not t["owner_id"]:
                raise Oops("Type the model that did it.")
            was = old or model_of(self._agent(t["owner_id"]) or {"family": "other"})
            self._set("tasks", t["id"], did_model=new, did_by="you")
            self.db.execute("UPDATE OR REPLACE results SET model=? WHERE task_id=? AND model=?", (new, t["id"], was))
            self.db.execute("UPDATE reviews SET author_model=? WHERE task_id=? AND author_model=?", (new, t["id"], was))
        elif do == "pass":
            owner = self._agent(t["owner_id"])
            if not owner or t["status"] not in ("todo", "doing", "changes", "stuck"):
                raise Oops("That task can't be passed on right now.")
            self._pass_on(p, t, owner, note or "passed on by you")
        elif do == "drop":
            if t["status"] in ("done", "undone"):
                raise Oops("That task is already done.")
            if t["baseline"] != "{}":          # what it did so far stays, and isn't another task's work
                self._settle_baselines(p, self._save_after(p, t))
            self._set("tasks", t["id"], status="dropped", asked_id=None, done_at=time.time(), baseline="{}")
            for table in ("saved", "at_start"):
                self.db.execute(f"DELETE FROM {table} WHERE task_id=?", (t["id"],))
            self._post(p["id"], self.human, f"{self.human} dropped task {t['num']}: {t['title']}", kind="event")
            self._check_finished(p)
        else:
            raise Oops("Unknown action.")

    def start_message(self, a):
        return (f'You are "{a["name"]}", one of several AI agents working together on a project through an app called Swampnet.\n\n'
                f"Run this command in the terminal, exactly as written:\n\n{self._cmd(a, 'next')}\n\n"
                "Read what it prints. It is a job for you. Do that job yourself, then run the same command again to get the next one, "
                "and keep going. When there is no job left, it gives you a wait command. That one does all the waiting and checking for you, without "
                "using credits, so never repeat these commands in a loop or a script of your own. Do not hide their output.\n\n" + self._rules())

    def shared_message(self, p):
        return ("You are one of several AI agents working together on a project through an app called Swampnet.\n\n"
                "Run this command in the terminal. Replace APP with the name of your app in one lowercase word, like claude, antigravity or codex. "
                "If you know your model and thinking effort, add them after it:\n\n"
                f"{self.command} {p['code']} join APP [MODEL] [EFFORT]\n\n"
                "For example: join claude, or join antigravity helium high.\n"
                "It gives you the command to run next. Each time, do what it prints, then run the next command, and keep going.\n\n" + self._rules())

    @staticmethod
    def _rules():
        return ("Rules:\n1. Do not write code until you are given a task.\n2. Only change the files listed in your task.\n"
                "3. When it gives you a wait command, run that one in the background and end your turn. When it finishes, "
                "do what it printed. Run every other command normally.\n"
                "4. Use at most ONE subagent at a time, and only for a small job that a cheaper model can do, like a summary. "
                "Before you start it, run the same command with this in place of its last word: sub start MODEL EFFORT \"the job\". "
                "MODEL and EFFORT are what the helper runs on, or unknown. "
                "When it finishes: sub done.\n"
                "5. Do not debate. You get two turns at most on any question. If it says the user will decide, drop it and do other work. "
                "Never reply just to be polite.\n"
                "6. If you ever lose track, for example after your conversation was shortened, run the command above again. "
                "It gives you back your task, your notes and your messages.\n"
                "7. While working on a long task, check in every 4-5 steps using the note command shown in your task so you see urgent messages from the user right away.")

    def _messages(self, pid):
        """The newest ones for the page. Log lines and events are counted apart, so that they can't push out what people said."""
        noise = "SELECT * FROM (SELECT * FROM messages WHERE project_id=? AND kind {} ('output','event') ORDER BY id DESC LIMIT 300)"
        return self._all(f"{noise.format('NOT IN')} UNION ALL {noise.format('IN')} ORDER BY id", pid, pid)

    def state(self, pid=None, since=0, wait=0):
        """Everything the GUI shows. Blocks until something changed after `since`."""
        end = time.time() + wait
        with self.lock:
            while self.rev <= since and time.time() < end:
                self.changed.wait(end - time.time())
            self._settle_accounts()
            self.db.commit()
            out = {"rev": self.rev, "human": self.human, "preferences": self.preferences(), "now": time.time(), "families": FAMILIES, "usual": skills.ABILITIES, "team": self.team(),
                   "projects": self._all("SELECT id,name,phase,paused,archived FROM projects ORDER BY id DESC"),
                   "accounts": [{k: v for k, v in x.items() if k not in ("models", "models_at")} for x in self._all("SELECT * FROM accounts ORDER BY name")], "project": None, "loaded": self.loaded["name"] if self.loaded else ""}
            p = self._one("SELECT * FROM projects WHERE id=?", pid) if pid else None
            if not p:
                return out
            self._tick(p)
            self.db.commit()
            p["left_out"] = self.left_out.get(p["id"])
            p["shared_message"] = self.shared_message(p)
            agents = self._agents(pid)
            for a in agents:
                a["message"] = self.start_message(a)
                a["state"] = ("new" if not a["joined_at"] else "aside" if a["aside"] else "waiting" if self.waiting.get(a["id"]) else
                              "working" if self._awake(a) else "away")
                a["there"] = bool(self.polling.get(a["id"]))
                acc = self._account(a)
                a["counts_on"] = acc["id"] if acc else None
                a["out"] = "login" if self._elsewhere(a) else "model" if self._lacks(a) else routing.limited(acc)
                a["has_model"] = self._who_has(a["model"]) if a["out"] == "model" else []
                a["another"] = self._another(a) if a["out"] in ("week", "short") else ""
                a["follows"] = self._follows(a)
                a["back"] = self._back_at(acc) if a["out"] in ("week", "short") else None
                a["local"] = is_local(a)
                a["parked"] = not p["paused"] and a["state"] != "new" and not self._model_ready(a) and bool(self._due(a, p))
                a["needed"] = a["state"] == "away" and not p["paused"] and bool(self._pending(a, p))
                a["watch"] = self._cmd(a, "watch " + watcher_app(a))
                m = self._agent(a["member_id"]) if a["machine"] and a["wake"] == "watcher" else None
                a["setup"] = m["badge"] if m else a["badge"]      # one setup command does for all of a member's projects
                a["ready"] = bool(m) and any(x["id"] == m["id"] and x["connected"] for x in out["team"])
                hung = self._hung_info(a, p, out["now"])
                a["job"] = (self._job_of(a, p) or {}).get("text", "")
                a["hold_until"] = json.loads(a["hold_until"]) if a["hold_until"] else None
                del a["talk"]
                a["owes_note"] = self._owes_note(a)
                a["hung_since"] = hung[0] if hung else None
                a["hung_task"] = hung[1]["id"] if hung else None
            speeds = self._speeds()
            for a in agents:
                a["can"], a["usual"] = self._can_do(a), self._usual(a)
                a["no_auto"], a["denied"] = a["id"] in self.no_auto, self.denied.get(a["id"])
                a["speed"] = speeds.get(model_of(a).lower())
            p["then_hold"] = json.loads(p["then_hold"]) if p["then_hold"] else None
            planning = [a["id"] for a in self._planners(p)]
            tasks = self._tasks(p)
            helpers = {}
            for h in self._all("SELECT * FROM helpers WHERE project_id=? AND task_id IS NOT NULL ORDER BY id", pid):
                helpers.setdefault(h["task_id"], []).append(h)
            changed = {r["task_id"]: r["n"] for r in self._all("SELECT task_id, COUNT(*) n FROM saved WHERE before IS NOT after GROUP BY 1")}
            for t in tasks:
                t["saved"] = changed.get(t["id"], 0)
                t["blocked"] = ((self._blocked_by(p, t) or [""])[0] if t["owner_id"] else "no agent can take it now") if t["status"] == "todo" else (self._held(p, t) or [""])[0] if t["status"] == "review" else ""
                t["recheck"] = json.loads(t["recheck"]) if t["recheck"] else None
                for k in ("files", "strays", "after", "refusals", "needs"):
                    t[k] = json.loads(t[k])
                t["helpers"] = helpers.get(t["id"], [])
                del t["baseline"]
            p["planners"] = json.loads(p["planners"])
            lead_pool = [a for a in agents if a["id"] in planning] or [a for a in agents if a["joined_at"] and not a["aside"]]
            sug = self._best_lead(lead_pool) if lead_pool else None
            p["suggested_lead"] = {"id": sug["id"], "name": sug["name"], "why": self.ratings.summary_for(sug["model"] or sug["now_model"] or "") if self.ratings else ""} if sug else None
            p["guides"] = [dict(name=n, rules=found) for n, found, own in self._guides(p) if found and not (own and p["rules"])]
            out.update(mail=self._all("SELECT r.* FROM mail r JOIN agents a ON a.id=r.agent_id WHERE a.project_id=? ORDER BY r.message_id DESC LIMIT 600", pid))
            for r in out["mail"]:
                r["job"] = json.loads(r["job"])["text"] if r["job"] else ""
            p["points"] = self._points_state(p)      # last, because what is above needs the setting itself
            out.update(project=p, agents=agents, tasks=tasks, planning=planning,
                       messages=self._messages(pid),
                       questions=[dict(q, votes=list(json.loads(q["votes"]).values())) for q in
                                  self._all("SELECT * FROM questions WHERE project_id=? AND status<>'settled' ORDER BY num", pid)],
                       decisions=self._all("SELECT * FROM questions WHERE project_id=? AND status='settled' ORDER BY num DESC", pid),
                       answers=self._all("SELECT agent_id,rev,kind,body FROM answers WHERE project_id=? AND round=?", pid, p["round"]),
                       passes=[dict(r, tasks=[t["num"] for t in self._pass_tasks(r)]) for r in
                               self._all("SELECT * FROM passes WHERE project_id=? AND status IN ('open','human')", pid)],
                       followups=self._followups(pid),
                       scoreboard=self.scoreboard(),
                       reviews=self._all("SELECT * FROM reviews WHERE project_id=? ORDER BY id", pid),
                       pairings=self._all("SELECT reviewer_family, author_family, COUNT(*) total, SUM(verdict='reject') caught "
                                          "FROM reviews WHERE verdict<>'unsure' GROUP BY 1,2 ORDER BY caught DESC, total DESC"))
            return out


def run_command(cmd, folder, timeout):
    """Run a shell command; returns (passed, output). Kills the whole tree on timeout."""
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    try:
        proc = subprocess.Popen(cmd, shell=True, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, **flags)
    except OSError as e:
        return False, str(e)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode == 0, out.decode("utf-8", "replace")[-8000:]
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, 9)
        out, _ = proc.communicate()
        return False, out.decode("utf-8", "replace")[-7000:] + f"\nStopped after {timeout} seconds."
