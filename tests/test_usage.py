"""Reset days, the last known number, asking agents, and how full a conversation is."""
import json
import os
import sys
import time
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import files, routing, swamp, usage  # noqa: E402


def at(*parts):
    return datetime(*parts).timestamp()


class Repeats(unittest.TestCase):
    def test_next_reset(self):
        self.assertEqual(usage.next_reset("week", at(2026, 12, 7, 9), at(2026, 12, 27, 12)), at(2026, 12, 28, 9))
        self.assertEqual(usage.next_reset("day", at(2026, 12, 27, 9), at(2026, 12, 27, 9)), at(2026, 12, 28, 9))
        self.assertEqual(usage.next_reset("week", at(2027, 1, 4, 9), at(2026, 12, 27)), at(2027, 1, 4, 9))
        self.assertEqual(usage.next_reset("month 31", at(2026, 12, 31, 9), at(2027, 2, 1)), at(2027, 2, 28, 9))
        self.assertEqual(usage.next_reset("month 31", at(2027, 2, 28, 9), at(2027, 3, 1)), at(2027, 3, 31, 9))


class Accounts(base.Project):
    def setUp(self):
        super().setUp()
        a = self.agent("claude")
        self.hub.human_call("update_agent", dict(id=a["id"], family="claude", account="Claude"))

    def agent(self, name):
        return next(a for a in self.state()["agents"] if a["name"] == name)

    def acc(self):
        return next(a for a in self.state()["accounts"] if a["name"] == "Claude")

    def set(self, **values):
        return self.hub.human_call("update_account", dict(id=self.acc()["id"], **values))

    def later(self, seconds):
        now = time.time()
        return mock.patch("time.time", lambda: now + seconds)

    def test_a_weekly_reset_fills_it_up_again_every_week(self):
        when = int(time.time()) + 3600
        self.set(left_pct=12, resets_at=when, every="week")
        self.assertEqual((self.acc()["left_pct"], self.acc()["cycle_at"]), (12, when))
        with self.later(7200):
            acc = self.acc()
            self.assertEqual((acc["left_pct"], acc["was"], acc["updated_at"], acc["source"]), (100, 12, when, "reset"))
            self.assertEqual(datetime.fromtimestamp(acc["resets_at"]).weekday(), datetime.fromtimestamp(when).weekday())
            self.set(left_pct=40)
        with self.later(8 * 86400):
            self.assertEqual((self.acc()["left_pct"], self.acc()["was"]), (100, 40))

    def test_the_reset_of_a_shorter_limit_claims_nothing(self):
        when = int(time.time()) + 5 * 86400
        self.set(resets_at=when, every="week")
        self.run_as("claude", "usage", "2", str(time.time() + 3600))
        self.assertLess(self.acc()["resets_at"], when)
        with self.later(7200):
            acc = self.acc()
            self.assertEqual((acc["left_pct"], acc["was"], acc["resets_at"]), (None, 2, when))

    def test_weekly_and_five_hour_limits_are_kept_apart(self):
        now = int(time.time())
        week, short = now + 5 * 86400, now + 3600
        self.run_as("claude", "usage", json.dumps({"five_hour": [2, short], "seven_day": [60, week], "seven_day_opus": [55, week]}))
        acc = self.acc()
        self.assertEqual((acc["left_pct"], acc["resets_at"], acc["short_left"], acc["short_resets"]), (55, week, 2, short))
        self.state()
        self.assertTrue(self.agent("claude")["out"])                          # either one stops it
        with self.later(3700):
            acc = self.acc()
            self.assertEqual((acc["left_pct"], acc["resets_at"], acc["short_left"], acc["short_source"]), (55, week, 100, "reset"))
            self.state()
            self.assertFalse(self.agent("claude")["out"])
        with self.later(6 * 86400):
            self.assertEqual((self.acc()["left_pct"], self.acc()["was"]), (100, 55))

    def test_a_typed_five_hour_limit_ends_by_itself(self):
        self.set(left_pct=50, short_left=20, short_stop=25)
        self.state()
        self.assertTrue(self.agent("claude")["out"])
        with self.assertRaises(files.Oops):
            self.set(short_resets=time.time() + 9 * 3600)
        with self.later(5 * 3600 + 5):
            self.assertEqual((self.acc()["short_left"], self.acc()["left_pct"]), (100, 50))
        self.set(short_left="")
        self.assertIsNone(self.acc()["short_left"])

    def test_an_agent_can_say_both(self):
        self.ask()
        self.assertIn("short 80", self.run_as("claude", "next"))
        self.assertIn("left 40", self.run_as("claude", "short", "70%"))
        self.run_as("claude", "left", "30")
        self.assertEqual((self.acc()["short_left"], self.acc()["left_pct"]), (70, 30))

    def test_who_is_careful_and_who_stops(self):
        acc = lambda **k: dict(dict(left_pct=60, resets_at=None, policy="normal"), **k)  # noqa: E731
        why = lambda need=4, **k: bool(routing.wary(acc(**k), need, now=1000))  # noqa: E731
        self.assertEqual([why(), why(left_pct=19), why(left_pct=19, resets_at=1000 + 3600), why(left_pct=19, policy="spend"), why(left_pct=19, soft_at=10)],
                         [False, True, False, False, False])
        self.assertEqual([why(short_left=30), why(1, short_left=30), why(short_left=30, short_resets=1600), why(3, short_left=30)], [True, False, False, False])
        stops = lambda **k: routing.limited(acc(**k), now=1000)  # noqa: E731
        self.assertEqual([stops(left_pct=6), stops(left_pct=5), stops(left_pct=5, resets_at=1060), stops(left_pct=8, stop_at=10), stops(short_left=10), stops(short_left=11)],
                         ["", "week", "week", "week", "short", ""])

    def test_a_low_week_gets_only_what_others_cannot_do(self):
        me, other, weak = (dict(id=n, family="claude", strength=x, cost="high") for n, x in ((1, 5), (2, 4), (3, 3)))
        order = lambda need: [a["id"] for _, a, _ in routing.rank([(me, dict(left_pct=15, resets_at=None, policy="normal"), 0), (other, None, 2), (weak, None, 0)], need, now=1000)]  # noqa: E731
        self.assertEqual(order(4), [2, 1, 3])
        self.assertEqual(order(5)[0], 1)

    def test_near_the_five_hour_limit_its_tasks_go_to_others(self):
        t = lambda n, d: dict(title=f"T{n}", details="x", files=[f"src/{n}.py"], difficulty=d, owner="claude")  # noqa: E731
        self.build(t(1, "medium"), t(2, "medium"), t(3, "hard"))
        self.hub.db.execute("UPDATE tasks SET why='' ")
        self.assertIn("YOUR TASK: 1", self.run_as("claude", "next"))
        back = int(time.time()) + 7200
        self.run_as("claude", "usage", json.dumps({"five_hour": [30, back]}))      # enough for a medium one, not for a hard one
        names = {a["id"]: a["name"] for a in self.state()["agents"]}
        owners = lambda: [names[self.task(n)["owner_id"]] for n in (1, 2, 3)]  # noqa: E731
        self.assertEqual(owners(), ["claude", "claude", "gemini"])
        self.run_as("claude", "usage", json.dumps({"five_hour": [8, back]}))
        self.assertEqual(owners(), ["claude", "gemini", "gemini"])
        a = self.agent("claude")
        self.assertEqual((a["out"], a["back"]), ("short", back))
        self.assertIn("YOUR TASK: 1", self.run_as("claude", "next"))               # it may finish what it is on
        self.assertFalse(os.path.exists(os.path.join(self.dir, "HANDOVER.md")))
        with self.later(7300):
            self.assertFalse(self.agent("claude")["out"])

    def test_it_has_reset_brings_an_agent_back(self):
        when = int(time.time()) + 86400
        self.set(left_pct=1, resets_at=when, every="week")
        self.state()
        self.assertTrue(self.agent("claude")["out"])
        self.hub.human_call("reset_account", dict(id=self.acc()["id"]))
        self.state()
        self.assertFalse(self.agent("claude")["out"])
        self.assertEqual((self.acc()["left_pct"], self.acc()["was"], self.acc()["resets_at"]), (100, 1, when))

    def test_a_date_in_the_past_does_not_count_as_a_reset(self):
        self.set(left_pct=12)
        with self.assertRaises(files.Oops):
            self.set(resets_at=time.time() - 60)
        self.assertEqual(self.acc()["left_pct"], 12)

    def ask(self):
        self.hub.human_call("update_project", dict(project=self.pid, ask_usage=True))
        self.hub.db.execute("UPDATE accounts SET updated_at=1")

    def test_asking_is_off_until_chosen(self):
        self.assertNotIn("left unknown", self.run_as("claude", "next"))

    def test_an_agent_is_asked_once_and_may_not_know(self):
        self.set(left_pct=55)
        self.ask()
        self.assertIn("left unknown", self.run_as("claude", "next"))
        self.run_as("claude", "left", "unknown")
        self.assertEqual((self.acc()["left_pct"], self.acc()["unsure"]), (55, "claude"))
        self.assertNotIn("left unknown", self.run_as("claude", "next"))
        self.assertNotIn("left unknown", self.run_as("qwen", "next"))         # free, so there is nothing to ask
        self.assertNotIn("left unknown", self.run_as("gemini", "next"))       # Antigravity can't see it

    def test_an_agents_answer_is_kept(self):
        self.ask()
        self.run_as("claude", "left", "lots", ok=False)
        self.run_as("claude", "left", "40", "2020-01-01 09:00", ok=False)
        soon = datetime.fromtimestamp(int(time.time()) + 7200)
        self.run_as("claude", "left", "40%", soon.isoformat(" "))
        acc = self.acc()
        self.assertEqual((acc["left_pct"], acc["source"], acc["resets_at"]), (40, "agent", soon.timestamp()))
        self.run_as("gemini", "left", "30")                                   # it had no account yet
        self.assertEqual([a["left_pct"] for a in self.state()["accounts"] if a["name"] == "Google"], [30])


