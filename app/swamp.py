"""The one command every agent uses to talk to Swampnet.

    python swamp.py <badge> next
    python swamp.py <badge> say all "message"
    python swamp.py <badge> wait             sleep until there is work, then exit
    python swamp.py <badge> watch opencode   start the agent whenever there is work
                                             (or: claude, antigravity, codex, goose)
    python swamp.py connect URL KEY BADGE    set up an agent on another computer
    python swamp.py <badge> help

It only talks to the Swampnet app: on this computer, or on the one it was
connected to. In that case the agent works in its own copy of the project. The
copy is brought up to date before each job, and the files of a finished task are
sent back. The app refuses anything outside the task's files.
"""
import base64
import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

HOME = os.path.dirname(os.path.abspath(__file__))
WAIT_HOURS = 12
PIECE = 3_000_000    # bytes of a file in one request
ASK_EVERY = 3        # seconds between asking whether the run may go on
TRIES = 3            # starts in a row on the same work before the watcher gives up
RUNNING = []                 # the app a watcher has started
OFFLINE = "Swampnet is not running. Tell the user to open Swampnet, then end your turn."

PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
IN_SANDBOX = ("--sandbox", "workspace-write", "-c", "approval_policy=never")      # Codex's, without asking anyone

# Each is the app's own command line, signed in by its owner and otherwise left alone.
# Only edits in the project and the Swampnet command are approved in advance.
HARNESSES = {
    "opencode": ["opencode", "run", "--title", "Swampnet", "{prompt}"],     # without a title it asks a model for one
    "goose": ["goose", "run", "-t", "{prompt}"],
    "claude": ["claude", "-p", "{prompt}", "--permission-mode", "acceptEdits", "--allowedTools", "{tools}",
               "--output-format", "stream-json", "--verbose"],
    "antigravity": ["agy", "-p", "{prompt}", "--mode", "accept-edits", "--settings", "{settings}"],
    # Codex can't be given one allowed command, so it runs them all in its own sandbox: only the project can be changed. That shuts off
    # the network unless told otherwise, and the Swampnet command needs it.
    "codex": ["codex", "exec", "--json", "--skip-git-repo-check", "-c", "sandbox_workspace_write.network_access=true",
              *IN_SANDBOX, "{prompt}"],
}

# How each app is told to go on with an earlier conversation. They all keep what was said when they are ended in the middle.
CARRY_ON = {"opencode": "--session", "claude": "--resume", "antigravity": "--conversation", "codex": "resume"}

# Where their installers put them, since they aren't always on the PATH of an app opened from a menu.
INSTALLED = {"opencode": ["Programs/OpenCode/opencode-cli.exe", "~/.opencode/bin/opencode"], "goose": ["Programs/Goose/resources/bin/goose.exe"],
             "agy": ["agy/bin/agy.exe", "~/.local/bin/agy"], "claude": ["~/.local/bin/claude.exe", "~/.local/bin/claude"],
             "codex": ["Programs/OpenAI/Codex/bin/codex.exe", "~/.local/bin/codex"]}


NO_AUTO = threading.Event()      # the app has said that its auto mode doesn't work here


def log_name(badge):
    """A badge lets its holder act as that agent, so it isn't used as a file name that others can see."""
    return f"{badge.rsplit('-', 3)[0]}-{hashlib.sha256(badge.encode()).hexdigest()[:6]}.log"


def new_places():
    """The PATH as Windows has it now. A program keeps the one from when it was opened, so it misses what was installed since."""
    import winreg
    found = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                found += winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(k, "Path")[0]).split(os.pathsep)
        except OSError:
            pass
    return found


def find(name):
    """Where this program is. With SWAMPNET_PATH_ONLY=1 only the PATH counts, so that the tests never start someone's real apps."""
    if os.environ.get("SWAMPNET_PATH_ONLY"):
        return shutil.which(name)
    if not shutil.which(name) and os.name == "nt":
        have = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(have + [p for p in dict.fromkeys(new_places()) if p and p not in have])
    places = [os.path.join(os.environ.get("LOCALAPPDATA", ""), os.path.expanduser(p)) for p in INSTALLED.get(name, [])]
    if os.environ.get("HOME"):               # Claude Code's installer goes by this, which on Windows can be another folder
        places += [os.path.join(os.environ["HOME"], p[2:]) for p in INSTALLED.get(name, []) if p.startswith("~/")]
    return shutil.which(name) or next((p for p in places if os.path.isfile(p)), None)


def config():
    with open(os.path.join(HOME, "server.json"), encoding="utf-8") as f:
        return json.load(f)


