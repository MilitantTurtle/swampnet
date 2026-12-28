"""Which model, effort and helpers did a task."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import swamp, who  # noqa: E402


class WhoDid(base.Project):
    def finish(self, *more, who="claude"):
        os.makedirs(os.path.join(self.dir, "src"), exist_ok=True)
        with open(os.path.join(self.dir, "src", "a.py"), "a") as f:
            f.write("x\n")
        self.run_as(who, "done", "1", "did it", *more)
        return self.state()["tasks"][0]

    def start(self, who="claude"):
        self.build(dict(title="T", details="x", files=["src/a.py"], difficulty="easy", owner=who))
        return self.run_as(who, "next")

    def test_one_name_for_a_model(self):
        for said in ("claude-opus-5-6", "Opus 5.6", "Claude Opus 5.6", "claude-opus-5-6-20260101", "opus 5.6 [1m]"):
            self.assertEqual(who.plain(said), "Opus 5.6", said)
        for said, want in (("Claude 3.5 Sonnet", "Sonnet 3.5"), ("Gemini 3.5 Pro (High)", "Gemini 3.5 Pro"), ("gemini-3.5-pro-high", "Gemini 3.5 Pro"),
                           ("unknown", ""), ("openrouter/x/y-1:free", "openrouter/x/y-1:free"), ("Dory2.0 4B", "Dory2.0 4B")):
            self.assertEqual(who.plain(said), want)
        self.assertEqual((who.effort_in("Gemini 3.5 Pro (High)"), who.effort_in("xhigh"), who.effort_in("unknown")), ("high", "xhigh", ""))

    def test_a_pasted_agent_says_it_and_the_owner_can_correct_it(self):
        self.assertIn("--model MODEL --effort LEVEL", self.start())
        t = self.finish("--model", "Opus 5.6", "--effort", "high")
        self.assertEqual([t[k] for k in ("summary", "did_model", "did_by", "did_effort", "did_effort_by")], ["did it", "Opus 5.6", "says", "high", "says"])
        self.assertEqual(self.agent("claude")["now_model"], "Opus 5.6")
        self.hub.human_call("task", dict(id=t["id"], do="approve"))
        self.assertEqual([m["model"] for m in self.state()["scoreboard"]["authors"]], ["Opus 5.6"])
        self.hub.human_call("task", dict(id=t["id"], do="model", model="claude-haiku-5-5"))
        self.assertEqual([m["model"] for m in self.state()["scoreboard"]["authors"]], ["Haiku 5.5"])

    def test_not_saying_is_fine(self):
        self.start()
        self.assertEqual(self.finish("--model=unknown", "--effort=unknown")["did_model"], "")

    def test_what_the_app_reports_wins(self):
        self.hub._set("agents", self.agent("claude")["id"], wake="watcher")
        self.run_as("claude", "ran", "claude-haiku-5-5")
        self.assertNotIn("--model", self.start())
        t = self.finish("--model", "Opus 9")
        self.assertEqual((t["did_model"], t["did_by"]), ("Haiku 5.5", "app"))

    def test_helpers_stay_with_the_task(self):
        self.start()
        self.run_as("claude", "sub", "start", "haiku", "low", "sum up the log")
        self.run_as("claude", "helper", "t1", "claude-haiku-5-5", "", "sum up")
        self.run_as("claude", "sub", "done")
        self.run_as("claude", "helper", "t2", "", "", "look around")
        self.run_as("claude", "helper", "t2", "claude-opus-5-6")
        got = [(h["model"], h["effort"], h["job"], h["told"], h["seen"]) for h in self.finish()["helpers"]]
        self.assertEqual(got, [("Haiku 5.5", "low", "sum up the log", 1, 1), ("Opus 5.6", "", "look around", 0, 1)])
        self.assertTrue(any("without saying so" in m["body"] for m in self.state()["messages"]))

    def test_claude_code_report_is_read(self):
        told = []
        lines = [dict(type="assistant", message=dict(model="claude-opus-5-6", content=[dict(type="tool_use", name="Agent", id="t1", input=dict(description="look", model="haiku"))])),
                 dict(type="assistant", parent_tool_use_id="t1", message=dict(model="claude-haiku-5-5", content=[])),
                 dict(type="assistant", message=dict(model="claude-opus-5-6", content=[]))]
        with mock.patch.object(swamp, "tell", lambda *a: told.append(a[1:]) or True), mock.patch.dict(swamp.MODELS, clear=True):
            for x in lines:
                swamp.show(json.dumps(x), "b")
        self.assertEqual(told, [("ran", "claude-opus-5-6"), ("helper", "t1", "haiku", "", "look"), ("helper", "t1", "claude-haiku-5-5")])


if __name__ == "__main__":
    unittest.main()
