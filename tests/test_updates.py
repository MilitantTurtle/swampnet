"""Updating Swampnet, on throwaway copies of it. GitHub is played by a folder, so nothing goes over the internet."""
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import swap, updates  # noqa: E402
from app.files import Oops  # noqa: E402
from app.version import VERSION  # noqa: E402

NEW, SHA, OLD_SHA = "999.0.0", "a" * 40, "b" * 40
# Swampnet as it always starts, except that what it asks GitHub for comes from a folder
START = """import json, os, sys
sys.path.insert(0, os.getcwd())
sys.argv[0] = "server"
from app import server, updates
answers = os.environ["FAKE_GITHUB"]
def fetch(url, limit=0):
    with open(os.path.join(answers, url.split("/", 3)[3].replace("/", "_").split("?")[0]), "rb") as f:
        return f.read()
updates.fetch = fetch
updates.GIT = os.environ.get("FAKE_GIT", "")
server.main()
"""


def read(*path):
    with open(os.path.join(*path), "rb") as f:
        return f.read()


def write(data, *path):
    os.makedirs(os.path.dirname(os.path.join(*path)), exist_ok=True)
    with open(os.path.join(*path), "wb") as f:
        f.write(data)


def released():
    """The files of this version, without the pictures."""
    out = {}
    for top in ("app", "tests"):
        for folder, dirs, names in os.walk(os.path.join(ROOT, top)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for n in names:
                out[os.path.relpath(os.path.join(folder, n), ROOT).replace(os.sep, "/")] = read(folder, n)
    for n in ("README.md", "Swampnet.bat", "swampnet.sh", ".gitignore"):
        out[n] = read(ROOT, n)
    return out


def newer(files, **more):
    """The next version: one file is new, one is gone, and the version is another."""
    out = dict(files, **{"app/brand_new.py": b"X = 1\n", "CHANGELOG.md": b"# New\n\n## 999.0.0\n\n- <b>Frogs</b>\n\n## 0.1.0\n\n- Old\n"})
    out["app/version.py"] = out["app/version.py"].replace(VERSION.encode(), NEW.encode())
    del out["tests/test_who.py"]
    out.update(more)
    return out


def zipped(files):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("swampnet-x/", "")
        for path, data in files.items():
            z.writestr("swampnet-x/" + path, data)
    return f.getvalue()


def tree(files):
    return json.dumps({"truncated": False, "tree": [{"path": "app", "type": "tree", "mode": "040000", "sha": "c" * 40}] + [
        {"path": p, "type": "blob", "mode": "100755" if p.endswith(".sh") else "100644", "sha": updates.blob(d), "size": len(d)} for p, d in files.items()]}).encode()


def git(folder, *args):
    return subprocess.run(["git", "-C", folder, "-c", "user.name=Sam", "-c", "user.email=sam@example.com", "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class Copy(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.web = os.path.join(self.tmp, "my swampnet"), os.path.join(self.tmp, "github")
        self.old = released()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.env = {k: v for k, v in os.environ.items() if k not in ("SWAMPNET_HOME", swap.FLAG)}
        self.env.update(HOME=self.tmp, USERPROFILE=self.tmp, FAKE_GITHUB=self.web, SWAMPNET_PATH_ONLY="1", PYTHONUNBUFFERED="1")
        for path, data in self.old.items():
            write(data, self.root, *path.split("/"))

    def github(self, files, sha=SHA, old_sha=OLD_SHA, spoil=lambda z: z):
        base = os.path.join(self.web, "repos_MilitantTurtle_swampnet_")
        write(json.dumps([{"name": n, "commit": {"sha": s}} for n, s in (("v" + VERSION, old_sha), ("v" + NEW, sha), ("v9999", sha))]).encode(), base + "tags")
        write(tree(files), base + "git_trees_" + sha)
        write(tree(self.old), base + "git_trees_" + old_sha)
        write(spoil(zipped(files)), self.web, f"MilitantTurtle_swampnet_zip_{sha}")
        write(files.get("CHANGELOG.md", b""), self.web, f"MilitantTurtle_swampnet_{sha}_CHANGELOG.md")

    def start(self, *how):
        # a window of its own on Windows would only get in the way
        self.proc = subprocess.Popen([sys.executable, *(how or ("-c", START)), "--port", str(self.port), "--no-window"], cwd=self.root, env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(self.end, self.proc)
        return self.proc

    def end(self, proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(10)
        proc.stdout.close()

    def quit(self):
        """End whichever Swampnet answers now."""
        try:
            self.do("quit")
        except (OSError, http.client.HTTPException):
            pass                             # it was gone before it had answered
        self.wait(lambda: not swap.answers(self.port))
        time.sleep(0.5)

    def get(self, path):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers={"X-Swampnet-Key": self.key})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=30) as a:
            return a.read().decode()

    def do(self, action, **more):
        self.key = ""
        self.key = self.get("/").split('swampnet-key" content="')[1].split('"')[0]
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/do", json.dumps(dict(more, action=action)).encode(),
                                   {"X-Swampnet-Key": self.key, "Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=60) as a:
            return json.load(a)

    def update(self):
        try:
            self.key = ""
            self.key = self.get("/").split('swampnet-key" content="')[1].split('"')[0]
            return json.loads(self.get("/api/state"))["update"]
        except (OSError, IndexError):
            return {}

    def wait(self, for_what, seconds=90):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            out = for_what()
            if out:
                return out
            time.sleep(0.2)
        self.fail("It took too long. " + str(self.update()))

    def go(self):
        """Press the buttons. Returns how it went, as the page of the next Swampnet tells it."""
        self.start()
        self.wait(lambda: swap.answers(self.port))
        self.do("set_option", name="any_command", on=True)           # something of the owner's
        self.assertEqual(self.update()["version"], VERSION)
        self.do("update_check")
        self.do("update_start")
        return self.wait(lambda: self.update().get("result"))

    def files(self):
        return {p: read(self.root, *p.split("/")) for p in self.old if os.path.exists(os.path.join(self.root, *p.split("/")))}

    def settings(self):
        return json.loads(read(self.root, "Data", "settings.json"))


class WholeUpdate(Copy):
    def test_new_version_comes_and_data_stays(self):
        self.github(newer(self.old))
        write(b"mine", self.root, "my notes.txt")
        result = self.go()
        self.assertTrue(result["ok"], result)
        now = self.update()
        self.assertEqual((now["version"], now["new"], now["step"]), (NEW, None, ""))
        self.assertTrue(self.settings()["any_command"])
        self.assertEqual(read(self.root, "my notes.txt"), b"mine")
        self.assertTrue(os.path.exists(os.path.join(self.root, "app", "brand_new.py")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "tests", "test_who.py")))
        kept = os.path.join(self.root, "Data", "update", "before-" + VERSION)
        self.assertEqual(read(kept, "files", "app", "version.py"), self.old["app/version.py"])
        self.assertTrue(os.path.exists(os.path.join(kept, "data", "swampnet.db")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "Data", "update", "new")))
        self.do("update_seen")
        self.assertIsNone(self.update()["result"])
        self.quit()

    def test_one_that_fails_after_all_is_taken_back(self):
        # it starts where it is tried out, and not where it's installed, after it has already changed the database
        breaks = (b"import os, sqlite3, sys\nif os.path.basename(os.getcwd()) != 'new':\n    db = sqlite3.connect(os.path.join('Data', 'swampnet.db'))\n"
                  b"    db.execute('CREATE TABLE spoiled(x)')\n    db.commit()\n    sys.exit('no')\n")
        self.github(newer(self.old, **{"app/server.py": breaks + self.old["app/server.py"]}))
        result = self.go()
        self.assertFalse(result["ok"])
        self.assertIn("didn't start", result["text"])
        self.assertEqual(self.update()["version"], VERSION)
        self.assertEqual(self.files(), self.old)
        self.assertFalse(os.path.exists(os.path.join(self.root, "app", "brand_new.py")))
        self.assertTrue(self.settings()["any_command"])
        self.quit()
        db = sqlite3.connect(os.path.join(self.root, "Data", "swampnet.db"))
        self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name='spoiled'").fetchall())
        db.close()

    def prepared(self, files, **how):
        """Press Update, and wait until it stops before Swampnet closes."""
        self.github(files, **how)
        self.start()
        self.wait(lambda: swap.answers(self.port))
        self.do("update_check")
        self.do("update_start")
        u = self.wait(lambda: self.update().get("problem") or self.update().get("step") == "ask")
        now = self.update()
        return now["problem"] or u, now

    def test_nothing_changes_when_the_download_is_not_right(self):
        other = dict(newer(self.old), **{"app/core.py": b"evil()"})
        for name, files, how, says in (
                ("changed on the way", newer(self.old), {"spoil": lambda z: zipped(other)}, "isn't the same"),
                ("cut off", newer(self.old), {"spoil": lambda z: z[:-2000]}, "isn't the same"),
                ("does not start", newer(self.old, **{"app/server.py": b"import nothing_like_this\n"}), {}, "nothing_like_this")):
            with self.subTest(name):
                problem, now = self.prepared(files, **how)
                self.assertIn(says, problem)
                self.assertEqual((now["step"], now["version"], now["new"]["version"]), ("", VERSION, NEW))
                self.assertEqual(self.files(), self.old)
                self.quit()

    def test_it_asks_before_it_replaces_what_the_owner_changed(self):
        write(b"my theme", self.root, "app", "web", "style.css")
        write(self.old["README.md"].replace(b"\n", b"\r\n"), self.root, "README.md")          # only the line ends, so not a change
        files = newer(self.old, **{"app/web/style.css": b"new theme", "README.md": b"new"})
        _, now = self.prepared(files)
        self.assertEqual(now["yours"], ["app/web/style.css"])
        self.do("update_cancel")
        self.assertEqual((self.update()["step"], read(self.root, "app", "web", "style.css")), ("", b"my theme"))
        self.do("update_start")
        self.wait(lambda: self.update().get("step") == "ask")
        self.do("update_go")
        self.assertTrue(self.wait(lambda: self.update().get("result"))["ok"])
        self.assertEqual(read(self.root, "app", "web", "style.css"), b"new theme")
        self.assertEqual(read(self.root, "Data", "update", "before-" + VERSION, "files", "app", "web", "style.css"), b"my theme")
        self.quit()


class CutOff(Copy):
    def half_way(self, state, change):
        """As if the power went out during an update."""
        new, folder = newer(self.old), swap.place(self.root)
        for path, data in new.items():
            write(data, folder, "new", *path.split("/"))
        write(b'{"before": 1}', self.root, "Data", "settings.json")
        copy, remove, yours = updates.compare(self.root, {p: (updates.blob(d), False) for p, d in new.items()},
                                              {p: (updates.blob(d), False) for p, d in self.old.items()})
        self.assertEqual((sorted(copy), remove, yours), (["CHANGELOG.md", "app/brand_new.py", "app/version.py"], ["tests/test_who.py"], []))
        plan = {"from": VERSION, "to": NEW, "root": self.root, "copy": copy, "remove": remove, "git": None, "data": os.path.join(self.root, "Data"),
                "port": self.port, "args": []}
        before = os.path.join(folder, "before-" + VERSION)
        swap.save(os.path.join(folder, "journal.json"), {"state": state, "plan": plan, "before": before, "had": swap.keep(plan, before)})
        change(plan, os.path.join(folder, "new"))

    def comes_up(self):
        self.start("-m", "app.server")
        self.wait(lambda: swap.answers(self.port))
        return self.wait(lambda: self.update().get("result"))

    def test_between_two_files_goes_back(self):
        self.half_way("copying", lambda plan, new: swap.put(os.path.join(new, "app", "version.py"), os.path.join(self.root, "app", "version.py")))
        result = self.comes_up()
        self.assertIn("cut off", result["text"])
        self.assertEqual((self.update()["version"], self.files()), (VERSION, self.old))
        self.assertFalse(os.path.exists(os.path.join(swap.place(self.root), "journal.json")))
        self.quit()

    def test_when_all_files_are_there_the_new_version_gets_a_try(self):
        self.half_way("starting", swap.change)
        self.assertTrue(self.comes_up()["ok"])
        self.assertEqual(self.update()["version"], NEW)
        self.quit()

    def test_the_second_try_goes_back_with_the_data(self):
        self.half_way("tried", swap.change)
        write(b'{"spoiled": 1}', self.root, "Data", "settings.json")
        self.assertFalse(self.comes_up()["ok"])
        self.assertEqual((self.update()["version"], self.files(), self.settings().get("before")), (VERSION, self.old, 1))
        self.quit()

    def test_a_start_during_an_update_waits_its_turn(self):
        self.half_way("copying", lambda plan, new: None)
        held = swap.lock(swap.place(self.root))
        try:
            out = self.start("-m", "app.server").communicate(timeout=30)[0]
            self.assertIn(b"being updated right now", out)
            self.assertTrue(os.path.exists(os.path.join(swap.place(self.root), "journal.json")))
        finally:
            held.close()

    def test_a_file_that_cannot_be_replaced_brings_the_old_version_back(self):
        self.half_way("copying", lambda plan, new: None)
        folder, real = swap.place(self.root), swap.put
        plan = swap.load(os.path.join(folder, "journal.json"))["plan"]
        swap.save(os.path.join(folder, "plan.json"), plan)

        def put(source, to, keep_time=False):
            if os.path.normpath(to) == os.path.join(self.root, "app", "version.py") and not keep_time:
                raise PermissionError("held by something")
            return real(source, to, keep_time)
        with mock.patch.object(swap, "put", put), mock.patch.object(swap, "closed", return_value=True), mock.patch.object(swap, "start_server") as start:
            swap.run(folder)
        self.assertEqual(self.files(), self.old)
        self.assertIn("held by something", swap.load(os.path.join(folder, "result.json"))["text"])
        self.assertEqual(start.call_count, 1)


@unittest.skipUnless(shutil.which("git"), "needs git")
class Cloned(Copy):
    def setUp(self):
        super().setUp()
        self.hub = os.path.join(self.tmp, "hub")
        for path, data in self.old.items():
            write(data, self.hub, *path.split("/"))
        git(self.tmp, "init", "-q", "-b", "main", self.hub)
        git(self.hub, "config", "core.autocrlf", "false")
        git(self.hub, "add", "-A")
        git(self.hub, "commit", "-qm", "old")
        self.old_sha = git(self.hub, "rev-parse", "HEAD")
        shutil.rmtree(self.root)
        git(self.tmp, "clone", "-q", self.hub, self.root)
        git(self.root, "remote", "set-url", "origin", "https://github.com/MilitantTurtle/swampnet.git")
        self.new = newer(self.old)
        write(self.new["app/brand_new.py"], self.hub, "app", "brand_new.py")
        write(self.new["app/version.py"], self.hub, "app", "version.py")
        write(self.new["CHANGELOG.md"], self.hub, "CHANGELOG.md")
        os.remove(os.path.join(self.hub, "tests", "test_who.py"))
        git(self.hub, "add", "-A")
        git(self.hub, "commit", "-qm", "new")
        git(self.hub, "tag", "v" + NEW)
        self.sha = git(self.hub, "rev-parse", "HEAD")
        self.env["FAKE_GIT"] = self.hub

    def test_git_makes_the_change(self):
        self.github(self.new, self.sha, self.old_sha)
        self.assertTrue(self.go()["ok"])
        self.assertEqual(self.update()["version"], NEW)
        self.assertEqual((git(self.root, "rev-parse", "HEAD"), git(self.root, "status", "--porcelain"), git(self.root, "branch", "--show-current")), (self.sha, "", "main"))
        self.quit()

    def test_going_back_leaves_a_clean_clone(self):
        with mock.patch.object(updates, "GIT", self.hub):
            copy, remove, how = updates.Clone(self.root).ready(self.sha, "v" + NEW)
        folder = swap.place(self.root)
        os.makedirs(folder)
        plan = {"from": VERSION, "to": NEW, "root": self.root, "copy": copy, "remove": remove, "git": how, "data": os.path.join(self.root, "Data"), "port": 1, "args": []}
        before = os.path.join(folder, "before")
        had = swap.keep(plan, before)
        swap.change(plan, "")
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), self.sha)
        swap.restore({"state": "copying", "plan": plan, "before": before, "had": had})
        self.assertEqual((git(self.root, "rev-parse", "HEAD"), git(self.root, "status", "--porcelain")), (self.old_sha, ""))

    def test_nothing_of_the_owners_is_lost(self):
        def refused(says):
            with mock.patch.object(updates, "GIT", self.hub), self.assertRaisesRegex(Oops, says):
                updates.Clone(self.root).ready(self.sha, "v" + NEW)
        write(b"mine", self.root, "app", "brand_new.py")
        refused("one of your own")
        os.remove(os.path.join(self.root, "app", "brand_new.py"))
        write(b"mine", self.root, "README.md")
        refused("Commit or stash")
        git(self.root, "commit", "-qam", "mine")
        refused("commits of its own")
        git(self.root, "checkout", "-qb", "other", "HEAD~1")
        refused("on the branch other")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "remote", "set-url", "origin", "https://github.com/someone/swampnet")
        refused("another repository")
        self.assertEqual(read(self.root, "README.md"), b"mine")
        with mock.patch.object(shutil, "which", return_value=None):
            refused("GitHub Desktop")


