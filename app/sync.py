"""Agents on other computers.

Their client keeps a copy of the project. It may read the project's files, and write only the files of the task its
agent is doing. Files go over in pieces, so their size doesn't matter. Contents are compared by hash. Hashes are
remembered, so after the first time only files that changed are read again.

What usually stays behind can be shared too (`projects.share`). Links and the folders in SKIP_DIRS go one way only:
the other computer gets them, but nothing it does to them comes back.
"""
import base64
import hashlib
import json
import os
import threading
import time

from . import files
from .files import Oops
from .team import TEAM

PIECE = 3_000_000                # bytes of a file in one request
HASH_FOR = 20                    # seconds a client waits for that before it is asked to call again
SHARE = ("private", "links", "folders", "git")
SCHEMA = "CREATE TABLE IF NOT EXISTS hashes(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, hash TEXT);"


class Reading(threading.Thread):
    """Works out the hashes of a project's new files."""

    def __init__(self, hub, todo):
        super().__init__(daemon=True)
        self.hub, self.todo, self.got, self.left = hub, todo, {}, sum(stamp[0] for _, stamp in todo)

    def run(self):
        waiting, saved = [], time.monotonic()
        for full, stamp in self.todo:
            value = self.got[full] = files.hash_file(full)
            self.left -= stamp[0]
            if value:
                waiting.append((full, stamp, value))
            if time.monotonic() - saved > 5:
                self.save(waiting)
                waiting, saved = [], time.monotonic()
        self.save(waiting)

    def save(self, found):
        with self.hub.lock:
            for x in found:
                self.hub._remember_hash(*x)
            self.hub.db.commit()


