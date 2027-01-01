"""What is left of a plan that can't be read, and limits that an app reports."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import estimate, routing  # noqa: E402


class Estimates(base.Project):
    def setUp(self):
        super().setUp()
        g = self.agent("gemini")
        self.hub.human_call("update_agent", dict(id=g["id"], family="gemini", strength=4, cost="medium", model="", wake="self", account="Google"))

    def acc(self):
        self.state()
        return self.hub._account(self.agent("gemini"))

    def type(self, **d):
        self.hub.human_call("update_account", dict(d, id=self.acc()["id"]))

    def work(self, units):
        with self.hub.lock:
            self.hub._spend(self.hub._one("SELECT * FROM agents WHERE name='gemini'"), units)

    def test_a_typed_number_goes_down_and_the_rate_is_learned(self):
        self.type(left_pct=80)
        self.work(5)
        self.assertEqual(self.acc()["left_pct"], 75)
        self.type(left_pct=60)                                      # it was really four percent per unit
        self.assertEqual((self.acc()["rate"], self.acc()["left_pct"], self.acc()["spent"]), (4, 60, 0))
        self.work(5)
        self.assertEqual(self.acc()["left_pct"], 40)
        self.type(left_pct=50)                                      # and now two, so in between
        self.assertEqual(self.acc()["rate"], 3)
        self.work(100)
        self.assertEqual(self.acc()["left_pct"], 0)

    def test_a_guess_never_stops_an_agent(self):
        self.type(left_pct=30, short_left=50)
        self.work(100)
        self.assertEqual((self.acc()["left_pct"], self.acc()["short_left"]), (7, 12))
        self.assertFalse(self.agent("gemini")["out"])
        self.type(left_pct=3)
        self.assertEqual(self.agent("gemini")["out"], "week")

    def test_numbers_that_are_read_are_left_alone(self):
        with self.hub.lock:
            self.hub._record_usage(self.acc(), 70, "plan")
        self.work(10)
        self.assertEqual(self.acc()["left_pct"], 70)

    def test_numbers_that_are_read_teach_what_work_takes(self):
        def read(left):
            with self.hub.lock:
                self.hub._record_usage(self.acc(), left, "plan")
        read(70)
        self.work(1)
        read(68)                                                    # too little work to tell, so it is kept for the next time
        self.assertEqual((self.acc()["left_pct"], self.acc()["rate"]), (68, None))
        self.work(3)
        read(58)
        self.assertEqual((self.acc()["left_pct"], self.acc()["rate"], self.acc()["spent"]), (58, 3, 0))
        read(100)                                                   # its week started again
        self.assertEqual((self.acc()["rate"], self.acc()["spent"]), (3, 0))

    def test_what_was_learned_keeps_big_work_away(self):
        acc = lambda **d: dict(dict(left_pct=50, resets_at=None, policy="normal"), **d)  # noqa: E731
        self.assertEqual(routing.wary(acc(rate=3), 4), "")
        self.assertIn("may take about 65%", routing.wary(acc(rate=10), 5))
        self.assertEqual(routing.wary(acc(rate=10), 2), "")
        self.assertIn("5-hour", routing.wary(acc(short_left=30), 4))
        self.assertEqual(routing.wary(acc(short_left=30, short_rate=2), 4), "")
        self.assertIn("5-hour", routing.wary(acc(short_left=30, short_rate=8), 4))

    def test_a_reset_teaches_nothing(self):
        self.type(left_pct=80)
        self.work(5)
        self.hub.human_call("reset_account", dict(id=self.acc()["id"]))
        self.assertEqual((self.acc()["left_pct"], self.acc()["rate"], self.acc()["spent"]), (100, None, 0))

    def test_real_work_counts(self):
        self.type(left_pct=80)
        self.build(dict(title="T", details="x", files=["src/a.py"], difficulty="medium", owner="gemini"))
        before = self.acc()["left_pct"]
        self.run_as("gemini", "next")
        os.makedirs(os.path.join(self.dir, "src"), exist_ok=True)
        with open(os.path.join(self.dir, "src", "a.py"), "w") as f:
            f.write("x\n" * 60)
        self.run_as("gemini", "done", "1", "did it")
        self.assertLess(self.acc()["left_pct"], before)

    def test_a_limit_that_its_app_reports(self):
        self.build(dict(title="T", details="x", files=["src/a.py"], difficulty="easy", owner="gemini"))
        self.run_as("gemini", "failed", "Error: usage limit reached. Resets in 3h 10m.")
        a = self.agent("gemini")
        self.assertEqual((a["out"], a["fails"], a["aside"]), ("short", 0, ""))
        self.assertAlmostEqual(self.acc()["short_resets"] - time.time(), 11400, delta=60)
        with mock.patch("time.time", return_value=time.time() + 11500):
            self.assertFalse(self.agent("gemini")["out"])
        self.run_as("gemini", "failed", "You have reached your weekly limit, it resets in 2 days")
        self.assertEqual(self.agent("gemini")["out"], "week")
        self.run_as("claude", "failed", "The server is busy")
        self.assertEqual(self.agent("claude")["fails"], 1)

    def test_an_old_number_promises_less(self):
        acc = lambda days, **d: dict(dict(left_pct=95, resets_at=None, policy="normal", source="you", updated_at=time.time() - days * 86400), **d)  # noqa: E731
        points = lambda x: routing.score(dict(id=1, strength=4, cost="medium", family="gemini"), x, 4)[0]  # noqa: E731
        self.assertGreater(points(acc(0)), points(acc(3)))
        self.assertGreater(points(acc(3)), points(acc(9)))
        self.assertEqual(points(acc(9, source="plan")), points(acc(0)))

    def test_waits(self):
        for text, want in (("in 2 hours", 7200), ("Try again after 45 minutes", 2700), ("in 1 day", 86400), ("in a while", None), ("nothing", None)):
            self.assertEqual(estimate.wait_in(text), want, text)


if __name__ == "__main__":
    unittest.main()