class Rules(unittest.TestCase):
    def test_only_github_over_https(self):
        for url in ("http://api.github.com/x", "https://example.com/x", "https://api.github.com.example.com/", "file:///etc/passwd"):
            with self.assertRaises(Oops):
                updates.fetch(url)

    def test_versions_and_notes(self):
        tags = [{"name": n, "commit": {"sha": SHA}} for n in ("v0.9.0", "v0.10.0", "nightly", "v1.0.0-beta", "0.2.0")]
        with mock.patch.object(updates, "fetch", return_value=json.dumps(tags).encode()):
            self.assertEqual(list(updates.versions()), ["0.10.0", "0.9.0", "0.2.0"])
        text = "# New\n\n## 0.10.0\n\n- One\n- Two\n\n## 0.9.0\n\n- Three\n\n## 0.8.0\n\n- Four\n"
        self.assertEqual(updates.whats_new(text, "0.8.0", "0.10.0"), [{"version": "0.10.0", "lines": ["One", "Two"]}, {"version": "0.9.0", "lines": ["Three"]}])

    def test_a_version_can_not_touch_what_is_yours(self):
        for path in ("Data/swampnet.db", "data/x", ".git/config", "../x", "/x", "a\\b", "C:x", "preferences.md", "app/x.", "app//x"):
            with mock.patch.object(updates, "fetch", return_value=tree({path: b""})), self.assertRaises(Oops, msg=path):
                updates.listing(SHA)

    def test_this_version_has_what_an_update_looks_for(self):
        updates.check_version(ROOT, VERSION)
        self.assertEqual(updates.whats_new(read(ROOT, "CHANGELOG.md").decode(), "0.0.1", VERSION)[0]["version"], VERSION)
        with self.assertRaisesRegex(Oops, "another version"):
            updates.check_version(ROOT, "0.0.1")


if __name__ == "__main__":
    unittest.main()