def call(payload, timeout=130, cfg=None):
    cfg = cfg or config()
    url = cfg.get("url") or f"http://127.0.0.1:{cfg['port']}"
    headers = {"Content-Type": "application/json", "X-Swampnet-Agent": cfg.get("key", "")}
    req = urllib.request.Request(url + "/agent", json.dumps(payload).encode(), headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.load(r)


def patiently(fn):
    """What fn returns, with Ctrl+C working meanwhile: on Windows Python doesn't notice it while the network is slow to answer."""
    out = {}

    def work():
        try:
            out["value"] = fn()
        except Exception as e:
            out["error"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.2)
    if "error" in out:
        raise out["error"]
    return out["value"]


def poll(badge, give_up_at=None, look=None):
    """Sleep until there is something for this agent. No model is involved, so
    waiting is free. Returns the reply, or None when time ran out. `look` is called when
    Swampnet wants to know which account the app is signed in with now."""
    offline_since = None
    while give_up_at is None or time.time() < give_up_at:
        try:
            reply = patiently(lambda: call({"badge": badge, "cmd": "peek", "args": []}, 60))
        except (OSError, ValueError):
            offline_since = offline_since or time.time()
            if give_up_at and time.time() - offline_since > 600:
                return {"ok": False, "text": OFFLINE}
            time.sleep(5)                    # Swampnet may just be restarting
            continue
        offline_since = None
        if look and reply.get("look"):
            look()
        if reply["text"] or not reply["ok"]:
            return reply
    return None


def me():
    return f"{sys.executable} {os.path.abspath(__file__)}".replace("\\", "/")


def wait(badge):
    reply = poll(badge, time.time() + WAIT_HOURS * 3600)
    if reply is None:
        print(f"Nothing happened for {WAIT_HOURS} hours. End your turn.")
        return 0
    if not reply["ok"]:
        print(reply["text"])
        return 1
    print(f"There is work for you. NOW RUN:\n{command()} {badge} next")
    return 0


def command():
    try:
        return config()["command"]
    except (OSError, ValueError, KeyError):
        return me()


# ---- an agent on another computer: its own copy of the project ----------------

def safe(folder, rel):
    """Where a project path lives in our copy. Refuses paths or links that lead out of it."""
    full = os.path.realpath(os.path.join(folder, *rel.split("/")))
    if not full.startswith(os.path.realpath(folder) + os.sep):
        raise ValueError(f"{rel} is outside the project")
    return full


def digest(full):
    h = hashlib.sha256()
    try:
        with open(full, "rb") as f:
            for piece in iter(lambda: f.read(4 << 20), b""):
                h.update(piece)
    except OSError:
        return None
    return h.hexdigest()


def gb(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


class Copy:
    """This computer's copy. `base` remembers each file as the app last had it, `own` the files that were in the folder
    already and are not the app's, and `seen` the hash of each file, so that it is read again only after a change."""

    def __init__(self, badge, folder):
        self.badge, self.folder = badge, folder
        self.path = os.path.join(HOME, badge + ".files.json")
        try:
            with open(self.path, encoding="utf-8") as f:
                kept = json.load(f)
        except (OSError, ValueError):
            kept = {}
        if not isinstance(kept.get("base"), dict):       # as it was kept before 0.11
            kept = {"base": kept, "known": bool(kept)}
        self.base, self.own, self.seen = kept["base"], kept.get("own") or {}, kept.get("seen") or {}
        self.roots = set(kept.get("roots") or [])            # folders such as node_modules that came from the app
        self.known = kept.get("known", bool(self.base))      # False until the first copy is complete

    def ask(self, cmd, *args):
        reply = call({"badge": self.badge, "cmd": cmd, "args": list(args)})
        if not reply["ok"]:
            raise ValueError(reply["text"])
        return reply

    def save(self):
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            json.dump({"known": self.known, "roots": sorted(self.roots), "base": self.base, "own": self.own, "seen": self.seen}, f)
        os.replace(self.path + ".new", self.path)

    def listing(self):
        while True:
            reply = self.ask("files", "3")
            if "wait" not in reply:
                self.skip = set(reply["skip"])
                return reply
            print(f"Swampnet is reading the project, {gb(reply['wait'])} to go.", flush=True)

    def now(self, rel):
        """The hash of our own file, or None when there is none."""
        full = safe(self.folder, rel)
        try:
            st = os.stat(full)
        except OSError:
            self.seen.pop(rel, None)
            return None
        kept = self.seen.get(rel)
        if not kept or kept[:2] != [st.st_size, st.st_mtime_ns]:
            kept = self.seen[rel] = [st.st_size, st.st_mtime_ns, digest(full)]
        return kept[2]

    def extra(self, rel):
        """The folder such as node_modules or .git that this is in, or "". Those only come here, nothing goes back."""
        parts = rel.split("/")
        return next(("/".join(parts[:i + 1]) for i, x in enumerate(parts[:-1]) if x in self.skip), "")

    def fetch(self, rel, want):
        """Get one file in pieces. Ours is replaced only when all of it is here. False if it changed meanwhile."""
        full, h, at, more = safe(self.folder, rel), hashlib.sha256(), 0, True
        os.makedirs(os.path.dirname(full), exist_ok=True)
        part = os.path.join(os.path.dirname(full), f".swampnet-{os.path.basename(full)[-80:]}.part")
        try:
            with open(part, "wb") as f:
                locked = False
                while more:
                    reply = self.ask("getfile", rel, at)
                    data, more = base64.b64decode(reply["data"]), reply["more"]
                    if reply.get("private") and not locked:
                        os.chmod(part, 0o600)            # a password or key: only for this user
                        locked = True
                    f.write(data)
                    h.update(data)
                    at += len(data)
            if h.hexdigest() != want:
                return False
            os.replace(part, full)
        finally:
            if os.path.exists(part):
                os.remove(part)
        st = os.stat(full)
        self.seen[rel] = [st.st_size, st.st_mtime_ns, want]
        return True

    def pull(self):
        """Match the app's files, but keep edits to the task in hand."""
        listing = self.listing()
        theirs, mine = listing["files"], set(listing["mine"])
        first = not self.known
        if first:                            # what is here already and isn't the app's is left alone, and never sent
            self.own = {rel: self.now(rel) for rel in self.local() if rel not in theirs}
        ours = {root for root in {self.extra(rel) for rel in theirs} - {""} - self.roots if os.path.exists(os.path.join(self.folder, *root.split("/")))}
        self.roots |= {self.extra(rel) for rel in theirs} - {""} - ours
        todo = []
        for rel in sorted(theirs.keys() | self.base.keys()):
            new, old = theirs.get(rel, [None])[0], self.base.get(rel)
            root = self.extra(rel)
            if root in ours:
                continue                     # this computer has its own, made for its own system
            now = self.now(rel)
            if now != new:
                if root and now != old:
                    if new is None:
                        self.base.pop(rel, None)
                    continue                 # it was changed here, such as by installing packages: it stays
                if now != old and not first and (rel in mine or (listing["busy"] and new == old)):
                    continue                 # our own unfinished work
                if new is None:
                    if now is not None and rel not in self.own:
                        os.remove(safe(self.folder, rel))
                else:
                    todo.append(rel)
                    continue
            if new is None:
                self.base.pop(rel, None)
            else:
                self.base[rel] = new
        size = sum(theirs[rel][1] for rel in todo)
        if size > shutil.disk_usage(self.folder).free - 1e9:
            raise ValueError(f"This needs {gb(size)}, and there isn't that much room on this computer.")
        self.save()
        done = told = saved = 0
        aside = os.path.join(self.folder, ".swampnet", "replaced-" + time.strftime("%Y%m%d-%H%M%S"))
        for rel in todo:
            if (first and rel not in self.base or rel in self.own) and self.now(rel) is not None:      # not the app's: keep it, in case it matters
                keep = os.path.join(aside, *rel.split("/"))
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.move(safe(self.folder, rel), keep)
            if self.fetch(rel, theirs[rel][0]):
                self.base[rel] = theirs[rel][0]
                self.own.pop(rel, None)
            done += theirs[rel][1]
            if size > 5e7 and time.time() - told > 10:
                told = time.time()
                print(f"Copying the project: {gb(done)} of {gb(size)}", flush=True)
            if done - saved > 2e8:           # so a broken connection doesn't start it all over
                saved = done
                self.save()
        if os.path.isdir(aside):
            print(f"Files here that differed from Swampnet's were moved to {aside}", flush=True)
        self.known = True
        self.save()

    def local(self):
        for root, dirs, names in os.walk(self.folder):
            dirs[:] = [d for d in dirs if d not in self.skip]
            for n in names:
                full = os.path.join(root, n)
                if not os.path.islink(full) and not (n.startswith(".swampnet-") and n.endswith(".part")):
                    yield os.path.relpath(full, self.folder).replace(os.sep, "/")

    def push(self):
        """Send the task's changed files. Returns the changed files the app would not take."""
        self.listing()
        have = {rel: self.now(rel) for rel in self.local()}
        changed = [rel for rel in sorted(have.keys() | self.base.keys())
                   if not self.extra(rel) and have.get(rel) != self.base.get(rel) and not (rel in self.own and have.get(rel) in (self.own[rel], None))]
        allowed = set(self.ask("mayput", *changed)["paths"]) if changed else set()
        for rel in changed:
            if rel not in allowed:
                continue
            if rel in have:
                self.send(rel, have[rel])
                self.base[rel] = have[rel]
                self.own.pop(rel, None)
            else:
                self.ask("dropfile", rel)
                self.base.pop(rel, None)
            self.save()
        return [rel for rel in changed if rel not in allowed]

    def send(self, rel, want):
        at = 0
        with open(safe(self.folder, rel), "rb") as f:
            piece = f.read(PIECE)
            while True:
                after = f.read(PIECE)
                self.ask("putfile", rel, base64.b64encode(piece).decode(), at, 1 if after else 0, want)
                if not after:
                    return
                at, piece = at + len(piece), after


def my_copy(badge):
    try:
        folder = config().get("places", {}).get(badge)
    except (OSError, ValueError):
        return None
    return Copy(badge, folder) if folder else None


def places_differ(folder, badge):
    return os.path.abspath(os.path.expanduser(folder)) != config().get("places", {}).get(badge)


def stop(proc):
    """A watcher started by serve_team ends itself, and the app it runs, when this closes."""
    proc.stdin.close()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()


@contextlib.contextmanager
def still_here(cfg, badge):
    """Keep saying that this computer is connected while a project is being copied, which can take long."""
    done = threading.Event()

    def beat():
        while not done.wait(10):
            try:
                call({"badge": badge, "cmd": "jobs", "args": [socket.gethostname()]}, 20, cfg)
            except (OSError, ValueError):
                pass

    threading.Thread(target=beat, daemon=True).start()
    try:
        yield
    finally:
        done.set()


def serve_team(cfg, url, key, badge, app):
    """Work on every project that this member of the team is put on, also later ones."""
    print("Connected. Projects start here by themselves when this agent is picked for them.\n"
          "Keep this running; press Ctrl+C to stop. After a restart, run the same command again.", flush=True)
    running, failed = {}, {}
    try:
        while True:
            try:
                reply = call({"badge": badge, "cmd": "jobs", "args": [socket.gethostname()]}, 20, cfg)
            except (OSError, ValueError):
                time.sleep(10)               # Swampnet is away, or no longer lets this computer in
                continue
            if not reply["ok"]:
                print(reply["text"])
                return 1
            jobs, folders = reply["jobs"], reply.get("folders", {})
            for job in jobs:
                if job in running and job in folders and places_differ(folders[job], job):
                    stop(running.pop(job))   # it was told to work in another folder
                if job in running or time.time() < failed.get(job, 0):
                    continue
                with still_here(cfg, badge):
                    bad = connect([url, key, job], quiet=True)
                if bad:
                    failed[job] = time.time() + 60
                else:
                    # It ends itself, and the app it runs, when this pipe closes, however this program ends
                    running[job] = subprocess.Popen([sys.executable, os.path.abspath(__file__), job, "watch", app], stdin=subprocess.PIPE,
                                                    env=dict(os.environ, SWAMPNET_HIDDEN="1"))
            for job in [j for j in running if j not in jobs]:      # taken off the project, or it is finished
                stop(running.pop(job))
            time.sleep(10)
    finally:
        for proc in running.values():
            stop(proc)


def connect(args, quiet=False):
    app = ""
    if "--watch" in args:
        at = args.index("--watch")
        app, args = "".join(args[at + 1:at + 2]), args[:at] + args[at + 2:]
    if len(args) not in (3, 4):
        print("Copy the whole setup command from the agent's page in Swampnet and run it again.")
        return 2
    url, key, badge = args[0].rstrip("/"), args[1], args[2]
    try:
        cfg = config()
    except (OSError, ValueError):
        cfg = {}
    if "port" in cfg:
        print("This folder belongs to the Swampnet app itself. Run the setup command exactly as it was copied.")
        return 1
    cfg.update(url=url, key=key, command=me())
    places = cfg.setdefault("places", {})
    try:
        about = call({"badge": badge, "cmd": "about", "args": []}, 20, cfg)
        if not about["ok"]:
            print(about["text"])
            return 1
        if about.get("team"):
            return serve_team(cfg, url, key, badge, app or "opencode")
        name = "".join(c if c.isalnum() or c in "-_" else "-" for c in about["project"]).strip("-") or "project"
        chosen = args[3] if len(args) == 4 else about.get("folder")       # typed on Swampnet's page: a copy that is here already
        folder = os.path.abspath(os.path.expanduser(chosen)) if chosen else places.get(badge) or os.path.abspath(os.path.expanduser(f"~/swampnet/{name}-{about['name']}"))
        if about.get("folder") and not os.path.isdir(folder):
            print(f"There is no folder {folder} on this computer. Correct it on {about['name']}'s card in Swampnet.")
            return 1
        if badge in places and places[badge] != folder and os.path.exists(os.path.join(HOME, badge + ".files.json")):
            os.remove(os.path.join(HOME, badge + ".files.json"))         # that described the other folder
        if places.get(badge) != folder and not about.get("folder") and os.path.isdir(folder) and os.listdir(folder):
            print(f"{folder} already has files in it, so it was left alone. Add an empty folder's path to the end of the command, or if this is "
                  f"a copy of the project, type it on {about['name']}'s card in Swampnet.")
            return 1
        os.makedirs(folder, exist_ok=True)
        places[badge] = folder
        with open(os.open(os.path.join(HOME, "server.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        Copy(badge, folder).pull()           # first, so nobody counts on this agent while gigabytes are on their way
        done = call({"badge": badge, "cmd": "moved", "args": [folder, me(), socket.gethostname()]}, 20)
    except (OSError, ValueError) as e:
        print(f"Could not connect to {url}: {e}")
        return 1
    if quiet:
        print(f"{about['name']} is on {about['project']}, in {folder}", flush=True)
        return 0
    if app:
        print(f"Connected. The project is in {folder}\nAfter a restart, run the same command again.\n")
        return watch(badge, [app])
    print(f"Connected. The project is in {folder}\n\nOpen that folder in {about['name']}'s app and paste this message:\n\n{done['text']}")
    return 0


def antigravity_settings(badge, windows=os.name == "nt", every=False):
    """Settings for the runs started here: the owner's own permission rules, plus
    the Swampnet command, or with `every` all commands. What the owner's rules deny or ask about stays that way. The owner's settings file is only read, never changed."""
    path = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    try:
        with open(path, encoding="utf-8-sig") as f:
            rules = dict(json.load(f).get("permissions") or {})
    except FileNotFoundError:
        rules = {}
    mine = f"{command()} {badge}"
    if windows:              # there, plain rules must match the whole command
        mine = "regex:" + " ".join(re.escape(word) for word in mine.split(" ")) + "( .*)?"
    rules["allow"] = list(rules.get("allow") or []) + [f"command({mine})"] + (["command(*)", "command(regex:.*)"] if every else [])
    out = os.path.join(HOME, badge + ".antigravity.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"permissions": rules}, f, indent=1)
    return out


def has_auto(exe, name):
    """Can this app judge by itself which commands are safe? If it turns out later that it can't, NO_AUTO is set."""
    if name == "agy":                        # it does that in a sandbox, which older Windows doesn't have
        return os.name != "nt" or sys.getwindowsversion().build >= 26100
    if name == "codex":
        return "--approve-for-me" in quick(exe, "exec", "--help")[1]
    try:
        about = subprocess.run([exe, "--help"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(re.search(rb'--permission-mode[^-]*"auto"', about))


def with_any(argv, name, badge):
    """The same command, where the app has no auto mode but its owner lets it run everything that its own rules don't forbid."""
    if name == "agy":
        antigravity_settings(badge, every=True)           # the same file, which is already on the command line
        return argv
    mine = f"Bash({command()} {badge}:*)"
    return [f"{mine},Bash,PowerShell" if a == mine else a for a in argv]


def in_auto(argv, name, badge):
    """The same command, but in the app's own auto mode: it runs ordinary commands and still refuses risky ones."""
    if name == "agy":
        return ["auto" if a == "accept-edits" else a for a in argv]
    if name == "codex":                      # still in its sandbox, but a second model may let a command out of it
        at = argv.index(IN_SANDBOX[0])
        return argv[:at] + ["--approve-for-me"] + argv[at + len(IN_SANDBOX):]
    mine = f"Bash({command()} {badge}:*)"       # auto mode may drop rules with a wildcard, so the main command also goes in as it is
    return ["auto" if a == "acceptEdits" else f"{mine},Bash({command()} {badge} next)" if a == mine else a for a in argv]


def pass_on(stream):
    """Show what Antigravity says on the side, and notice when it has no auto mode here."""
    for line in stream:
        say(line)
        if re.search(r"\bauto\b.*(unavailable|not (available|supported))", line, re.I):
            NO_AUTO.set()


def chosen_model(reply, given, env):
    """(extra options, environment) that make OpenCode use this agent's own model, whatever its default is.
    Everything goes to this one run: OpenCode's own settings are not changed."""
    try:
        about = json.loads(reply)
        model = about["model"]
        maker, name = model.split("/", 1)
    except (ValueError, KeyError, TypeError):
        return [], env
    if "--model" in given or "-m" in given:
        return [], env
    size, env = about.get("context") or 0, dict(env)
    # OpenCode shortens the conversation when what is left can't hold a full answer, so half for answers would waste half.
    limit = {"limit": {"context": size, "output": min(32768, max(1024, size // 4))}} if size else {}
    if about.get("effort"):                  # how hard it thinks before it answers
        limit["options"] = {"reasoning": {"effort": about["effort"]}}
    provider = {"models": {name: limit}}
    if maker == "launchpad":                 # like the settings Launchpad writes, but always for the model that is loaded now
        provider = {"npm": "@ai-sdk/openai-compatible", "name": "Local Model Launchpad", "models": {name: dict(limit, name="Loaded model")},
                    "options": {"baseURL": f"http://127.0.0.1:{about['port']}/v1", "timeout": 3600000, "chunkTimeout": 3600000}}
    elif about.get("url"):                   # Ollama, LM Studio and the like
        provider = {"npm": "@ai-sdk/openai-compatible", "name": "Local models", "models": {name: dict(limit, name=name)},
                    "options": {"baseURL": about["url"], "timeout": 3600000, "chunkTimeout": 3600000}}
    elif about.get("custom") and about.get("via"):
        slug = about["custom"]
        maker = f"swampnet-{slug}"
        model = f"{maker}/{name}"
        provider = {"npm": "@ai-sdk/openai-compatible", "name": about.get("custom_name") or slug, "models": {name: dict(limit, name=name)},
                    "options": {"baseURL": f"http://127.0.0.1:{config()['port']}/custom/{slug}/v1", "apiKey": about["via"],
                                "timeout": 3600000, "chunkTimeout": 3600000}}
    elif maker == "openrouter":
        # Swampnet passes these requests on and adds the key, so neither OpenCode nor the model ever has it. On another
        # computer OpenCode has to be signed in itself. Its own provider name stops OpenCode from sending a saved
        # OpenRouter sign-in instead of the agent's badge.
        if about.get("via"):
            maker = "swampnet-openrouter"
            model = f"{maker}/{name}"
            provider = {"npm": "@ai-sdk/openai-compatible", "name": "OpenRouter (Swampnet)", "models": {name: dict(limit, name=name)},
                        "options": {"baseURL": f"http://127.0.0.1:{config()['port']}/openrouter/v1", "apiKey": about["via"],
                                    "timeout": 3600000, "chunkTimeout": 3600000}}
    # A provider that OpenCode knows and is signed in to itself, such as Z.AI, needs nothing more than its name
    env.setdefault("OPENCODE_CONFIG_CONTENT", json.dumps({"small_model": model, **({"provider": {maker: provider}} if limit or provider.get("options") else {})}))
    return ["--model", model], env


def quick(exe, *args, wait=60):
    """(exit code, what it printed) of a command that only looks something up, or (None, "")."""
    try:
        r = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=wait,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return r.returncode, (r.stdout + b"\n" + r.stderr).decode("utf-8", "replace")


def antigravity_options(known, given):
    """Newer versions can report what they do, and with it the conversation they are in. `known`: what its --help says."""
    return ["--output-format", "stream-json"] if "output-format" in known and "--output-format" not in given else []


def has_commands(known, *names):
    """Does this version have these subcommands? An older one could take them for a prompt, so it's never just tried."""
    return all(re.search(rf"^\s+{n}\s", known, re.M) for n in names)


def antigravity_limits(text):
    """{"main": ..., "other": ...} from `agy usage --json`: the limits of its Gemini models and of the others, each like
    {"five_hour": [percent left, reset time or None], "seven_day": ...}."""
    out = {}
    try:
        groups = json.loads(text[text.index("{"):text.rindex("}") + 1])["command"]["data"]["groups"]
        for bucket in (b for g in groups for b in g["buckets"]):
            window, left = {"5h": "five_hour", "weekly": "seven_day"}.get(bucket.get("window")), bucket.get("remaining_fraction")
            if not window or not isinstance(left, (int, float)):
                continue
            try:
                at = datetime.fromisoformat(bucket["reset_time"].replace("Z", "+00:00")).timestamp()
            except (KeyError, ValueError, AttributeError):
                at = None
            out.setdefault("main" if str(bucket.get("id")).startswith("gemini") else "other", {})[window] = [round(100 * min(1, max(0, left)), 1), at]
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


READ = {}                                # whose usage was read last, and when
LISTED = {"who": None, "at": 0, "text": ""}      # the models that `agy models` named last, and for which account
KEEP_LIST = 6 * 3600                     # seconds before that is asked again


def who_is_signed_in(exe):
    code, said = quick(exe, "login", "--status")
    who = re.search(r"Signed in as (\S+@\S+)", said) if code == 0 else None
    return who[1].lower() if who else ""


def listed_models(exe, who="", again=False):
    """What `agy models` prints: the models that the account `who` can use. It uses no model. "" if it couldn't be read."""
    if again or LISTED["who"] != who or time.time() - LISTED["at"] > KEEP_LIST:
        text = quick(exe, "models")[1]
        if antigravity_models(text) and (not who or who_is_signed_in(exe) == who):      # not switched meanwhile
            LISTED.update(who=who, at=time.time(), text=text)
    return LISTED["text"] if LISTED["who"] == who else ""


def signed_in(badge, exe, usage, again=True, lists=False):
    """Tell Swampnet which account Antigravity is signed in with, how much that has left, and which models it has when Swampnet
    doesn't know that or it's a while ago. None of this uses a model. `again`: read the usage also when that was done just now.
    `lists`: this version can name its models. Returns "wait" if this agent shouldn't start now, "new" if it goes on with
    another account than before, or ""."""
    who, limits = who_is_signed_in(exe), {}
    if who and usage and (again or READ.get("who") != who or time.time() - READ["at"] > 60):
        limits = antigravity_limits(quick(exe, "usage", "--json")[1])
        READ.update(who=who, at=time.time())
    READ["now"] = who
    tell_it = lambda *args: call({"badge": badge, "cmd": "signed", "args": [who, *args]}, 20)  # noqa: E731
    try:
        reply = tell_it(json.dumps(limits), *(["?"] if lists else []))
        said = reply["text"].split() if reply["ok"] else []
        if "models" in said:
            reply = tell_it("{}", listed_models(exe, who, again=True))
            said = [x for x in said if x == "new"] + (reply["text"].split() if reply["ok"] else [])
    except (OSError, ValueError):
        return ""                            # Swampnet is away; it is asked again before the start
    return "wait" if "wait" in said else "new" if "new" in said else ""


LEVELS = ("minimal", "low", "medium", "high", "xhigh", "max")      # how hard a model thinks
MAKERS = {"gemini", "claude", "google", "anthropic", "antigravity", "code", "model", "thinking", "latest", "default"}      # says nothing about which one


def model_words(name):
    """What tells this model from others: "Claude Opus 5.5 (Low)" and "claude-opus-5-5-low" are both opus and 5.5."""
    name = re.sub(r"(?<=\d)-(?=\d)", ".", re.sub(r"\(.*", "", name.lower()))
    return set(re.sub(r"[^a-z0-9.]+", " ", name).split()) - MAKERS - set(LEVELS)


@functools.lru_cache(32)
def antigravity_models(listed):
    """[(name, {level: its own name for that})] from what `agy models` prints, a line for each level. The level is "" if it has none."""
    found = {}
    for line in listed.splitlines():
        m = re.fullmatch(r"([a-z0-9][\w.-]*)(?:\t+| {2,})([^\t(]+?)\s*(?:\(([^)]*)\))?", line.strip())
        if m:
            level = (m[3] or "").lower()
            found.setdefault(m[2] if level in LEVELS or not m[3] or level == "thinking" else f"{m[2]} ({m[3]})", {})[level if level in LEVELS else ""] = m[1]
    return list(found.items())


@functools.lru_cache(256)
def antigravity_model(listed, model, effort=""):
    """(its own name for this model, the name it shows, the level) from what `agy models` prints, or None. A level that
    the model doesn't have becomes the next lower one."""
    want, fits = model_words(model), []
    for name, levels in antigravity_models(listed):
        for has in (model_words(name), *(model_words(slug) for slug in levels.values())):
            if want and want <= has and ("orchestrator" in want or "orchestrator" not in has):      # a pair of models is only used when asked for
                fits.append((len(has - want), name, levels))
    if not fits:
        return None
    _, name, levels = min(fits, key=lambda x: x[0])
    said = re.findall(r"[a-z]+", model.lower())
    asked = next((x for x in ((effort or "").lower(), *said[::-1]) if x in LEVELS), "medium")
    have = [x for x in LEVELS if x in levels]
    lower = [x for x in have if LEVELS.index(x) <= LEVELS.index(asked)]
    level = lower[-1] if lower else have[0] if have else ""
    return levels[level], name, level


def claude_model(name):
    """What Claude Code calls this model: "Opus" is opus, its newest one, and "Opus 5.6" is claude-opus-5-6. "" if it can't be told."""
    name = name.strip().lower()
    if re.fullmatch(r"(claude-[\w.-]+|opusplan|best)(\[1m\])?", name):
        return name
    m = re.search(r"\b(opus|sonnet|haiku|fable)\b[\s-]*(\d+(?:[.-]\d+)?)?", name)
    if not m:
        return ""
    return (f"claude-{m[1]}-{m[2].replace('.', '-')}" if m[2] else m[1]) + ("[1m]" if "[1m]" in name else "")


def claude_keeps_model(known, given):
    """When a safety check stops Claude Code, it would go on with another model by itself. Swampnet leaves that to its owner, who
    may want to look first. Only for the runs that we start: the owner's own settings aren't changed."""
    if not re.search(r"--settings\b", known) or any(x.split("=")[0] == "--settings" for x in given):
        return []
    path = os.path.join(HOME, "claude-settings.json")      # a file, because on Windows quotes may not survive
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"switchModelsOnFlag": False}, f)
    return ["--settings=" + path]                          # one word: "--settings" on its own means Antigravity here


def claude_options(known, given, model, effort, env):
    """(extra options, environment) that start Claude Code with this agent's own model and thinking level. Its settings aren't changed."""
    more, env = [], dict(env)
    name = claude_model(model or "")
    if "--model" not in given:
        if name:
            more += ["--model", name]
            env["CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK"] = "1"      # say so if the account doesn't have it, and don't take another
        elif model:
            print(f"Claude Code uses its usual model, because Swampnet doesn't know one called {model}.", flush=True)
    if effort in LEVELS[1:] and "--effort" not in given:
        if re.search(r"--effort\b", known):
            more += ["--effort", effort]
            env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)                    # this would count for more
        else:
            print("This Claude Code can't be told how hard to think. Update it to use that.", flush=True)
    return more, env


def ask_codex(exe, *methods, wait=30):
    """{method: its answer} from Codex's own app server, which only looks these things up. What it refuses or doesn't know is left out."""
    asks = [{"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "swampnet", "title": "Swampnet", "version": "1"}}}, {"method": "initialized"},
            *({"id": n, "method": m, "params": {}} for n, m in enumerate(methods, 1))]
    out, left = {}, set(range(1, len(methods) + 1))
    try:
        proc = subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                                start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return out
    late = threading.Timer(wait, end, [proc])
    late.start()
    try:
        proc.stdin.write("".join(json.dumps(a) + "\n" for a in asks))
        proc.stdin.flush()
        for line in proc.stdout:
            try:
                said = json.loads(line)
            except ValueError:
                continue
            n = said.get("id") if isinstance(said, dict) and "method" not in said else None
            if n in left:
                left.discard(n)
                if isinstance(said.get("result"), dict):
                    out[methods[n - 1]] = said["result"]
            if not left:
                break
    except (OSError, ValueError):
        pass
    finally:
        late.cancel()
        try:
            proc.stdin.close()               # it ends itself then
        except OSError:
            pass
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            end(proc)
        proc.stdout.close()
    return out


def codex_limits(answer):
    """{"five_hour": [percent left, reset time or None], ...} from what Codex says about the limits of its plan."""
    out = {}
    limits = (answer.get("rateLimitsByLimitId") or {}).get("codex") or answer.get("rateLimits") or {}
    for w in (limits.get("primary"), limits.get("secondary")):
        if isinstance(w, dict) and isinstance(w.get("usedPercent"), (int, float)):
            mins, at = w.get("windowDurationMins"), w.get("resetsAt")
            out[{300: "five_hour", 10080: "seven_day"}.get(mins, f"{mins}_minutes")] = [
                100 - min(100, max(0, w["usedPercent"])), at if isinstance(at, (int, float)) else None]
    return out


def codex_usage(badge, exe):
    """Tell Swampnet which plan Codex is signed in with, and what is left of it. This uses no model."""
    said = ask_codex(exe, "account/rateLimits/read", "account/read")
    account = (said.get("account/read") or {}).get("account") or {}
    plan = "key" if account.get("type") == "apiKey" else account.get("planType")
    if plan:
        tell(badge, "account", str(plan))
    limits = codex_limits(said.get("account/rateLimits/read") or {})
    if limits:
        tell(badge, "usage", json.dumps(limits))


def codex_models(answer):
    """[(its own name, the name it shows, levels, about, is there a newer one to use instead)] from what Codex says about its models."""
    return [(m["model"], m.get("displayName") or m["model"], [x["reasoningEffort"] for x in m.get("supportedReasoningEfforts") or ()],
             m.get("description") or "", bool(m.get("upgrade"))) for m in answer.get("data") or () if m.get("model") and not m.get("hidden")]


def codex_model(name, models):
    """What Codex calls this model: "GPT-6.2 Sol" is gpt-6.2-sol, and "Sol" the first Sol on its list. One that isn't on the
    list is passed on as it is, so that Codex says so itself and never takes another."""
    slug = re.sub(r"\s+", "-", name.strip().lower())
    words = set(re.findall(r"[a-z0-9.]+", slug))
    return next((m[0] for m in models if m[0] == slug), None) or next((m[0] for m in models if words <= set(re.findall(r"[a-z0-9.]+", m[0]))), slug)


def codex_settings(exe, windows=os.name == "nt"):
    """Settings for the runs started here that not every Codex takes: one helper at a time, which older versions call something else.
    Codex's stronger sandbox on Windows runs commands as another user, who can't open a Python that was installed for its owner only."""
    more = ["-c", "windows.sandbox=unelevated"] if windows else []
    for name in ("max_concurrent_threads_per_session", "max_threads"):
        one = ["-c", f"agents.{name}=1"]
        if "Error loading config" not in quick(exe, *one, "login", "status")[1]:
            return more + one
    return more


def codex_options(known, given, model, effort, models):
    """Extra options that start Codex with this agent's own model and thinking level. Its settings aren't changed."""
    more = []
    if model and not {"--model", "-m"} & set(given):
        more += ["--model", codex_model(model, models)]
        levels = next((m[2] for m in models if m[0] == more[1]), None)
        if levels and effort in LEVELS and effort not in levels:       # the next lower one that it has
            effort = next((x for x in LEVELS[LEVELS.index(effort)::-1] if x in levels), "")
    if effort in LEVELS and "--effort" not in given:
        more += ["--effort", effort] if re.search(r"--effort\b", known) else ["-c", f"model_reasoning_effort={effort}"]
    return more


def opencode_options(exe, given):
    """Options that not every OpenCode has. OpenCode 2 shares one background server that keeps the settings it was first
    started with. Each agent needs its own model and key, so each run gets a server of its own. Its JSON output says how
    full the conversation is."""
    try:
        about = subprocess.run([exe, "run", "--help"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    known, more = about.stdout + about.stderr, []
    if b"--standalone" in known and "--standalone" not in given and "--server" not in given:
        more.append("--standalone")
    if b"--format" in known and not any(g.startswith("--format") for g in given):
        more += ["--format", "json"]
    if b"--thinking" in known and "--thinking" not in given:
        more.append("--thinking")
    return more


FAILED = threading.Event()               # the run that is on ended with an error or was closed, and Swampnet has been told


MIDWAY = threading.Event()               # the app is reporting what it does, and has not said that it is done


SAID = [""]                              # the last thing the app said


TALK = [""]                              # the conversation the app is in, once Swampnet knows it


RESUMED, GOING = threading.Event(), threading.Event()      # this run goes on with an earlier conversation; the app has done something in it


BLOCKED = []                             # what its model's safety check said, if that stopped this run


ENDING = threading.Event()               # we are ending the app, so an error that it reports now isn't one


def talk(badge, which):
    """Tell Swampnet which conversation the app is in, so that it can go on there if it's stopped."""
    if which and not TALK[0] and tell(badge, "talk", which):
        TALK[0] = which


def blocked(event):
    """Was this agent's answer stopped by its model's safety check? Then {category, explanation}, which may both be None.
    One that stops a helper doesn't count: the agent hears about that and goes on."""
    about = event.get("message") or {} if event.get("type") == "assistant" else event if event.get("type") == "result" else {}
    if about.get("stop_reason") != "refusal" or event.get("parent_tool_use_id") or event.get("type") == "assistant" and about.get("model") != "<synthetic>":
        return None
    return about.get("stop_details") or {}


def lost():
    """Did it fail to go on with the earlier conversation? Then it simply starts a new one."""
    return RESUMED.is_set() and not GOING.is_set()


LIVE = [None]                            # how the app that runs now takes a message in the middle of its work, or None


class ClaudeInput:
    """Claude Code with its input kept open. It reads what comes in there at its next step, and then repeats it on its output.
    Nothing is running when it reports a result, so then the input is closed and it ends, unless a message has just gone in."""
    ready = True

    def __init__(self, badge, proc, prompt):
        self.badge, self.proc, self.lock, self.waiting = badge, proc, threading.Lock(), {}
        self.give(prompt, None)

    def give(self, text, upto):
        about = {"type": "user", "message": {"role": "user", "content": text}, "parent_tool_use_id": None, "uuid": str(uuid.uuid4())}
        with self.lock:
            try:
                self.proc.stdin.write(json.dumps(about if upto is None else dict(about, priority="next")) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                return False                 # it has just finished, so it gets this with its next start
            if upto is not None:
                self.waiting[about["uuid"]] = upto
            return True

    def saw(self, event):
        if event.get("type") == "user" and event.get("uuid") in self.waiting:
            with self.lock:
                upto = self.waiting.pop(event["uuid"])
            read_it(self.badge, upto)
        elif event.get("type") == "result" and not self.waiting:
            self.close()

    def check(self):
        pass                                 # it says so by itself

    def close(self):
        with self.lock:
            try:
                self.proc.stdin.close()
            except OSError:
                pass


class OpenCodeServer:
    """OpenCode 2 works through a server, which can be sent messages for a conversation that is going on. This one is for a single
    run, and only reachable from this computer, with a password of its own."""

    def __init__(self, badge, exe, folder, env):
        self.badge, self.url, self.waiting, self.stepped, self.proc = badge, "", {}, 0, None
        word = secrets.token_urlsafe(24)
        self.env = dict(env, OPENCODE_PASSWORD=word, OPENCODE_SERVER_PASSWORD=word)
        self.headers = {"Authorization": "Basic " + base64.b64encode(f"opencode:{word}".encode()).decode(), "Content-Type": "application/json"}
        try:
            self.proc = subprocess.Popen([exe, "serve", "--hostname", "127.0.0.1", "--port", "0"], cwd=folder, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", start_new_session=os.name != "nt", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return
        RUNNING.append(self.proc)
        up = threading.Event()

        def listen():
            for line in self.proc.stdout:
                m = None if self.url else re.search(r"http://127\.0\.0\.1:\d+", line)
                if m:
                    self.url = m[0]
                    up.set()
            up.set()
        threading.Thread(target=listen, daemon=True).start()
        up.wait(20)
        if not self.url:
            self.close()

    @property
    def ready(self):
        return bool(self.url and TALK[0])

    def ask(self, path, body=None):
        req = urllib.request.Request(f"{self.url}/api/session/{TALK[0]}/{path}", json.dumps(body).encode() if body else None, self.headers)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
            return json.load(r)["data"]

    def give(self, text, upto):
        try:
            at = time.time()
            self.waiting[self.ask("prompt", {"text": text, "delivery": "steer"})["id"]] = (upto, at)
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def saw(self, event):
        if event.get("type") == "step_start":
            self.stepped = time.time()

    def check(self):
        """It has read a message that left the inbox, once it has begun a step since."""
        late = [i for i, (_, at) in self.waiting.items() if self.stepped > at]
        try:
            inbox = {x["id"] for x in self.ask("inbox")} if late else ()
        except (OSError, ValueError, KeyError, TypeError):
            return
        for i in late:
            if i not in inbox:
                read_it(self.badge, self.waiting.pop(i)[0])

    def close(self):
        self.url = ""
        if self.proc:
            end(self.proc)
            if self.proc in RUNNING:
                RUNNING.remove(self.proc)
            self.proc = None


def read_it(badge, upto):
    print("  (It has read your message.)", flush=True)
    tell(badge, "ack", upto)


def say(text):
    if text.strip():
        SAID[0] = " ".join(text.split())[-240:]
    print(text, end="" if text.endswith("\n") else "\n", flush=True)


def tell(badge, cmd, *args):
    try:
        call({"badge": badge, "cmd": cmd, "args": [str(a) for a in args]}, 10)
        return True
    except (OSError, ValueError):
        return False                         # Swampnet is away


def why_failed(error):
    """(what went wrong, HTTP status or "") from OpenCode's report. "Provider returned error" is all OpenRouter says itself.
    What the company behind the model said is further in."""
    about = error.get("data") or error
    status, text = about.get("status") or about.get("statusCode") or "", about.get("message") or error.get("name") or error.get("type") or ""
    try:
        inner = json.loads((about.get("response") or {}).get("body") or about.get("responseBody") or "{}")["error"]
        more = inner.get("metadata") or {}
        status = inner.get("code") if isinstance(inner.get("code"), int) else status
        said = more.get("raw") or ""
        try:
            said = json.loads(said)
            said = (said.get("error") or said) if isinstance(said, dict) else said
            said = said.get("message") if isinstance(said, dict) else said
        except (ValueError, TypeError):
            pass
        if said:
            text = f"{more.get('provider_name') or 'Its provider'} said: {said}"
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    low = str(text).lower()
    no_image = bool(re.search(r"support image|image input|does not support images|doesn't support images|not multimodal|cannot (?:process|read|accept) images", low))
    no_cap = not no_image and "no endpoints found that support" in low
    kind = {429: "The model is busy or out of requests for now. ", 402: "The account has no credit for this. ", 401: "The sign-in or key wasn't accepted. ",
            403: "The provider doesn't allow this. ", 404: "The provider doesn't have this model. "}.get(status, "")
    if no_image:
        kind = "This model can't read images. "
    elif no_cap and status == 404:
        kind = "No provider endpoint supports that request. "
    elif not kind and ("rate-limit" in str(error.get("type")) or "rate-limited" in low):
        kind = "The model is busy or out of requests for now. "
    elif not kind and isinstance(status, int) and status >= 500:
        kind = "The company running the model has a problem. "
    return kind + str(text)[:300], status


def claude_usage(event):
    """{"five_hour": [percent left, reset time], "seven_day": ...} from Claude Code's own report. The report isn't
    documented, so anything unexpected is ignored."""
    windows = (event.get("rate_limit_info") or {}).get("unifiedWindows") or {}
    return {k: [round(100 * (1 - min(1, max(0, w["utilization"]))), 1), w.get("resetsAt") if isinstance(w.get("resetsAt"), (int, float)) else None]
            for k, w in windows.items() if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float))}


MODELS = {}                              # {helper id, or None for the agent itself: the model that Claude Code said it used}


def block(kind, text):
    """Print a thinking or message section with markers so the log viewer can fold it."""
    text = str(text or "").strip()
    if text:
        print(f"\n[{kind}]\n{text}\n[/{kind}]", flush=True)


DETAIL_KEYS = ("path", "filePath", "file", "command", "commandline", "cmd", "pattern", "query", "url", "description", "prompt")


def tool_detail(tool, state):
    """Short one-line description of a tool call, falling back to state.input when title just repeats the tool name."""
    state = state if isinstance(state, dict) else {}
    title = " ".join(str(state.get("title") or "").split())
    if title and title.lower() != str(tool or "").lower():
        return title[:160]
    about = state.get("input")
    if isinstance(about, dict):
        for k in DETAIL_KEYS:
            val = about.get(k)
            if isinstance(val, str) and val.strip():
                line = " ".join(val.split())
                return line[:160] + ("..." if len(line) > 160 else "")
    return title


def stop_blocked(no):
    """End the app at once, and `run` tells Swampnet: Claude Code may go on by itself after this, and be stopped again and again."""
    if ENDING.is_set():
        return
    ENDING.set()
    print(f"Its model's safety check stopped it{' (' + str(no['category']) + ')' if no.get('category') else ''}. The same request isn't sent again.", flush=True)
    BLOCKED.append([no.get("category") or "", no.get("explanation") or "", "resumed" if RESUMED.is_set() else ""])
    for proc in list(RUNNING):
        end(proc)


def show(line, badge):
    """Print what Claude Code says, and pass on how much usage it has left."""
    try:
        event = json.loads(line)
        kind, no = event.get("type"), blocked(event)
        if kind != "command_lifecycle":      # these also come after the result
            MIDWAY.clear() if kind == "result" else MIDWAY.set()
        if LIVE[0]:
            LIVE[0].saw(event)
        if no is not None:
            stop_blocked(no)
            return
        if kind == "assistant":
            GOING.set()
        if not lost() or kind == "system":
            talk(badge, event.get("session_id"))
        if kind == "system" and event.get("subtype") == "init" and event.get("permissionMode") in ("default", "manual"):
            NO_AUTO.set()                    # with -p that refuses even edits
        elif kind == "assistant":
            helper, model = event.get("parent_tool_use_id"), event["message"].get("model")
            if model and model != "<synthetic>" and MODELS.get(helper) != model:
                MODELS[helper] = model
                tell(badge, *(("helper", helper, model) if helper else ("ran", model)))
            for part in event["message"]["content"]:
                if part.get("type") == "text":
                    block("message", part.get("text"))
                    if (part.get("text") or "").strip():
                        tell(badge, "output", part["text"][:4000])
                elif part.get("type") == "thinking":
                    block("thinking", part.get("thinking"))
                elif part.get("type") == "tool_use":
                    print(f"  [{part.get('name')}] {tool_detail(part.get('name'), {'input': part.get('input')})}".rstrip(), flush=True)
                    if part.get("name") in ("Agent", "Task"):
                        about = part.get("input") or {}
                        tell(badge, "helper", part.get("id"), about.get("model") or "", about.get("effort") or "", about.get("description") or "")
        elif kind == "result" and event.get("is_error"):
            said = event.get("result") or "Claude Code stopped with an error."
            print(said, flush=True)
            if not lost() and not ENDING.is_set() and tell(badge, "failed", said):
                FAILED.set()
        elif kind == "rate_limit_event" and claude_usage(event):
            call({"badge": badge, "cmd": "usage", "args": [json.dumps(claude_usage(event))]}, 10)
    except (ValueError, KeyError, TypeError, AttributeError):
        say(line)
    except OSError:
        pass                                 # Swampnet is away; the next report will do


class OpenCodeOutput:
    """Prints what OpenCode says, and passes on how full the conversation is. OpenCode makes room by itself, by
    replacing the conversation with a summary; that shows as a sudden drop."""

    def __init__(self, badge, env):
        self.badge, self.peak, self.shortened, self.full = badge, 0, 0, 0
        try:
            about = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            maker, name = about["small_model"].split("/", 1)
            limit = about["provider"][maker]["models"][name]["limit"]
            self.full = limit["context"] - limit["output"]
        except (KeyError, ValueError, TypeError, AttributeError):
            pass                             # a model that Swampnet didn't choose

    def show(self, line):
        try:
            event = json.loads(line)
            kind, part = event.get("type"), event.get("part") or {}
            if LIVE[0]:
                LIVE[0].saw(event)
            MIDWAY.clear() if kind == "error" else MIDWAY.set()
            if kind != "error":
                GOING.set()
                talk(self.badge, event.get("sessionID"))
            if kind == "text":
                block("message", part.get("text"))
                if (part.get("text") or "").strip():
                    tell(self.badge, "output", part["text"][:4000])
            elif kind == "reasoning":
                block("thinking", part.get("text"))
            elif kind == "tool_use":
                detail = tool_detail(part.get("tool"), part.get("state"))
                print(f"  [{part.get('tool')}] {detail}".rstrip(), flush=True)
                about = (part.get("state") or {}).get("input") or {}
                if part.get("tool") in ("subagent", "task") and isinstance(about, dict):
                    tell(self.badge, "helper", part.get("callID") or part.get("id"), about.get("model") or "", "", about.get("description") or "")
            elif kind == "error":
                said, status = why_failed(event.get("error") or {})
                print("Error:", said, flush=True)
                if not lost() and not ENDING.is_set() and tell(self.badge, "failed", said, status):
                    FAILED.set()
            elif kind == "retry" and event.get("attempt", 0) >= 3:      # it goes on trying for a minute or more
                tell(self.badge, "trouble", why_failed(event.get("error") or {})[0])
            elif kind == "step_finish":
                self.count(part["tokens"])
        except (ValueError, KeyError, TypeError, AttributeError):
            say(line)
        except OSError:
            pass                             # Swampnet is away; the next step will do

    def count(self, tokens):
        cache = tokens.get("cache") or {}
        used = sum(n or 0 for n in (tokens["input"], tokens["output"], tokens.get("reasoning"), cache.get("read"), cache.get("write")))
        if not used:
            return
        if used < self.peak * 0.7:
            self.shortened, self.peak = self.shortened + 1, used
        self.peak = max(self.peak, used)
        call({"badge": self.badge, "cmd": "context", "args": [used, self.full, self.shortened]}, 10)


class AntigravityOutput:
    """Prints what Antigravity reports. A text comes in pieces, which are put together."""

    def __init__(self, badge):
        self.badge, self.text, self.refused = badge, {}, ""

    def show(self, line):
        try:
            event = json.loads(line)
            kind = event["event"]
            about = event.get(kind) or {}
            MIDWAY.clear() if kind == "result" else MIDWAY.set()
            if kind == "result":
                wrong = about.get("error")
                if wrong:
                    say("Error: " + str(wrong.get("message") or wrong if isinstance(wrong, dict) else wrong))
                # Nobody is there to allow a command, so agy refuses it and mostly ends the run there, as if all went well.
                if any(x.get("action") == "command" for x in about.get("denied_actions") or []):
                    tell(self.badge, "denied", self.refused[:200])
                return
            if kind == "step_update" and about.get("step_type") != "user_input":
                GOING.set()
            talk(self.badge, event.get("conversation_id") or about.get("conversation_id"))
            at, done = about.get("step_index"), about.get("state") == "DONE"
            if about.get("step_type") == "agent_response":
                self.text[at] = self.text.get(at, "") + (about.get("text_delta") or "")
                text = self.text.pop(at) if done else ""
                block("message", text)
                if text.strip():
                    SAID[0] = " ".join(text.split())[-240:]
                    tell(self.badge, "output", text[:4000])
            elif about.get("step_type") == "tool" and about.get("state") == "ERROR":
                info = about.get("tool_info") or {}
                if "denied permission to run command" in str((info.get("error") or {}).get("message")):
                    self.refused = " ".join(str((info.get("parameters") or {}).get("CommandLine") or "").split())
                    print(f"  [{about.get('tool_name')}] Not allowed: {self.refused}", flush=True)
            elif about.get("step_type") == "tool" and done:
                info = about.get("tool_info") or {}
                detail = tool_detail(about.get("tool_name"), {"input": {k.lower(): v for k, v in (info.get("parameters") or {}).items()}})
                print(f"  [{about.get('tool_name')}] {detail}".rstrip(), flush=True)
        except (ValueError, KeyError, TypeError, AttributeError):
            say(line)


def codex_blocked(text):
    """Was this error of Codex its model's safety check? `codex exec` passes on only the words, not OpenAI's code for it.
    Then {category, explanation}, like `blocked` above."""
    if not re.search(r"\bflagged (?:for|as)\b|for safety reasons|usage polic|content policy violation|reason: content_filter", text or "", re.I):
        return None
    m = re.search(r"cyber|biolog", text, re.I)
    return {"category": {"cyber": "cyber", "biolog": "bio"}[m[0].lower()] if m else None, "explanation": "" if "content_filter" in text else text}


class CodexOutput:
    """Prints what `codex exec --json` reports. What isn't JSON comes from before a conversation has begun, such as that nobody is signed in."""

    def __init__(self, badge):
        self.badge, self.retries = badge, 0

    @staticmethod
    def words(event):
        text = event.get("message") or (event.get("error") or {}).get("message") or ""
        try:
            inner = json.loads(text)
            return inner.get("detail") or (inner.get("error") or {}).get("message") or text
        except (ValueError, TypeError, AttributeError):
            return text

    def failed(self, text):
        """(the error in plain words, its HTTP status or "")."""
        text = self.words({"message": text})
        m = re.search(r"unexpected status (\d{3})[^:]*: ?(.*?)(?:, url: \S+)?(?:, request id.*)?$", text, re.S)
        status = int(m[1]) if m else 401 if re.search(r"not logged in|log ?in again|sign in again", text, re.I) else 404 if re.search(r"model .*(does not exist|not supported|not found)", text, re.I) else ""
        if "not supported when using Codex with a ChatGPT account" in text:      # on its list all the same
            return "This ChatGPT account can't use this model in Codex. An old Codex may list only old models, so update it, then pick another one. " + text, 404
        said = why_failed({"message": (m and m[2]) or text, "status": status})[0] if status else text
        return said, status

    def show(self, line):
        try:
            event = json.loads(line)
            kind, item = event["type"], event.get("item") or {}
            MIDWAY.clear() if kind in ("turn.completed", "turn.failed") else MIDWAY.set()
            GOING.set()                      # a conversation that is gone is refused before the first event
            if kind == "thread.started":
                talk(self.badge, event.get("thread_id"))
            elif kind in ("turn.failed", "error") and codex_blocked(self.words(event)):
                stop_blocked(codex_blocked(self.words(event)))      # also when it's about to try again by itself
            elif kind == "turn.failed":
                said, status = self.failed((event.get("error") or {}).get("message") or "Codex stopped with an error.")
                print("Error:", said, flush=True)
                if not ENDING.is_set() and tell(self.badge, "failed", said, status):
                    FAILED.set()
            elif kind == "error":
                again = re.match(r"Reconnecting\.* \d+/\d+ \((.*)\)$", event.get("message") or "", re.S)
                if again:                    # it is still trying; the last error comes with turn.failed
                    self.retries += 1
                    print("Trying again:", again[1], flush=True)
                    if self.retries == 3:
                        tell(self.badge, "trouble", again[1])
            elif kind == "item.started" and item.get("type") == "command_execution":
                print(f"  [shell] {tool_detail('shell', {'input': {'command': self.command(item.get('command'))}})}", flush=True)
            elif kind == "item.completed":
                self.retries = 0
                self.item(item)
        except (ValueError, KeyError, TypeError, AttributeError):
            if line.strip() and not line.startswith("Reading additional input"):
                say(line)

    @staticmethod
    def command(text):
        """The command itself, without the shell that Codex starts it in."""
        m = re.match(r"""(?:\S*/(?:ba|z|da)?sh -l?c|.*?(?:powershell|pwsh)(?:\.exe)?["']? (?:-NoProfile )?-Command) (.*)$""", str(text or ""), re.S | re.I)
        said = m[1] if m else str(text or "")
        return said[1:-1] if len(said) > 1 and said[0] == said[-1] and said[0] in "'\"" else said

    def item(self, item):
        kind = item.get("type")
        if kind == "agent_message":
            text = item.get("text") or ""
            block("message", text)
            if text.strip():
                SAID[0] = " ".join(text.split())[-240:]
                tell(self.badge, "output", text[:4000])
        elif kind == "reasoning":
            block("thinking", item.get("text"))
        elif kind == "command_execution" and item.get("status") == "declined":
            print("  [shell] Codex didn't allow that one.", flush=True)
        elif kind == "file_change":
            for c in item.get("changes") or ():
                print(f"  [{c.get('kind') or 'edit'}] {c.get('path')}", flush=True)
        elif kind == "web_search":
            print(f"  [web_search] {item.get('query') or ''}".rstrip(), flush=True)
        elif kind == "mcp_tool_call":
            print(f"  [{item.get('server')}.{item.get('tool')}]", flush=True)
        elif kind == "collab_tool_call" and item.get("tool") == "spawn_agent":
            tell(self.badge, "helper", item.get("id"), "", "", " ".join((item.get("prompt") or "").split())[:200])
        elif kind == "error":
            print(item.get("message") or "", flush=True)


def end(proc):
    """End the app and everything it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
                proc.wait(5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
    proc.wait()


def end_with_swampnet():
    """In automatic mode Swampnet holds the other end of our input. When that closes it has stopped, so we do too."""
    def listen():
        try:
            while os.read(0, 1024):          # not sys.stdin: Python can't end while a thread is reading that
                pass
        except OSError:
            pass
        for proc in list(RUNNING):
            end(proc)
        os._exit(0)
    threading.Thread(target=listen, daemon=True).start()


def ended_by_hand(code):
    """Task Manager gives a program that it ends the code 1. That is also a common code for errors, so it only counts for an
    app that was in the middle of its work and reported no error."""
    return code in (-signal.SIGTERM, -signal.SIGKILL) if os.name != "nt" else code == 1 and MIDWAY.is_set()


def run(badge, argv, folder, env, finished=None, live=""):
    """Run the app until it finishes. Returns True if the owner stopped the project meanwhile.
    `finished` is called when it has done a task and goes on. `live`: the app, if it takes messages in the middle of its work."""
    env = dict(env, PWD=folder) if "PWD" in env else env      # OpenCode 2 goes by this
    reads = None                             # what turns the app's own report into plain lines
    if "stream-json" in argv and "--settings" in argv:
        reads = AntigravityOutput(badge).show
    elif "stream-json" in argv:
        reads = functools.partial(show, badge=badge)
    elif "--format" in argv and "json" in argv:
        reads = OpenCodeOutput(badge, env).show
    codex = "--json" in argv and "exec" in argv
    if codex:
        reads = CodexOutput(badge).show
    auto, says, plain = "auto" in argv, {}, "--settings" in argv
    reads = reads or (say if plain else None)      # an older Antigravity: plain text
    if auto and plain:
        says = dict(stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    if codex:                                # that nobody is signed in is only said there
        says = dict(stderr=subprocess.STDOUT)
    LIVE[0], prompt = None, ""
    if live == "claude":
        at = argv.index("-p") + 1
        prompt, argv = argv[at], argv[:at] + argv[at + 1:] + ["--input-format", "stream-json", "--replay-user-messages"]
        says = dict(stdin=subprocess.PIPE)
    elif live == "opencode":
        server = OpenCodeServer(badge, argv[0], folder, env)
        if server.url:                       # otherwise as usual, and a message then interrupts it
            LIVE[0], env, at = server, server.env, argv.index("--standalone")
            argv = argv[:at] + ["--server", server.url] + argv[at + 1:]
    try:
        proc = subprocess.Popen(argv, cwd=folder, env=env, start_new_session=os.name != "nt", **dict(dict(stdin=subprocess.DEVNULL),
                                **dict(dict(stdout=subprocess.PIPE, encoding="utf-8", errors="replace") if reads else {}, **says)))
    except OSError:
        if LIVE[0]:
            LIVE[0].close()
        raise
    RUNNING.append(proc)
    try:
        if live == "claude":
            LIVE[0] = ClaudeInput(badge, proc, prompt)
        if auto and plain:
            threading.Thread(target=pass_on, args=(proc.stderr,), daemon=True).start()
        stopped = follow(badge, proc, reads, auto, finished)
        if BLOCKED:
            while not tell(badge, "blocked", *BLOCKED[0]):
                time.sleep(ASK_EVERY)        # it must not be started on the same work before Swampnet knows
            FAILED.set()
            return False
        if auto and NO_AUTO.is_set():
            if not codex:
                tell(badge, "noauto", "1")
            print("Its auto mode isn't available here. Starting it again without.", flush=True)
            return True
        if not stopped and lost():
            print("\nIts earlier conversation isn't there any more, so it starts a new one.", flush=True)
            return False
        if not stopped and not FAILED.is_set() and ended_by_hand(proc.returncode) and tell(badge, "ended"):
            print("\nIts app was closed while it worked. It stays stopped until you press Try again in Swampnet.", flush=True)
            FAILED.set()
        elif plain and not stopped and proc.returncode and SAID[0] and tell(badge, "failed", SAID[0]):
            FAILED.set()
        elif codex and not stopped and proc.returncode and SAID[0] and not FAILED.is_set() and tell(badge, "failed", *CodexOutput(badge).failed(SAID[0])):
            FAILED.set()
        return stopped
    finally:
        RUNNING.remove(proc)
        if LIVE[0]:
            LIVE[0].close()
            LIVE[0] = None


def follow(badge, proc, reads, auto=False, finished=None):
    heard = [time.time()]                    # when the app last printed something, where that passes through here

    def read():
        for line in proc.stdout:
            heard[0] = time.time()
            reads(line)
    if reads:
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
    try:
        while True:
            try:
                proc.wait(ASK_EVERY)
                if reads:
                    reader.join(5)           # its last lines
                if LIVE[0]:
                    LIVE[0].check()
                return False
            except subprocess.TimeoutExpired:
                pass
            if auto and NO_AUTO.is_set():
                end(proc)
                return True
            live = LIVE[0]
            try:
                if live:
                    live.check()
                reply = call({"badge": badge, "cmd": "running", "args": ([int(time.time() - heard[0])] if reads else []) + (["live"] if live and live.ready else [])}, 10)
                said = reply["text"]
                if said == "mail" and live and live.give(reply["mail"], reply["upto"]):
                    print("\nYour message is in its conversation. It reads that after the step it's on.", flush=True)
                if said == "usage" and finished:
                    threading.Thread(target=finished, daemon=True).start()
                if said == "stop":
                    ENDING.set()
                    end(proc)
                    return True
            except (OSError, ValueError, KeyError):
                pass                         # Swampnet is restarting; let the agent carry on
    except KeyboardInterrupt:
        end(proc)
        raise


class Both:
    """Prints to the window and keeps a copy, so what an agent said can still be read when its window is closed."""

    def __init__(self, window, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.window, self.copy = window, open(path, "w", encoding="utf-8", errors="replace")

    def write(self, text):
        self.copy.write(text)
        self.copy.flush()
        return self.window.write(text)

    def __getattr__(self, name):
        return getattr(self.window, name)


def watch(badge, args):
    """Poll for free and start the agent's own app only when there is work. Each start is a fresh conversation, which suits
    small context windows, unless the last one was stopped in the middle of its work."""
    if args and args[0] == "--run" and len(args) > 1 and any("{prompt}" in a for a in args[1:]):
        template = args[1:]
    elif args and args[0] in HARNESSES:
        template = HARNESSES[args[0]] + args[1:]
    else:
        print("Say what to start: " + ", ".join(HARNESSES) + "\nExtra options go after the name, for example: "
              "watch opencode --model ollama/qwen3-coder\nFor another app: watch --run myapp {prompt}")
        return 2
    exe = find(template[0])
    if not exe:
        print(f"Could not find {template[0]}. Check that it runs from this window.")
        return 1
    try:
        allowed = call({"badge": badge, "cmd": "watching", "args": [template[0]]}, 20)
        settings = antigravity_settings(badge) if "{settings}" in template else ""
    except OSError:
        print("Swampnet is not running. Open it, then run this again.")
        return 1
    except (ValueError, AttributeError, TypeError):
        print("Could not read Antigravity's own settings file (~/.gemini/antigravity-cli/settings.json), so it was not started.")
        return 1
    if not allowed["ok"]:
        print(allowed["text"])
        return 1
    if os.name == "nt":                      # a window can inherit from the program that opened it that Ctrl+C does nothing
        import ctypes
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    # One plain line: on Windows this may pass through a .cmd file, which mangles quotes and newlines.
    place = my_copy(badge)
    prompt = ("You take your work from a terminal command. Each time you run it, it prints one job. Do that job yourself, then "
              "run the same command again to get the next job. Keep going until it prints STOP. Run it exactly as written, "
              f"never in a loop or a script. It prints everything you need, so don't look in the folder it is in. The command is: {command()} {badge} next")
    again = ("You were stopped in the middle of your work, and may go on now. Files may have changed meanwhile. Run your command again, exactly as written. "
             "It prints any messages for you and the job you have now, which may be another one. Do that job yourself, then run the same command again "
             f"to get the next job, and keep going until it prints STOP. The command is: {command()} {badge} next")
    argv = [exe] + [a.replace("{prompt}", prompt).replace("{tools}", f"Bash({command()} {badge}:*)").replace("{settings}", settings) for a in template[1:]]
    if args[0] == "codex":                   # on another computer the command keeps notes about the copy in its own folder
        argv[2:2] = codex_settings(exe) + (["--add-dir", HOME] if place else [])
    can_auto = args[0] in ("claude", "antigravity", "codex") and has_auto(exe, template[0])
    if args[0] in ("claude", "antigravity"):
        tell(badge, "noauto", "" if can_auto else "1")
    if args[0] == "opencode":
        argv += opencode_options(exe, args)
    reports, lists = False, False            # whether it can say who is signed in, and which models it has
    known = quick(exe, "--help")[1] if args[0] in ("claude", "antigravity") else quick(exe, "exec", "--help")[1] if args[0] == "codex" else ""
    offered = None                           # the models that Codex names
    if args[0] == "claude":
        argv += claude_keeps_model(known, args)
    if args[0] == "antigravity":
        argv += antigravity_options(known, args)
        reports = has_commands(known, "login", "usage")
        lists = has_commands(known, "models") and "--model" not in args
    live = ""                                # can it be sent messages while it works?
    if args[0] == "claude" and "--input-format" in known and "--replay-user-messages" in known or args[0] == "opencode" and "--standalone" in argv and "--format" in argv:
        live = args[0]
    print("Watching for work. Waiting costs nothing. Keep this running; press Ctrl+C to stop.", flush=True)
    if allowed["text"]:
        print(allowed["text"], flush=True)
    env = dict(os.environ, CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS="1", CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH="1")
    last, tries = None, 0
    look = (lambda: signed_in(badge, exe, False, lists=lists)) if reports else (lambda: tell(badge, "signed", ""))      # an older version can't say
    while True:
        reply = poll(badge, look=look if args[0] == "antigravity" else None)
        if not reply["ok"]:
            print(reply["text"])
            return 1
        account = signed_in(badge, exe, reply.get("usage"), again=False, lists=lists) if reports else ""
        if account == "new":                 # the other one may not be able to open that conversation
            reply["resume"] = ""
        if account == "wait":
            print("\nThe account that is signed in isn't this agent's, doesn't have its model, or has too little usage left. Waiting until that changes.", flush=True)
            last = None
            continue
        tries = tries + 1 if reply["text"] == last else 1
        last = reply["text"]
        if tries > TRIES:
            tell(badge, "gaveup", TRIES, SAID[0])
            print(f"\nStarted {TRIES} times but the same work is still waiting ({last}). Check the messages above.\n"
                  "It is set aside now. To go on, press Try again in Swampnet.", flush=True)
            last = None
            continue
        try:
            allowed = call({"badge": badge, "cmd": "watching", "args": [template[0], "start"]}, 20)
        except (OSError, ValueError):
            continue                         # Swampnet just went away; poll waits for it
        if not allowed["ok"]:                # switched off while this window was open
            print(allowed["text"])
            return 1
        print(f"\n[{time.strftime('%H:%M')}] {last}. Starting {template[0]}.", flush=True)
        try:
            more, its_env = chosen_model(allowed["text"], args, env) if template[0] == "opencode" else ([], env)
            runs = None                      # the model that Antigravity is started with
            if args[0] == "claude":
                more, its_env = claude_options(known, args, reply.get("model"), reply.get("effort"), env)
            elif args[0] == "codex":
                if offered is None and reply.get("model"):
                    offered = codex_models(ask_codex(exe, "model/list").get("model/list") or {}) or None
                more = codex_options(known, args, reply.get("model"), reply.get("effort"), offered or [])
                if "--model" in more:
                    tell(badge, "ran", more[more.index("--model") + 1], more[more.index("--effort") + 1] if "--effort" in more else "")
            elif lists and model_words(reply.get("model") or ""):
                listed = listed_models(exe, READ.get("now") or "")
                runs = antigravity_model(listed, reply["model"], reply.get("effort")) if listed else None
                if not runs:                 # never another one without saying so: that could use up another limit
                    why = (f"Antigravity has no model called {reply['model']} on this account. Change it on the agent's Edit page." if listed
                           else f"Antigravity couldn't say which models it has, so {reply['model']} wasn't started.")
                    print(why, flush=True)
                    tell(badge, "failed", why, *([404] if listed else []))
                    last = None
                    continue
                more = ["--model", runs[0]]
            elif args[0] == "antigravity" and "--model" not in args:
                if reply.get("model") and model_words(reply["model"]):
                    print(f"This version of agy can't say which models it has, so it uses its usual one and not {reply['model']}. Update it to use that.", flush=True)
                elif reply.get("effort") in LEVELS and re.search(r"--effort\b", known):
                    more = ["--effort", reply["effort"]]
            titled = [reply.get("title") or x if x == "Swampnet" else x for x in argv]
            auto = can_auto and allowed["text"] == "auto" and not NO_AUTO.is_set()
            for flag in (FAILED, MIDWAY, GOING, RESUMED, ENDING):
                flag.clear()
            BLOCKED.clear()
            SAID[0] = TALK[0] = ""
            if reply.get("resume") and args[0] in CARRY_ON:
                titled = [again if x == prompt else x for x in titled]
                if args[0] == "codex":       # a command of its own, in front of the prompt
                    titled[titled.index(again):titled.index(again)] = [CARRY_ON["codex"], reply["resume"]]
                else:
                    more = [*more, CARRY_ON[args[0]], reply["resume"]]
                RESUMED.set()
                print("It goes on with the conversation it was in.", flush=True)
            try:
                if settings:
                    antigravity_settings(badge)
                if auto:
                    titled = in_auto(titled, template[0], badge)
                elif reply.get("any") and args[0] in ("claude", "antigravity"):
                    titled = with_any(titled, template[0], badge)
            except (ValueError, AttributeError, TypeError):
                print("Could not read Antigravity's own settings file (~/.gemini/antigravity-cli/settings.json), so it was not started.")
                return 1
            if runs:
                tell(badge, "ran", runs[1], runs[2])
            finished = (lambda: signed_in(badge, exe, True)) if reports and reply.get("usage") else (lambda: codex_usage(badge, exe)) if args[0] == "codex" else None
            if run(badge, titled + more, place.folder if place else reply["folder"], its_env, finished, live):
                if not (auto and NO_AUTO.is_set()):
                    print("\nStopped from Swampnet. Waiting until it may work again.", flush=True)
                last = None
            elif lost():
                tell(badge, "talk", "", "lost")
                last = None
            else:
                tell(badge, "talk")
            if reports:
                signed_in(badge, exe, reply.get("usage"))      # what this run used
            elif args[0] == "codex":
                codex_usage(badge, exe)
            if FAILED.is_set():
                last = None                  # Swampnet knows, and says when to try again
        except OSError as e:
            print(f"Could not start {template[0]}: {e}")
            return 1


def window(badge):
    """A window that shows what a watcher prints that Swampnet runs out of sight. It closes when Swampnet says so."""
    if os.name == "nt":
        import ctypes
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")      # its own window, not the one Swampnet has
        ctypes.windll.kernel32.SetConsoleTitleW(f"Swampnet: {badge.rsplit('-', 3)[0]}")
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    print("What this agent's app prints. You can close this window, the agent carries on.\n", flush=True)
    path, at = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", log_name(badge)), 0
    while True:
        try:
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < at:                # it was started again
                    at = 0
                f.seek(at)
                new = f.read()
        except OSError:
            new = b""
        cut = len(new) if new.endswith(b"\n") else new.rfind(b"\n") + 1      # whole lines, so no letter is cut in half
        if cut:
            print(new[:cut].decode("utf-8", "replace").replace("\r", ""), end="", flush=True)
            at += cut
        time.sleep(0.5)


def made_pictures():
    """The pictures that Antigravity and Codex saved in their own folders, newest first."""
    roots = [os.path.expanduser("~/.gemini/antigravity-cli/brain"), os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "generated_images")]
    found = [os.path.realpath(os.path.join(d, n)) for root in roots for d, _, names in os.walk(root) for n in names if n.lower().endswith(PICTURES)]
    return sorted(found, key=os.path.getmtime, reverse=True)


def picture(badge, args):
    """Copy a picture that an app's image maker saved into the project. Some apps may run no other command that could do it."""
    made = made_pictures()
    if len(args) < 2:
        print("The newest saved images:\n" + "\n".join(f"- {datetime.fromtimestamp(os.path.getmtime(x)):%H:%M:%S}  {x}" for x in made[:5]) if made else "No saved images were found.")
        return 0 if made else 1
    saved, rel = os.path.realpath(os.path.expanduser(args[0])), args[1].replace("\\", "/")
    if saved not in made:
        print("That isn't an image that Antigravity or Codex saved in its own folder. Run the command without any path to see them.")
        return 1
    with open(saved, "rb") as f:
        data = f.read()
    kind = next((k for start, k in ((b"\x89PNG\r\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"RIFF", ".webp"), (b"GIF8", ".gif")) if data.startswith(start)), "")
    if not kind or not rel.lower().endswith(PICTURES):
        print("Both have to be pictures: .jpg, .png, .webp or .gif.")
        return 1
    reply = call({"badge": badge, "cmd": "picture", "args": [rel]})
    if not reply["ok"]:
        print(reply["text"])
        return 1
    place = my_copy(badge)
    to = safe(place.folder if place else reply["text"], rel)
    os.makedirs(os.path.dirname(to), exist_ok=True)
    with open(to, "wb") as f:
        f.write(data)
    print(f"Saved as {rel}." + ("" if rel.lower().replace(".jpeg", ".jpg").endswith(kind) else f" It is a {kind[1:].upper()} file whatever its name says, so a name that ends in {kind} is better if the task allows it."))
    return 0


def main(argv):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    if argv and argv[0] == "connect":
        try:
            return connect(argv[1:])
        except KeyboardInterrupt:
            return 0
    if len(argv) < 2:
        print("Usage: python swamp.py <badge> next")
        return 2
    badge, cmd, args = argv[0], argv[1].lower(), argv[2:]
    if cmd == "window":
        end_with_swampnet()
        try:
            window(badge)
        except KeyboardInterrupt:
            return 0
    if cmd in ("wait", "watch"):
        try:
            if os.environ.pop("SWAMPNET_HIDDEN", ""):
                end_with_swampnet()          # Swampnet keeps what this prints
            elif cmd == "watch":
                try:
                    sys.stdout = Both(sys.stdout, os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", log_name(badge)))
                except OSError:
                    pass
            code = wait(badge) if cmd == "wait" else watch(badge, args)
            return code
        except KeyboardInterrupt:
            return 0
    if "--file" in args:                    # long text is safer in a file than in quotes
        i = args.index("--file")
        try:
            with open(args[i + 1], encoding="utf-8-sig") as f:
                args[i:i + 2] = [f.read()]
        except (IndexError, OSError, UnicodeDecodeError) as e:
            print(f"Could not read the file after --file: {e}")
            return 1
    elif cmd == "plan" and args or cmd == "replan" and args[1:]:
        try:
            with open(args[-1], encoding="utf-8-sig") as f:
                args = args[:-1] + [f.read()]
        except (OSError, UnicodeDecodeError) as e:
            print(f"Could not read the plan file: {e}")
            return 1
    try:
        if cmd == "picture":
            return picture(badge, args)
        place, left = my_copy(badge), []
        if place and cmd in ("done", "stuck", "refuse"):
            left = place.push()
        if cmd in ("propose", "done") and os.environ.get("CLAUDECODE") and os.environ.get("CLAUDE_EFFORT"):
            tell(badge, "ran", "", os.environ["CLAUDE_EFFORT"])      # Claude Code says this itself
        reply = call({"badge": badge, "cmd": cmd, "args": args})
        if place and cmd == "next":
            place.pull()
        print(reply["text"], flush=True)
        if left and cmd == "done":
            print("\nNOT SENT, because these are not in your task's files: " + ", ".join(left[:20]))
        if reply.get("ack"):
            call({"badge": badge, "cmd": "ack", "args": [reply["ack"]]}, 10)
        return 0 if reply["ok"] else 1
    except urllib.error.HTTPError as e:
        print(f"Swampnet refused this ({e.code}). Tell the user to check that agents on other computers are allowed, then end your turn.")
        return 1
    except OSError:
        print(OFFLINE)
        return 1
    except ValueError as e:
        print(f"That did not work. {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
