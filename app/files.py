"""Working out who may touch which files, and what actually changed."""
import difflib
import fnmatch
import hashlib
import os
import re

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next",
             ".idea", ".vs", ".gradle", "target", ".pytest_cache", ".mypy_cache", ".swampnet"}
MAX_TEXT = 1_000_000
OURS = []         # the folders with Swampnet's own data, which are never part of a project; real paths, set by the server


class Oops(Exception):
    """A mistake worth explaining to whoever made it."""


def clean_scope(entry):
    """Normalise one scope entry to a forward-slash path relative to the project."""
    s = str(entry).strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    if not s or s.startswith("/") or re.match(r"^[A-Za-z]:", s) or ".." in s.split("/"):
        raise ValueError(f'"{entry}" must be a path inside the project folder, like src/app.py or src/**')
    if s.endswith("/"):
        s += "**"
    return s


def _is_glob(s):
    return any(c in s for c in "*?[")


def matches(path, scope):
    p, s = path.lower(), scope.lower()
    if s in ("**", "*", "**/*"):
        return s != "*" or "/" not in p
    if s.endswith("/**"):
        base = s[:-3]
        if not _is_glob(base):
            return p == base or p.startswith(base + "/")
    if _is_glob(s):
        if "/" in p and "/" not in s:      # *.md means top level only
            return False
        return fnmatch.fnmatchcase(p, s) or fnmatch.fnmatchcase(p, s.replace("**/", ""))
    return p == s or p.startswith(s + "/")  # a plain folder name covers what is in it


def _prefix(s):
    return re.split(r"[*?\[]", s, maxsplit=1)[0]


def _ext(s):
    m = re.search(r"\*(\.[a-z0-9]+)$", s) or re.search(r"[^/*?\[\]](\.[a-z0-9]+)$", s)
    return m.group(1) if m else None


def overlap(a, b):
    """True if two scope entries could cover the same file. Errs towards True."""
    a, b = a.lower(), b.lower()
    ga, gb = _is_glob(a), _is_glob(b)
    if not ga and not gb:
        return a == b or a.startswith(b + "/") or b.startswith(a + "/")
    if not ga and matches(a, b) or not gb and matches(b, a):
        return True
    ea, eb = _ext(a), _ext(b)
    if ea and eb and ea != eb:
        return False
    pa, pb = _prefix(a), _prefix(b)
    for x, other in ((a, pb), (b, pa)):     # a bare *.md only covers the top folder
        if _is_glob(x) and "/" not in x and "**" not in x and "/" in other:
            return False
    if not ga:
        return pb.startswith(a + "/")
    if not gb:
        return pa.startswith(b + "/")
    return pa.startswith(pb) or pb.startswith(pa)


def scopes_overlap(xs, ys):
    return any(overlap(x, y) for x in xs for y in ys)


def hash_file(full, copy_to=None):
    """The file's hash, read in pieces. With `copy_to` it is copied on the way. None when that fails."""
    h = hashlib.sha256()
    try:
        with open(full, "rb") as f, open(copy_to or os.devnull, "wb") as out:
            while True:
                piece = f.read(4 << 20)
                if not piece:
                    return h.hexdigest()
                h.update(piece)
                if copy_to:
                    out.write(piece)
    except OSError:
        return None


def part_of(full, badge):
    """Where a file is put together before it takes the real one's place. In the same folder, so that is one step."""
    return os.path.join(os.path.dirname(full), f".swampnet-{badge[-12:]}-{os.path.basename(full)[-80:]}.part")


def real(path):
    return os.path.normcase(os.path.realpath(path)).rstrip(os.sep)


def ours(path):
    """Is this one of Swampnet's own data folders, or in one? Links are followed."""
    full = real(path) + os.sep
    return any(full.startswith(os.path.normcase(x) + os.sep) for x in OURS)


def ours_in(folder):
    """Swampnet's own data folders inside this one, relative to it."""
    top = real(folder) + os.sep
    return [os.path.relpath(x, os.path.realpath(folder)) for x in OURS if os.path.normcase(x).startswith(top)]


def linked(folder, path):
    """True when a link stands anywhere on the way to this path."""
    straight = os.path.join(os.path.realpath(folder), *path.split("/"))
    return os.path.normcase(os.path.realpath(straight)) != os.path.normcase(straight)


