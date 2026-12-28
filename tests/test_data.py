"""The folder with the owner's data: brought along from older versions, and out of reach of projects and other computers."""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import core, data, files  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Bring(unittest.TestCase):
    def test_everything_is_copied_once_and_the_old_folder_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = os.path.join(tmp, "old"), os.path.join(tmp, "new")
            self.assertFalse(data.bring(old, new))                             # nothing to bring
            for name in ("settings.json", "logs/a.log", "server.json", "swamp.py"):
                write(os.path.join(old, *name.split("/")), name)
            hub = core.Hub(os.path.join(old, data.DATABASE), wait_seconds=0)
            hub.human_call("create_project", dict(name="P", folder=tmp, agents=[]))
            write(os.path.join(old, "undo", "saved"))
            hub.db.execute("PRAGMA journal_mode=WAL")
            hub.db.execute("UPDATE projects SET name='Q'")
            hub.db.commit()                                                    # still open, so partly in the -wal file
            self.assertTrue(data.bring(old, new))
            hub.db.close()
            self.assertEqual(sorted(os.listdir(new)), ["settings.json", data.DATABASE, "undo"])
            db = sqlite3.connect(os.path.join(new, data.DATABASE))
            self.assertEqual(db.execute("SELECT name FROM projects").fetchall(), [("Q",)])
            db.close()
            write(os.path.join(old, "settings.json"), "changed later")
            self.assertFalse(data.bring(old, new))
            with open(os.path.join(new, "settings.json")) as f:
                self.assertEqual(f.read(), "settings.json")
            self.assertTrue(os.path.exists(os.path.join(old, "swamp.py")))

    def test_first_start_of_a_new_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home = os.path.join(tmp, "with a space"), os.path.join(tmp, "home")
            shutil.copytree(os.path.join(ROOT, "app"), os.path.join(root, "app"), ignore=shutil.ignore_patterns("__pycache__"))
            write(os.path.join(home, ".swampnet", "settings.json"), '{"name": "Kim"}')
            hub = core.Hub(os.path.join(home, ".swampnet", data.DATABASE), wait_seconds=0)
            pid = hub.human_call("create_project", dict(name="P", folder=tmp, brief="Build it", agents=[dict(name="claude")]))["id"]
            badge = hub.state(pid)["agents"][0]["badge"]
            hub.db.close()
            env = {k: v for k, v in os.environ.items() if k != "SWAMPNET_HOME"}
            port = 4871
            server = subprocess.Popen([sys.executable, "-m", "app.server", "--port", str(port), "--no-window"], cwd=root,
                                      env=dict(env, HOME=home, USERPROFILE=home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                end = time.time() + 15
                while time.time() < end:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1).close()
                        break
                    except OSError:
                        time.sleep(0.1)
                there = os.path.join(home, ".swampnet-command")
                said = subprocess.run([sys.executable, os.path.join(there, "swamp.py"), badge, "say", "all", "hello"], capture_output=True, text=True, timeout=30).stdout
            finally:
                server.terminate()
                out = server.communicate(timeout=15)[0]
            self.assertIn("The old folder stays as a backup", out)
            self.assertIn(f"{there}/swamp.py {badge}".replace("\\", "/"), said)      # a command without spaces
            self.assertEqual(sorted(os.listdir(there)), ["server.json", "swamp.py"])
            self.assertLessEqual({"settings.json", data.DATABASE}, set(os.listdir(os.path.join(root, "Data"))))


class OutOfReach(base.Project):
    def setUp(self):
        super().setUp()
        self.addCleanup(files.OURS.clear)
        self.data = os.path.join(os.path.realpath(self.dir), "Data")
        write(os.path.join(self.data, "settings.json"))
        write(os.path.join(self.dir, "mine.txt"))
        files.OURS[:] = [self.data]

    def test_never_part_of_a_project(self):
        p = self.hub._project(self.pid)
        self.assertIn("mine.txt", self.hub._walk(p))
        self.assertNotIn("Data/settings.json", self.hub._walk(p))
        self.assertTrue(self.hub._of_another(p, "Data/settings.json"))
        self.assertIn("Leave these folders in it alone", self.hub._where(self.hub._agents(self.pid)[0], p))
        for folder in (self.data, os.path.join(self.data, "undo")):
            os.makedirs(folder, exist_ok=True)
            with self.assertRaises(core.Oops):
                self.hub.human_call("create_project", dict(name="X", folder=folder))

    @unittest.skipIf(os.name == "nt", "links need rights there")
    def test_nor_through_a_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = os.path.join(tmp, "work")
            os.mkdir(work)
            for name, to in (("straight", self.data), ("around", self.dir), ("file.json", os.path.join(self.data, "settings.json"))):
                os.symlink(to, os.path.join(work, name))
            pid = self.hub.human_call("create_project", dict(name="W", folder=work))["id"]
            self.hub._set("projects", pid, share="links folders private git")
            p = self.hub._project(pid)
            found = files.walk(work, followed=[])
            self.assertIn("around/mine.txt", found)
            self.assertFalse([x for x in found if "Data" in x or x.startswith("straight")])
            for path in ("straight/settings.json", "around/Data/settings.json", "file.json"):
                self.assertFalse(self.hub._shared(p, path), path)
            self.assertTrue(self.hub._shared(p, "around/mine.txt"))


if __name__ == "__main__":
    unittest.main()
