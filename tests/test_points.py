"""Save points: the whole project before and after each task, kept by Swampnet itself or in a hidden Git history."""
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import points  # noqa: E402

HAS_GIT = bool(points.find_git())


def job(n, files=None, owner="qwen", **more):
    return dict(dict(title=f"T{n}", details=f"Edit f{n}", files=files or [f"src/f{n}.py"], difficulty="easy", owner=owner, after=[]), **more)


class Base(base.Project):
    mode = "on"

    def setUp(self):
        super().setUp()
        self.hub.human_call("update_project", dict(project=self.pid, points=self.mode))

    def tearDown(self):
        for _ in range(200):                  # a thread may still be saving
            if not any(self.hub.point_saving.values()) and not self.hub.point_waits and threading.active_count() == 1:
                break
            time.sleep(.02)
        super().tearDown()

    def read(self, path):
        full = os.path.join(self.dir, *path.split("/"))
        if not os.path.exists(full):
            return None
        with open(full, "rb") as f:
            return f.read()

    def tree(self):
        out = {}
        for top, _, names in os.walk(self.dir):
            for n in names:
                full = os.path.join(top, n)
                with open(full, "rb") as f:
                    out[os.path.relpath(full, self.dir).replace(os.sep, "/")] = f.read()
        return {k: v for k, v in out.items() if not k.startswith("HANDOVER")}

    def list(self):
        return self.hub.point_list(self.pid)["points"]

    def titles(self):
        return [x["title"] for x in self.list()]

    def until(self, yes):
        for _ in range(500):
            if yes():
                return
            time.sleep(.02)
        self.fail("It took too long.")

    def save(self, name=""):
        n = self.hub._one("SELECT COALESCE(SUM(LENGTH(labels)),0) n FROM points")["n"]
        self.hub.human_call("save_point", dict(project=self.pid, name=name))
        self.until(lambda: self.hub._one("SELECT COALESCE(SUM(LENGTH(labels)),0) n FROM points")["n"] != n and not self.hub.point_saving.get(self.pid))
        return self.list()[0]

    def go(self, title, **more):
        point = title if isinstance(title, int) else next(x["id"] for x in self.list() if x["title"] == title)
        self.hub.human_call("go_back", dict(project=self.pid, point=point, **more))
        self.until(lambda: self.hub.going[self.pid].get("over"))
        out = self.hub.going[self.pid]
        self.hub.human_call("point_seen", dict(project=self.pid))
        return out

    def resume(self):
        self.hub.human_call("pause", dict(project=self.pid, paused=False))

    def work(self, n, text, path=None):
        who = self.names([self.task(n)["owner_id"]])[0]
        self.assertIn(f"YOUR TASK: {n}.", self.run_as(who, "next"))
        self.write(path or f"src/f{n}.py", text)
        self.run_as(who, "done", str(n), f"did {n}")
        if self.task(n)["status"] == "review":
            self.hub.human_call("task", dict(id=self.task(n)["id"], do="approve"))


