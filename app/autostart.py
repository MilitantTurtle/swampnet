"""Swampnet runs the watchers itself, out of sight: all of them in automatic mode, and otherwise those its owner started.

A watcher waits without using any credits and starts the agent's own app when there is work, so there
is nothing to paste and no window to keep open. Each one ends when Swampnet does, or when all work is stopped.

Their windows (on Windows) only show what they print. Closing one doesn't stop anything.
"""
import os
import re
import shlex
import shutil
import subprocess
import threading
import time

from .core import Oops, is_local, watcher_app
from .swamp import HARNESSES, ask_codex, find, has_commands, log_name, quick

EVERY = 2
NAMES = {"claude": "Claude Code", "agy": "Antigravity's command line, agy,", "codex": "Codex", "opencode": "OpenCode", "goose": "Goose"}
# The makers' own install commands: (Windows PowerShell, Mac and Linux, where they say so).
INSTALL = {
    "claude": ("irm https://claude.ai/install.ps1 | iex", "curl -fsSL https://claude.ai/install.sh | bash",
               "https://code.claude.com/docs/en/setup"),
    "agy": ("irm https://antigravity.google/cli/install.ps1 | iex", "curl -fsSL https://antigravity.google/cli/install.sh | bash",
            "https://www.antigravity.google/docs/cli/install"),
    "codex": ("irm https://chatgpt.com/codex/install.ps1 | iex", "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
              "https://developers.openai.com/codex/cli"),
}

# The apps' own commands: (the command for it, which part of it says who is signed in, what that says when nobody is, signing in).
# An older version without it isn't asked. Anything else it says, such as that there is no internet, doesn't count as signed out.
SIGN_IN = {
    "claude": ("auth", "status", r'"loggedIn":\s*false', ["auth", "login"]),
    "agy": ("login", "--status", r"\bnot signed in\b", ["login"]),
    "codex": ("login", "status", r"(?m)^Not logged in", ["login"]),
}
OFTEN, RARELY = 15, 60               # seconds between looks whether the owner has signed in, and that much after ten minutes


def signed_out(program):
    """Does this app itself say that nobody is signed in? Its command only looks; Swampnet never signs in."""
    exe = find(program) if program in SIGN_IN else None
    if not exe:
        return False
    command, status, says, _ = SIGN_IN[program]
    if not has_commands(quick(exe, "--help", wait=20)[1], command) or not has_commands(quick(exe, command, "--help", wait=20)[1], status):
        return False
    code, said = quick(exe, command, status, wait=20)
    out = bool(code and re.search(says, said.strip()))
    if out and program == "codex":           # with another provider in its settings, or a key in the environment, it needs no sign-in
        about = ask_codex(exe, "account/read").get("account/read") or {}
        return bool(about.get("requiresOpenaiAuth", True) and not about.get("account") and not os.environ.get("CODEX_API_KEY"))
    return out


def how_to_sign_in(program, windows=os.name == "nt"):
    """The command to sign in, with the whole path where a new terminal wouldn't find the app by its name."""
    words, exe = SIGN_IN[program][-1], find(program)
    if shutil.which(program):
        start = program
    elif windows:
        start = "& '" + os.path.normpath(exe).replace("'", "''") + "'"
    else:
        start = shlex.quote(exe)
    return {"run": program, "command": " ".join([start, *words]), "shell": "PowerShell" if windows else "a terminal", "sign_in": True}


def how_to_install(program):
    windows, other, page = INSTALL[program]
    return {"run": program, "command": windows if os.name == "nt" else other, "shell": "PowerShell" if os.name == "nt" else "a terminal", "page": page}


