"""Tests for join APP [MODEL] [EFFORT], takeover log snippets, and project-scoped read-only logs."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402


TASK = dict(title="Widget", details="Build the widget", files=["widget.py"], difficulty="medium")


class JoinAndLogs(base.Project):
    def test_join_plain_keeps_existing_behavior(self):
        p = self.hub._project(self.pid)
        res = self.hub.agent_call(p["code"], "join", ["codex"])
        self.assertTrue(res["ok"], res)
        self.assertIn("You are codex.", res["text"])
        a = self.agent("codex")
        self.assertEqual(a["family"], "gpt")
        self.assertEqual(a["now_model"], "")
        self.assertEqual(a["now_effort"], "")

    def test_join_with_model_and_effort(self):
        p = self.hub._project(self.pid)
        res = self.hub.agent_call(p["code"], "join", ["antigravity", "helium", "high"])
        self.assertTrue(res["ok"], res)
        self.assertIn("You are antigravity-helium.", res["text"])
        a = self.agent("antigravity-helium")
        self.assertEqual(a["family"], "gemini")
        self.assertEqual(a["now_model"], "helium")
        self.assertEqual(a["now_model_by"], "says")
        self.assertEqual(a["now_effort"], "high")
        self.assertEqual(a["now_effort_by"], "says")
        # Duplicate while awake is refused with a suggestion.
        dup = self.hub.agent_call(p["code"], "join", ["antigravity", "helium", "high"])
        self.assertFalse(dup["ok"])
        self.assertIn("antigravity-helium-2", dup["text"])

    def test_join_effort_only_and_multiword_model(self):
        p = self.hub._project(self.pid)
        r1 = self.hub.agent_call(p["code"], "join", ["codex", "medium"])
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(self.agent("codex")["now_effort"], "medium")
        r2 = self.hub.agent_call(p["code"], "join", ["antigravity", "Gemini 4 Neon (XHigh)"])
        self.assertTrue(r2["ok"], r2)
        self.assertIn("You are antigravity-gemini-4-neon-xhigh.", r2["text"])
        a = self.agent("antigravity-gemini-4-neon-xhigh")
        self.assertEqual(a["family"], "gemini")
        self.assertEqual(a["now_model"], "Gemini 4 Neon")
        self.assertEqual(a["now_effort"], "xhigh")
        # App name wins over model name so Antigravity running Sonnet stays in gemini family.
        r3 = self.hub.agent_call(p["code"], "join", ["antigravity", "claude-sonnet-5.5", "high"])
        self.assertTrue(r3["ok"], r3)
        self.assertEqual(self.agent("antigravity-claude-sonnet-5-5")["family"], "gemini")
        # Non-app prefix like opencode still falls back to model name.
        r4 = self.hub.agent_call(p["code"], "join", ["opencode", "deepseek-v4.1-flash"])
        self.assertTrue(r4["ok"], r4)
        self.assertEqual(self.agent("opencode-deepseek-v4-1-flash")["family"], "deepseek")

    def test_join_shared_message_mentions_optional_args(self):
        p = self.hub._project(self.pid)
        msg = self.hub.shared_message(p)
        self.assertIn("join APP [MODEL] [EFFORT]", msg)
        self.assertIn("join antigravity helium high", msg)

    def test_pass_on_includes_recent_log_snippet(self):
        self.build(TASK)
        t = self.hub._one("SELECT * FROM tasks WHERE project_id=? AND num=1", self.pid)
        owner = self.hub._agent(t["owner_id"])
        self.run_as(owner["name"], "next")
        # Post 5 output messages; only the last 4 should be included, each trimmed to 300 chars.
        long_msg = "step five " + ("x" * 350)
        for i, body in enumerate(("step one", "step two", "step three", "step four", long_msg), 1):
            self.hub._post(self.pid, owner["name"], body, self.hub.human, kind="output")
        with self.hub.lock:
            self.hub._pass_on(self.hub._project(self.pid), self.hub._one("SELECT * FROM tasks WHERE id=?", t["id"]), owner, why="is testing")
        updated = self.hub._one("SELECT * FROM tasks WHERE id=?", t["id"])
        self.assertNotEqual(updated["owner_id"], owner["id"])
        self.assertEqual(updated["status"], "changes")
        self.assertNotIn("step one", updated["note"])
        self.assertIn("step two", updated["note"])
        self.assertIn("step three", updated["note"])
        self.assertIn("step four", updated["note"])
        self.assertIn("step five", updated["note"])
        self.assertIn("…", updated["note"])
        self.assertIn(f"RECENT LOG FROM {owner['name'].upper()}:", updated["note"])
        self.assertIn(f"logs {owner['name']}", updated["note"])
        # A second handover replaces the old takeover log block instead of stacking forever, while keeping real notes.
        self.hub._set("tasks", t["id"], note=updated["note"] + "\n\nKeep dark mode.")
        second = self.hub._agent(updated["owner_id"])
        self.hub._post(self.pid, second["name"], "second owner output", self.hub.human, kind="output")
        with self.hub.lock:
            self.hub._pass_on(self.hub._project(self.pid), self.hub._one("SELECT * FROM tasks WHERE id=?", t["id"]), second, why="paused")
        final = self.hub._one("SELECT * FROM tasks WHERE id=?", t["id"])
        self.assertIn(f"RECENT LOG FROM {second['name'].upper()}:", final["note"])
        self.assertNotIn(f"RECENT LOG FROM {owner['name'].upper()}:", final["note"])
        self.assertIn("Keep dark mode.", final["note"])

    def test_logs_command_scoped_to_project_and_filters(self):
        self.build(TASK)
        t = self.hub._one("SELECT * FROM tasks WHERE project_id=? AND num=1", self.pid)
        owner = self.hub._agent(t["owner_id"])
        other = next(name for name in self.badges if name != owner["name"])
        self.run_as(owner["name"], "next")
        self.hub._post(self.pid, owner["name"], "owner secret work note", self.hub.human, kind="output")
        self.hub._post(self.pid, owner["name"], "regular chat message", "all", kind="chat")
        self.hub._post(self.pid, other, "teammate output line", self.hub.human, kind="output")
        # Create a second project with its own output message that must never leak.
        p2 = self.hub.human_call("create_project", dict(name="Other", folder=self.dir))
        self.hub._post(p2["id"], owner["name"], "OTHER_PROJECT_SECRET", self.hub.human, kind="output")
        # Unfiltered logs in project 1
        all_out = self.run_as(other, "logs")
        self.assertIn("owner secret work note", all_out)
        self.assertIn("teammate output line", all_out)
        self.assertNotIn("regular chat message", all_out)
        self.assertNotIn("OTHER_PROJECT_SECRET", all_out)
        # Filter by agent name
        by_agent = self.run_as(other, "logs", owner["name"])
        self.assertIn("owner secret work note", by_agent)
        self.assertNotIn("teammate output line", by_agent)
        self.assertNotIn("OTHER_PROJECT_SECRET", by_agent)
        # Filter by task number
        by_task = self.run_as(other, "logs", "1")
        self.assertIn("owner secret work note", by_task)
        self.assertNotIn("teammate output line", by_task)
        self.assertNotIn("OTHER_PROJECT_SECRET", by_task)
        # Unknown agent / task fail cleanly
        bad_agent = self.hub.agent_call(self.badges[other], "logs", ["nobody"])
        self.assertFalse(bad_agent["ok"])
        bad_task = self.hub.agent_call(self.badges[other], "logs", ["99"])
        self.assertFalse(bad_task["ok"])


if __name__ == "__main__":
    unittest.main()
