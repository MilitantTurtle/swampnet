"""Putting back the files one task changed.

Before a task starts, the files it may touch are saved exactly as they are. When
it finishes, their new state is noted too. Undoing writes the old contents back,
for those files only. The project's own git repository, if it has one, is never
touched, so branches and uncommitted work stay as they were.
"""
import hashlib
import json
import os
import shutil
import threading
import time
import zlib

from . import files, handover, skills
from .files import Oops

KEEP_DAYS = 30
BIG = 1_000_000            # bytes; a larger file is saved as a file of its own instead of in the database
MAX_STORE = 20_000_000_000 # all of those together, for every project
KEEP_FREE = 10_000_000_000 # what they leave free on the disk
AHEAD = 20_000_000         # saving more than this before a task starts happens in the background
TOO_BIG = "too big"
START_SIZE = 50_000_000    # bytes of a project's other files that are saved when a task starts, in case its agent adds one later
START_NOW = 5_000_000      # reading more than this, or more files than START_FILES, happens in the background
START_FILES = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS blobs(hash TEXT PRIMARY KEY, data BLOB);
CREATE TABLE IF NOT EXISTS saved(
  task_id INTEGER, path TEXT, before TEXT, after TEXT, undone TEXT, PRIMARY KEY(task_id, path));
CREATE TABLE IF NOT EXISTS at_start(task_id INTEGER, path TEXT, state TEXT, at REAL, PRIMARY KEY(task_id, path));
"""
# at_start: what the files outside an open task's own ones were like when it started. An agent may change one before it adds it.


class Undo:
    """Part of the Hub. A state is a content hash, None when the file doesn't exist, or TOO_BIG."""

    def _forget_old_saves(self):
        self.db.execute("DELETE FROM saved WHERE task_id IN (SELECT id FROM tasks WHERE done_at<?)", (time.time() - KEEP_DAYS * 86400,))
        self.db.execute("DELETE FROM at_start WHERE task_id NOT IN (SELECT id FROM tasks WHERE status NOT IN ('done','dropped','undone'))")
        self.db.execute("DELETE FROM blobs WHERE hash NOT IN (SELECT state FROM at_start WHERE state IS NOT NULL UNION "
                        "SELECT before FROM saved WHERE before IS NOT NULL UNION "
                        "SELECT after FROM saved WHERE after IS NOT NULL UNION SELECT undone FROM saved WHERE undone IS NOT NULL)")
        used = {r["h"] for r in self._all("SELECT before h FROM saved UNION SELECT after FROM saved UNION SELECT undone FROM saved UNION SELECT state FROM at_start")}
        self.stored = 0
        for name in os.listdir(self.store) if os.path.isdir(self.store) else ():
            full = os.path.join(self.store, name)
            if name in used:
                self.stored += os.path.getsize(full)
            else:
                os.remove(full)

    def _room(self, size):
        os.makedirs(self.store, exist_ok=True)
        return self.stored + size <= MAX_STORE and shutil.disk_usage(self.store).free - size > KEEP_FREE

    def _store_big(self, full, stamp):
        """Copy a big file into the store. Returns its hash, or TOO_BIG when there's no room for it."""
        if not self._room(stamp[0]):
            return TOO_BIG
        part = os.path.join(self.store, f"{threading.get_ident()}.part")
        value = files.hash_file(full, part)
        st = os.stat(full)
        if not value or (st.st_size, st.st_mtime_ns) != tuple(stamp):
            if os.path.exists(part):
                os.remove(part)
            return TOO_BIG                   # it can't be read, or it changed meanwhile
        os.replace(part, os.path.join(self.store, value))
        with self.lock:
            self.stored += stamp[0]
            self._remember_hash(full, stamp, value)
        return value

    def _is_kept(self, state):
        return os.path.exists(os.path.join(self.store, state)) or bool(self._one("SELECT 1 FROM blobs WHERE hash=?", state))

    def _saved_ahead(self, p, t):
        """May this task start? When its files are big they are saved first, in the background, so the app isn't held up."""
        if t["id"] in self.saving or not self._point_before(p, t):
            return False
        if t["id"] in self.ready:
            return True
        manifest, todo, size = self._walk(p), [], 0
        for path in files.in_scope(manifest, json.loads(t["files"])):
            full, stamp = os.path.join(p["folder"], *path.split("/")), manifest[path]
            known = self._known_hash(full, stamp)
            if not (known and self._is_kept(known)) and not files.outside(p["folder"], path):
                todo.append((full, stamp, path))
                size += stamp[0]
        if size <= AHEAD:
            return True
        self.saving.add(t["id"])
        threading.Thread(target=self._save_ahead, args=(p, t["id"], todo), daemon=True).start()
        self._bump()
        return False

    def _save_ahead(self, p, tid, todo):
        try:
            for full, stamp, path in todo:
                if stamp[0] > BIG:
                    try:
                        self._store_big(full, stamp)
                    except OSError:
                        pass                 # it has gone, or can't be saved: undoing the task says so
                else:
                    with self.lock:
                        self._keep(p["folder"], path)
                        self.db.commit()
        finally:
            with self.lock:
                self.saving.discard(tid)
                self.ready.add(tid)
                self.db.commit()
                self._bump()

    def _keep(self, folder, path, contents=True):
        """Save a file's contents as they are now and return its state. Without `contents`, a big file is only noted."""
        full = os.path.join(folder, *path.split("/"))
        if not os.path.lexists(full):
            return None
        try:
            if files.outside(folder, path):
                return TOO_BIG
            st = os.stat(full)
            stamp = (st.st_size, st.st_mtime_ns)
            key = self._known_hash(full, stamp)
            if key and self._is_kept(key):
                return key
            if stamp[0] > BIG:
                if contents:
                    return self._store_big(full, stamp)
                key = key or files.hash_file(full)
                if key:
                    self._remember_hash(full, stamp, key)
                return key or TOO_BIG
        except OSError:
            return TOO_BIG
        data = files.read_bytes(folder, path)
        if data is None:
            return TOO_BIG
        key = hashlib.sha256(data).hexdigest()
        self._remember_hash(full, stamp, key)
        if not self._one("SELECT 1 FROM blobs WHERE hash=?", key):
            self.db.execute("INSERT INTO blobs VALUES(?,?)", (key, zlib.compress(data, 1)))
        return key

    def _bytes(self, state):
        row = self._one("SELECT data FROM blobs WHERE hash=?", state)
        return zlib.decompress(row["data"]) if row else None

    def _old_text(self, state):
        data = self._bytes(state) if state and state != TOO_BIG else None
        return files.as_text(data) if data is not None else None

    def _diff(self, r):
        """The change to one row of `saved`, as text."""
        data = self._bytes(r["after"]) if r["after"] and r["after"] != TOO_BIG else None
        return files.diff_texts(r["path"], self._old_text(r["before"]), self._old_text(r["after"]), r["before"] is not None, r["after"] is not None,
                                skills.about(r["path"], data) if data is not None else "")

    def _save_start(self, p, t, manifest):
        """Note what the project's other files are like now. Not the big ones, nor those that usually hold keys."""
        mine, size, rows, todo, reading = set(files.in_scope(manifest, json.loads(t["files"]))), 0, [], [], 0
        kept = {r["hash"] for r in self._all("SELECT hash FROM blobs")}
        for path in sorted((x for x in manifest if x not in mine and not files.private(x)), key=lambda x: manifest[x][0]):
            stamp = manifest[path]
            size += stamp[0]
            if stamp[0] > BIG or size > START_SIZE:
                break
            known = self._known_hash(os.path.join(p["folder"], *path.split("/")), stamp)
            if known in kept:
                rows.append((t["id"], path, known, time.time()))
            else:
                todo.append(path)
                reading += stamp[0]
        self.db.executemany("INSERT OR IGNORE INTO at_start VALUES(?,?,?,?)", rows)
        if reading <= START_NOW and len(todo) <= START_FILES:
            self._save_some(p, t, manifest, todo)
        else:
            threading.Thread(target=self._save_rest, args=(p, t, manifest, todo), daemon=True).start()

    def _save_rest(self, p, t, manifest, todo):
        for i in range(0, len(todo), 20):          # a few at a time, so the app isn't held up
            with self.lock:
                now = self._one("SELECT started_at FROM tasks WHERE id=?", t["id"])
                if not now or not now["started_at"]:
                    return
                self._save_some(p, t, manifest, todo[i:i + 20])
                self.db.commit()

    def _save_some(self, p, t, manifest, paths):
        for path in paths:
            try:
                st = os.stat(os.path.join(p["folder"], *path.split("/")))
            except OSError:
                continue
            if [st.st_size, st.st_mtime_ns] != list(manifest[path]):
                continue                           # changed already, so this isn't how it was
            state = self._keep(p["folder"], path)
            if state != TOO_BIG:
                self.db.execute("INSERT OR IGNORE INTO at_start VALUES(?,?,?,?)", (t["id"], path, state, time.time()))

    def _add_file(self, p, t, scope):
        """The task may change these from now on. Its agent can have changed them already, so save them as they were before that."""
        base = json.loads(t["baseline"])
        for path in files.in_scope({**self._walk(p), **base}, [scope]):
            start = self._one("SELECT * FROM at_start WHERE task_id=? AND path=?", t["id"], path)
            other = self._one("SELECT s.after FROM saved s JOIN tasks o ON o.id=s.task_id WHERE o.project_id=? AND o.id<>? AND s.path=? "
                              "AND s.before IS NOT s.after AND o.status<>'undone' AND MAX(COALESCE(o.sent_at,0), COALESCE(o.done_at,0))>=? "
                              "ORDER BY MAX(COALESCE(o.sent_at,0), COALESCE(o.done_at,0)) DESC LIMIT 1",
                              p["id"], t["id"], path, start["at"] if start else t["started_at"] or 0)
            if path not in base and not other:
                continue                           # this task made it
            now = self._keep(p["folder"], path)
            if other or start:
                was = other["after"] if other else start["state"]
                if was not in (now, None) and not self._is_kept(was):
                    was = TOO_BIG
            else:                                  # without a copy from then, at least show that it changed
                was = now if self._same_file(p, path, base[path]) else TOO_BIG
            self.db.execute("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)", (t["id"], path, was, now, now))

    @staticmethod
    def _same_file(p, path, stamp):
        try:
            st = os.stat(os.path.join(p["folder"], *path.split("/")))
        except OSError:
            return False
        return [st.st_size, st.st_mtime_ns] == list(stamp)

    def _save_before(self, p, t, path):
        state = self._keep(p["folder"], path)
        self.db.execute("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)", (t["id"], path, state, state, state))

    def _save_after(self, p, t):
        """Note what the task's files look like now. Returns the ones it changed."""
        if t["recheck"]:                     # it was finished before, and that was noted then
            return [r["path"] for r in self._changed(t)]
        before, now, scope = json.loads(t["baseline"]), self._walk(p), json.loads(t["files"])
        paths = {f for f in files.compare(before, now) if any(files.matches(f, s) for s in scope)}
        paths -= {n for n in handover.NAMES if handover.ours(p["folder"], n)}
        paths |= {r["path"] for r in self._changed(t)}
        for path in paths:
            state = self._keep(p["folder"], path, contents=False)
            self.db.execute("INSERT INTO saved VALUES(?,?,NULL,?,?) ON CONFLICT(task_id,path) DO UPDATE SET after=excluded.after, "
                            "undone=excluded.undone", (t["id"], path, state, state))
        return sorted(paths)

    def _changed(self, t):
        return self._all("SELECT * FROM saved WHERE task_id=? AND before IS NOT after ORDER BY path", t["id"])

    def _in_use(self, p, t, paths):
        for o in self._all("SELECT * FROM tasks WHERE project_id=? AND id<>? AND status IN ('doing','testing','review','changes','stuck','refused')",
                           p["id"], t["id"]):
            hit = next((f for f in paths if any(files.matches(f, s) for s in json.loads(o["files"]))), None)
            if hit:
                raise Oops(f"Task {o['num']} is using {hit} right now. Wait until it is finished, or drop it first.")

    def _put(self, p, path, state):
        full = os.path.join(p["folder"], *path.split("/"))
        if files.outside(p["folder"], path):
            raise Oops(f"{path} now leads outside the project, so it was left alone.")
        try:
            if state is None:
                if os.path.lexists(full):
                    os.remove(full)
            else:
                os.makedirs(os.path.dirname(full), exist_ok=True)
                data, big, part = self._bytes(state), os.path.join(self.store, state), files.part_of(full, "undo")
                if data is None and not os.path.exists(big):
                    raise Oops(f"The saved copy of {path} is gone.")
                if data is None:
                    shutil.copyfile(big, part)
                else:
                    with open(part, "wb") as f:
                        f.write(data)
                os.replace(part, full)       # in one step, so a full disk leaves the file as it was
        except OSError as e:
            raise Oops(f"Could not write {path}: {e.strerror}. Close any program that is using it, then try again.")

    def _settle_baselines(self, p, paths):
        """So running tasks don't take these changes for their own."""
        now = self._walk(p)
        for o in self._all("SELECT id, baseline FROM tasks WHERE project_id=? AND baseline NOT IN ('','{}')", p["id"]):
            base = json.loads(o["baseline"])
            for path in paths:
                base.pop(path, None)
                if path in now:
                    base[path] = now[path]
            self._set("tasks", o["id"], baseline=json.dumps(base))
        for path in paths:
            if self._one("SELECT 1 FROM at_start s JOIN tasks o ON o.id=s.task_id WHERE o.project_id=? AND s.path=?", p["id"], path):
                self.db.execute("UPDATE at_start SET state=?, at=? WHERE path=? AND task_id IN (SELECT id FROM tasks WHERE project_id=?)",
                                (self._keep(p["folder"], path), time.time(), path, p["id"]))

    def _task_by_id(self, d):
        t = self._one("SELECT * FROM tasks WHERE id=?", d["id"])
        if not t:
            raise Oops("That task is gone.")
        return t, self._project(t["project_id"])

    def gui_undo(self, d):
        """Without a `mode`, stops to ask when some files were changed again later.
        "safe" leaves those alone, "all" puts them back too."""
        t, p = self._task_by_id(d)
        self._not_going(p)
        mode, owner = d.get("mode"), self._agent(t["owner_id"])
        if t["status"] not in ("done", "review", "stuck", "doing", "changes"):
            raise Oops("There is nothing to undo in this task now.")
        if t["status"] in ("doing", "changes") and owner and self._awake(owner) and not self.polling.get(owner["id"]):
            raise Oops(f"{owner['name']} is working on this. Wait until it is done, or press Stop all and wait for it to stop.")
        if t["status"] != "done":
            self._save_after(p, t)
        rows = self._changed(t)
        if not rows:
            raise Oops(f"No saved changes for this task. They are kept for {KEEP_DAYS} days.")
        self._in_use(p, t, [r["path"] for r in rows])
        ready, later, lost = [], [], []
        for r in rows:
            r["now"] = self._keep(p["folder"], r["path"])
            if r["now"] == r["before"] and r["now"] != TOO_BIG:
                continue
            if TOO_BIG in (r["before"], r["now"]):
                lost.append(r["path"])
            elif r["now"] == r["after"]:
                ready.append(r)
            else:
                later.append(r)
        if (later or lost) and mode not in ("safe", "all"):
            return {"later": [{"path": r["path"], "tasks": self._changed_later(t, r["path"])} for r in later], "lost": lost, "ready": len(ready)}
        chosen = ready + (later if mode == "all" else [])
        if not chosen and mode:
            raise Oops("That leaves no files to put back.")
        for r in chosen:
            self._put(p, r["path"], r["before"])
            self.db.execute("UPDATE saved SET undone=? WHERE task_id=? AND path=?", (r["now"], t["id"], r["path"]))
        kept = [r["path"] for r in later if mode != "all"] + lost
        for path in kept:          # not put back, so not part of a later "put the changes back" either
            self.db.execute("DELETE FROM saved WHERE task_id=? AND path=?", (t["id"], path))
        self._settle_baselines(p, [r["path"] for r in chosen])
        self._mark_undone(t)
        self._post(p["id"], self.human, f"{self.human} undid task {t['num']}: {t['title']}"
                   + (f"\nLeft as they are: {', '.join(kept)}" if kept else ""), kind="event")
        self._check_finished(p)
        return {}

    def _mark_undone(self, t):
        owner = self._agent(t["owner_id"])
        self._set("tasks", t["id"], status="undone", undone_at=time.time(), done_at=t["done_at"] or time.time(), checked=1,
                  pass_id=None, reviewer_id=None, baseline="{}", recheck="", early="")
        if owner:
            self._result(t, owner, undone=1)

    def _mark_done_again(self, t):
        """Returns whether it was approved before."""
        seen = self._one("SELECT 1 FROM reviews WHERE task_id=? AND verdict='approve'", t["id"])
        self._set("tasks", t["id"], status="done", undone_at=None, checked=int(bool(seen)))
        self.db.execute("UPDATE results SET undone=0 WHERE task_id=?", (t["id"],))
        return bool(seen)

    def _changed_later(self, t, path):
        return [r["num"] for r in self._all(
            "SELECT t.num FROM saved s JOIN tasks t ON t.id=s.task_id WHERE t.project_id=? AND t.id<>? AND s.path=? AND s.before IS NOT s.after "
            "AND t.status<>'undone' AND t.sent_at>=? ORDER BY t.num", t["project_id"], t["id"], path, t["sent_at"] or 0)]

    def gui_redo(self, d):
        """Put an undone task's changes back."""
        t, p = self._task_by_id(d)
        self._not_going(p)
        rows = self._changed(t)
        if t["status"] != "undone" or not rows:
            raise Oops("There are no changes to put back.")
        self._in_use(p, t, [r["path"] for r in rows])
        for r in rows:
            r["now"] = self._keep(p["folder"], r["path"])
            if r["now"] not in (r["before"], r["undone"]):
                raise Oops(f"{r['path']} has changed since you undid this, so nothing was put back.")
        for r in rows:
            if r["now"] != r["undone"]:
                self._put(p, r["path"], r["undone"])
        self._settle_baselines(p, [r["path"] for r in rows])
        seen = self._mark_done_again(t)
        self._post(p["id"], self.human, f"{self.human} put back the changes from task {t['num']}: {t['title']}", kind="event")
        if p["phase"] == "finished" and not seen:
            self._set("projects", p["id"], phase="building")
        self._check_finished(self._project(p["id"]))

    def gui_again(self, d):
        """Have an undone task done afresh."""
        t, p = self._task_by_id(d)
        if t["status"] != "undone":
            raise Oops("Undo the task first.")
        note = str(d.get("note", "")).strip()
        self.db.execute("DELETE FROM saved WHERE task_id=?", (t["id"],))
        self.db.execute("DELETE FROM at_start WHERE task_id=?", (t["id"],))
        self._set("tasks", t["id"], status="todo", undone_at=None, done_at=None, started_at=None, sent_at=None, rejections=0, diff="", summary="",
                  tests="", tests_ok=None, strays="[]", progress="", progress_at=None, check_now=1, fix_num=None, since="", reopened=0,
                  note="An earlier try was undone, so start afresh." + (f" {note}" if note else ""))
        self._set("projects", p["id"], phase="building")
        self._post(p["id"], self.human, f"{self.human} wants task {t['num']} done again: {t['title']}", kind="event")
