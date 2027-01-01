"""Updating Swampnet from inside the app.

It asks GitHub for the newest version only when the owner presses the button, or once a day if they turned that on.
Nothing is downloaded before they press Update. What was downloaded is compared file by file with what GitHub lists for
that version, and started once from a folder of its own, before the installed one is touched. swap.py does the rest.
"""
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import data as data_folder
from . import swap
from .files import Oops
from .version import VERSION

REPOSITORY = "MilitantTurtle/swampnet"
API = f"https://api.github.com/repos/{REPOSITORY}"
RAW = f"https://raw.githubusercontent.com/{REPOSITORY}"
ZIP = f"https://codeload.github.com/{REPOSITORY}/zip"
GIT = f"https://github.com/{REPOSITORY}.git"
HOSTS = {"api.github.com", "raw.githubusercontent.com", "codeload.github.com"}
BIGGEST = 200_000_000
DAY, HOUR = 86400, 3600
NEEDED = {"app/server.py", "app/swap.py", "app/version.py"}
NEVER = ("data", "data/*", ".git", ".git/*", "preferences.md", "handover.md")       # the owner's, whatever a version brings
ROOT = data_folder.ROOT


def number(version):
    m = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", str(version))
    return tuple(map(int, m.groups())) if m else None


class _SameHosts(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        allowed(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def allowed(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in HOSTS:
        raise Oops("GitHub pointed to a place that Swampnet doesn't download from, so it stopped.")


def fetch(url, limit=5_000_000):
    allowed(url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Swampnet"})
        with urllib.request.build_opener(_SameHosts).open(req, timeout=30) as r:
            out = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise Oops("GitHub answers only so many questions an hour from one network, and that's used up. Try again in an hour.")
        raise Oops(f"GitHub answered with error {e.code}. Try again later.")
    except (OSError, ValueError):
        raise Oops("GitHub can't be reached right now. Check the internet connection and try again.")
    if len(out) > limit:
        raise Oops("The download is much bigger than it should be, so Swampnet stopped.")
    return out


def fetch_json(url):
    try:
        return json.loads(fetch(url))
    except ValueError:
        raise Oops("GitHub's answer couldn't be read. Try again later.")


def versions():
    """Every released version and its commit, the newest first."""
    out = {}
    for t in fetch_json(f"{API}/tags?per_page=100"):
        sha = str(t["commit"]["sha"])
        if number(t["name"]) and re.fullmatch(r"[0-9a-f]{40}", sha):
            out[t["name"].lstrip("v")] = sha
    return dict(sorted(out.items(), key=lambda x: number(x[0]), reverse=True))


def whats_new(text, since, to):
    """The parts of CHANGELOG.md about the versions after `since`, up to `to`."""
    out = []
    for part in re.split(r"^## ", text, flags=re.M)[1:]:
        head, _, body = part.partition("\n")
        v = head.split()[0] if head.split() else ""
        if number(v) and number(since) < number(v) <= number(to):
            out.append({"version": v, "lines": [re.sub(r"^[-*] ", "", x.strip()) for x in body.splitlines() if x.strip()][:40]})
    return out[:20]


def blob(data):
    """The name Git gives to a file with this in it."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def listing(sha):
    """The files of a version, as {path: (name of its contents, may it be run)}."""
    tree = fetch_json(f"{API}/git/trees/{sha}?recursive=1")
    out, size = {}, 0
    for x in tree["tree"]:
        if x["type"] == "tree":
            continue
        path = x["path"]
        parts = path.split("/")
        if (x["type"] != "blob" or x["mode"] not in ("100644", "100755") or re.search(r'[\\:*?"<>|\x00-\x1f]', path)
                or any(p in ("", ".", "..") or p != p.rstrip(". ") for p in parts) or any(fnmatch.fnmatch(path.lower(), n) for n in NEVER)):
            raise Oops(f"The new version has something in it that Swampnet won't install by itself: {path}")
        out[path] = (x["sha"], x["mode"] == "100755")
        size += x.get("size", 0)
    if tree.get("truncated") or size > BIGGEST or len({p.lower() for p in out}) != len(out):
        raise Oops("The list of the new version's files isn't right, so Swampnet stopped.")
    return out


def unpack(packed, files, to):
    """Write the files out, but only if they are exactly the ones that GitHub lists for this version."""
    wrong = Oops("The download isn't the same as what GitHub lists for this version, so nothing was changed. Try again.")
    try:
        with zipfile.ZipFile(io.BytesIO(packed)) as z:
            inside = {i.filename.partition("/")[2]: i for i in z.infolist() if not i.is_dir()}
            if set(inside) != set(files) or sum(i.file_size for i in inside.values()) > BIGGEST:
                raise wrong
            for path, (name, runs) in files.items():
                data = z.read(inside[path])
                if blob(data) != name:
                    raise wrong
                full = os.path.join(to, *path.split("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "wb") as f:
                    f.write(data)
                if runs and os.name != "nt":
                    os.chmod(full, 0o755)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError):
        raise wrong


def says(text, name):
    m = re.search(rf"^{name} = (.+?)\s*(?:#.*)?$", text, re.M)
    return m.group(1).strip("\"'") if m else ""


def check_version(folder, version):
    with open(os.path.join(folder, "app", "version.py"), encoding="utf-8") as f:
        text = f.read()
    if says(text, "VERSION") != version:
        raise Oops("The download says it's another version than it should be, so nothing was changed.")
    needs = tuple(map(int, re.findall(r"\d+", says(text, "PYTHON"))))
    if needs > sys.version_info[:len(needs)]:
        raise Oops(f"Version {version} needs Python {'.'.join(map(str, needs))} or newer, and this computer runs Swampnet with "
                   f"{sys.version_info[0]}.{sys.version_info[1]}. Install a newer one from python.org first.")


def try_out(folder, seconds=60):
    """Start the new version once, with an empty data folder and no window."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory() as home:
        with open(os.path.join(home, "said"), "w+b") as said:
            proc = subprocess.Popen([sys.executable, "-m", "app.server", "--port", str(port), "--no-window"], cwd=folder,
                                    env=dict(os.environ, SWAMPNET_HOME=home, PYTHONDONTWRITEBYTECODE="1"), stdin=subprocess.DEVNULL,
                                    stdout=said, stderr=said, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                if not swap.comes_up(proc, port, seconds):
                    said.seek(0)
                    last = (said.read().decode("utf-8", "replace").strip().splitlines() or ["It didn't say why."])[-1]
                    raise Oops(f"The new version doesn't start on this computer, so nothing was changed. {last[:300]}")
            finally:
                swap.stop(proc)


def inside(root, path):
    top, folder = os.path.realpath(root), os.path.realpath(os.path.dirname(os.path.join(root, path)))
    return folder == top or folder.startswith(top + os.sep)


def compare(root, new, old):
    """What to copy and what to remove, and which of those files the owner has changed. `old` are the files of the
    version that is installed. Only those can be removed, and only when they are still as they came."""
    def there(path):
        full = os.path.join(root, path)
        if os.path.isdir(full) or not inside(root, path):
            raise Oops(f"{path} isn't an ordinary file in Swampnet's folder, so it can't be updated by itself.")
        try:
            with open(full, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return ()
        return blob(data), blob(data.replace(b"\r\n", b"\n"))      # Git for Windows may have changed the line ends
    copy, remove, yours, names = [], [], [], {p.lower() for p in new}
    for path, (name, _) in sorted(new.items()):
        have = there(path)
        if name not in have[:1]:
            copy.append(path)
            if have and name not in have and old.get(path, ("",))[0] not in have:
                yours.append(path)
    for path, (name, _) in sorted(old.items()):
        if path.lower() not in names and name in there(path):
            remove.append(path)
    return copy, remove, yours


class Clone:
    """Swampnet's folder when it was cloned with Git. Then Git makes the change, and only when it loses nothing."""

    def __init__(self, root):
        self.root, self.program = root, shutil.which("git")
        if not self.program:
            raise Oops("This copy was made with Git, and the git command wasn't found. If you use GitHub Desktop, press Fetch origin and "
                       "then Pull origin there. Then restart Swampnet.")

    def run(self, *args, fine=(0,)):
        try:
            r = subprocess.run([self.program, "-C", self.root, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               stdin=subprocess.DEVNULL, timeout=300, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Oops(f"Git didn't work: {e}")
        if r.returncode not in fine:
            raise Oops(f"Git said: {(r.stderr.strip() or r.stdout.strip())[-400:]}")
        return r

    def ready(self, sha, tag):
        """Get the new version, and see that nothing of the owner's is in its way. Returns what swap.py needs."""
        origin = self.run("remote", "get-url", "origin", fine=(0, 2, 128)).stdout.strip()
        by_hand = "Update it with Git yourself, then restart Swampnet."
        if not re.search(rf"github\.com[:/]{re.escape(REPOSITORY)}(\.git)?/?$", origin, re.I):
            raise Oops(f"This copy comes from another repository than {REPOSITORY}. {by_hand}")
        branch = self.run("symbolic-ref", "-q", "--short", "HEAD", fine=(0, 1)).stdout.strip()
        if branch not in ("", "main"):
            raise Oops(f"This copy is on the branch {branch}. {by_hand}")
        mine = self.run("status", "--porcelain", "--untracked-files=no").stdout
        if mine.strip():
            names = [x[3:] for x in mine.splitlines()]
            raise Oops(f"You changed {len(names)} of Swampnet's files, such as {names[0]}. Commit or stash your changes first, so they aren't lost.")
        self.run("fetch", "-q", "--no-tags", GIT, f"refs/tags/{tag}")
        if self.run("rev-parse", "FETCH_HEAD^{commit}").stdout.strip() != sha:
            raise Oops("Git got another version than GitHub lists, so nothing was changed.")
        head = self.run("rev-parse", "HEAD").stdout.strip()
        if self.run("merge-base", "--is-ancestor", sha, head, fine=(0, 1)).returncode == 0:
            raise Oops("This copy already has that version. Restart Swampnet to use it.")
        if self.run("merge-base", "--is-ancestor", head, sha, fine=(0, 1)).returncode:
            raise Oops(f"This copy has commits of its own. {by_hand}")
        parts = self.run("diff", "--name-status", "--no-renames", "-z", head, sha).stdout.split("\0")
        kinds = dict(zip(parts[1::2], parts[::2]))
        in_the_way = [p for p, k in kinds.items() if k == "A" and os.path.lexists(os.path.join(self.root, p))]
        if in_the_way:
            raise Oops(f"The new version has a file {in_the_way[0]}, and you have one of your own there. Move yours first.")
        return ([p for p, k in kinds.items() if k != "D"], [p for p, k in kinds.items() if k == "D"],
                {"program": self.program, "from": head, "to": sha})


class Updates:
    def __init__(self, app):
        self.app, self.lock = app, threading.Lock()
        self.step, self.problem, self.yours, self.plan, self.tried = "", "", [], None, 0
        self.folder = swap.place(ROOT)
        self.result = swap.load(os.path.join(self.folder, "result.json"))
        self.restart = None                  # set in main

    def _known(self):
        k = self.app.settings.get("update") or {}
        return k if k.get("version") and number(k["version"]) > number(VERSION) else {"at": k.get("at", 0)}

    def status(self):
        k = self._known()
        new = {x: k.get(x) for x in ("version", "notes")} if "version" in k else None
        return {"version": VERSION, "new": new, "checked": k["at"], "step": self.step, "problem": self.problem, "yours": self.yours,
                "busy": self.app.hub.busy() if new else [], "result": self.result}

    def _now(self, step, problem=""):
        self.step, self.problem = step, problem
        self.app.hub.touch()

    def _begin(self, step, *needs):
        with self.lock:
            if self.step not in (needs or ("",)):
                raise Oops("Swampnet is busy with an update already." if self.step else "Press Update again.")
            self._now(step)

    def check(self):
        """Ask GitHub for the newest version."""
        self._begin("checking")
        problem = ""
        try:
            self._look()
        except Oops as e:
            problem = str(e)
        except (KeyError, TypeError, AttributeError):
            problem = "GitHub's answer couldn't be read. Try again later."
        finally:
            self._now("", problem)
        return {}

    def _look(self):
        self.tried = time.time()
        found = versions()
        newest, known = next(iter(found), VERSION), {"at": time.time()}
        if number(newest) > number(VERSION):
            try:
                notes = whats_new(fetch(f"{RAW}/{found[newest]}/CHANGELOG.md").decode("utf-8", "replace"), VERSION, newest)
            except Oops:
                notes = []                   # it can be updated without them
            known.update(version=newest, sha=found[newest], old=found.get(VERSION, ""), notes=notes)
        self.app.save(update=known)

    def keep_looking(self):
        """Once a day, if the owner turned that on."""
        while True:
            now = time.time()
            if self.app.settings.get("look_for_updates") and not self.step and now - self._known()["at"] > DAY and now - self.tried > HOUR:
                try:
                    self.check()
                except Oops:
                    pass                     # the owner just pressed something
                self.problem = ""            # nobody asked, so nobody is told that it failed
            time.sleep(60)

    def after_start(self):
        """Once this Swampnet answers, learn how the update went that it was started by."""
        for _ in range(240):
            if swap.answers(self.app.port) and swap.settled(ROOT):
                break
            time.sleep(0.5)
        self.result = swap.load(os.path.join(self.folder, "result.json"))
        if self.result:
            self.app.hub.touch()

    def seen(self):
        self.result = None
        swap.remove(os.path.join(self.folder, "result.json"))
        self.app.hub.touch()

    def start(self):
        """The owner pressed Update."""
        if not self._known().get("version"):
            raise Oops("There is no newer version.")
        self._begin("downloading")
        threading.Thread(target=self._try, args=(self._get_ready,), daemon=True).start()
        return {}

    def _get_ready(self):
        self.yours = []
        self.plan = self._prepare(self._known())
        if self.yours:
            return self._now("ask")
        self._go()

    def _try(self, do):
        problem = ""
        try:
            return do()
        except Oops as e:
            problem = str(e)
        except (KeyError, TypeError, AttributeError):
            problem = "GitHub's answer couldn't be read. Try again later."
        except (OSError, subprocess.SubprocessError) as e:
            problem = f"The update couldn't be prepared, and nothing was changed: {e}"
        self._clear()
        self._now("", problem)

    def _clear(self):
        self.plan = None
        shutil.rmtree(os.path.join(self.folder, "new"), ignore_errors=True)

    def _prepare(self, k):
        version, sha, new = k["version"], k["sha"], os.path.join(self.folder, "new")
        data_folder.make(data_folder.DEFAULT if ROOT == data_folder.ROOT else os.path.join(ROOT, "Data"))
        os.makedirs(self.folder, exist_ok=True)
        shutil.rmtree(new, ignore_errors=True)
        for where in (ROOT, os.path.join(ROOT, "app")):
            try:
                with tempfile.TemporaryFile(dir=where):
                    pass
            except OSError:
                raise Oops(f"Swampnet may not change the files in {where}. Move it to a folder of your own, or update it by hand.")
        cloned = os.path.exists(os.path.join(ROOT, ".git"))
        changes = Clone(ROOT).ready(sha, f"v{version}") if cloned else None
        files = listing(sha)
        if not NEEDED <= set(files):
            raise Oops("The new version has to be installed by hand. The README says how.")
        unpack(fetch(f"{ZIP}/{sha}", BIGGEST), files, new)
        check_version(new, version)
        self._now("testing")
        try_out(new)
        if not changes:
            copy, remove, self.yours = compare(ROOT, files, listing(k["old"]) if k.get("old") else {})
            changes = copy, remove, None
        return {"from": VERSION, "to": version, "root": ROOT, "copy": changes[0], "remove": changes[1], "git": changes[2],
                "data": os.path.dirname(self.app.path), "port": self.app.port, "args": sys.argv[1:]}

    def go(self):
        """The owner has seen which changed files will be replaced."""
        self._begin("restarting", "ask")
        threading.Thread(target=self._try, args=(self._go,), daemon=True).start()       # so that this is answered first
        return {}

    def cancel(self):
        self._begin("", "ask")
        self._clear()
        return {}

    def _go(self):
        swap.save(os.path.join(self.folder, "plan.json"), self.plan)
        shutil.copyfile(swap.__file__, os.path.join(self.folder, "swap.py"))
        self._now("restarting")
        time.sleep(1)                        # so that the page can say so
        self.restart()

    def hand_over(self):
        """Swampnet has closed. The copy of swap.py waits until this program is gone as well, which is when its input ends."""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            with open(os.path.join(self.folder, "log.txt"), "wb") as log:
                self.helper = subprocess.Popen([sys.executable, "-I", os.path.join(self.folder, "swap.py")], cwd=self.folder, stdin=subprocess.PIPE,
                                               stdout=log, stderr=log, creationflags=flags, start_new_session=os.name != "nt")
        except OSError as e:
            swap.finish(self.folder, self.plan, f"The update couldn't be started, and nothing was changed: {e}")
            swap.start_server(ROOT, sys.argv[1:])
