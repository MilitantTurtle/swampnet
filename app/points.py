"""Save points: the whole project as it was at one moment, to go back to.

One is made before and after each task, and when the owner asks for it. Where the contents are kept is the owner's choice:

    Own    compressed copies in Swampnet's data folder. Nothing to install. The automatic ones go after KEEP_DAYS
    Git    a hidden Git history in the same place, which is kept for as long as the project is in Swampnet

Both get the same list of files from Swampnet's own walk. Git never looks at the project folder by itself: it would take a
repository in a folder for a link, leave out what .gitignore names, and change line endings. A repository of the project's
own is never read or written, apart from looking up which commit it is at.

Lock order: a project's store lock first, then the Hub's. A thread that has the Hub's may only try the store's.
"""
import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import zlib

from . import files, handover
from .files import Oops

KEEP_DAYS = 30
BIG = 50_000_000             # bytes; larger files are left out
MOST = 2_000_000_000         # all files of one save point together; the largest are left out first
KEEP_FREE = 2_000_000_000    # what has to stay free on the disk
NOW_SIZE, NOW_FILES = 5_000_000, 300     # up to this much that is new is saved at once, more in the background
STOP_WAIT = 90               # seconds that agents get to stop before going back
READY_FOR = 600              # seconds that a save point still counts as "just before" a task
MODES = ("on", "git", "off")

SCHEMA = """
CREATE TABLE IF NOT EXISTS points(
  id INTEGER PRIMARY KEY, project_id INTEGER, at REAL, store TEXT, ref TEXT, sum TEXT, labels TEXT, by_you INTEGER DEFAULT 0,
  done TEXT, skipped TEXT, heads TEXT, files INTEGER, size INTEGER);
CREATE INDEX IF NOT EXISTS points_of ON points(project_id, id);
"""
# labels: what it was made for, such as [["after", 3], ["before", 4]]: the same files are never saved twice in a row.
# done: ids of the tasks that were finished then. skipped: {folders: [...], files: [[path, why]]}. heads: {repository: its commit}
# points: where a project's save points go, see MODES. going_to: the one it is going back to, while files are being written
COLUMNS = [("projects", "points", "TEXT DEFAULT 'on'"), ("projects", "going_to", "INTEGER")]


# ---- where the contents are kept ---------------------------------------------

def _remove_tree(folder):
    def again(do, path, _):
        with contextlib.suppress(OSError):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)     # Git makes its files read-only, and Windows then refuses
            do(path)
    shutil.rmtree(folder, onerror=again)


class Store:
    def __init__(self, folder):
        self.folder = folder
        self.seen = os.path.join(folder, "seen.json")

    def known(self):
        """{path: [size, mtime, hash]} of what was saved last, without files that changed just before that."""
        try:
            with open(self.seen, encoding="utf-8") as f:
                d = json.load(f)
            return {k: v for k, v in d["files"].items() if v[1] < (d["at"] - 2) * 1e9}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def remember(self, stamps, at):
        part = self.seen + ".part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump(dict(at=at, files=stamps), f)
        os.replace(part, self.seen)


class Own(Store):
    name = "own"

    def ready(self):
        os.makedirs(os.path.join(self.folder, "objects"), exist_ok=True)

    def _at(self, key):
        return os.path.join(self.folder, "objects", key[:2], key[2:])

    def has(self, key):
        return os.path.exists(self._at(key))

    def _put(self, data):
        key = hashlib.sha256(data).hexdigest()
        full = self._at(key)
        if not os.path.exists(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full + ".part", "wb") as f:
                f.write(zlib.compress(data, 1))
            os.replace(full + ".part", full)
        return key

    @staticmethod
    def digest(data):
        return hashlib.sha256(data).hexdigest()

    def keep(self, paths):
        """{path: hash} for the files that could be read."""
        out = {}
        for full in paths:
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                continue                     # in use, or gone
            out[full] = self._put(data)
        return out

    def write(self, found, title):
        return self._put(json.dumps(sorted(found.items())).encode())

    def _get(self, key):
        try:
            with open(self._at(key), "rb") as f:
                data = zlib.decompress(f.read())
        except (OSError, zlib.error):
            data = None
        if data is None or hashlib.sha256(data).hexdigest() != key:
            raise Oops("The saved copies of that save point are damaged or gone.")
        return data

    def read(self, ref):
        return dict(json.loads(self._get(ref)))

    @contextlib.contextmanager
    def reader(self):
        yield self._get

    def tidy(self, refs):
        """Drop what no save point needs any more."""
        used = set(refs)
        for ref in refs:
            used |= {v[0] for v in self.read(ref).values()}
        top = os.path.join(self.folder, "objects")
        for d in os.listdir(top):
            for n in os.listdir(os.path.join(top, d)):
                if d + n not in used:
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(top, d, n))


