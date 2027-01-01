"""Messages that go into an agent's own conversation, now or after its task, and what happens when one isn't read."""
import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
import test_swampnet as base  # noqa: E402
import test_watcher  # noqa: E402
from app import direct, swamp  # noqa: E402


class Mail(base.Project):
    def setUp(self):
        super().setUp()
        self.build(self.T1)
        self.assertIn("YOUR TASK: 1.", self.run_as("qwen", "next"))
        self.hub._set("agents", self.id("qwen"), wake="watcher", talk="ses_1")

    def say(self, body="use blue", **d):
        self.hub.human_call("say", dict(d, project=self.pid, to="qwen", body=body))

    def running(self, *more):
        return self.hub.agent_call(self.badges["qwen"], "running", ["0", *more])

    def mail(self):
        return [(r["job"], bool(r["read_at"])) for r in self.state()["mail"]]

    def later(self, seconds):
        real = time.time
        return mock.patch.object(time, "time", lambda: real() + seconds)

    def events(self):
        return " ".join(m["body"] for m in self.state()["messages"] if m["sender"] == "Swampnet")

    def test_now_goes_into_the_conversation_once(self):
        self.say()
        r = self.running("live")
        self.assertEqual(r["text"], "mail")
        self.assertIn("use blue", r["mail"])
        self.assertIn("COMES FIRST", r["mail"])
        self.assertEqual(self.running("live")["text"], "")
        self.assertEqual(self.mail(), [("", False)])
        self.hub.agent_call(self.badges["qwen"], "ack", [r["upto"]])
        self.assertEqual(self.mail(), [("", True)])
        self.assertEqual(self.agent("qwen")["rush"], 0)
        self.assertNotIn("use blue", self.run_as("qwen", "next"))

    def test_other_apps_are_stopped_and_go_on(self):
        self.say()
        self.assertEqual(self.running()["text"], "stop")
        self.assertEqual(self.running()["text"], "")
        self.assertIn("use blue", self.run_as("qwen", "next"))
        self.assertEqual(self.mail(), [("", True)])

    def test_without_a_conversation_to_go_on_with_it_gets_longer(self):
        self.hub._set("agents", self.id("qwen"), talk="")
        self.say()
        self.assertEqual(self.running()["text"], "")
        with self.later(direct.LATE + 1):
            self.assertEqual(self.running()["text"], "stop")

    def test_an_unread_one_interrupts_and_says_so(self):
        self.say()
        self.running("live")
        with self.later(direct.READ_WITHIN + 2):
            self.assertEqual(self.running("live")["text"], "stop")
            self.assertIn("hadn't read the last message", self.events())
            self.hub.agent_call(self.badges["qwen"], "watching", ["claude", "start"])
            self.assertEqual(self.running("live")["text"], "")       # it gets time to fetch it by itself
        with self.later(direct.READ_WITHIN + direct.LATE * 2 + 70):
            self.assertEqual(self.running()["text"], "")             # never in a circle
            self.assertIn("still hasn't read", self.events())

    def test_after_this_task(self):
        self.say("then do the docs", when="task")
        self.say("and use blue")
        self.assertEqual(self.mail()[1:], [("task 1", False)])
        r = self.running("live")
        self.assertIn("use blue", r["mail"])
        self.assertNotIn("docs", r["mail"])
        self.hub.agent_call(self.badges["qwen"], "ack", [r["upto"]])
        self.assertNotIn("docs", self.run_as("qwen", "note", "1", "half"))
        self.assertEqual(self.mail()[1:], [("task 1", False)])        # a newer one that was read doesn't count for it
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        self.assertIn("docs", self.run_as("qwen", "next"))
        self.assertEqual(self.mail(), [("", True)] * 2)

    def test_after_a_task_that_gets_stuck_or_moves(self):
        self.say("then do the docs", when="task")
        self.run_as("qwen", "stuck", "1", "no idea")
        self.assertIn("docs", self.run_as("qwen", "next"))

    def test_send_now_for_one_that_waits(self):
        self.say("then do the docs", when="task")
        self.assertIn("gets it now", self.hub.human_call("send_now", dict(project=self.pid, to="qwen"))["said"])
        self.assertIn("docs", self.running("live")["mail"])

    def test_interrupt_now(self):
        self.say()
        self.running("live")
        self.hub.human_call("send_now", dict(project=self.pid, to="qwen"))
        self.assertEqual(self.running("live")["text"], "stop")

    def test_nothing_to_interrupt_when_it_waits_or_is_paused(self):
        self.hub.human_call("hold", dict(project=self.pid))
        self.say()
        self.assertEqual(self.agent("qwen")["rush"], 0)