class Sync:
    """Part of the Hub."""

    def _load_hashes(self):
        self.hashes = {r["path"]: (r["size"], r["mtime"], r["hash"]) for r in self._all("SELECT * FROM hashes")}
        self.receiving, self.reading, self.left_out = {}, {}, {}

    def _known_hash(self, full, stamp):
        h = self.hashes.get(full)
        return h[2] if h and h[:2] == tuple(stamp) else None

    def _remember_hash(self, full, stamp, value):
        self.hashes[full] = (*stamp, value)
        self.db.execute("INSERT OR REPLACE INTO hashes VALUES(?,?,?,?)", (full, *stamp, value))

    def sync_call(self, badge, cmd, args):
        if cmd == "files":
            return self._listing(badge, args)
        with self.lock:
            a = self._badge(badge)
            args = [x if isinstance(x, int) else str(x) for x in args]
            if a["project_id"] == TEAM:
                out = self._team_call(a, cmd, args)
            else:
                out = getattr(self, "_sync_" + cmd)(a, self._project(a["project_id"]), args)
            self.db.commit()
            return dict({"ok": True, "text": ""}, **out)

    def _busy_scope(self, a):
        t = self._one("SELECT files FROM tasks WHERE owner_id=? AND status IN ('doing','changes')", a["id"])
        return json.loads(t["files"]) if t else []

    def _sync_about(self, a, p, args):
        return {"project": p["name"], "name": a["name"], "folder": a["want_folder"] or ""}

    def _sync_moved(self, a, p, args):
        folder, command, machine = args
        self._set("agents", a["id"], folder=folder, command=command, machine=machine[:60])
        self._post(p["id"], a["name"], f"{a['name']} is set up on {machine[:60]}.", kind="event")
        self._bump()
        return {"text": self.start_message(self._agent(a["id"]))}

    def _listing(self, badge, args):
        """{path: [hash, size]} of what is shared. Reading gigabytes takes a while, so that happens in the background, and
        until it is done the client is told how much is left and asks again."""
        with self.lock:
            a = self._badge(badge)
            p = self._project(a["project_id"])
            share = self._share(p)
            if args[:1] != ["3"] and (args[:1] != ["2"] or share):
                raise Oops("Swampnet was updated. Run this agent's setup command again on this computer.")
            scope = self._busy_scope(a)
        end = time.monotonic() + HASH_FOR
        while True:
            skipped, links, inside, found, out, new = [], [], {}, {}, [], []
            followed = [] if "links" in share else None
            also = ({".git"} if "git" in share else set()) | (files.SKIP_DIRS - {".git", ".swampnet"} if "folders" in share else set())
            job = self.reading.get(p["id"])
            manifest = self._walk(p, skipped, links, also, followed)
            out += [x for x in links if x not in manifest and x not in (followed or ())]
            links = set(links)
            for path, stamp in manifest.items():
                top = path.rpartition("/")[0]
                if top not in inside:
                    inside[top] = not top or self._shared(p, top)
                if not inside[top] or files.private(path) and "private" not in share or path in links and not self._shared(p, path):
                    out.append(path)
                    continue
                full = os.path.join(p["folder"], *path.split("/"))
                value = self._known_hash(full, stamp)
                if not value and job and full in job.got:
                    value = job.got[full]            # it can't be read, or changes all the time
                    if not value:
                        out.append(path)
                        continue
                if value:
                    found[path] = [value, stamp[0]]
                else:
                    new.append((full, stamp))
            if not new:
                break
            with self.lock:
                job = self.reading.get(p["id"])
                if not job or not job.is_alive():
                    job = self.reading[p["id"]] = Reading(self, new)
                    job.start()
            job.join(max(0, end - time.monotonic()))
            if job.is_alive() or time.monotonic() > end:
                return {"ok": True, "text": "", "wait": max(0, job.left)}
        with self.lock:
            if job and not job.is_alive() and self.reading.get(p["id"]) is job:
                del self.reading[p["id"]]
            now = dict(files=sorted(out)[:30], more=max(0, len(out) - 30), folders=sorted(skipped)[:30])
            if self.left_out.get(p["id"]) != now:
                self.left_out[p["id"]] = now
                self._bump()
        return {"ok": True, "text": "", "files": found, "mine": [f for f in found if any(files.matches(f, s) for s in scope)],
                "busy": bool(scope), "skip": sorted(files.SKIP_DIRS)}

    def _share(self, p):
        return set((p["share"] or "").split())

    def _shared(self, p, path):
        """May other computers have this? A link is judged by where it leads, too."""
        share, real = self._share(p), ""
        if files.ours(os.path.join(p["folder"], *path.split("/"))):
            return False
        if files.linked(p["folder"], path):
            if "links" not in share:
                return False
            real = os.path.realpath(os.path.join(p["folder"], *path.split("/")))
            root = os.path.realpath(p["folder"]) + os.sep
            real = (real[len(root):] if real.startswith(root) else os.path.basename(real)).replace(os.sep, "/")
        for x in filter(None, (path, real)):
            dirs = files.SKIP_DIRS & set(x.split("/"))
            if (".swampnet" in dirs or ".git" in dirs and "git" not in share or dirs - {".git"} and "folders" not in share
                    or files.private(x) and "private" not in share):
                return False
        return True

    def _sync_getfile(self, a, p, args):
        """One piece of a file, from an offset on."""
        path, at = files.clean_scope(args[0]), int(args[1]) if args[1:] else 0
        if not self._shared(p, path) or self._of_another(p, path):
            raise Oops(f"{path} is not shared with other computers.")
        try:
            with open(os.path.join(p["folder"], *path.split("/")), "rb") as f:
                f.seek(max(0, at))
                data, more = f.read(PIECE), bool(f.read(1))
        except OSError:
            raise Oops(f"{path} has just gone. Run the same command again.")
        if more and not args[1:]:
            raise Oops("Swampnet was updated. Run this agent's setup command again on this computer.")
        return {"data": base64.b64encode(data).decode(), "more": more, "private": files.private(path)}

    def _may_put(self, a, p, path):
        try:
            path = files.clean_scope(path)
        except ValueError:
            return False
        return (not p["archived"] and p["id"] not in self.going and not self._of_another(p, path) and (not files.private(path) or "private" in self._share(p)) and not files.SKIP_DIRS & set(path.split("/"))
                and not files.outside(p["folder"], path) and not files.ours(os.path.join(p["folder"], *path.split("/"))) and not files.linked(p["folder"], path)
                and any(files.matches(path, s) for s in self._busy_scope(a)))

    def _sync_mayput(self, a, p, args):
        return {"paths": [x for x in args if self._may_put(a, p, x)]}

    def _writable(self, a, p, path):
        if not self._may_put(a, p, path):
            raise Oops(f"{path} is not one of your task's files.")
        return os.path.join(p["folder"], *path.split("/"))

    def _sync_putfile(self, a, p, args):
        """One piece of a file. The file in the project is replaced only once all of it is here and its hash is right."""
        path, data = args[0], base64.b64decode(args[1], validate=True)
        full = self._writable(a, p, path)
        at, more, want = (int(args[2]), bool(args[3]), args[4]) if len(args) > 4 else (0, False, "")
        key = (a["id"], path)
        part = files.part_of(full, a["badge"])
        if at == 0:
            self.receiving[key] = (0, hashlib.sha256())
        size, seen = self.receiving.get(key, (None, None))
        if size != at:
            raise Oops(f"Sending {path} was interrupted. Run the same command again.")
        try:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(part, "ab" if at else "wb") as f:
                f.write(data)
            seen.update(data)
            self.receiving[key] = (at + len(data), seen)
            if more:
                return {}
            del self.receiving[key]
            if want and seen.hexdigest() != want:
                os.remove(part)
                raise Oops(f"{path} changed while it was being sent. Run the same command again.")
            os.replace(part, full)
            st = os.stat(full)
            self._remember_hash(full, (st.st_size, st.st_mtime_ns), seen.hexdigest())
        except OSError as e:
            raise Oops(f"Could not write {path}: {e.strerror}.")
        return {}

    def _sync_dropfile(self, a, p, args):
        full = self._writable(a, p, args[0])
        if os.path.isfile(full):
            os.remove(full)
        return {}