_git = {"at": 0, "path": None}


def find_git():
    """Git's program, or None. Looked up again after a minute, so installing it is noticed."""
    if time.time() - _git["at"] > 60:
        path = shutil.which("git")
        if not path and os.name == "nt":
            places = [os.path.join(os.environ.get(k) or "", *more, "Git", "cmd", "git.exe") for k, more in
                      (("ProgramFiles", ()), ("LOCALAPPDATA", ("Programs",)), ("ProgramFiles(x86)", ()))]
            path = next((x for x in places if os.path.isabs(x) and os.path.exists(x)), None)
        if path == "/usr/bin/git" and sys.platform == "darwin" and subprocess.run(["xcode-select", "-p"], capture_output=True).returncode:
            path = None                      # only a stand-in, which opens an installer
        _git.update(at=time.time(), path=path)
    return _git["path"]


class Git(Store):
    name = "git"
    # None of the owner's own settings count here: no hooks, no signing, no changed line endings.
    SET = ["core.looseCompression=1", "core.bigFileThreshold=10m", "core.longpaths=true", "core.protectNTFS=false", "core.protectHFS=false",
           "core.autocrlf=false", "core.fsmonitor=false", "gc.autoDetach=false", "gc.reflogExpire=never", "maintenance.auto=false"]

    def __init__(self, folder):
        super().__init__(folder)
        self.repo = os.path.join(folder, "history")

    def _start(self, *args, **more):
        git = find_git()
        if not git:
            raise Oops("These save points are kept with Git, and Git isn't installed on this computer now.")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_INDEX_FILE=os.path.join(self.folder, "index"), LC_ALL="C",
                   **{f"GIT_{who}_{what}": v for who in ("AUTHOR", "COMMITTER") for what, v in (("NAME", "Swampnet"), ("EMAIL", "swampnet@localhost"))})
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        # --git-dir is always given, so Git never looks for a repository by itself
        try:
            return subprocess.Popen([git, "--git-dir=" + self.repo, *(x for s in self.SET for x in ("-c", s)), *args], cwd=self.folder, env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, **dict(dict(stderr=subprocess.PIPE), **more), **flags)
        except OSError as e:
            raise Oops(f"Git could not be started: {e.strerror or e}")

    def _run(self, *args, data=b"", fails=False):
        with self._start(*args) as proc:
            out, err = proc.communicate(data)
        if proc.returncode and not fails:
            raise Oops("Git could not do that: " + (err.decode("utf-8", "replace").strip()[-300:] or f"code {proc.returncode}"))
        return (proc.returncode, out) if fails else out

    def ready(self):
        os.makedirs(self.folder, exist_ok=True)
        if not os.path.exists(os.path.join(self.repo, "HEAD")):
            self._run("init", "-q", "--bare", "--template=")

    def has(self, key):
        return True                          # the history keeps everything it was given

    @staticmethod
    def digest(data):
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

    def keep(self, paths):
        out, todo = {}, list(paths)
        while todo:
            code, got = self._run("hash-object", "-w", "--no-filters", "--stdin-paths", data=b"".join(os.fsencode(x) + b"\n" for x in todo), fails=True)
            keys = got.decode().split()
            out.update(zip(todo, keys))
            if not code:
                break
            todo = todo[len(keys) + 1:]      # it stops at the first file it can't read
        return out

    def write(self, found, title):
        with contextlib.suppress(OSError):
            os.remove(os.path.join(self.folder, "index"))
        self._run("update-index", "-z", "--add", "--index-info", data=b"".join(
            f"{'100755' if x else '100644'} {key}\t".encode() + os.fsencode(path) + b"\0" for path, (key, x) in sorted(found.items())))
        tree = self._run("write-tree").decode().strip()
        code, last = self._run("rev-parse", "-q", "--verify", "refs/heads/main", fails=True)
        ref = self._run("commit-tree", tree, *([] if code else ["-p", last.decode().strip()]), data=title.encode("utf-8", "replace")).decode().strip()
        self._run("update-ref", "refs/heads/main", ref)
        self._run("gc", "--auto", "-q", fails=True)
        return ref

    def read(self, ref):
        code, got = self._run("ls-tree", "-r", "-z", ref, fails=True)
        if code:
            raise Oops("The hidden Git history of that save point is damaged or gone.")
        out = {}
        for line in got.split(b"\0")[:-1]:
            about, path = line.split(b"\t", 1)
            mode, _, key = about.decode().split()
            out[os.fsdecode(path)] = [key, int(mode == "100755")]
        return out

    @contextlib.contextmanager
    def reader(self):
        with self._start("cat-file", "--batch", stderr=subprocess.DEVNULL) as proc:
            def get(key):
                try:
                    proc.stdin.write(key.encode() + b"\n")
                    proc.stdin.flush()
                    about = proc.stdout.readline().split()
                    data = proc.stdout.read(int(about[2]) + 1)[:-1]
                    if self.digest(data) == key:
                        return data
                except (OSError, IndexError, ValueError):
                    pass
                raise Oops("The hidden Git history of that save point is damaged or gone.")
            try:
                yield get
            finally:
                proc.stdin.close()

    def tidy(self, refs):
        pass