class Both:
    """What has to work the same with either storage."""

    def test_before_and_after_each_task_and_back_and_forward(self):
        self.build(job(1), job(2))
        self.work(1, "one\n")
        self.write("notes.txt", "an agent changed this without saying so\n")
        self.work(2, "two\n")
        self.assertEqual(self.titles(), ["After task 2", "Before task 2", "After task 1", "Before task 1"])
        end = self.tree()
        look = self.hub.point_changes(self.pid, self.list()[2]["id"])
        self.assertEqual((look["files"], look["undone"], look["n"]), ([["notes.txt", "gone"], ["src/f2.py", "gone"]], [2], 2))
        self.assertEqual(self.tree(), end)                                  # looking changes nothing
        said = self.go("After task 1")
        self.assertTrue(said["ok"], said)
        self.assertEqual(self.tree(), {"src/a.py": b"x = 1\n", "src/f1.py": b"one\n"})
        self.assertEqual([self.task(n)["status"] for n in (1, 2)], ["done", "undone"])
        self.assertTrue(self.state()["project"]["paused"])
        self.assertEqual(self.titles()[0], "After task 2, Before going back to \u201cAfter task 1\u201d")
        self.assertTrue(self.go(said["before"])["ok"])
        self.assertEqual(self.tree(), end)
        self.assertEqual([self.task(n)["status"] for n in (1, 2)], ["done", "done"])

    def test_a_repository_inside_the_project_is_saved_and_left_alone(self):
        def git(*args):
            return subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", *args], cwd=os.path.join(self.dir, "inner"), check=True, capture_output=True).stdout
        if not HAS_GIT:
            self.skipTest("Git isn't installed")
        self.write("inner/.gitignore", "data.txt\n")
        self.write("inner/code.py", "1\n")
        self.write("inner/data.txt", "ignored by Git\n")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "first")
        self.save("start")
        git("checkout", "-qb", "other")
        self.write("inner/code.py", "2\n")
        git("commit", "-qam", "second")
        self.write("inner/code.py", "3\n")
        git("add", ".")
        self.write("inner/code.py", "4\n")
        self.write("inner/data.txt", "changed\n")
        was = {k: v for k, v in self.tree().items() if k.startswith("inner/.git/")}
        look = self.hub.point_changes(self.pid, self.list()[0]["id"])
        self.assertEqual(look["commits"], ["inner"])
        self.assertTrue(self.go("start")["ok"])
        self.assertEqual((self.read("inner/code.py"), self.read("inner/data.txt")), (b"1\n", b"ignored by Git\n"))
        self.assertEqual({k: v for k, v in self.tree().items() if k.startswith("inner/.git/")}, was)

    def test_every_kind_of_file_comes_back_exactly(self):
        odd = {"cr.txt": b"a\r\nb\n", "bin.dat": bytes(range(256)) * 50, "empty": b"", "with space/\u00e9\u4e2d.txt": b"u", "old/deep/x.txt": b"x"}
        for path, data in odd.items():
            os.makedirs(os.path.dirname(os.path.join(self.dir, path)), exist_ok=True)
            with open(os.path.join(self.dir, path), "wb") as f:
                f.write(data)
        self.write("run.sh", "echo\n")
        os.chmod(os.path.join(self.dir, "run.sh"), 0o755)
        self.save("all")
        was = self.tree()
        for path in odd:
            os.remove(os.path.join(self.dir, path))
        os.rmdir(os.path.join(self.dir, "old", "deep"))
        os.rmdir(os.path.join(self.dir, "old"))
        self.write("old", "a file where a folder was")
        self.write("more/new.txt", "n")
        self.write("run.sh", "changed\n")
        os.chmod(os.path.join(self.dir, "run.sh"), 0o444)                 # read-only
        said = self.go("all")
        self.assertEqual(self.tree(), was, said)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "more")))
        if os.name != "nt":
            self.assertTrue(os.stat(os.path.join(self.dir, "run.sh")).st_mode & 0o100)

    def test_what_is_left_out_is_named_and_never_touched(self):
        self.write(".env", "KEY=1")
        self.write("node_modules/x.js", "1")
        self.write("big.bin", "b" * 3000)
        self.write("grows.bin", "s")
        self.write("shrinks.bin", "b" * 3000)
        with mock.patch.object(points, "BIG", 2000):
            self.save("start")
            left = self.hub.point_list(self.pid)["left"]
            self.assertEqual(left["files"], [[".env", "usually holds keys"], ["big.bin", "very big"], ["shrinks.bin", "very big"]])
            self.assertEqual(left["folders"], ["node_modules"])
            kept = {".env": "KEY=2", "node_modules/x.js": "2", "big.bin": "c" * 3000, "grows.bin": "g" * 3000, "shrinks.bin": "small", "node_modules/y.js": "3"}
            for path, text in kept.items():
                self.write(path, text)
            self.write("src/a.py", "changed\n")
            self.assertEqual(self.hub.point_changes(self.pid, self.list()[0]["id"])["kept"], ["grows.bin"])
            self.assertTrue(self.go("start")["ok"])
        self.assertEqual({k: self.read(k).decode() for k in kept}, kept)
        self.assertEqual(self.read("src/a.py"), b"x = 1\n")

    def test_another_projects_folder_is_not_part_of_it_even_after_that_project_is_gone(self):
        self.write("other/mine.txt", "1")
        other = self.hub.human_call("create_project", dict(name="Q", folder=os.path.join(self.dir, "other")))["id"]
        self.save("start")
        self.write("other/mine.txt", "2")
        self.write("src/a.py", "changed\n")
        self.hub.forget_project(other)
        self.assertTrue(self.go("start")["ok"])
        self.assertEqual((self.read("other/mine.txt"), self.read("src/a.py")), (b"2", b"x = 1\n"))

    def test_work_in_hand_starts_again(self):
        self.build(job(1), job(2, owner="gemini"))
        self.run_as("gemini", "next")
        self.work(1, "one\n")
        self.write("src/f2.py", "half\n")
        said = self.go(self.list()[-1]["id"], force=True)
        self.assertTrue(said["ok"], said)
        self.assertEqual([self.task(n)["status"] for n in (1, 2)], ["undone", "todo"])
        self.assertIsNone(self.read("src/f2.py"))
        self.resume()
        self.assertIn("put the project's files back", self.run_as("gemini", "next"))
        self.write("src/f2.py", "two\n")
        self.run_as("gemini", "done", "2", "did it")
        self.assertEqual(self.task(2)["strays"], [])

    def test_it_waits_for_agents_that_are_still_at_work(self):
        self.build(job(1))
        self.run_as("qwen", "next")
        self.write("src/f1.py", "half\n")
        with mock.patch.object(points, "STOP_WAIT", 0):
            said = self.go("Before task 1")
        self.assertEqual((said["busy"], said.get("ok")), (["qwen"], None))
        self.assertEqual(self.read("src/f1.py"), b"half\n")
        self.assertTrue(self.go("Before task 1", force=True)["ok"])
        self.assertIsNone(self.read("src/f1.py"))

    def test_a_file_that_changes_meanwhile_is_left_alone(self):
        self.save("start")
        self.write("src/a.py", "2\n")
        put, hub = self.hub._put_one, self.hub

        def late(p, path, *more):
            self.write("src/a.py", "typed just now\n")
            return put(p, path, *more)
        with mock.patch.object(type(hub), "_put_one", staticmethod(late)):
            said = self.go("start")
        self.assertIn("src/a.py", said["text"])
        self.assertEqual(self.read("src/a.py"), b"typed just now\n")

    def test_the_same_files_are_not_saved_twice(self):
        self.save("one")
        self.save("two")
        self.assertEqual(self.titles(), ["one, two"])
        self.write("src/a.py", "2\n")
        self.save("three")
        self.write("src/a.py", "x = 1\n")
        self.save("four")
        self.assertEqual(self.titles(), ["four", "three", "one, two"])

    def test_a_big_project_is_saved_in_the_background_and_the_task_waits(self):
        self.build(job(1))
        with mock.patch.object(points, "NOW_FILES", 0):
            self.assertNotIn("YOUR TASK", self.run_as("qwen", "next"))
            self.until(lambda: self.hub.point_ready)
        self.assertIn("YOUR TASK: 1", self.run_as("qwen", "next"))
        self.assertEqual(self.titles(), ["Before task 1"])

    def test_work_goes_on_when_saving_fails(self):
        self.build(job(1))
        with mock.patch.object(points, "KEEP_FREE", 10 ** 18):
            self.assertIn("YOUR TASK: 1", self.run_as("qwen", "next"))
        self.assertIn("too little room", self.state()["project"]["points"]["trouble"])

    def test_a_folder_that_cannot_be_found_is_never_taken_for_an_empty_project(self):
        self.save("start")
        os.rename(self.dir, self.dir + "2")
        try:
            self.assertRaises(points.Oops, self.hub.point_changes, self.pid, self.list()[0]["id"])
            self.assertTrue(self.go("start")["failed"])
        finally:
            os.rename(self.dir + "2", self.dir)
        self.assertEqual(self.titles(), ["start"])
        self.assertEqual(self.read("src/a.py"), b"x = 1\n")

    def test_deleting_the_project_deletes_its_save_points(self):
        self.save("start")
        folder = self.hub._points_folder(self.hub._project(self.pid))
        self.assertTrue(os.path.isdir(folder))
        self.hub.forget_project(self.pid)
        self.until(lambda: not os.path.exists(folder))

    def test_damaged_copies_change_nothing(self):
        self.save("start")
        self.write("src/a.py", "2\n")
        folder = self.hub._points_folder(self.hub._project(self.pid))
        for top, _, names in os.walk(folder):
            for n in names:
                if "objects" in top:
                    os.chmod(os.path.join(top, n), 0o644)
                    with open(os.path.join(top, n), "wb") as f:
                        f.write(b"?")
        self.assertTrue(self.go("start")["failed"])
        self.assertEqual(self.read("src/a.py"), b"2\n")