class Context(unittest.TestCase):
    ABOUT = json.dumps({"model": "launchpad/current", "context": 65536, "port": 8000})

    def test_counts_and_notices_when_it_was_shortened(self):
        _, env = swamp.chosen_model(self.ABOUT, [], {})
        out, sent = swamp.OpenCodeOutput("x", env), []
        with mock.patch.object(swamp, "call", lambda d, t: sent.append(d["args"])):
            # As OpenCode 1.19 reports it: the 10000 is the summary being written
            for n in (19000, 28000, 48000, 10000, 19000, 28000):
                out.show(json.dumps({"type": "step_finish", "part": {"tokens": {"input": n - 1050, "output": 50, "reasoning": 0,
                                                                              "cache": {"read": 1000, "write": 0}}}}))
        self.assertEqual(sent, [[19000, 49152, 0], [28000, 49152, 0], [48000, 49152, 0], [10000, 49152, 1], [19000, 49152, 1], [28000, 49152, 1]])

    def test_a_model_that_swampnet_did_not_choose(self):
        self.assertEqual(swamp.OpenCodeOutput("x", {}).full, 0)

    def test_shows_tool_details_thinking_and_messages(self):
        import io
        from contextlib import redirect_stdout
        out, buf = swamp.OpenCodeOutput("x", {}), io.StringIO()
        sent = []
        with mock.patch.object(swamp, "tell", lambda *a: sent.append(a)), redirect_stdout(buf):
            out.show(json.dumps({"type": "reasoning", "part": {"text": "Checking file"}}))
            out.show(json.dumps({"type": "tool_use", "part": {"tool": "read", "state": {"title": "read", "input": {"path": "src/a.py"}}}}))
            out.show(json.dumps({"type": "tool_use", "part": {"tool": "shell", "state": {"title": "List files", "input": {"command": "ls"}}}}))
            out.show(json.dumps({"type": "text", "part": {"text": "Done reading."}}))
        printed = buf.getvalue()
        self.assertIn("[thinking]\nChecking file\n[/thinking]", printed)
        self.assertIn("  [read] src/a.py", printed)
        self.assertIn("  [shell] List files", printed)
        self.assertIn("[message]\nDone reading.\n[/message]", printed)
        self.assertEqual(sent, [("x", "output", "Done reading.")])


class OnTheCard(base.Project):
    def test_context_is_shown_until_the_next_start(self):
        self.run_as("qwen", "context", "41000", "49152", "1")
        a = next(a for a in self.state()["agents"] if a["name"] == "qwen")
        self.assertEqual((a["ctx_used"], a["ctx_full"], a["ctx_short"]), (41000, 49152, 1))
        self.run_as("qwen", "watching", "opencode", "start")
        a = next(a for a in self.state()["agents"] if a["name"] == "qwen")
        self.assertEqual((a["ctx_used"], a["ctx_short"]), (None, 0))


if __name__ == "__main__":
    unittest.main()
