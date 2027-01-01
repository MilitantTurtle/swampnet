"""Renaming, archiving and deleting projects.

A project's files are only ever moved to the Recycle Bin, never deleted for good. Copies on other computers are left alone.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time

from .files import Oops
from .team import TEAM

LOOK_FOR = 15                    # seconds spent on adding up a folder's size
PERSONAL = {"desktop", "documents", "downloads", "pictures", "music", "videos", "onedrive", "appdata"}


def same_or_in(path, folder):
    path, folder = (os.path.normcase(os.path.realpath(x)).rstrip(os.sep) + os.sep for x in (path, folder))
    return path.startswith(folder)


def why_not(folder, others, ours, made=False):
    """Why this folder must not be thrown away, or "". `others` are the projects' (name, folder), `ours` Swampnet's own.
    `made`: Swampnet made it for this project, so a project around it doesn't use it."""
    home = os.path.expanduser("~")
    if os.path.normcase(os.path.realpath(folder)) != os.path.normcase(os.path.abspath(folder)):
        return "It is a link, or inside one."
    if os.path.dirname(folder) == folder or os.path.ismount(folder):
        return "It is a whole drive."
    if same_or_in(home, folder) or os.path.basename(folder).lower() in PERSONAL and same_or_in(os.path.dirname(folder), home):
        return "It is one of your personal folders."
    if any(same_or_in(x, folder) or same_or_in(folder, x) for x in ours):
        return "Swampnet itself is in it."
    name = next((n for n, f in others if same_or_in(f, folder) or same_or_in(folder, f) and not made), None)
    return f"The project {name} uses it too." if name else ""


def size_of(folder):
    """(files, bytes, whether that is all of them), with everything that would go."""
    count, size, todo, end = 0, 0, [folder], time.monotonic() + LOOK_FOR
    while todo:
        if time.monotonic() > end:
            return count, size, False
        try:
            with os.scandir(todo.pop()) as entries:
                for e in entries:
                    try:
                        if e.is_dir(follow_symlinks=False) and not getattr(e, "is_junction", bool)():
                            todo.append(e.path)
                        else:
                            count, size = count + 1, size + e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return count, size, True


def recycle(folder):
    """Move a folder to the Recycle Bin, or raise. Windows itself asks first when the folder is too big for the bin."""
    if sys.platform == "win32":
        problem = _windows_recycle(folder)
    elif shutil.which("gio"):
        r = subprocess.run(["gio", "trash", "--", folder], capture_output=True, text=True)
        problem = r.returncode and (r.stderr.strip() or "it was refused")
    else:
        problem = "there is no trash here that Swampnet can use"
    if problem or os.path.lexists(folder):
        raise Oops(f"The folder could not be moved to the Recycle Bin: {problem or 'part of it is still there'}. "
                   "Close programs that use it and try again, or delete the project without its files.")


def _windows_recycle(folder):
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _pack_ = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 1
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    names = ctypes.create_unicode_buffer(folder + "\0")          # a list, so it ends with two zeros
    # Delete with undo, without asking, except (0x4000) when it would be gone for good.
    op = Operation(None, 3, ctypes.addressof(names), None, 0x40 | 0x10 | 0x4000, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return "you stopped it" if op.fAnyOperationsAborted else f"Windows gave error {code}" if code else ""


class Projects:
    """Part of the Hub."""

    def gui_rename_project(self, d):
        name = str(d["name"]).strip()
        if not name:
            raise Oops("Give the project a name.")
        self._set("projects", self._project(d["project"])["id"], name=name)

    def gui_archive_project(self, d):
        """Out of the list, with nobody working on it. Restored, it stays stopped until the owner resumes it."""
        p, on = self._project(d["project"]), bool(d["on"])
        if on != bool(p["archived"]):
            self._set("projects", p["id"], archived=int(on), paused=1)
            self._post(p["id"], self.human, "Archived the project." if on else "Restored the project.", kind="event")

    def about_project(self, pid, ours):
        """What the owner should know before deleting it."""
        with self.lock:
            p = self._project(pid)
            others = [(x["name"], x["folder"]) for x in self._all("SELECT name, folder FROM projects WHERE id<>?", p["id"])]
            copies = [dict(name=a["name"], machine=a["machine"], folder=a["folder"]) for a in self._agents(p["id"]) if a["machine"] and a["folder"]]
        out = dict(id=p["id"], name=p["name"], folder=p["folder"], copies=copies, there=os.path.isdir(p["folder"]), refuse="")
        if out["there"]:
            out["refuse"] = why_not(p["folder"], others, ours, bool(p["made"]))
            if not out["refuse"]:
                out["files"], out["size"], out["all"] = size_of(p["folder"])
        return out

    def agents_of(self, pid):
        with self.lock:
            return self._agents(pid)

    def still_working(self, pid):
        with self.lock:
            return [a["name"] for a in self._agents(pid) if self._awake(a)]

    def forget_project(self, pid):
        """Take a project out of Swampnet. How its models did still counts on the scoreboard."""
        with self.lock:
            p = self._project(pid)
            self._not_going(p)
            for t in self._all("SELECT id FROM tasks WHERE project_id=?", p["id"]):
                self.ready.discard(t["id"])
                for table in ("saved", "at_start"):
                    self.db.execute(f"DELETE FROM {table} WHERE task_id=?", (t["id"],))
                low = self._one("SELECT MIN(0, (SELECT COALESCE(MIN(task_id),0) FROM results), (SELECT COALESCE(MIN(task_id),0) FROM reviews)) m")["m"]
                for table in ("results", "reviews"):         # a later task may get the same number
                    self.db.execute(f"UPDATE {table} SET task_id=? WHERE task_id=?", (low - 1, t["id"]))
            self.db.execute("UPDATE reviews SET project_id=?, notes='' WHERE project_id=?", (TEAM, p["id"]))
            self.db.execute("DELETE FROM mail WHERE agent_id IN (SELECT id FROM agents WHERE project_id=?)", (p["id"],))
            for table in ("messages", "answers", "questions", "passes", "followups", "notes", "tasks", "agents"):
                self.db.execute(f"DELETE FROM {table} WHERE project_id=?", (p["id"],))
            self._forget_points(p)
            self.db.execute("DELETE FROM projects WHERE id=?", (p["id"],))
            self.left_out.pop(p["id"], None)
            if not self.saving and not self.ready:           # else that waits for the next start
                self._forget_old_saves()
            self.db.commit()
            self._bump()
