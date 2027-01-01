"""An agent changes a file first and adds it to its task afterwards."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import undo  # noqa: E402


class LateFiles(base.Project):
    T1 = dict(title="T1", details="Edit a", files=["src/a.py"], difficulty="easy", owner="qwen")
    T2 = dict(title="T2", details="Edit b", files=["src/b.py"], difficulty="easy", owner="gemini")

    def setUp(self):
        super().setUp()
        self.write("src/b.py", "old = 1\n")

    def read(self, path):
        with open(os.path.join(self.dir, path)) as f:
            return f.read()

    def finish(self, n=1, who="qwen"):
        """Returns the diff that its checker sees."""
        self.run_as(who, "done", str(n), "did it")
        return self.task(n)["diff"]

    def undo(self, n=1, **more):
        return self.hub.human_call("undo", dict(id=self.task(n)["id"], **more))

    def late(self, text="new = 2\n"):
        self.run_as("qwen", "next")
        self.write("src/b.py", text)
        self.run_as("qwen", "grow", "1", "src/b.py")

    def test_the_checker_sees_it_and_undo_puts_it_back(self):
        self.build(self.T1)
        self.late()
        self.write("src/b.py", "new = 3\n")
        diff = self.finish()
        self.assertIn("-old = 1", diff)
        self.assertIn("+new = 3", diff)
        self.undo()
        self.assertEqual(self.read("src/b.py"), "old = 1\n")

    def test_a_deleted_file(self):
        self.build(self.T1)
        self.run_as("qwen", "next")
        os.remove(os.path.join(self.dir, "src/b.py"))
        self.run_as("qwen", "grow", "1", "src/**")
        self.assertIn("-old = 1", self.finish())
        self.undo()
        self.assertEqual(self.read("src/b.py"), "old = 1\n")

    def test_an_unchanged_or_new_file(self):
        self.build(self.T1)
        self.run_as("qwen", "next")
        self.write("src/new.py", "n = 1\n")
        self.run_as("qwen", "grow", "1", "src/**")
        diff = self.finish()
        self.assertNotIn("src/b.py", diff)
        self.assertIn("+n = 1", diff)
        self.undo()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "src/new.py")))

    def other_task(self):
        """Another task changes src/b.py, and makes src/c.py, after this one started. It is approved."""
        self.build(self.T1, dict(self.T2, files=["src/b.py", "src/c.py"]))
        self.run_as("qwen", "next")
        self.run_as("gemini", "next")
        self.write("src/b.py", "theirs = 1\n")
        self.write("src/c.py", "theirs = 2\n")
        self.finish(2, "gemini")
        if self.task(2)["status"] != "done":
            self.hub.human_call("task", dict(id=self.task(2)["id"], do="approve"))

    def test_work_of_another_task_is_not_taken_for_its_own(self):
        self.other_task()
        self.write("src/b.py", "theirs = 1\nmine = 1\n")
        self.run_as("qwen", "grow", "1", "src/b.py")
        self.run_as("qwen", "grow", "1", "src/c.py")
        diff = self.finish()
        self.assertIn("+mine = 1", diff)
        self.assertNotIn("+theirs", diff)
        self.assertNotIn("src/c.py", diff)
        self.undo()
        self.assertEqual((self.read("src/b.py"), self.read("src/c.py")), ("theirs = 1\n", "theirs = 2\n"))

    def test_after_another_task_was_undone(self):
        self.other_task()
        self.undo(2)
        self.write("src/b.py", "old = 1\nmine = 1\n")
        self.run_as("qwen", "grow", "1", "src/b.py")
        diff = self.finish()
        self.assertIn(" old = 1", diff)
        self.assertNotIn("theirs", diff)

    def test_what_a_dropped_task_left_behind(self):
        self.build(self.T1, self.T2)
        self.run_as("qwen", "next")
        self.run_as("gemini", "next")
        self.write("src/b.py", "half = 1\n")
        self.hub.human_call("task", dict(id=self.task(2)["id"], do="drop"))
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "grow", "1", "src/b.py")
        self.assertNotIn("half", self.finish())

    def test_without_a_copy_it_says_so(self):
        self.write(".env", "A=1\n")                                        # files that usually hold keys are never copied unasked
        self.build(self.T1)
        self.run_as("qwen", "next")
        self.assertEqual(self.hub._all("SELECT path FROM at_start WHERE path='.env'"), [])
        self.write(".env", "A=2\n")
        self.run_as("qwen", "grow", "1", ".env")
        self.assertIn(".env", self.finish())
        self.assertEqual(self.undo()["lost"], [".env"])

    def test_copies_in_the_background_and_cleared_when_finished(self):
        with mock.patch.object(undo, "START_FILES", 0):
            self.build(self.T1)
            self.run_as("qwen", "next")
            for x in threading.enumerate():
                if x is not threading.current_thread() and x.daemon:
                    x.join(10)
        count = lambda: self.hub._one("SELECT COUNT(*) n FROM at_start")["n"]  # noqa: E731
        self.assertEqual(count(), 1)
        self.hub._forget_old_saves()                                       # it is still needed
        self.write("src/b.py", "new = 2\n")
        self.run_as("qwen", "grow", "1", "src/b.py")
        self.assertIn("-old = 1", self.finish())
        if self.task(1)["status"] != "done":
            self.hub.human_call("task", dict(id=self.task(1)["id"], do="approve"))
        self.assertEqual(count(), 0)


if __name__ == "__main__":
    unittest.main()