class WithOwn(Both, Base):
    def test_old_ones_go_but_not_the_owners(self):
        self.build(job(1), job(2))
        self.work(1, "one\n" * 50)
        self.write("src/f1.py", "changed\n")
        self.save("mine")
        self.write("src/f1.py", "again\n")
        self.work(2, "two\n")
        self.hub.db.execute("UPDATE points SET at=1")
        self.hub.point_upkeep.clear()
        p = self.hub._project(self.pid)
        store = self.hub._point_store(p, "own")
        gone = store.digest(b"one\n" * 50)
        self.assertTrue(store.has(gone))
        with self.hub.lock:
            self.hub._points_upkeep(p)
        self.until(lambda: not store.has(gone))
        self.assertEqual(self.titles(), ["After task 2", "mine"])
        self.assertTrue(self.go("mine")["ok"])
        self.assertEqual(self.read("src/f1.py"), b"changed\n")
        self.hub.human_call("drop_point", dict(id=next(x["id"] for x in self.list() if x["title"] == "mine")))
        self.until(lambda: "mine" not in self.titles())

    def test_off_makes_none(self):
        self.hub.human_call("update_project", dict(project=self.pid, points="off"))
        self.build(job(1))
        self.work(1, "one\n")
        self.assertEqual(self.list(), [])

    def test_without_git_swampnet_keeps_them_itself(self):
        with mock.patch.object(points, "find_git", lambda: None):
            self.assertRaises(points.Oops, self.hub.human_call, "update_project", dict(project=self.pid, points="git"))
            self.hub.db.execute("UPDATE projects SET points='git'")
            self.assertEqual(self.save("x")["store"], "own")
            self.assertFalse(self.state()["project"]["points"]["git"])

    def test_closed_while_going_back(self):
        self.hub.db.execute("UPDATE projects SET going_to=1")
        self.hub._points_ready()
        self.assertIn("closed while it was going back", self.state()["messages"][-1]["body"])
        self.assertIsNone(self.state()["project"]["going_to"])

    def test_pages_get_what_they_need(self):
        self.save("start")
        json.dumps([self.state()["project"]["points"], self.hub.point_list(self.pid), self.hub.point_changes(self.pid, self.list()[0]["id"])])