STORES = {"own": Own, "git": Git}


def head_of(repo):
    """The commit that a repository is at, read from its files. "" if that isn't clear."""
    try:
        with open(os.path.join(repo, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:]
        if os.path.exists(os.path.join(repo, *ref.split("/"))):
            with open(os.path.join(repo, *ref.split("/")), encoding="utf-8") as f:
                return f.read().strip()
        with open(os.path.join(repo, "packed-refs"), encoding="utf-8") as f:
            return next((x.split()[0] for x in f if x.strip().endswith(" " + ref)), "")
    except (OSError, ValueError):
        return ""


def _spared(skipped):
    """Is this path one that the save point left out? Then it says nothing about it."""
    names, folders = {x[0] for x in skipped["files"]}, tuple(x + "/" for x in skipped["folders"])
    return lambda path: path in names or path.startswith(folders)


class Points:
    """Part of the Hub."""

    def _points_ready(self):
        """At the start of Swampnet."""
        self.point_locks, self.point_ready, self.point_waits = {}, {}, set()
        self.point_trouble, self.point_saving, self.going, self.point_upkeep = {}, {}, {}, {}
        for p in self._all("SELECT * FROM projects WHERE going_to IS NOT NULL"):
            self._set("projects", p["id"], going_to=None)
            self._post(p["id"], "Swampnet", "Swampnet was closed while it was going back to a save point, so some files are from then and some aren't. "
                       "Open Save points and go back again, or go back to how it was before.", kind="event")

    def _point_lock(self, pid):
        return self.point_locks.setdefault(pid, threading.Lock())

    def _points_folder(self, p):
        return os.path.join(os.path.dirname(self.store), "points", p["code"])

    def _point_store(self, p, name):
        return STORES[name](os.path.join(self._points_folder(p), name))

    def _point_mode(self, p):
        """Without Git on this computer, Swampnet's own storage does it."""
        return "" if p["points"] == "off" else "git" if p["points"] == "git" and find_git() else "own"

    # ---- making one

    def _look_at(self, p, store, save, cheap=False):
        """The project as it is now: {files: {path: [hash, runs]}, stamps, skipped, heads, size}. With `save` the contents are kept too.
        `cheap`: None when that isn't done in a moment."""
        if not os.path.isdir(p["folder"]):
            raise Oops("The project folder can't be found.")
        began, skipped, links, missed = time.time(), [], [], []
        found, known = self._walk(p, skipped, links, missed=missed), store.known()
        if "" in missed:
            raise Oops("The project folder can't be read.")
        out = [[x, "a link"] for x in sorted(links)]
        total, mine, todo = 0, {}, []
        for path in links:
            found.pop(path, None)
        for path in sorted(found, key=lambda x: found[x][0]):
            size, mtime = found[path]
            why = ("usually holds keys" if files.private(path) else "belongs to Git" if path.rsplit("/", 1)[-1] == ".git" else
                   "its name has a line break" if "\n" in path else "very big" if size > BIG or total + size > MOST else "")
            if why:
                out.append([path, why])
                continue
            total += size
            was = known.get(path)
            if was and was[:2] == [size, mtime] and store.has(was[2]):
                mine[path] = was[2]
            else:
                todo.append(path)
        new = sum(found[x][0] for x in todo)
        if cheap and (new > NOW_SIZE or len(todo) > NOW_FILES):
            return None
        full = {x: os.path.join(p["folder"], *x.split("/")) for x in todo}
        if save:
            os.makedirs(store.folder, exist_ok=True)
            if new and shutil.disk_usage(store.folder).free - new < KEEP_FREE:
                raise Oops("There is too little room left on the disk.")
            store.ready()
            kept = store.keep(full.values())
            mine.update({x: kept[full[x]] for x in todo if full[x] in kept})
        else:
            for x in todo:
                with contextlib.suppress(OSError), open(full[x], "rb") as f:
                    mine[x] = store.digest(f.read())
        out += [[x, "could not be read"] for x in todo if x not in mine]
        runs = {}
        if os.name != "nt":
            for x in mine:
                with contextlib.suppress(OSError):
                    runs[x] = int(bool(os.stat(os.path.join(p["folder"], *x.split("/"))).st_mode & 0o100))
        stamps = {x: [*found[x], mine[x]] for x in mine}
        if save:
            store.remember(stamps, began)
        with self.lock:
            inner = self._inner(p)
        heads = {x[:-4].rstrip("/") or ".": head_of(os.path.join(p["folder"], *x.split("/"))) for x in skipped if x.rsplit("/", 1)[-1] == ".git"}
        return dict(files={x: [mine[x], runs.get(x, 0)] for x in mine}, stamps=stamps, heads=heads, size=total,
                    skipped=dict(folders=sorted({*skipped, *missed, *inner}), files=sorted(out)))

    def _save_point(self, p, label, kind, by_you=False, cheap=False):
        """Make one, or add the label to the newest if nothing has changed. Needs the store lock. Returns (its row, what is there now),
        or None when it was to be `cheap` and isn't."""
        store = self._point_store(p, kind)
        now = self._look_at(p, store, True, cheap)
        if now is None:
            return None
        mine = {n for n in handover.NAMES if handover.ours(p["folder"], n)}         # Swampnet writes in these itself; see _compare_point
        total = hashlib.sha256(json.dumps(sorted((k, v) for k, v in now["files"].items() if k not in mine)).encode()).hexdigest()
        last = self._newest_point(p)
        same = bool(last) and (last["store"], last["sum"]) == (kind, total)
        ref = None if same else store.write(now["files"], self._point_title([label]))
        with self.lock:
            cols = dict(done=json.dumps([t["id"] for t in self._all("SELECT id FROM tasks WHERE project_id=? AND (status='done' OR recheck<>'')", p["id"])]),
                        skipped=json.dumps(now["skipped"]), heads=json.dumps(now["heads"]))
            if same:
                labels = json.loads(last["labels"])
                pid = last["id"]
                self._set("points", pid, labels=json.dumps(labels if label in labels else labels + [label]), by_you=int(by_you or last["by_you"]), **cols)
            else:
                cols.update(project_id=p["id"], at=time.time(), store=kind, ref=ref, sum=total, labels=json.dumps([label]), by_you=int(by_you),
                            files=len(now["files"]), size=now["size"])
                pid = self.db.execute(f"INSERT INTO points({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values())).lastrowid
            self.point_trouble.pop(p["id"], None)
            self._bump()
            row = self._one("SELECT * FROM points WHERE id=?", pid)
        return row, now

    def _newest_point(self, p):
        with self.lock:
            return self._one("SELECT * FROM points WHERE project_id=? ORDER BY id DESC LIMIT 1", p["id"])

    def _points_upkeep(self, p):
        """Once a day, drop the automatic ones that are old. Git's stay, and so do those that the owner made."""
        if time.time() - self.point_upkeep.get(p["id"], 0) < 86400:
            return
        self.point_upkeep[p["id"]] = time.time()
        old = "project_id=? AND store='own' AND by_you=0 AND at<? AND id<>(SELECT MAX(id) FROM points WHERE project_id=?)"
        what = (p["id"], time.time() - KEEP_DAYS * 86400, p["id"])
        if self._one(f"SELECT 1 FROM points WHERE {old}", *what):
            self._drop_points(p, old, what)

    def _drop_points(self, p, where, what):
        """In the background, because what only these needed is looked for among all the copies."""
        def drop():
            with self._point_lock(p["id"]):
                with self.lock:
                    self.db.execute(f"DELETE FROM points WHERE {where}", what)
                    refs = [r["ref"] for r in self._all("SELECT ref FROM points WHERE project_id=? AND store='own'", p["id"])]
                    self.db.commit()
                    self._bump()
                with contextlib.suppress(OSError, Oops):
                    self._point_store(p, "own").tidy(refs)
        threading.Thread(target=drop, daemon=True).start()

    def _point_soon(self, p, label, task=None):
        """Save the project as it is now: at once when that is quick, otherwise in the background. Needs the Hub's lock.
        `task`: the id of a task that waits for it. True when it's done."""
        lock = self._point_lock(p["id"])
        if lock.acquire(blocking=False):
            try:
                if self._save_point(p, label, self._point_mode(p), cheap=True):
                    self._points_upkeep(p)
                    return True
            except (Oops, OSError, sqlite3.Error) as e:
                self._point_failed(p, e)     # work goes on without it
                return True
            finally:
                lock.release()
        if task:
            self.point_waits.add(task)
        threading.Thread(target=self._point_later, args=(p, label, task), daemon=True).start()
        return False

    def _point_later(self, p, label, task=None, by_you=False):
        try:
            with self._point_lock(p["id"]):
                with self.lock:
                    self.point_saving[p["id"]] = self.point_saving.get(p["id"], 0) + 1
                    self._bump()
                try:
                    self._save_point(p, label, self._point_mode(p) or "own", by_you)
                except (Oops, OSError, sqlite3.Error) as e:
                    with self.lock:
                        self._point_failed(p, e)
        finally:
            with self.lock:
                self.point_saving[p["id"]] = max(0, self.point_saving.get(p["id"], 0) - 1)
                if task:
                    self.point_waits.discard(task)
                    self.point_ready[task] = time.time()
                self._points_upkeep(p)
                self.db.commit()
                self._bump()

    def _point_failed(self, p, e):
        why = str(e) if isinstance(e, Oops) else f"A file could not be written: {getattr(e, 'strerror', None) or e}."
        if self.point_trouble.get(p["id"]) != why:
            self.point_trouble[p["id"]] = why
            self._post(p["id"], "Swampnet", f"The save point wasn't made. {why} Work goes on without it, and single tasks can still be undone.", kind="event")

    def _point_before(self, p, t):
        """May this task start? First the project is saved as it is."""
        if p["id"] in self.going or t["id"] in self.point_waits:
            return False
        if not self._point_mode(p) or time.time() - self.point_ready.get(t["id"], 0) < READY_FOR:
            return True
        if not self._point_soon(p, ["before", t["num"]], t["id"]):
            return False
        self.point_ready[t["id"]] = time.time()
        return True

    def _point_after(self, p, t):
        if self._point_mode(p) and p["id"] not in self.going:
            self._point_soon(p, ["after", t["num"]])

    def gui_save_point(self, d):
        """The owner's own, which stays until it is removed."""
        p = self._project(d["project"])
        self._not_going(p)
        label = ["you", " ".join(str(d.get("name") or "").split())[:80]]
        threading.Thread(target=self._point_later, args=(p, label, None, True), daemon=True).start()

    def gui_drop_point(self, d):
        r = self._one("SELECT * FROM points WHERE id=?", d["id"])
        if r:
            p = self._project(r["project_id"])
            self._not_going(p)
            self._drop_points(p, "id=?", (r["id"],))

    def _forget_points(self, p):
        """The project leaves Swampnet, and its save points with it."""
        self.db.execute("DELETE FROM points WHERE project_id=?", (p["id"],))
        lock, folder = self._point_lock(p["id"]), self._points_folder(p)

        def gone():
            with lock:
                if os.path.isdir(folder):
                    _remove_tree(folder)
        threading.Thread(target=gone, daemon=True).start()

    # ---- looking

    @staticmethod
    def _point_title(labels, short=False):
        """What the page calls it, too."""
        labels, out = sorted(labels, key=lambda x: x[0] != "you"), []      # the owner's own name for it first
        for kind, what in labels:
            out.append({"before": f"Before task {what}", "after": f"After task {what}", "you": what or "Saved by you", "back": f"Before going back to \u201c{what}\u201d"}[kind])
        if short:
            return out[0]
        return ", ".join([out[0], *(x[0].lower() + x[1:] if k[0] in ("before", "after") else x for k, x in zip(labels[1:], out[1:]))])

    def _points_state(self, p):
        """For the page, with every change."""
        last = self._one("SELECT COUNT(*) n, COALESCE(MAX(id),0) last, COALESCE(SUM(LENGTH(labels)),0) size FROM points WHERE project_id=?", p["id"])
        return dict(mode=p["points"], git=bool(find_git()), rev=f"{last['n']}-{last['last']}-{last['size']}", saving=bool(self.point_saving.get(p["id"])),
                    trouble=self.point_trouble.get(p["id"], ""), going=self.going.get(p["id"]))

    def point_list(self, pid):
        with self.lock:
            p = self._project(pid)
            rows = self._all("SELECT * FROM points WHERE project_id=? ORDER BY id DESC LIMIT 500", p["id"])
        out = []
        for r in rows:
            out.append(dict(id=r["id"], at=r["at"], title=self._point_title(json.loads(r["labels"])), by_you=r["by_you"], store=r["store"]))
        left = json.loads(rows[0]["skipped"]) if rows else dict(files=[], folders=[])
        names = [[x, why] for x, why in left["files"] if why != "belongs to Git"]
        return dict(points=out, left=dict(files=names[:30], more=max(0, len(names) - 30), folders=left["folders"][:30], more_folders=max(0, len(left["folders"]) - 30)))

    def _point(self, pid, id_):
        r = self._one("SELECT * FROM points WHERE id=? AND project_id=?", id_, pid)
        if not r:
            raise Oops("That save point is gone.")
        return r

    def point_changes(self, pid, id_):
        """What going back to it would do. Takes the time it takes, so never under the Hub's lock."""
        with self.lock:
            p = self._project(pid)
            self._not_going(p)
            r = self._point(p["id"], id_)
        with self._point_lock(p["id"]):
            store = self._point_store(p, r["store"])
            want = store.read(r["ref"])
            now = self._look_at(p, store, False)
        back, new, gone, kept = self._compare_point(p, r, want, now)
        rows = [[x, "gone"] for x in gone] + [[x, "back"] for x in back] + [[x, "new"] for x in new]
        with self.lock:
            tasks = self._tasks_after(p, r, set(back + new + gone))
        before = json.loads(r["heads"])
        return dict(id=r["id"], title=self._point_title(json.loads(r["labels"])), at=r["at"], n=len(rows), files=sorted(rows)[:300], kept=kept[:30],
                    undone=[t["num"] for t in tasks["undone"]], done=[t["num"] for t in tasks["done"]], again=[t["num"] for t in tasks["again"]],
                    commits=[x for x, head in now["heads"].items() if before.get(x) and head and head != before[x]])

    @staticmethod
    def _compare_point(p, r, want, now):
        """(files that get their old contents, files that come back, files that go, files left alone because they can't be saved now).
        The handover that Swampnet writes stays: it is about the project as it is, and holds the agents' notes."""
        then, here = _spared(json.loads(r["skipped"])), _spared(now["skipped"])
        have = {k: v for k, v in now["files"].items() if k not in handover.NAMES or not handover.ours(p["folder"], k)}
        want = {k: v for k, v in want.items() if k in have or k not in now["files"]}
        return ([x for x in want if x in have and want[x] != have[x]], [x for x in want if x not in have and not here(x)],
                [x for x in have if x not in want and not then(x)], sorted(x for x in want if x not in have and here(x)))

    # ---- going back

    def _not_going(self, p):
        if p["id"] in self.going and not self.going[p["id"]].get("over"):
            raise Oops("Swampnet is going back to a save point. Wait until that is done.")

    def _still_at_it(self, p):
        return [a["name"] for a in self._agents(p["id"]) if self._job_of(a, p) and self._awake(a) and not self.polling.get(a["id"]) and not self.waiting.get(a["id"])]

    def gui_go_back(self, d):
        """Stops the agents, saves how things are now and puts the project back. It stays paused. How it goes is in `going`.
        `force`: don't wait for agents that seem to be at work still."""
        p = self._project(d["project"])
        self._not_going(p)
        r = self._point(p["id"], d["point"])
        if r["store"] == "git" and not find_git():
            raise Oops("That save point is kept with Git, and Git isn't installed on this computer now.")
        if not p["paused"]:
            self.gui_pause(dict(project=p["id"], paused=True, one=True))
        self.going[p["id"]] = dict(point=r["id"], text="Waiting until the agents have stopped...")
        threading.Thread(target=self._go_back, args=(p["id"], r, bool(d.get("force"))), daemon=True).start()

    def gui_point_seen(self, d):
        """The owner has read how going back went."""
        if self.going.get(d["project"], {}).get("over"):
            del self.going[d["project"]]

    def _going_says(self, pid, **what):
        with self.lock:
            self.going[pid] = dict(self.going[pid], **what)
            self._bump()

    def _go_back(self, pid, r, force):
        over = dict(over=True, text="Something went wrong, so nothing more was changed.")
        try:
            end = time.time() + STOP_WAIT
            while True:
                with self.lock:
                    p = self._project(pid)
                    busy = [] if force else self._still_at_it(p)
                    tests = self._one("SELECT 1 FROM tasks WHERE project_id=? AND status='testing'", pid)
                if not busy and not tests:
                    break
                if time.time() > end:
                    over.update(busy=busy, text=f"{' and '.join(busy) or 'A test'} may still be working in the project, so nothing was changed.")
                    return
                time.sleep(.5)
            with self._point_lock(pid):
                over.update(self._put_back(p, r))
        except (Oops, OSError, sqlite3.Error) as e:
            over.update(text=str(e) if isinstance(e, Oops) else f"A file could not be used: {getattr(e, 'strerror', None) or e}.", failed=True)
        finally:
            with self.lock:
                self.db.commit()
                self._going_says(pid, **over)

    def _put_back(self, p, r):
        self._going_says(p["id"], text="Saving how the project is now...")
        store, title = self._point_store(p, r["store"]), self._point_title(json.loads(r["labels"]), short=True)
        want = store.read(r["ref"])
        safe, now = self._save_point(p, ["back", title], r["store"])
        with self.lock:
            self.db.commit()
        back, new, gone, kept = self._compare_point(p, r, want, now)
        if not (back or new or gone):
            return dict(text="Nothing had to change: the files are the same as they were then.", ok=True)
        lost = [x for x in back + new if not store.has(want[x][0])]
        if lost:
            raise Oops(f"The saved copy of {lost[0]} is gone, so nothing was changed.")
        with self.lock:
            tasks = self._tasks_after(p, r, set(back + new + gone))
            self._set("projects", p["id"], going_to=r["id"])
            self.db.commit()
        self._going_says(p["id"], text="Putting the files back...")
        failed, changed = [], []
        with store.reader() as get:
            for path in gone + back + new:              # what goes is first, because a folder may have to become a file
                try:
                    done = self._put_one(p, path, want.get(path) if path not in gone else None, now, get)
                except OSError:
                    done = False
                (changed if done else failed).append(path)
        with self.lock:
            self._tasks_back(p, r, tasks, set(changed), failed)
            self._settle_baselines(p, changed)
            self._set("projects", p["id"], going_to=None)
            for a in self._agents(p["id"]):
                self._set("agents", a["id"], talk="")      # what its app remembers of the files is no longer true
            bad = sorted(failed + kept)
            said = f"Back to \u201c{title}\u201d: {len(changed)} {'file' if len(changed) == 1 else 'files'} changed."
            if bad:
                said += f" Left as they are, because they are in use, changed just now or can't be saved: {', '.join(bad[:8])}{f' and {len(bad) - 8} more' if len(bad) > 8 else ''}."
            self._post(p["id"], self.human, said + " How it was before is a save point too.", kind="event")
            self._handover_soon(p, 0)
            self._check_finished(self._project(p["id"]))
            self.db.commit()
        return dict(text=said, ok=True, before=safe["id"])

    @staticmethod
    def _put_one(p, path, to, now, get):
        """Write one file, or remove it when `to` is None. False when it isn't what was saved just now, or can't be written."""
        full = os.path.join(p["folder"], *path.split("/"))
        if files.linked(p["folder"], path):
            return False
        if path in now["stamps"]:
            st = os.stat(full)
            if [st.st_size, st.st_mtime_ns] != now["stamps"][path][:2]:
                return False
        elif os.path.lexists(full):
            return False

        def twice(do):
            try:
                do()
            except PermissionError:              # on Windows a file can be marked read-only
                if not os.path.exists(full):
                    raise
                os.chmod(full, stat.S_IWRITE | stat.S_IREAD)
                do()

        if to is None:
            twice(lambda: os.remove(full))
            folder = os.path.dirname(path)
            while folder:                        # folders that are empty now
                try:
                    os.rmdir(os.path.join(p["folder"], *folder.split("/")))
                except OSError:
                    break
                folder = os.path.dirname(folder)
            return True
        key, runs = to
        mode = stat.S_IMODE(os.stat(full).st_mode) if path in now["stamps"] else None
        if mode is None or now["files"][path][0] != key:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            part, data = files.part_of(full, "back"), get(key)
            try:
                with open(part, "wb") as f:
                    f.write(data)
                if os.name != "nt" and mode is not None:
                    os.chmod(part, mode)
                twice(lambda: os.replace(part, full))
            finally:
                if os.path.exists(part):
                    os.remove(part)
        if os.name != "nt":
            mode = stat.S_IMODE(os.stat(full).st_mode)
            os.chmod(full, mode | (mode & 0o444) >> 2 if runs else mode & ~0o111)
        return True

    # ---- what it means for the tasks

    def _tasks_after(self, p, r, paths):
        """{undone: finished since then, done: undone since then, again: in hand now and have to start over}, as far as these files matter."""
        then, out = set(json.loads(r["done"])), dict(undone=[], done=[], again=[])
        for t in self._all("SELECT * FROM tasks WHERE project_id=? ORDER BY num", p["id"]):
            if t["status"] == "done" or t["recheck"]:
                if t["id"] not in then and any(x["path"] in paths for x in self._changed(t)):
                    out["undone"].append(t)
            elif t["status"] == "undone":
                if t["id"] in then and any(x["path"] in paths for x in self._changed(t)):
                    out["done"].append(t)
            elif t["status"] in ("doing", "changes", "review"):
                if any(files.matches(x, s) for s in json.loads(t["files"]) for x in paths) or (t["started_at"] or 0) > r["at"] and t["files"] != "[]":
                    out["again"].append(t)
        return out

    def _tasks_back(self, p, r, tasks, changed, failed):
        """Going back also undoes what was finished since, and going forward again brings it back."""
        def now(x):
            return files.hash_file(os.path.join(p["folder"], *x["path"].split("/")))
        for t in tasks["undone"]:
            if any(x["path"] in changed and now(x) != x["after"] for x in self._changed(t)):
                self._mark_undone(t)
        for t in tasks["done"]:
            if all(now(x) == x["after"] for x in self._changed(t)):
                self._mark_done_again(t)
        for t in tasks["again"]:
            for table in ("saved", "at_start"):
                self.db.execute(f"DELETE FROM {table} WHERE task_id=?", (t["id"],))
            self._set("tasks", t["id"], status="todo", started_at=None, sent_at=None, rejections=0, diff="", summary="", tests="", tests_ok=None, strays="[]",
                      progress="", progress_at=None, baseline="{}", reviewer_id=None, pass_id=None, early="", busy=0, tick_at=None,
                      note=f"{self.human} put the project's files back to an earlier moment, so what you did may be gone or only partly there. "
                           "Look at the files first, then do what is missing.")
        for t in self._all("SELECT id FROM tasks WHERE project_id=?", p["id"]):
            self.point_ready.pop(t["id"], None)