class AutoStart:
    def __init__(self, app, home):
        self.app, self.logs = app, os.path.join(home, "logs")
        self.lock = threading.Lock()
        self.running, self.problems, self.missing, self.closed = {}, {}, {}, False     # by agent id
        self.asking, self.out = threading.Lock(), {}      # apps that nobody is signed in to: (since when, when to look again)
        self.manual = set()                  # agents whose watcher the owner started; they come back after a stop
        self.shown, self.windows = set(), {}      # agents that should have a window, and the ones that are open

    def keep_going(self):
        self.app.hub.all_asleep()            # those from before ended with the last Swampnet
        while not self.closed:
            self.look()
            time.sleep(EVERY)

    def _app(self, agent):
        return self.app.launchpad.settings["watch"] if is_local(agent) else watcher_app(agent)

    def open(self, aid):
        """The owner starts this one, in a project without automatic mode."""
        with self.lock:
            self.manual.add(aid)
            self.problems.pop(aid, None)
        self.look()

    def shut(self, aid):
        with self.lock:
            self.manual.discard(aid)
        self.look()

    def show(self, aids, on):
        """Open or close the windows of these agents."""
        with self.lock:
            self.shown = self.shown | set(aids) if on else self.shown - set(aids)
            self._arrange()
        self.app.hub.touch()

    def _arrange(self):
        """Have a window open for each one that runs and should have one, and no others."""
        if self.windows_here():
            for aid, w in list(self.windows.items()):
                if w.poll() is not None:             # its owner closed it
                    self.shown.discard(aid)
                    del self.windows[aid]
                    self.app.hub.touch()
                elif aid not in self.running or aid not in self.shown:
                    self._end(self.windows.pop(aid))
                    self.app.hub.touch()
            for aid in self.shown & set(self.running) - set(self.windows):
                try:
                    self.windows[aid] = subprocess.Popen([*self.app.client, self.app.hub.agent_row(aid)["badge"], "window"], stdin=subprocess.PIPE,
                                                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
                except OSError:
                    self.shown.discard(aid)

    @staticmethod
    def windows_here():
        return os.name == "nt"

    def look(self):
        """Start whoever should be running, and see who has ended."""
        agents = {a["id"]: a for a in self.app.hub.automatic(self.manual)}
        self._ask_who_is_signed_in(agents)
        with self.lock:
            if self.closed:
                return
            self.manual &= set(agents)
            for aid, proc in list(self.running.items()):
                if proc.poll() is not None:
                    del self.running[aid]
                    self.app.hub.fell_asleep(aid)
                    if aid in agents:
                        self._problem(agents[aid], self._last_words(agents[aid]) or "It stopped without saying why.")
                elif aid not in agents or agents[aid]["paused"]:
                    del self.running[aid]
                    self._end(proc)
                    self.app.hub.fell_asleep(aid)
            for aid in set(self.problems) - set(agents):
                del self.problems[aid]
            for aid in self._signed_out_agents():
                if self.missing[aid]["run"] not in self.out:      # its owner has signed in
                    del self.missing[aid], self.problems[aid]
                    self.app.hub.touch()
            for aid, a in agents.items():
                if aid not in self.running and aid not in self.problems and a["wanted"] and self._app(a):
                    self._start(a)
            self._arrange()

    def _signed_out_agents(self):
        return [aid for aid, how in list(self.missing.items()) if how.get("sign_in") and aid in self.problems]

    def _ask_who_is_signed_in(self, agents):
        """Before an app is started, and now and then while it waits for its owner to sign in. Not while `lock` is held, since it can take seconds."""
        with self.asking:
            waiting, now = {self.missing[aid]["run"] for aid in self._signed_out_agents()}, time.monotonic()
            starting = {HARNESSES[self._app(a)][0] for aid, a in agents.items()
                        if a["wanted"] and self._app(a) and aid not in self.running and aid not in self.problems}
            for program in starting | waiting:
                since, again = self.out.get(program, (now, 0))
                if now < again:
                    continue
                if signed_out(program):
                    now = time.monotonic()
                    self.out[program] = since, now + (OFTEN if now - since < 600 else RARELY)
                else:
                    self.out.pop(program, None)

    def let_go(self, aids):
        """End these agents for good, and wait until they have."""
        with self.lock:
            self.manual -= set(aids)
            procs = [self.running.pop(aid) for aid in aids if aid in self.running]
            self._arrange()
            for aid in aids:
                self.problems.pop(aid, None)
        self._wait_for(procs, 10)
        for aid in aids:
            self.app.hub.fell_asleep(aid)

    def _wait_for(self, procs, seconds):
        for p in procs:
            self._end(p)
        end = time.monotonic() + seconds
        for p in procs:
            try:
                p.wait(max(0.1, end - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.kill()

    def _problem(self, a, text):
        self.problems[a["id"]] = text
        self.app.hub.touch()

    def _start(self, a):
        app = self._app(a)
        program = HARNESSES[app][0]
        self.missing.pop(a["id"], None)
        if not find(program):
            if program not in INSTALL:
                return self._problem(a, f"{NAMES[program]} wasn't found on this computer. Install it, run it once and sign in, then try again.")
            self.missing[a["id"]] = how_to_install(program)
            return self._problem(a, f"the {program} command wasn't found on this computer. The desktop app doesn't include it, so it has to be installed as well.")
        if program in self.out:
            self.missing[a["id"]] = how_to_sign_in(program)
            return self._problem(a, f"nobody is signed in to the {program} command on this computer. It has a sign-in of its own, which you do once.")
        os.makedirs(self.logs, exist_ok=True)
        try:
            with open(self._log(a), "wb") as out:
                self.running[a["id"]] = subprocess.Popen(
                    [*self.app.client, a["badge"], "watch", app], stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                    env=dict(os.environ, SWAMPNET_HIDDEN="1", PYTHONUNBUFFERED="1"),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            self._problem(a, f"It could not be started: {e}")

    def _log(self, a):
        return os.path.join(self.logs, log_name(a["badge"]))

    def log(self, aid):
        """What the agent's app printed, the end of it."""
        try:
            with open(self._log(self.app.hub.agent_row(aid)), "rb") as f:
                f.seek(max(0, os.fstat(f.fileno()).st_size - 60000))
                return f.read().decode("utf-8", "replace")
        except OSError:
            return ""

    def _last_words(self, a):
        """What its app said the last time, without the watcher's own lines around it."""
        said = re.split(r"\n\[\d\d:\d\d\] .*\n", self.log(a["id"]).replace("\r", ""))[-1].strip()
        said, gave_up, _ = said.partition("\nStarted ")
        said = " ".join(said.split())
        said = "..." + said[-240:] if len(said) > 240 else said
        return f'It was started a few times but did none of its work. It said: "{said}"' if gave_up and said else said or gave_up.strip()

    def again(self, aid):
        with self.lock:
            if self.problems.pop(aid, None) is None:
                raise Oops("It is running already.")
            self.out = {}                    # look at once
        self.app.hub.touch()

    def restart(self, aid):
        """End a hung watcher cleanly and let it start again."""
        with self.lock:
            keep_manual = aid in self.manual
        self.let_go([aid])
        self.app.hub.new_talk(aid)           # what hung may hang again in the same conversation
        if keep_manual:
            with self.lock:
                self.manual.add(aid)
        self.app.hub.touch()
        self.look()

    def status(self):
        return {"running": list(self.running), "manual": list(self.manual), "shown": [aid for aid, w in list(self.windows.items()) if w.poll() is None], "problems": dict(self.problems),
                "missing": {aid: how for aid, how in list(self.missing.items()) if aid in self.problems}}

    @staticmethod
    def _end(proc):
        """It ends itself, and the app it runs, when this pipe closes. The same happens if Swampnet crashes."""
        try:
            proc.stdin.close()
        except OSError:
            pass

    def close(self):
        with self.lock:
            self.closed = True
            procs = list(self.running.values())
            self.running = {}
            self._arrange()
        self._wait_for(procs, 8)
