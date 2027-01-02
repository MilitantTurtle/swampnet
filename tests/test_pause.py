"""Pausing agents, letting them go on, sending a message now, and going on in the same conversation."""
import json
import os

import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
import test_swampnet as base  # noqa: E402
import test_watcher  # noqa: E402
from app import core, swamp  # noqa: E402


class Holds(base.Project):
    def setUp(self):
        super().setUp()
        self.build(self.T1)
        self.assertIn("YOUR TASK: 1.", self.run_as("qwen", "next"))

    def row(self, name):
        return self.hub._one("SELECT * FROM agents WHERE project_id=? AND name=?", self.pid, name)

    def act(self, action, **d):
        return self.hub.human_call(action, dict(d, project=self.pid))

    def due(self, name):
        return self.hub._due(self.row(name), self.hub._project(self.pid))

    def hand_in(self):
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        self.state()

    def test_a_paused_agent_stops_and_keeps_its_task(self):
        self.act("hold", agents=[self.row("qwen")["id"]])
        badge = self.row("qwen")["badge"]
        self.assertEqual(self.hub.agent_call(badge, "running", ["0"])["text"], "stop")
        self.assertIn("has paused you", self.run_as("qwen", "note", "1", "half done"))
        self.assertIn("paused you", self.run_as("qwen", "next"))
        self.assertEqual(self.due("qwen"), "")
        t = self.state()["tasks"][0]
        self.assertEqual((t["status"], t["owner_id"]), ("doing", self.row("qwen")["id"]))
        self.assertEqual(self.row("claude")["hold"], "")           # nobody else
        self.act("release")
        self.assertIn("YOUR TASK: 1.", self.run_as("qwen", "next"))

    def test_after_this_task(self):
        self.act("hold", when="task")
        self.assertEqual((self.row("qwen")["hold"], self.row("claude")["hold"]), ("after", "now"))      # claude had nothing in hand
        self.assertIn("YOUR TASK: 1.", self.run_as("qwen", "next"))
        self.hand_in()
        self.assertEqual(self.row("qwen")["hold"], "now")

    def test_others_go_on_by_themselves_when_it_finishes(self):
        q = self.row("qwen")["id"]
        self.act("hold", until=q)
        self.assertEqual((self.row("qwen")["hold"], self.row("claude")["hold"]), ("", "now"))
        self.hand_in()
        self.assertEqual(self.row("claude")["hold"], "")

    def test_everyone_waits_after_one_finishes(self):
        q = self.row("qwen")["id"]
        self.act("hold", when=q)
        self.assertEqual(self.row("claude")["hold"], "")
        self.hand_in()
        self.assertEqual((self.row("qwen")["hold"], self.row("claude")["hold"]), ("", "now"))
        self.act("pause", paused=False)                            # the Resume button frees everybody
        self.assertEqual(self.row("claude")["hold"], "")

    def test_a_planned_pause_can_be_called_off(self):
        self.act("hold", when=self.row("qwen")["id"], agents=[self.row("claude")["id"], self.row("qwen")["id"]])
        self.act("release")
        self.hand_in()
        self.assertEqual(self.row("claude")["hold"], "")

    def test_what_makes_no_sense_is_refused(self):
        q, c = self.row("qwen")["id"], self.row("claude")["id"]
        for d in (dict(until=c), dict(when=c), dict(agents=[q], until=q), dict(agents=[]), dict(agents=[999]), dict(when=q, until=q)):
            with self.assertRaises(core.Oops):
                self.act("hold", **d)
        self.act("hold", agents=[q])
        with self.assertRaises(core.Oops):                         # it would never finish
            self.act("hold", agents=[c], until=q)

    def test_new_work_goes_to_others(self):
        p = self.hub._project(self.pid)
        self.act("hold", agents=[self.row("claude")["id"]])
        self.assertNotIn("claude", [a["name"] for a in self.hub._team(p)])
        self.act("hold")
        self.assertIn("claude", [a["name"] for a in self.hub._team(p)])      # unless nobody is left

    def test_send_now_interrupts_once(self):
        badge = self.row("qwen")["badge"]
        self.hub._set("agents", self.row("qwen")["id"], wake="watcher")
        self.assertIn("read already", self.act("send_now", to="qwen")["said"])
        self.act("send_now", to="qwen", body="use blue")
        self.assertEqual(self.hub.agent_call(badge, "running", ["0"])["text"], "stop")
        self.assertEqual(self.hub.agent_call(badge, "running", ["0"])["text"], "")
        self.assertIn("use blue", self.run_as("qwen", "next"))

    def test_send_now_is_not_needed_once_it_is_read(self):
        badge = self.row("qwen")["badge"]
        self.hub._set("agents", self.row("qwen")["id"], wake="watcher")
        self.act("send_now", to="qwen", body="use blue")
        r = self.hub.agent_call(badge, "next", [])
        self.hub.agent_call(badge, "ack", [r["ack"]])
        self.assertEqual(self.hub.agent_call(badge, "running", ["0"])["text"], "")

    def test_send_now_says_when_it_cannot(self):
        self.hub._set("agents", self.row("qwen")["id"], wake="self")
        self.assertIn("can't be interrupted", self.act("send_now", to="qwen", body="hello")["said"])
        self.act("hold", agents=[self.row("qwen")["id"]])
        self.assertIn("press Resume", self.act("send_now", to="qwen", body="hello")["said"])

    def test_a_paused_agent_that_waits_reads_it_after_resume(self):
        a = self.row("qwen")
        self.hub._set("agents", a["id"], wake="self")
        self.hub.polling[a["id"]] = 1
        self.assertIn("read already", self.act("send_now", to="qwen", body="hello")["said"])
        self.act("hold", agents=[a["id"]])
        self.assertIn("press Resume", self.act("send_now", to="qwen")["said"])
        self.assertEqual(self.due("qwen"), "")
        self.act("release")
        self.assertIn("message", self.due("qwen"))
        self.act("pause", paused=True, one=True)
        self.assertIn("press Resume", self.act("send_now", to="qwen")["said"])

    def test_which_conversation_is_kept(self):
        a, badge = self.row("qwen"), self.row("qwen")["badge"]
        p = self.hub._project(self.pid)
        kept = lambda what="task 1": self.hub._unfinished_talk(self.row("qwen"), p, what)
        self.hub.agent_call(badge, "talk", ["ses_1"])
        self.assertEqual(kept(), "ses_1")
        self.act("hold", agents=[a["id"]])
        self.hub.agent_call(badge, "talk", [])                     # it was told to stop and did
        self.assertEqual(kept(), "ses_1")
        self.hub.agent_call(badge, "talk", ["", "lost"])
        self.assertEqual(kept(), "")
        self.act("release")
        self.hub.agent_call(badge, "talk", ["ses_2"])
        self.hand_in()
        self.assertEqual(kept(), "")                               # other work, so a new one
        self.assertEqual(kept("message 5"), "ses_2")
        self.hub.agent_call(badge, "talk", [])                     # the run ended by itself
        self.assertEqual(kept("message 5"), "")