TALKS = """import json, os, subprocess, sys, threading, time
if "--help" in sys.argv:
    print('--input-format --replay-user-messages --resume --permission-mode <mode> (choices: "acceptEdits", "auto")')
    sys.exit()
say = lambda **d: print(json.dumps(d), flush=True)
with open(os.environ["STARTS"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
text = json.loads(sys.stdin.readline())["message"]["content"]
say(type="assistant", session_id="s-1", message={"content": [{"type": "text", "text": "on it"}]})
subprocess.run(text.split("The command is: ")[1].split(), capture_output=True)
got = json.loads(sys.stdin.readline())
say(type="user", isReplay=True, uuid=got["uuid"], message=got["message"])
say(type="assistant", session_id="s-1", message={"content": [{"type": "text", "text": "HEARD " + got["message"]["content"]}]})
say(type="result", session_id="s-1")
assert sys.stdin.readline() == ""
"""


class Claude(test_watcher.Watcher):
    """The real watcher, with an app that takes messages on its input."""

    def stand_in(self, name):
        stand_ins.stand_in(self.bin, name, TALKS)

    def test_a_message_reaches_the_run_that_is_on(self):
        self.wake("claude", "watcher")
        self.watch("claude")
        self.say("claude", "begin")
        self.until(lambda: self.agent("claude")["read_upto"] and any(m["body"] == "on it" for m in self.hub.state(self.pid)["messages"]))
        self.until(lambda: all(r["read_at"] for r in self.hub.state(self.pid)["mail"]))
        self.hub.human_call("say", dict(project=self.pid, to="claude", body="use blue"))
        self.until(lambda: any(m["kind"] == "output" and "HEARD" in m["body"] and "use blue" in m["body"] for m in self.hub.state(self.pid)["messages"]))
        self.until(lambda: all(r["read_at"] for r in self.hub.state(self.pid)["mail"]))
        with open(self.starts) as f:
            self.assertEqual(len(f.readlines()), 1)                  # it was never stopped


class OpenCode(unittest.TestCase):
    """What is sent to OpenCode 2's server, and when a message counts as read."""

    def test_read_once_it_left_the_inbox_and_a_step_began(self):
        inbox, got = [], []

        class Web(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def answer(self, data):
                body = json.dumps({"data": data}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer(inbox)

            def do_POST(self):
                got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                inbox.append({"id": "msg_1"})
                self.answer(inbox[-1])
        web = HTTPServer(("127.0.0.1", 0), Web)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        with mock.patch.object(swamp.subprocess, "Popen", side_effect=OSError):
            live = swamp.OpenCodeServer("b", "opencode", ".", {})
        self.assertFalse(live.ready)
        live.url = f"http://127.0.0.1:{web.server_address[1]}"
        told = []
        with mock.patch.object(swamp, "tell", lambda *a: told.append(a) or True), mock.patch.object(swamp, "TALK", ["ses_1"]):
            self.assertTrue(live.ready and live.give("use blue", 7))
            self.assertEqual(got, [("/api/session/ses_1/prompt", {"text": "use blue", "delivery": "steer"})])
            live.check()
            inbox.clear()
            live.check()
            self.assertEqual(told, [])
            time.sleep(0.02)
            live.saw({"type": "step_start"})
            live.check()
        self.assertEqual(told, [("b", "ack", 7)])


for cls, parent in ((Mail, base.Project), (Claude, test_watcher.Watcher)):
    for name in dir(parent):
        if name.startswith("test_") and name not in cls.__dict__:
            setattr(cls, name, None)
del cls, parent                             # or its tests would run here too

if __name__ == "__main__":
    unittest.main()
