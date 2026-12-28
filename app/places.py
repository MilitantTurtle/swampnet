"""Where projects live: a new folder for each in one main folder, and projects whose folder holds other projects' folders."""
import os
import re

from . import files
from .files import Oops

RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)      # names that Windows keeps for itself


def folder_name(name):
    """A project's name as a folder name that works on every system."""
    out = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).split())[:60].strip(". ")
    return f"{out} project" if RESERVED.fullmatch(out) else out or "project"


def make(home, name):
    """A new, empty folder for a project in the main one. Never one that exists already. Returns its path."""
    home = os.path.abspath(os.path.expanduser(str(home).strip().strip('"')))
    if not os.path.isdir(home):
        raise Oops("The main projects folder does not exist. Create it first, or pick another.")
    base = os.path.join(home, folder_name(name))
    for n in range(1, 100):
        path = base if n == 1 else f"{base} {n}"
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            continue
        except OSError as e:
            raise Oops(f"The folder could not be made: {e.strerror or e}")
    raise Oops("There are too many folders with that name. Pick another name.")


def _whole(path):
    return os.path.normcase(os.path.realpath(path)).rstrip(os.sep) + os.sep


class Places:
    """Part of the Hub."""

    def _inner(self, p):
        """The folders of other projects inside this one's, and of Swampnet's own data, relative to it. What is in them is none
        of its business."""
        top, out = _whole(p["folder"]), []
        for x in self._all("SELECT folder FROM projects WHERE id<>?", p["id"]):
            full = _whole(x["folder"])
            if full != top and full.startswith(top):
                rel = os.path.relpath(os.path.realpath(x["folder"]), os.path.realpath(p["folder"])).replace(os.sep, "/")
                out.append(rel)
        out += [x.replace(os.sep, "/") for x in files.ours_in(p["folder"])]
        return sorted(set(out))

    def _walk(self, p, *args, **more):
        with self.lock:
            inner = self._inner(p)
        return files.walk(p["folder"], *args, without=inner, **more)

    def _of_another(self, p, path):
        """Is this path inside another project's folder, or Swampnet's own data?"""
        path = os.path.normcase(path).replace(os.sep, "/")
        return any(path == x or path.startswith(x + "/") for x in (os.path.normcase(i).replace(os.sep, "/") for i in self._inner(p)))

    def _where(self, a, p):
        text = (f"FOLDER: {a['folder'] or p['folder']}\nWork in that folder, even if your app was opened in another one. "
                "File names here are inside it. Don't create or change files anywhere else.")
        inner = [] if a["folder"] else self._inner(p)
        return text + (f"\nLeave these folders in it alone, they are not part of this project: {', '.join(inner)}" if inner else "")