TALKS = """import json, os, subprocess, sys, time
if "--help" in sys.argv:
    print('--output-format --format --standalone --thinking --permission-mode <mode> (choices: "acceptEdits", "auto")')
    sys.exit()
name, a = os.path.basename(sys.argv[0]).split("_")[0], sys.argv[1:]
with open(os.environ["STARTS"], "a") as f:
    f.write(json.dumps(a) + "\\n")
flag = {"claude": "--resume", "agy": "--conversation", "opencode": "--session"}[name]
old = a[a.index(flag) + 1] if flag in a else ""
if old and os.path.exists(os.environ["STARTS"] + ".gone"):
    if name == "claude":
        print(json.dumps({"type": "result", "is_error": True, "session_id": old}), flush=True)
    sys.exit(1)
sid = old or "s-1"
print(json.dumps({"claude": {"type": "assistant", "session_id": sid, "message": {"content": [{"type": "text", "text": "on it"}]}},
    "agy": {"event": "step_update", "step_update": {"conversation_id": sid, "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "on it"}},
    "opencode": {"type": "text", "sessionID": sid, "part": {"text": "on it"}}}[name]), flush=True)
prompt = next(x for x in a if "The command is: " in x)
text = subprocess.run(prompt.split("The command is: ")[1].split(), capture_output=True, text=True).stdout
if "take your time" in text:
    time.sleep(60)
"""