def walk(folder, skipped=None, links=None, also=(), followed=None, without=(), missed=None):
    """{relative path: [size, mtime_ns]} for the files in a project. All of them, however many there are.
    Folders that never count are added to `skipped`, and links to `links`.
    `also` names such folders to go into anyway. Given a list `followed`, linked folders are gone into and noted there.
    `without`: folders, relative to this one, that belong to other projects.
    Folders that can't be read are added to `missed`."""
    without = {os.path.normcase(x) for x in [*without, *ours_in(folder)]}
    found, todo, skip = {}, [(folder, "")], SKIP_DIRS - set(also)
    top, seen = os.path.realpath(folder), set()

    def enter(e, rel):
        """Each linked folder once, and never one that holds the project itself, so this always ends."""
        there = os.path.realpath(e.path)
        if there not in seen and not (top + os.sep).startswith(there.rstrip(os.sep) + os.sep) and not SKIP_DIRS & {e.name, os.path.basename(there)} and not ours(there):
            seen.add(there)
            without.update(os.path.normcase(f"{rel}{e.name}/{x}") for x in ours_in(there))
            followed.append(rel + e.name)
            todo.append((e.path, f"{rel}{e.name}/"))

    while todo:
        full, rel = todo.pop()
        try:
            with os.scandir(full) as entries:
                for e in entries:
                    try:
                        if without and os.path.normcase(rel + e.name) in without:
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if getattr(e, "is_junction", bool)():
                                if links is not None:
                                    links.append(rel + e.name)
                                if followed is not None:
                                    enter(e, rel)
                            elif e.name not in skip:
                                todo.append((e.path, f"{rel}{e.name}/"))
                            elif skipped is not None:
                                skipped.append(rel + e.name)
                            continue
                        if links is not None and e.is_symlink():
                            links.append(rel + e.name)
                        if e.is_dir():
                            if followed is not None:
                                enter(e, rel)
                        elif not (e.name.startswith(".swampnet-") and e.name.endswith(".part")):
                            st = e.stat()        # on Windows this comes with the listing, so it is quick
                            found[rel + e.name] = [st.st_size, st.st_mtime_ns]
                    except OSError:
                        continue
        except OSError:
            if missed is not None:
                missed.append(rel.rstrip("/"))
            continue
    return found


def as_text(raw):
    """Contents as text, or None when binary or very large."""
    if len(raw) > MAX_TEXT or b"\0" in raw:
        return None
    return raw.decode("utf-8", "replace").replace("\r\n", "\n")


def in_scope(manifest, scopes):
    return [p for p in manifest if any(matches(p, s) for s in scopes)]


def compare(before, after):
    """Paths added, removed or modified between two manifests."""
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))


def diff_texts(path, old, new, was, now, about=""):
    """Unified diff for one file. `was` and `now` say whether it existed; its text is None when it can't be shown.
    `about`: what is known of a file like that, such as the size of a picture."""
    if was and old is None or now and new is None:
        return f"--- {path}\n({'binary or very large file' if not about else about}{', deleted' if not now else ', new' if not was else ' changed' if not about else ', changed'})\n"
    a, b = (old or "").splitlines(), (new or "").splitlines()
    if a == b and was and now:
        return ""
    lines = difflib.unified_diff(a, b, "a/" + path if was else "/dev/null", "b/" + path if now else "/dev/null", lineterm="")
    return "\n".join(lines) + "\n"


def private(path):
    """Files that usually hold passwords or keys, which stay on this computer."""
    name = path.rsplit("/", 1)[-1].lower()
    return name.startswith(".env") or name.endswith((".pem", ".key", ".pfx", ".p12")) or name.startswith("id_rsa") or name.startswith("id_ed25519")


def outside(folder, path):
    """True when a link would lead out of the project."""
    full = os.path.join(folder, *path.split("/"))
    root = os.path.realpath(folder)
    return os.path.islink(full) or not os.path.realpath(full).startswith(root.rstrip(os.sep) + os.sep)


def read_bytes(folder, path):
    try:
        with open(os.path.join(folder, *path.split("/")), "rb") as f:
            return f.read()
    except OSError:
        return None
