"""Puts a downloaded version in place of the one that is installed, and takes it back if it doesn't start.

updates.py downloads and checks the new version, and writes down what has to change. Then Swampnet closes, and a copy of
this file does the work, because a program can't replace itself safely. Nothing else of Swampnet's is used here.

All of it is in Data/update:
  new/           the downloaded version
  plan.json      what to do
  before-0.35.0/ the files that were replaced or removed, and the database and settings as they were
  journal.json   there from the first change until the new version has started. If it is still there when Swampnet starts,
                 the update was cut off, for example by a power cut, and `recover` goes back to the version from before
  result.json    how it went, for the page
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request

FLAG = "SWAMPNET_UPDATING"                   # set for a start that belongs to an update
START_SECS = 90                              # how long the new version may take to answer
CLOSE_SECS = 60                              # and the old one to close
RETRY_SECS = 10                              # a virus scanner can hold a file for a moment
DATABASE = "swampnet.db"


def place(root):
    return os.path.join(root, "Data", "update")


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _settle(f):
    f.flush()
    os.fsync(f.fileno())


def save(path, data):
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        _settle(f)
    _patiently(os.replace, path + ".part", path)


def _patiently(do, *args):
    end = time.monotonic() + RETRY_SECS
    while True:
        try:
            return do(*args)
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.2)


def put(source, to, keep_time=False):
    """The whole file or nothing: it is copied beside the old one first. An old file's permissions stay."""
    os.makedirs(os.path.dirname(to), exist_ok=True)
    part = to + ".swampnet-part"
    with open(source, "rb") as a, open(part, "wb") as b:
        shutil.copyfileobj(a, b)
        _settle(b)
    shutil.copymode(to if os.path.isfile(to) and not keep_time else source, part)
    if keep_time:                            # also so that Python doesn't mistake a compiled copy of the other version for this one
        shutil.copystat(source, part)
    _patiently(os.replace, part, to)


def remove(path):
    try:
        _patiently(os.remove, path)
    except FileNotFoundError:
        pass


def tidy(root, path):
    """Remove the folders that are empty now that this file is gone."""
    folder = os.path.dirname(path)
    while folder:
        shutil.rmtree(os.path.join(root, folder, "__pycache__"), ignore_errors=True) if _only_cache(os.path.join(root, folder)) else None
        try:
            os.rmdir(os.path.join(root, folder))
        except OSError:
            return
        folder = os.path.dirname(folder)


def _only_cache(folder):
    try:
        return os.listdir(folder) == ["__pycache__"]
    except OSError:
        return False


