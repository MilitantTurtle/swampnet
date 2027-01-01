import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import core, openrouter, routing  # noqa: E402


class HungWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "proj")
        os.makedirs(self.dir)
        self.hub = core.Hub(os.path.join(self.tmp.name, "swampnet.db"), "python swamp.py", "User", wait_seconds=0)
        self.pid = self.hub.human_call("create_project", dict(name="P", folder=self.dir, agents=[
            dict(name="worker", family="glm", strength=4, cost="low"),
            dict(name="backup", family="claude", strength=5, cost="high"),
        ]))["id"]
        self.worker = self.agent("worker")
        self.backup = self.agent("backup")
        now = time.time()
        self.hub._set("agents", self.worker["id"], joined_at=now, last_seen=now, awake=1) if False else None
        self.hub._set("agents", self.worker["id"], joined_at=now, last_seen=now, asleep=0)
        self.hub._set("agents", self.backup["id"], joined_at=now, last_seen=now, asleep=0)
        self.hub._set("projects", self.pid, phase="building")
        self.hub.human_call("add_task", dict(project=self.pid, title="Build kernel", details="Do it", files=["src/a.py"], difficulty="medium", owner_id=self.worker["id"]))
        self.tid = self.hub._one("SELECT id FROM tasks WHERE project_id=? AND num=1", self.pid)["id"]
        self.hub._set("tasks", self.tid, status="doing", started_at=now - 7200)
        self.hub.began = now - 7200

    def tearDown(self):
        self.hub.db.close()
        self.tmp.cleanup()

    def agent(self, name):
        return self.hub._one("SELECT * FROM agents WHERE project_id=? AND name=?", self.pid, name)

    def test_recent_activity_prevents_hung_flag(self):
        now = time.time()
        self.hub._set("agents", self.worker["id"], ran_at=now - 10 * 3600, heard_at=now - 59 * 60, last_seen=now)
        st = self.hub.state(self.pid)
        w = next(a for a in st["agents"] if a["name"] == "worker")
        self.assertIsNone(w["hung_since"])
        self.assertFalse(any("no log activity" in m["body"] for m in st["messages"]))

    def test_a_task_that_changes_hands_starts_a_new_hour(self):
        now = time.time()
        for a in (self.worker, self.backup):
            self.hub._set("agents", a["id"], ran_at=now - 10 * 3600, heard_at=now - 2 * 3600, last_seen=now)
        self.hub.human_call("task", dict(id=self.tid, do="pass"))
        st = self.hub.state(self.pid)
        self.assertEqual(st["tasks"][0]["owner_id"], self.backup["id"])
        self.assertIsNone(next(a for a in st["agents"] if a["name"] == "backup")["hung_since"])
        self.assertFalse(any("no log activity" in m["body"] for m in st["messages"]))
        self.hub.handed_at[self.tid] = now - 3700                  # an hour later it does count
        self.assertIsNotNone(next(a for a in self.hub.state(self.pid)["agents"] if a["name"] == "backup")["hung_since"])

    def test_log_lines_do_not_push_out_what_people_said(self):
        with self.hub.lock:
            self.hub._post(self.pid, "User", "Use the blue one")
            for i in range(700):
                self.hub._post(self.pid, "worker", f"line {i}", "User", kind="output")
            self.hub._post(self.pid, "User", "And the big one")
        got = self.hub.state(self.pid)["messages"]
        self.assertEqual([m["body"] for m in got if m["kind"] == "chat"], ["Use the blue one", "And the big one"])
        self.assertEqual(sum(m["kind"] == "output" for m in got), 300)
        self.assertEqual([m["id"] for m in got], sorted(m["id"] for m in got))

    def test_heartbeat_cannot_hide_one_hour_silence_and_output_clears_it(self):
        now = time.time()
        self.hub._set("agents", self.worker["id"], ran_at=now - 10 * 3600, heard_at=now - 61 * 60, last_seen=now)
        st = self.hub.state(self.pid)
        w = next(a for a in st["agents"] if a["name"] == "worker")
        self.assertIsNotNone(w["hung_since"])
        self.assertEqual(w["hung_task"], self.tid)
        # Posted exactly once across repeated ticks
        self.hub.state(self.pid)
        alerts = [m for m in self.hub.state(self.pid)["messages"] if "no log activity" in m["body"]]
        self.assertEqual(len(alerts), 1)

        # Any new message from log immediately clears hung status
        self.hub.agent_call(self.agent("worker")["badge"], "output", ["still working"])
        w2 = next(a for a in self.hub.state(self.pid)["agents"] if a["name"] == "worker")
        self.assertIsNone(w2["hung_since"])

    def test_paused_project_not_flagged_and_pass_hands_task_over(self):
        now = time.time()
        self.hub._set("agents", self.worker["id"], ran_at=now - 10 * 3600, heard_at=now - 61 * 60, last_seen=now)
        self.hub._set("projects", self.pid, paused=1)
        w = next(a for a in self.hub.state(self.pid)["agents"] if a["name"] == "worker")
        self.assertIsNone(w["hung_since"])

        self.hub._set("projects", self.pid, paused=0)
        self.hub.human_call("task", dict(id=self.tid, do="pass"))
        t = self.hub._one("SELECT * FROM tasks WHERE id=?", self.tid)
        self.assertEqual(t["owner_id"], self.backup["id"])

    def test_hung_alert_dedupes_heartbeat_rounding_jitter(self):
        now = time.time()
        self.hub._set("agents", self.worker["id"], ran_at=now - 10 * 3600, heard_at=now - 61 * 60, last_seen=now)
        self.hub.state(self.pid)
        # Simulate heard_at drifting by +1s from integer silence rounding
        self.hub._set("agents", self.worker["id"], heard_at=now - 61 * 60 + 1)
        alerts = [m for m in self.hub.state(self.pid)["messages"] if "no log activity" in m["body"]]
        self.assertEqual(len(alerts), 1)

    def test_lingering_watcher_after_stop_is_closed_once_silent(self):
        badge = self.agent("worker")["badge"]
        self.hub._set("agents", self.worker["id"], wake="watcher")
        with self.hub.lock:
            self.hub._idle(self.hub._badge(badge), "Nothing right now.")
        # Still within grace window
        self.assertEqual(self.hub._running(badge, ["30"])["text"], "")
        # Past grace window on server, but app still printing output
        self.hub.stopped_at[self.worker["id"]] = time.time() - core.IDLE_END_SECS - 5
        self.assertEqual(self.hub._running(badge, ["10"])["text"], "")
        # Past grace window AND app silent for IDLE_END_SECS
        self.assertEqual(self.hub._running(badge, [str(core.IDLE_END_SECS + 1)])["text"], "stop")
        msgs = [m["body"] for m in self.hub.state(self.pid)["messages"] if "stayed open" in m["body"]]
        self.assertEqual(len(msgs), 1)
        # Active agent (not asleep) is never stopped even if silent
        self.hub._set("agents", self.worker["id"], asleep=0)
        self.hub.stopped_at[self.worker["id"]] = time.time() - core.IDLE_END_SECS - 5
        self.assertEqual(self.hub._running(badge, [str(core.IDLE_END_SECS + 1)])["text"], "")