class Conversations(test_watcher.Watcher):
    """The real watcher, with apps that report which conversation they are in."""

    def stand_in(self, name):
        stand_ins.stand_in(self.bin, name, TALKS)

    def begin(self, name):
        self.wake(name, "watcher")
        w = self.watch(name)
        self.say(name, "take your time")
        self.runs(1)
        self.until(lambda: self.hub._one("SELECT talk FROM agents WHERE name=? AND project_id=?", name, self.pid)["talk"] == "s-1")
        return w

    def runs(self, n):
        def lines():
            if not os.path.exists(self.starts):
                return []
            with open(self.starts) as f:
                return [json.loads(x) for x in f]
        self.until(lambda: len(lines()) >= n)
        return lines()

    def read(self, name):
        return lambda: self.agent(name)["read_upto"] >= max(m["id"] for m in self.hub.state(self.pid)["messages"] if m["sender"] == "Sam" and m["kind"] == "chat")

    def test_send_now_goes_on_in_the_same_conversation(self):
        for n, (name, flag) in enumerate((("claude", "--resume"), ("antigravity", "--conversation"))):
            if os.path.exists(self.starts):
                os.remove(self.starts)
            self.begin(name)
            self.until(self.read(name))
            self.assertIn("same conversation", self.hub.human_call("send_now", dict(project=self.pid, to=name, body="use blue"))["said"])
            last = self.runs(2)[1]
            self.assertEqual(last[last.index(flag) + 1], "s-1")
            self.assertTrue(any("You were stopped" in x for x in last))
            self.until(self.read(name))

    def test_a_lost_conversation_starts_a_new_one(self):
        self.begin("claude")
        self.until(self.read("claude"))
        open(self.starts + ".gone", "w").close()
        self.hub.human_call("send_now", dict(project=self.pid, to="claude", body="use blue"))
        runs = self.runs(3)
        self.assertIn("--resume", runs[1])
        self.assertNotIn("--resume", runs[2])
        self.until(self.read("claude"))
        self.assertEqual((self.agent("claude")["trouble"], self.agent("claude")["aside"]), ("", ""))

    def test_a_pause_ends_the_app_and_its_watcher_waits(self):
        w = self.begin("claude")
        self.until(self.read("claude"))
        a = self.agent("claude")["id"]
        self.hub.human_call("hold", dict(project=self.pid, agents=[a]))
        self.until(lambda: self.agent("claude")["there"])
        self.hub.human_call("say", dict(project=self.pid, to="claude", body="more"))
        time.sleep(1)
        self.assertEqual(len(self.runs(1)), 1)                     # it stays paused, also with news
        self.assertIsNone(w.poll())
        self.hub.human_call("release", dict(project=self.pid))
        self.assertIn("--resume", self.runs(2)[1])


# only what is new here, not the tests it builds on
for name in dir(test_watcher.Watcher):
    if name.startswith("test_") and name not in Conversations.__dict__:
        setattr(Conversations, name, None)
for name in dir(base.Project):
    if name.startswith("test_") and name not in Holds.__dict__:
        setattr(Holds, name, None)


class Output(unittest.TestCase):
    def test_antigravity_pieces_are_put_together(self):
        told = []
        with mock.patch.object(swamp, "tell", lambda *a: told.append(a[1:]) or True):
            swamp.TALK[0] = ""
            out = swamp.AntigravityOutput("b")
            step = lambda **k: out.show(json.dumps({"event": "step_update", "step_update": dict(conversation_id="c-1", step_index=2, **k)}))
            out.show(json.dumps({"event": "init", "conversation_id": "c-1", "init": {}}))
            step(step_type="agent_response", state="ACTIVE", text_delta="Hel")
            step(step_type="agent_response", state="DONE", text_delta="lo")
            step(step_type="tool", state="DONE", tool_name="run_command", tool_info={"parameters": {"CommandLine": "ls"}})
            out.show("plain words")
        self.assertEqual(told, [("talk", "c-1"), ("output", "Hello")])
        for flag in (swamp.MIDWAY, swamp.GOING):
            flag.clear()
        swamp.TALK[0] = ""


if __name__ == "__main__":
    unittest.main()
