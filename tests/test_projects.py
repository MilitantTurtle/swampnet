"""Renaming, archiving and deleting projects."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, projects, server  # noqa: E402


class Projects(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "swampnet-home")
        os.makedirs(self.home)
        for patch in (mock.patch.object(server, "HOME", self.home), mock.patch.object(server.App, "ours", (self.home,))):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = server.App(0)
        self.hub = self.app.hub = core.Hub(os.path.join(self.home, "db"), "swamp", "Sam", wait_seconds=0)
        self.a, self.b = self.project("a"), self.project("b")

    def tearDown(self):
        self.app.auto.close()
        self.hub.db.close()
        self.tmp.cleanup()

    def project(self, name, folder=None):
        folder = folder or os.path.join(self.root, name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "x.txt"), "w") as f:
            f.write("hello")
        return self.hub.human_call("create_project", dict(name=name, folder=folder, agents=[dict(name="claude")]))["id"]

    def row(self, pid):
        return next((p for p in self.hub.state()["projects"] if p["id"] == pid), None)

    def about(self, pid):
        return self.hub.about_project(pid, self.app.ours)

    def test_rename_archive_restore(self):
        self.hub.human_call("rename_project", dict(project=self.a, name=" New name "))
        self.hub.human_call("archive_project", dict(project=self.a, on=True))
        self.assertEqual([self.row(self.a)[k] for k in ("name", "archived", "paused")], ["New name", 1, 1])
        self.hub.human_call("pause", dict(project=self.a, paused=False))         # working on it takes it out of the archive
        self.assertEqual([self.row(self.a)[k] for k in ("archived", "paused")], [0, 0])

    def test_archived_project_starts_nobody(self):
        self.hub.human_call("update_project", dict(project=self.a, auto=True))
        self.assertEqual(len(self.hub.automatic()), 1)
        self.hub.human_call("archive_project", dict(project=self.a, on=True))
        self.assertEqual(self.hub.automatic(), [])

    def test_delete_keeps_files_other_projects_and_the_record(self):
        badge = self.hub.agents_of(self.a)[0]["badge"]
        with self.hub.lock:
            for pid in (self.a, self.b):
                self.hub.db.execute("INSERT INTO tasks(project_id,num,title,status) VALUES(?,1,'T','done')", (pid,))
            ids = [r["id"] for r in self.hub._all("SELECT id FROM tasks ORDER BY id")]
            for i in ids:
                self.hub.db.execute("INSERT INTO results(task_id,model,family,tests_ok) VALUES(?,'m','claude',1)", (i,))
            self.hub.db.execute("INSERT INTO saved VALUES(?,'x.txt','h',NULL,NULL)", (ids[0],))
        aid = self.hub.agents_of(self.a)[0]["id"]
        proc = self.app.auto.running[aid] = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.app.delete_project(self.a, False)
        self.assertIsNotNone(proc.poll())                                       # its agent was ended first
        self.assertIsNone(self.row(self.a))
        self.assertTrue(os.path.exists(os.path.join(self.root, "a", "x.txt")))
        self.assertEqual(len(self.hub.agents_of(self.b)), 1)
        with self.hub.lock:
            self.assertEqual([r["task_id"] for r in self.hub._all("SELECT task_id FROM results ORDER BY task_id")], [-1, ids[1]])
            self.assertEqual(self.hub._all("SELECT * FROM saved"), [])
        self.assertIn("not known", self.hub.agent_call(badge, "next", [])["text"])

    def test_files_go_only_to_the_bin_and_nothing_is_deleted_when_that_fails(self):
        about = self.about(self.a)
        self.assertEqual((about["files"], about["size"], about["all"], about["refuse"]), (1, 5, True, ""))
        with mock.patch.object(projects, "recycle", side_effect=core.Oops("no")) as bin_:
            with self.assertRaises(core.Oops):
                self.app.delete_project(self.a, True, about["folder"])
            self.assertEqual(self.row(self.a)["archived"], 0)
            with self.assertRaisesRegex(core.Oops, "has changed"):
                self.app.delete_project(self.a, True, "elsewhere")
            with self.hub.lock:                                                  # someone the owner started is at work
                self.hub.db.execute("UPDATE agents SET joined_at=1, last_seen=?, asleep=0 WHERE project_id=?", (time.time(), self.a))
            self.hub.agents_of(self.a)
            with mock.patch.object(self.app.auto, "let_go"), self.assertRaisesRegex(core.Oops, "may still be working"):
                self.app.delete_project(self.a, True, about["folder"])
            bin_.assert_called_once()
        with mock.patch.object(projects, "recycle") as bin_:
            self.app.delete_project(self.a, True, about["folder"])
            bin_.assert_called_once_with(about["folder"])
        self.assertIsNone(self.row(self.a))

    def test_folders_that_are_never_thrown_away(self):
        inner = self.project("inner", os.path.join(self.root, "b", "inner"))
        self.assertIn("inner uses it too", self.about(self.b)["refuse"])
        self.assertIn("b uses it too", self.about(inner)["refuse"])
        self.assertIn("Swampnet itself", self.about(self.project("s", os.path.join(self.home, "p")))["refuse"])
        why = lambda f: projects.why_not(f, [], ())  # noqa: E731
        home = os.path.realpath(os.path.join(self.root, "me"))
        os.makedirs(os.path.join(home, "Documents", "game"))
        with mock.patch.object(os.path, "expanduser", lambda x: home):
            self.assertIn("personal", why(home))
            self.assertIn("personal", why(self.root))
            self.assertIn("personal", why(os.path.join(home, "Documents")))
            self.assertEqual(why(os.path.join(home, "Documents", "game")), "")
        self.assertIn("drive", why(os.path.abspath(os.sep)))
        try:
            os.symlink(home, os.path.join(self.root, "link"))
        except OSError:                          # Windows needs extra rights for links
            return
        self.assertIn("link", why(os.path.join(self.root, "link")))


if __name__ == "__main__":
    unittest.main()