class TierTests(unittest.TestCase):
    def test_five_cost_tiers_and_six_strength_levels(self):
        self.assertEqual(openrouter.cost_of(0, 0), "free")
        self.assertEqual(openrouter.cost_of(0.2, 0.5), "low")
        self.assertEqual(openrouter.cost_of(1.5, 4.0), "medium")
        self.assertEqual(openrouter.cost_of(4.0, 20.0), "high")       # blended = 8.0
        self.assertEqual(openrouter.cost_of(10.0, 30.0), "very_high") # blended = 15.0

        mid = dict(id=1, family="glm", strength=4, cost="low")
        top = dict(id=2, family="claude", strength=6, cost="very_high")
        self.assertEqual(routing.STRENGTH_FOR, {"basic": 1, "easy": 2, "medium": 3, "hard": 4, "very_hard": 5, "extreme": 6})
        # Ordinary hard task goes to strength 4 low-cost agent, saving strength 6 very_high
        hard_rank = routing.rank([(mid, None, 0), (top, None, 0)], routing.STRENGTH_FOR["hard"])
        self.assertEqual(hard_rank[0][1]["id"], 1)
        # Extreme task goes to strength 6 top-tier agent
        ext_rank = routing.rank([(mid, None, 0), (top, None, 0)], routing.STRENGTH_FOR["extreme"])
        self.assertEqual(ext_rank[0][1]["id"], 2)

    def test_hub_accepts_strength_6_very_high_and_extreme_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "proj")
            os.makedirs(proj)
            hub = core.Hub(os.path.join(tmp, "swampnet.db"), "python swamp.py", "User", wait_seconds=0)
            try:
                pid = hub.human_call("create_project", dict(name="P", folder=proj, agents=[]))["id"]
                hub.human_call("add_agent", dict(project=pid, name="apex", family="claude", strength=9, cost="very_high"))
                a = hub._one("SELECT * FROM agents WHERE project_id=? AND name='apex'", pid)
                self.assertEqual((a["strength"], a["cost"]), (6, "very_high"))
                hub._set("projects", pid, phase="building")
                hub.human_call("add_task", dict(project=pid, title="Hardest", details="x", files=["a.py"], difficulty="extreme"))
                t = hub._one("SELECT * FROM tasks WHERE project_id=? AND num=1", pid)
                self.assertEqual(t["difficulty"], "extreme")
            finally:
                hub.db.close()

    def test_best_lead_uses_ratings_db_to_break_strength_ties(self):
        class FakeRatings:
            def rank_score(self, model_name):
                return {"high-model": 95, "low-model": 60}.get(model_name, 0)

            def summary_for(self, model_name):
                return {"high-model": "coding 59, intel 59", "low-model": "coding 40"}.get(model_name, "")

        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "proj")
            os.makedirs(proj)
            hub = core.Hub(os.path.join(tmp, "swampnet.db"), "python swamp.py", "User", wait_seconds=0)
            try:
                hub.ratings = FakeRatings()
                pid = hub.human_call("create_project", dict(name="P", folder=proj, agents=[
                    dict(name="first", family="claude", model="low-model", strength=5, cost="high"),
                    dict(name="second", family="gemini", model="high-model", strength=5, cost="high"),
                ]))["id"]
                now = time.time()
                for a in hub._agents(pid):
                    hub._set("agents", a["id"], joined_at=now, last_seen=now, asleep=0)
                st = hub.state(pid)
                self.assertEqual(st["project"]["suggested_lead"]["name"], "second")
                self.assertEqual(st["project"]["suggested_lead"]["why"], "coding 59, intel 59")
            finally:
                hub.db.close()


if __name__ == "__main__":
    unittest.main()