def lock(folder):
    """Only one program at a time may change the files. The system lets go of it when that program ends, however it ends."""
    f = open(os.path.join(folder, "lock"), "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def git(plan, *args):
    r = subprocess.run([plan["git"]["program"], "-C", plan["root"], *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise OSError("Git said: " + (r.stderr.strip() or r.stdout.strip() or "it failed")[-400:])
    return r.stdout.strip()


def keep(plan, before):
    """Copy everything that is about to change."""
    shutil.rmtree(before, ignore_errors=True)
    had = [p for p in plan["copy"] + plan["remove"] if os.path.isfile(os.path.join(plan["root"], p))]
    for p in had:
        put(os.path.join(plan["root"], p), os.path.join(before, "files", p), keep_time=True)
    data = os.path.join(before, "data")
    os.makedirs(data, exist_ok=True)
    if os.path.exists(os.path.join(plan["data"], DATABASE)):
        a, b = sqlite3.connect(os.path.join(plan["data"], DATABASE)), sqlite3.connect(os.path.join(data, DATABASE))
        try:
            a.backup(b)
        finally:
            a.close()
            b.close()
    if os.path.exists(os.path.join(plan["data"], "settings.json")):
        put(os.path.join(plan["data"], "settings.json"), os.path.join(data, "settings.json"), keep_time=True)
    return had


def change(plan, new):
    if plan["git"]:
        git(plan, "merge", "--ff-only", "-q", plan["git"]["to"])
        return
    for p in plan["copy"]:
        put(os.path.join(new, p), os.path.join(plan["root"], p))
    for p in plan["remove"]:
        remove(os.path.join(plan["root"], p))
        tidy(plan["root"], p)


def restore(journal):
    """Back to how it was. Can be done again when it was cut off itself."""
    plan, before = journal["plan"], journal["before"]
    for p in plan["copy"] + plan["remove"]:
        if p in journal["had"]:
            put(os.path.join(before, "files", p), os.path.join(plan["root"], p), keep_time=True)
        else:
            remove(os.path.join(plan["root"], p))
            tidy(plan["root"], p)
    if plan["git"] and git(plan, "rev-parse", "HEAD") != plan["git"]["from"]:
        git(plan, "reset", "-q", "--mixed", plan["git"]["from"])      # the files are back already, this is Git's own record
    if journal["state"] != "copying":        # the new version may have changed the database before it failed
        kept, there = os.path.join(before, "data"), os.path.join(plan["data"], DATABASE)
        if os.path.exists(os.path.join(kept, DATABASE)):
            remove(there + "-wal")
            remove(there + "-shm")
            put(os.path.join(kept, DATABASE), there, keep_time=True)
        if os.path.exists(os.path.join(kept, "settings.json")):
            put(os.path.join(kept, "settings.json"), os.path.join(plan["data"], "settings.json"), keep_time=True)


def finish(folder, plan, text=""):
    """Write down how it went. Without a text it went well."""
    save(os.path.join(folder, "result.json"), {"ok": not text, "from": plan["from"], "to": plan["to"], "text": text, "at": time.time()})
    remove(os.path.join(folder, "journal.json"))
    shutil.rmtree(os.path.join(folder, "new"), ignore_errors=True)


def start_server(root, args, **env):
    """Start Swampnet on its own, so that it goes on when this program ends."""
    how = {"cwd": root, "close_fds": True, "env": dict(os.environ, **env)}
    if os.name != "nt":
        how["start_new_session"] = True
    elif os.path.basename(sys.executable).lower() == "pythonw.exe":
        how["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        how["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NEW_CONSOLE
    return subprocess.Popen([sys.executable, "-m", "app.server", *args], **how)


def answers(port):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/ping", timeout=2) as r:
            return json.load(r).get("app") == "swampnet"
    except (OSError, ValueError, AttributeError):
        return False


def comes_up(proc, port, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and proc.poll() is None:
        if answers(port):
            return True
        time.sleep(0.3)
    return False


def stop(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait(20)


def settled(root):
    """Asked by a Swampnet that answers, so there is nothing to go back from any more. False while the update's own
    program is still busy. If that one was cut off, this finishes what it would have done."""
    folder = place(root)
    journal = load(os.path.join(folder, "journal.json"))
    if not journal:
        return True
    held = lock(folder)
    if not held:
        return False
    try:
        if os.path.exists(os.path.join(folder, "journal.json")):
            finish(folder, journal["plan"])
        return True
    finally:
        held.close()


def recover(root):
    """At each start, before the rest of Swampnet is loaded, since its files may be a mix of two versions."""
    ours = os.environ.pop(FLAG, None)
    folder = place(root)
    path = os.path.join(folder, "journal.json")
    if ours or not os.path.exists(path):
        return
    held = lock(folder)
    if not held:
        sys.exit("Swampnet is being updated right now. It opens by itself in a moment.")
    try:
        journal = load(path)
        if not journal:
            return
        if journal["state"] == "starting":   # all its files are there, but it was cut off before it answered: one more try
            return save(path, dict(journal, state="tried"))
        print("The last update was cut off. Going back to the version from before...", flush=True)
        restore(journal)
        finish(folder, journal["plan"], "The update was cut off before it was done, so Swampnet went back to the version you had.")
    except (OSError, sqlite3.Error, subprocess.SubprocessError) as e:
        sys.exit(f"An update was cut off, and going back didn't work yet: {e}\nStart Swampnet again. The files from before are in {journal['before']}")
    finally:
        held.close()


def closed(seconds):
    """Wait for the old Swampnet to end. It holds the other end of our input, and so does nobody else."""
    t = threading.Thread(target=sys.stdin.buffer.read, daemon=True)
    t.start()
    t.join(seconds)
    return not t.is_alive()


def run(folder):
    plan, held = load(os.path.join(folder, "plan.json")), lock(folder)
    if held:
        try:
            if plan:
                _run(folder, plan)
        finally:
            held.close()


def _run(folder, plan):
    path = os.path.join(folder, "journal.json")
    again = lambda: start_server(plan["root"], plan["args"], **{FLAG: "1"})       # noqa: E731
    if not closed(CLOSE_SECS):
        finish(folder, plan, "Swampnet didn't close in time. Nothing was changed.")
        return again()
    before = os.path.join(folder, "before-" + plan["from"])
    journal, proc, why = None, None, ""
    try:
        had = keep(plan, before)
        journal = {"state": "copying", "plan": plan, "before": before, "had": had}
        save(path, journal)
        change(plan, os.path.join(folder, "new"))
        journal["state"] = "starting"
        save(path, journal)
        proc = again()
        if not comes_up(proc, plan["port"], START_SECS):
            why = "The new version didn't start, so Swampnet went back to the version you had."
    except Exception as e:                   # whatever it is, the old version has to come back
        why = f"The update didn't work, so Swampnet went back to the version you had. {e}"
    if why:
        if proc:
            stop(proc)
        if journal:
            try:
                restore(journal)
            except Exception as e:           # the journal stays, so the next start tries again
                return print(f"Going back didn't work: {e}", flush=True)
        finish(folder, plan, why)
        return again()
    finish(folder, plan)
    for name in os.listdir(folder):          # one way back is enough
        if name.startswith("before-") and os.path.join(folder, name) != before:
            shutil.rmtree(os.path.join(folder, name), ignore_errors=True)


if __name__ == "__main__":
    run(os.path.dirname(os.path.abspath(__file__)))
