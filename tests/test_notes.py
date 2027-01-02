"""The handover: one writer, notes from the agents, and the owner's own words in the same file."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import core, handover, notes  # noqa: E402

MINE = "# My project\r\n\r\nFlash slot B only.\r\n\r\n## Rules\r\n\r\n- Never wipe.\r\n"


class Files(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.copies = os.path.join(self.tmp.name, "proj"), os.path.join(self.tmp.name, "copies")
        os.makedirs(self.dir)

    def put(self, text, name="HANDOVER.md"):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def get(self, name="HANDOVER.md", folder=None):
        with open(os.path.join(folder or self.dir, name), encoding="utf-8", newline="") as f:
            return f.read()

    def write(self, section="facts", **k):
        return handover.write(self.dir, "P", section, self.copies, **k)

    def test_a_new_one(self):
        self.assertEqual(self.write(), ("HANDOVER.md", ""))
        self.assertEqual(handover.theirs(self.get()).strip(), "")
        self.write("newer")
        self.assertIn("newer", self.get())
        self.assertNotIn("facts", self.get())
        self.assertFalse(os.path.exists(self.copies))

    def test_the_owners_words_stay_and_a_copy_is_first(self):
        self.put(MINE)
        name, copy = self.write("one\ntwo")
        self.assertEqual(self.get("HANDOVER-original.md", self.copies), MINE)
        self.assertEqual(copy, os.path.join(self.copies, "HANDOVER-original.md"))
        text = self.get()
        self.assertTrue(text.startswith(MINE))
        self.assertIn("one\r\ntwo", text)
        self.assertEqual(self.write("three"), ("HANDOVER.md", ""))
        self.assertTrue(self.get().startswith(MINE))
        self.assertEqual(len(os.listdir(self.copies)), 1)
        self.put(self.get().replace("slot B", "slot A") + "More below.\r\n")       # they wrote above and below it
        self.write("four")
        self.assertIn("slot A", self.get())
        self.assertTrue(self.get().endswith("More below.\r\n"))
        self.assertEqual(len(os.listdir(self.copies)), 2)
        self.assertEqual(self.get("HANDOVER-original.md", self.copies), MINE)

    def test_damaged_marks_change_nothing(self):
        for text in (MINE + handover.START + "\nx", MINE + handover.END, handover.END + MINE + handover.START, MINE + (handover.START + "\n" + handover.END) * 2):
            self.put(text)
            with self.assertRaises(ValueError):
                self.write()
            self.assertEqual(self.get(), text)

    def test_other_text_is_left_alone(self):
        path = os.path.join(self.dir, "HANDOVER.md")
        with open(path, "wb") as f:
            f.write(b"caf\xe9")
        with self.assertRaises(ValueError):
            self.write()
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"caf\xe9")

    def test_a_change_at_the_same_moment_is_not_lost(self):
        self.put(MINE)
        real = handover._keep

        def meanwhile(*a):
            out = real(*a)
            self.put(MINE + "typed just now")
            return out
        with mock.patch.object(handover, "_keep", meanwhile), self.assertRaises(OSError):
            self.write()
        self.assertEqual(self.get(), MINE + "typed just now")
        self.assertEqual(os.listdir(self.dir), ["HANDOVER.md"])

    def test_keep_mine_as_it_is(self):
        self.put(MINE)
        self.assertEqual(self.write(mine=True)[0], "HANDOVER-swampnet.md")
        self.assertEqual(self.get(), MINE)
        self.assertIn("HANDOVER.md. Read that too", self.get("HANDOVER-swampnet.md"))
        self.write()                         # changed their mind: one file again
        self.assertEqual(os.listdir(self.dir), ["HANDOVER.md"])
        self.assertIn("HANDOVER-swampnet.md", os.listdir(self.copies))
        self.write(mine=True)                # and back
        self.assertEqual(self.get().split(), MINE.split())

    def test_files_of_older_versions(self):
        self.put(handover.OLD_MARK + "\nold facts")
        self.write()
        self.assertNotIn("old facts", self.get())
        self.put(MINE)
        self.put(handover.OLD_MARK + "\nold facts", "HANDOVER-swampnet.md")
        self.write()
        self.assertEqual(os.listdir(self.dir), ["HANDOVER.md"])


class Notes(base.Project):
    def setUp(self):
        super().setUp()
        self.build(self.T1, self.T2)
        self.first = self.run_as("qwen", "next")
        self.assertIn("YOUR TASK: 1.", self.first)

    def act(self, action, **d):
        return self.hub.human_call(action, dict(d, project=self.pid))

    def file(self):
        with open(os.path.join(self.dir, "HANDOVER.md"), encoding="utf-8") as f:
            return f.read()

    def later(self, seconds):
        real = time.time
        return mock.patch.object(time, "time", lambda: real() + seconds)

    def test_notes_become_one_update(self):
        self.run_as("qwen", "tell", "blue, because red <!-- swampnet:end --> is taken")
        self.run_as("claude", "tell", "mind the trap")
        self.state()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "HANDOVER.md")))
        with self.later(notes.SOON + 1):
            self.state()
        self.assertIn("**qwen**, task 1 (", self.file())
        self.assertIn("mind the trap", self.file())
        self.assertEqual(handover.theirs(self.file()).strip(), "")        # a note can't end the section
        self.assertIn("so don't change it", self.first)

    def test_an_approved_task_updates_it(self):
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "made it blue")
        t = self.state()["tasks"][0]
        self.act("task", id=t["id"], do="approve")
        with self.later(notes.SOON + 1):
            self.state()
        self.assertIn("made it blue", self.file())

    def test_only_what_is_new_comes_with_later_tasks(self):
        self.write("HANDOVER.md", "# Mine\nStory.\n")
        self.assertIn("READ FIRST: HANDOVER.md", self.run_as("qwen", "next"))
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        self.run_as("gemini", "tell", "use the other driver")
        self.act("add_task", title="C", details="c", files=["src/c.py"], difficulty="easy", owner=self.id("qwen"))
        self.hub._set("tasks", self.state()["tasks"][0]["id"], status="done")
        text = self.run_as("qwen", "next")
        self.assertIn("YOUR TASK: 3.", text)
        self.assertNotIn("READ FIRST", text)
        self.assertIn("- gemini: use the other driver", text)

    def test_a_fresh_conversation_is_greeted_again(self):
        self.write("HANDOVER.md", "# Mine\nStory.\n")
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")                     # notes_upto is set now
        self.act("task", id=self.state()["tasks"][0]["id"], do="approve")
        self.act("add_task", title="C", details="c", files=["src/c.py"], difficulty="easy", owner=self.id("qwen"))
        self.assertIsNotNone(self.agent("qwen")["notes_upto"])
        self.hub._set("agents", self.id("qwen"), wake="watcher", talk="")     # its app ended; next run starts a new conversation
        peek = self.hub.agent_call(self.badges["qwen"], "peek", [])
        self.assertEqual(peek.get("resume"), "")                       # a fresh conversation
        self.assertIsNone(self.agent("qwen")["notes_upto"])            # so it will be greeted with the handover again
        text = self.run_as("qwen", "next")
        self.assertIn("YOUR TASK: 3.", text)
        self.assertIn("READ FIRST: HANDOVER.md", text)

    def test_a_resumed_conversation_is_not_greeted_again(self):
        self.write("HANDOVER.md", "# Mine\nStory.\n")
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        self.act("task", id=self.state()["tasks"][0]["id"], do="approve")
        self.act("add_task", title="C", details="c", files=["src/c.py"], difficulty="easy", owner=self.id("qwen"))
        self.hub._set("agents", self.id("qwen"), wake="watcher", talk="s9")
        self.run_as("qwen", "next")                                    # picks up task 3
        self.hub.agent_call(self.badges["qwen"], "peek", [])           # mid-task poll: it is in its conversation
        self.assertIsNotNone(self.agent("qwen")["notes_upto"])         # not reset, so no second greeting

    def test_agents_cannot_take_the_file(self):
        self.assertIn("tell", self.run_as("qwen", "grow", "1", "HANDOVER.md", ok=False))
        with self.assertRaises(core.Oops):
            self.hub._parse_plan(self.hub._project(self.pid), '[{"title": "x", "details": "y", "files": ["HANDOVER.md"]}]')

    def test_a_pause_with_a_note(self):
        self.act("hold", note=True)
        row = lambda n: self.hub._one("SELECT * FROM agents WHERE name=? AND project_id=?", n, self.pid)  # noqa: E731
        self.assertEqual((row("qwen")["hold"], row("claude")["hold"]), ("after", "now"))
        self.state()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "HANDOVER.md")))        # written last
        text = self.run_as("qwen", "next")
        self.assertIn("is pausing you", text)
        self.assertNotIn("YOUR TASK", text)
        self.assertIn("has paused you", self.run_as("qwen", "tell", "half of a is done"))
        self.state()
        self.assertEqual(row("qwen")["hold"], "now")
        self.assertIn("half of a is done", self.file())
        self.act("release")
        again = self.run_as("qwen", "next")
        self.assertIn("YOUR TASK: 1.", again)
        self.assertNotIn("is pausing you", again)        # that request is over

    def test_a_pause_does_not_wait_forever(self):
        self.act("hold", note=True)
        with self.later(notes.NOTE_TIME + 1):
            self.state()
        self.assertEqual(self.agent("qwen")["hold"], "now")
        self.assertIn("sent no note", self.file())

    def test_stop_all_writes_only_where_work_is_going_on(self):
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        self.hub.human_call("create_project", dict(name="Q", folder=other, agents=[dict(name="claude")]))
        self.act("pause", paused=True)
        self.assertEqual(os.listdir(other), [])
        self.assertIn("1. A", self.file())

    def test_a_file_in_use_is_tried_again(self):
        with mock.patch.object(handover, "_put", side_effect=PermissionError("in use")):
            self.act("hold")
            self.state()
            self.assertIn("in use", self.state()["messages"][-1]["body"])
        with self.later(61):
            self.state()
        self.assertIn("1. A", self.file())

    def test_it_can_be_called_off_or_pressed_twice(self):
        self.act("hold", note=True)
        self.act("release")
        self.assertNotIn("is pausing you", self.run_as("qwen", "next"))
        self.act("hold", note=True)
        self.act("hold", note=True)
        self.assertEqual(self.agent("qwen")["hold"], "now")


for name in dir(base.Project):
    if name.startswith("test_") and name not in Notes.__dict__:
        setattr(Notes, name, None)

if __name__ == "__main__":
    unittest.main()
