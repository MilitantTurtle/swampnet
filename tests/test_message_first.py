"""What a busy agent is told when its human writes to it: the message comes before the work."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402

NOW = "Do the task now."
FIRST = "MESSAGE COMES FIRST"


class MessageFirst(base.Project):
    def setUp(self):
        super().setUp()
        self.build(self.T1)
        self.assertIn(NOW, self.run_as("qwen", "next"))

    def say(self, body, to="all"):
        self.hub.human_call("say", dict(project=self.pid, to=to, body=body))

    def test_message_replaces_do_the_task_now(self):
        self.say("wait for claude")
        text = self.run_as("qwen", "next")
        self.assertLess(text.index("wait for claude"), text.index(FIRST))
        self.assertLess(text.index(FIRST), text.index("YOUR TASK: 1."))
        self.assertNotIn(NOW, text)
        self.assertIn('stuck 1 "waiting', text)
        again = self.run_as("qwen", "next")          # once it's read, the task is as before
        self.assertIn(NOW, again)
        self.assertNotIn(FIRST, again)

    def test_message_with_a_note_or_grow(self):
        for cmd in (("note", "1", "half done"), ("grow", "1", "src/more.py")):
            self.assertIn("Carry on with the task.", self.run_as("qwen", *cmd))
            self.say("wait for claude", "qwen")
            text = self.run_as("qwen", *cmd)
            self.assertIn(FIRST, text)
            self.assertNotIn("Carry on with the task.", text)

    def test_words_from_an_agent_change_nothing(self):
        self.run_as("claude", "say", "qwen", "the colour is blue")
        text = self.run_as("qwen", "next")
        self.assertIn("the colour is blue", text)
        self.assertIn(NOW, text)
        self.assertNotIn(FIRST, text)

    def test_waiting_lasts_until_it_is_given_back(self):
        self.say("wait for claude", "qwen")
        self.run_as("qwen", "next")
        self.run_as("qwen", "stuck", "1", "waiting, because User asked")
        a = self.hub._one("SELECT * FROM agents WHERE project_id=? AND name='qwen'", self.pid)
        p = self.hub._project(self.pid)
        self.assertEqual(self.hub._due(a, p), "")    # nothing starts it again
        t = self.state()["tasks"][0]
        self.hub.human_call("task", dict(id=t["id"], do="back", note="go on"))
        self.assertIn("go on", self.run_as("qwen", "next"))

    def test_a_review_is_not_handed_back(self):
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        self.hub._tick(self.hub._project(self.pid))
        t = self.hub._one("SELECT * FROM tasks WHERE project_id=? AND num=1", self.pid)
        self.assertEqual(t["status"], "review")
        name = self.hub._agent(t["reviewer_id"])["name"]
        self.say("wait", name)
        text = self.run_as(name, "next")
        self.assertIn("REVIEW TASK 1", text)
        self.assertIn(FIRST, text)
        self.assertNotIn("stuck 1", text)


if __name__ == "__main__":
    unittest.main()
