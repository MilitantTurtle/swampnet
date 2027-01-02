"""What only some agents can do, and pictures."""
import contextlib
import io
import json
import os
import shutil
import struct
import sys
import unittest
import zlib
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import skills, swamp  # noqa: E402


def png(w, h, shade=0):
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    rows = (b"\0" + bytes([shade]) * w * 3) * h
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


PICTURE = dict(title="Background", details="A pond at night", files=["art/**"], difficulty="easy", needs=["make images"])


class Skills(base.Project):
    def draw(self, data):
        os.makedirs(os.path.join(self.dir, "art"), exist_ok=True)
        with open(os.path.join(self.dir, "art", "pond.png"), "wb") as f:
            f.write(data)

    def task(self, n=1):
        return next(t for t in self.state()["tasks"] if t["num"] == n)

    def owner(self, n=1):
        return next(a["name"] for a in self.state()["agents"] if a["id"] == self.task(n)["owner_id"])

    def change(self, name, **d):
        a = self.agent(name)
        self.hub.human_call("update_agent", dict(dict(id=a["id"], family=a["family"], strength=a["strength"], cost=a["cost"], model=a["model"], wake=a["wake"]), **d))

    def test_what_an_agent_can_do(self):
        a = dict(skills="", family="gemini", model="", runs_on="")
        self.assertEqual(skills.can_do(a), ["make images", "search the web", "read images", "read PDFs", "watch videos", "listen to audio"])
        self.assertNotIn("watch videos", skills.can_do(dict(a, model="Claude Opus 5.6")))
        self.assertIn("make images", skills.can_do(dict(a, model="Claude Opus 5.6")))
        self.assertEqual(skills.can_do(dict(a, model="openrouter/google/gemini")), [])
        self.assertEqual(skills.can_do(dict(a, model="openrouter/google/gemini"), extra_vision=True), ["read images"])
        self.assertEqual(skills.can_do(dict(a, model="openrouter/google/gemini"), extra_vision=False), [])
        self.assertEqual(skills.can_do(dict(a, skills="none")), [])
        self.assertEqual(skills.can_do(dict(a, skills="none"), extra_vision=True), [])
        self.assertEqual(skills.can_do(dict(a, family="qwen", skills="Make Sounds, make sounds")), ["Make Sounds"])
        self.assertEqual(skills.can_do(dict(skills="", family="claude", model="", runs_on="")), ["search the web", "read images", "read PDFs"])

    def test_the_list_follows_the_project_and_the_plan(self):
        can = lambda name: self.hub._can_do(self.hub._agent(self.agent(name)["id"]))  # noqa: E731
        self.assertIn("search the web", can("claude"))
        self.hub._set("projects", self.pid, commands=0)
        self.hub._set("agents", self.agent("claude")["id"], wake="watcher")
        self.assertNotIn("search the web", can("claude"))           # nobody is there to allow it
        self.change("claude", skills="search the web")
        self.assertIn("search the web", can("claude"))              # its owner knows better
        self.change("qwen", family="gpt", model="", account="ChatGPT")
        self.assertNotIn("make images", can("qwen"))
        for plan, has in (("plus", True), ("free", False), ("key", False)):
            self.run_as("qwen", "account", plan)
            self.assertEqual("make images" in can("qwen"), has, plan)
            self.assertEqual("make images" in next(a for a in self.state()["agents"] if a["name"] == "qwen")["usual"], has)

    def test_a_saved_picture_is_brought_into_the_project(self):
        home = os.path.join(self.dir, "..", os.path.basename(self.dir) + "-home")
        brain = os.path.join(home, ".gemini", "antigravity-cli", "brain", "talk")
        os.makedirs(brain)
        self.addCleanup(shutil.rmtree, home, True)
        saved, other = os.path.join(brain, "pond_1.jpg"), os.path.join(home, "private.jpg")
        for f in (saved, other):
            with open(f, "wb") as out:
                out.write(b"\xff\xd8\xff\xe0 pond")
        self.build(PICTURE)
        text = self.run_as("gemini", "next")
        self.assertIn("Nano Banana", text)
        self.assertIn("link from the web doesn't count", text)
        self.assertIn(' picture "path/to/the saved image"', text)

        def picture(*args):
            said = io.StringIO()
            with mock.patch.dict(os.environ, HOME=home, USERPROFILE=home), mock.patch.object(swamp, "my_copy", lambda b: None), contextlib.redirect_stdout(said), \
                    mock.patch.object(swamp, "call", lambda d, *a: self.hub.agent_call(d["badge"], d["cmd"], d["args"])):
                try:
                    return swamp.picture(self.badges["gemini"], list(args)), said.getvalue()
                except ValueError as e:
                    return 1, str(e)
        self.assertIn(os.path.realpath(saved), picture()[1])
        self.assertEqual(picture(other, "art/a.jpg")[0], 1)         # only what an image maker saved
        self.assertIn("isn't one of the files", picture(saved, "src/a.jpg")[1])
        self.assertEqual(picture(saved, "art/../../a.jpg")[0], 1)
        self.assertEqual(picture(saved, "art/a.py")[0], 1)
        self.assertEqual(os.listdir(os.path.join(self.dir, "art")) if os.path.isdir(os.path.join(self.dir, "art")) else [], [])
        self.assertEqual(picture(saved, "art/a.jpg"), (0, "Saved as art/a.jpg.\n"))
        self.assertIn("It is a JPG file", picture(saved, "art/a.png")[1])
        with open(os.path.join(self.dir, "art", "a.jpg"), "rb") as f:
            self.assertEqual(f.read(), b"\xff\xd8\xff\xe0 pond")

    def test_launchpad_and_external_vision(self):
        self.hub.launchpad_models = lambda: [
            {"card": "qwen-vl", "presets": [{"id": "vl-64k", "about": "remembers 64K, reads pictures", "vision": True},
                                             {"id": "txt-64k", "about": "remembers 64K", "vision": False}]}
        ]
        a = self.hub._add_agent(self.pid, "local-vl", "qwen", strength=2, cost="free", wake="watcher", model="launchpad/current")
        self.hub._set("agents", a["id"], runs_on="launchpad", card="qwen-vl", profile="vl-64k")
        self.assertEqual(self.hub._can_do(self.hub._agent(a["id"])), ["read images"])
        self.hub._set("agents", a["id"], profile="txt-64k")
        self.assertEqual(self.hub._can_do(self.hub._agent(a["id"])), [])
        self.hub._set("agents", a["id"], skills="none", profile="vl-64k")
        self.assertEqual(self.hub._can_do(self.hub._agent(a["id"])), [])
        # Legacy preset saved before "vision" bool existed falls back to "reads pictures" in about.
        self.hub.launchpad_models = lambda: [{"card": "legacy", "presets": [{"id": "p1", "about": "remembers 64K, reads pictures"}]}]
        self.hub._set("agents", a["id"], skills="", card="legacy", profile="p1")
        self.assertEqual(self.hub._can_do(self.hub._agent(a["id"])), ["read images"])
        # External provider model queries ratings.has_vision() without touching the network.
        class FakeRatings:
            def has_vision(self, name):
                return True if "vl" in name else False if "text" in name else None
        self.hub.ratings = FakeRatings()
        ext = self.hub._add_agent(self.pid, "ext-vl", "qwen", strength=3, cost="free", wake="watcher", model="openrouter/qwen/qwen-vl")
        self.assertEqual(self.hub._can_do(self.hub._agent(ext["id"])), ["read images"])
        self.hub._set("agents", ext["id"], model="openrouter/qwen/qwen-text")
        self.assertEqual(self.hub._can_do(self.hub._agent(ext["id"])), [])
        self.hub._set("agents", ext["id"], model="openrouter/unknown/model")
        self.assertEqual(self.hub._can_do(self.hub._agent(ext["id"])), [])

    def test_picture_facts(self):
        self.assertRegex(skills.about("a.PNG", png(40, 30)), r"^PNG picture, 40 x 30, 1 KB$")
        self.assertIn("NOT A PICTURE", skills.about("a.png", b"pretend"))
        self.assertIn("NOT A PICTURE", skills.about("a.jpg", b"\xff\xd8\xff\xe0"))
        jpg = b"\xff\xd8\xff\xe0\0\x04ab\xff\xc0\0\x11\x08" + struct.pack(">HH", 30, 40) + b"\0" * 9
        self.assertIn("JPEG picture, 40 x 30", skills.about("a.jpg", jpg))
        self.assertEqual(skills.about("a.zip", b"PK"), "")

    def test_the_planners_know_and_the_task_goes_to_one_that_can(self):
        self.build(PICTURE)
        self.assertEqual(self.owner(), "gemini")
        p = self.hub._project(self.pid)
        self.assertIn("- make images: gemini (with Nano Banana)", self.hub._known_text(p))
        text = self.run_as("gemini", "next")
        self.assertIn("THIS TASK NEEDS YOU TO: make images", text)
        self.assertIn("--simple", text)

    def test_a_plan_cannot_ask_for_what_nobody_can_do(self):
        p = self.hub._project(self.pid)
        with self.assertRaisesRegex(skills.Oops, "make music"):
            self.hub._parse_plan(p, json.dumps([dict(PICTURE, needs="make music")]))
        for who in self.badges:
            self.run_as(who, "next")
        with self.assertRaisesRegex(skills.Oops, "claude can't make images"):
            self.hub._parse_plan(p, json.dumps([dict(PICTURE, owner="claude")]))

    def test_a_simple_version_says_so(self):
        self.build(PICTURE)
        self.run_as("gemini", "next")
        self.draw(png(20, 10))
        self.run_as("gemini", "done", "1", "the image maker was at its limit, so I drew it with code", "--simple")
        t = self.task()
        self.assertEqual(t["simple"], 1)
        self.assertIn("PNG picture, 20 x 10, 1 KB, new", t["diff"])
        self.assertTrue(any("gemini couldn't make images for task 1, so it made a simple version" in m["body"] for m in self.state()["messages"]))
        text = self.hub._review_text(self.agent("claude"), self.hub._project(self.pid), self.hub._one("SELECT * FROM tasks"))
        self.assertIn("A SIMPLE VERSION", text)
        self.assertIn("Open each changed picture", text)

    def test_without_one_that_can_somebody_makes_a_simple_version(self):
        self.build(PICTURE)
        self.hub.human_call("set_aside", dict(id=self.agent("gemini")["id"]))
        self.state()
        self.assertNotEqual(self.owner(), "gemini")
        self.assertIn("Nobody who can is free", self.run_as(self.owner(), "next"))

    def test_a_plan_made_while_the_one_that_can_is_away_still_has_an_owner(self):
        for who in self.badges:
            self.run_as(who, "next")
        self.hub._set("agents", self.agent("gemini")["id"], aside="x")
        p = self.hub._project(self.pid)
        self.hub._add_task(p, 1, dict(self.hub._valid_task(PICTURE)), [], "todo")
        self.assertNotIn(self.owner(), ("gemini", None))

    def test_undo_brings_a_picture_back_exactly(self):
        old = png(20, 10, 7)
        self.draw(old)
        self.build(PICTURE)
        self.run_as("gemini", "next")
        self.draw(png(64, 64, 200))
        self.run_as("gemini", "done", "1", "made it")
        self.assertIn("64 x 64", self.task()["diff"])
        self.hub.human_call("undo", dict(id=self.task()["id"]))
        with open(os.path.join(self.dir, "art", "pond.png"), "rb") as f:
            self.assertEqual(f.read(), old)

    def test_the_owner_can_change_the_list(self):
        self.change("gemini", skills="none")
        self.change("qwen", skills="make images")
        self.build(PICTURE)
        self.assertEqual(self.owner(), "qwen")

    def add(self, **d):
        self.build(dict(title="T1", details="x", files=["src/a.py"], difficulty="easy", owner="claude"))
        self.hub.human_call("add_task", dict(dict(project=self.pid, title="Loose", details="do it", files=[], difficulty="", owner_id=None), **d))

    def test_image_tasks_go_to_a_model_that_is_known_to_see(self):
        class Ratings:
            has_vision = staticmethod(lambda name: "seer" in name)
            rank_score = staticmethod(lambda name: 0)
            summary_for = staticmethod(lambda name: "")
        self.hub.ratings = Ratings()
        for name, model in (("claude", "openrouter/x/blind"), ("gemini", "openrouter/x/seer")):
            self.hub._set("agents", self.agent(name)["id"], model=model, strength=3, skills="", cost="free" if name == "claude" else "high")
        rank = lambda: [x[1]["name"] for x in self.hub._rank([self.hub._agent(self.agent(n)["id"]) for n in ("claude", "gemini")], 3,  # noqa: E731
                                                             job={"prefer": "balanced", "awaited": 0, "needs": ["read images"]})]
        self.assertEqual(rank(), ["gemini"])
        self.hub.no_vision.add(self.agent("gemini")["id"])          # it turned a picture down, whatever the list says
        self.assertEqual(self.hub._can_do(self.hub._agent(self.agent("gemini")["id"])), [])
        self.assertEqual(sorted(rank()), ["claude", "gemini"])      # nobody can, so someone makes a simple version

    def test_a_task_without_files_or_difficulty(self):
        self.add(owner_id=self.agent("gemini")["id"])
        text = self.run_as("gemini", "next")
        self.assertIn("work out which files it has to change, also new ones and how hard it is", text)
        self.assertIn("First say what", self.run_as("gemini", "done", "2", "x", ok=False))
        self.assertIn("Add the files", self.run_as("gemini", "needs", "2", "--easy", ok=False))
        self.assertIn("how hard", self.run_as("gemini", "needs", "2", "art/pond.png", ok=False))
        self.run_as("gemini", "needs", "2", "art/pond.png,", "src/b.py", "--hard")
        self.assertEqual((self.task(2)["files"], self.task(2)["difficulty"], self.owner(2)), (["art/pond.png", "src/b.py"], "hard", "gemini"))
        self.assertIn("ONLY CHANGE THESE FILES:\n- art/pond.png\n- src/b.py", self.run_as("gemini", "next"))
        self.draw(png(5, 5))
        self.run_as("gemini", "done", "2", "did it")
        self.assertIn("5 x 5", self.task(2)["diff"])

    def test_files_that_someone_uses_make_it_wait(self):
        self.add(owner_id=self.agent("gemini")["id"], difficulty="easy")
        self.run_as("claude", "next")
        self.assertNotIn("how hard", self.run_as("gemini", "next"))
        self.run_as("gemini", "needs", "2", "src/**")
        self.assertNotIn("Loose", self.run_as("gemini", "next"))
        self.assertIn("waiting for task 1", self.task(2)["blocked"])
        self.run_as("claude", "note", "1", "Left: run the tests")
        told = self.run_as("gemini", "next")
        self.assertIn("is with claude", told)
        self.assertNotIn("run the tests", told)                     # it took that as its own work
        self.assertIn("run the tests", self.run_as("gemini", "ask", "claude"))

    def test_a_task_that_is_too_hard_goes_to_a_stronger_agent(self):
        self.add()
        who = self.owner(2)
        self.hub._set("agents", self.agent(who)["id"], strength=3)
        self.run_as(who, "next")
        self.run_as(who, "needs", "2", "src/z.py", "--hard")
        self.assertNotEqual(self.owner(2), who)
        self.assertIn("found it hard", self.task(2)["why"])

    def test_conversations_are_named_after_the_agent_and_its_task(self):
        self.build(dict(PICTURE, title='Pond & "moon" %PATH%'))
        a, p = self.hub._one("SELECT * FROM agents WHERE name='gemini'"), self.hub._project(self.pid)
        self.assertEqual(self.hub._run_title(a, p), "Swampnet gemini 1. Pond moon PATH")

    def test_tasks_of_a_removed_agent_go_to_someone_else(self):
        t = lambda n, who, **d: dict(dict(title=f"T{n}", details="x", files=[f"src/{n}.py"], difficulty="easy", owner=who), **d)  # noqa: E731
        self.build(t(1, "claude"), t(2, "qwen", after=[1]))
        self.hub.human_call("remove_agent", dict(id=self.agent("qwen")["id"]))
        self.assertIn(self.owner(2), ("claude", "gemini"))
        self.hub.db.execute("UPDATE tasks SET owner_id=NULL WHERE num=2")       # as an older version left it
        self.assertIn(self.owner(2), ("claude", "gemini"))


if __name__ == "__main__":
    unittest.main()