@unittest.skipUnless(HAS_GIT, "Git isn't installed")
class WithGit(Both, Base):
    mode = "git"

    def test_the_owners_git_settings_do_not_count(self):
        settings = os.path.join(self.tmp.name, "config")
        with open(settings, "w") as f:
            f.write("[core]\n\tautocrlf = true\n\thooksPath = /nowhere\n[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = false\n")
        self.write("crlf.txt", "a\r\n")
        with mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=settings, GIT_DIR="/nowhere", GIT_WORK_TREE="/nowhere"):
            self.save("x")
        self.write("crlf.txt", "b")
        self.assertTrue(self.go("x")["ok"])
        self.assertEqual(self.read("crlf.txt"), b"a\r\n")

    def test_switching_keeps_the_older_ones(self):
        self.hub.human_call("update_project", dict(project=self.pid, points="on"))
        self.save("own")
        self.hub.human_call("update_project", dict(project=self.pid, points="git"))
        self.write("src/a.py", "2\n")
        self.save("git")
        self.assertEqual([x["store"] for x in self.list()], ["git", "own"])
        self.assertTrue(self.go("own")["ok"])
        self.assertEqual(self.read("src/a.py"), b"x = 1\n")
        self.assertTrue(self.go("git")["ok"])
        self.assertEqual(self.read("src/a.py"), b"2\n")


if __name__ == "__main__":
    unittest.main()
