import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, files  # noqa: E402


class SetUpOnce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "db")
        self.hub = core.Hub(self.path, human="Sam", wait_seconds=0)

    def tearDown(self):
        self.hub.db.close()
        self.tmp.cleanup()

    def do(self, action, **d):
        return self.hub.human_call(action, d)

    def project(self, **d):
        return self.do("create_project", **dict(dict(name="P", folder=self.tmp.name), **d))["id"]

    def agents(self, pid):
        return {a["name"]: a for a in self.hub.state(pid)["agents"]}

    def team(self):
        return {m["name"]: m for m in self.hub.state()["team"]}

    def test_a_project_gets_a_copy_of_whoever_is_picked(self):
        one = self.do("add_agent", project=0, name="claude", account="Work", wake="watcher")["id"]
        self.do("add_agent", project=0, name="claude-2", family="claude", account="work 2", wake="self")
        pid = self.project(auto=True, members=[one])
        a = self.agents(pid)["claude"]
        self.assertEqual((a["member_id"], a["wake"], a["account_id"]), (one, "watcher", self.team()["claude"]["account_id"]))
        self.assertNotEqual(a["badge"], self.team()["claude"]["badge"])
        self.do("pick", project=pid, members=[self.team()["claude-2"]["id"]])
        self.assertEqual(self.agents(pid)["claude-2"]["wake"], "self")
        with self.assertRaisesRegex(core.Oops, "already"):
            self.do("pick", project=pid, members=[one])
        with self.assertRaises(core.Oops):
            self.do("pick", project=pid, members=[a["id"]])            # not someone on the team
        self.assertFalse(self.hub.agent_call(self.team()["claude"]["badge"], "next", [])["ok"])

    def test_a_change_to_the_team_counts_in_its_projects(self):
        one = self.do("add_agent", project=0, name="claude", family="claude", strength=5, model="Opus", wake="watcher")["id"]
        auto, manual = self.project(auto=True, members=[one]), self.project(name="Q", members=[one])
        self.assertEqual(self.agents(manual)["claude"]["wake"], "self")
        here = self.agents(auto)["claude"]["id"]
        self.do("update_agent", id=here, family="claude", strength=3, model="Opus", wake="watcher")     # for this project only
        self.do("update_agent", id=one, family="claude", strength=5, model="Haiku", wake="self")
        self.assertEqual([(self.agents(p)["claude"]["model"], self.agents(p)["claude"]["strength"], self.agents(p)["claude"]["wake"]) for p in (auto, manual)],
                         [("Haiku", 3, "self"), ("Haiku", 5, "self")])
        self.do("remove_agent", id=one)
        self.assertEqual((self.team(), list(self.agents(auto))), ({}, ["claude"]))

    def test_switching_to_automatic_keeps_who_is_set_to_pasting(self):
        ids = [self.do("add_agent", project=0, name=n, wake=w)["id"] for n, w in (("claude", "watcher"), ("gemini", "self"))]
        pid = self.project(members=ids)
        self.do("update_project", project=pid, auto=True)
        self.assertEqual([a["wake"] for a in self.agents(pid).values()], ["watcher", "self"])
        self.do("set_wake", id=self.agents(pid)["gemini"]["id"], wake="watcher")
        self.assertEqual(self.agents(pid)["gemini"]["wake"], "watcher")

    def test_switching_one_leaves_the_others_and_the_last_one_ends_automatic(self):
        ids = [self.do("add_agent", project=0, name=n, wake="watcher")["id"] for n in ("claude", "gemini", "dory")]
        self.hub.db.execute("UPDATE agents SET runs_on='launchpad' WHERE name='dory'")
        pid, other = self.project(auto=True, members=ids), self.project(name="Q", auto=True, members=ids)
        now = lambda p: ([a["wake"] for a in self.agents(p).values()], self.hub.state(p)["project"]["auto"])  # noqa: E731
        for n, name in enumerate(("claude", "gemini", "dory"), 1):
            self.do("set_wake", id=self.agents(pid)[name]["id"], wake="self")
            self.assertEqual(now(pid), (["self"] * n + ["watcher"] * (3 - n), int(n < 3)))
        self.assertEqual(now(other), (["watcher"] * 3, 1))
        self.do("update_project", project=pid, auto=True)
        self.assertEqual(now(pid), (["watcher"] * 3, 1))
        for i in ids:
            self.do("update_agent", id=i, wake="self")                 # on the team, so in both projects
        self.assertEqual((now(pid), now(other)), ((["self"] * 3, 0),) * 2)
        self.do("update_project", project=pid, auto=True)              # asked for, so it is for all of them
        self.assertEqual(now(pid), (["watcher"] * 3, 1))

    def test_agents_from_before_become_the_team(self):
        for n in ("First", "Second"):
            self.project(name=n, agents=[dict(name="claude", account="Claude", model=n), dict(name="dory", family="qwen", cost="free")])
        self.hub.db.execute("UPDATE agents SET family='dory', runs_on='launchpad', card='d', machine=NULL WHERE name='dory'")
        self.hub.db.execute("ALTER TABLE agents DROP COLUMN member_id")
        self.hub.db.commit()
        self.hub.db.close()
        self.hub = core.Hub(self.path, human="Sam", wait_seconds=0)
        team = self.team()
        self.assertEqual(sorted(team), ["claude", "dory"])
        self.assertEqual((team["claude"]["model"], team["dory"]["card"], team["dory"]["runs_on"]), ("Second", "d", "launchpad"))
        pids = [p["id"] for p in self.hub.state()["projects"]]
        self.assertEqual({self.agents(p)["claude"]["member_id"] for p in pids}, {team["claude"]["id"]})
        self.assertEqual({self.agents(p)["claude"]["wake"] for p in pids}, {"self"})         # they go on as they were
        new = self.agents(self.project(name="Third", auto=True, members=[team["dory"]["id"]]))["dory"]
        self.assertEqual(core.model_of(new), core.model_of(self.agents(pids[0])["dory"]))    # the same record

    def test_follow_setting_tracks_each_project(self):
        one = self.do("add_agent", project=0, name="claude", family="claude", wake="follow")["id"]
        two = self.do("add_agent", project=0, name="gemini", family="gemini", wake="self")["id"]
        pid = self.project(auto=True, members=[one, two])
        other = self.project(name="Q", auto=False, members=[one, two])
        self.assertEqual((self.agents(pid)["claude"]["wake"], self.agents(pid)["gemini"]["wake"]), ("watcher", "self"))
        self.assertEqual((self.agents(other)["claude"]["wake"], self.agents(other)["gemini"]["wake"]), ("self", "self"))
        self.do("update_project", project=pid, auto=False)
        self.assertEqual((self.agents(pid)["claude"]["wake"], self.agents(pid)["gemini"]["wake"]), ("self", "self"))
        self.do("update_project", project=pid, auto=True)
        self.assertEqual((self.agents(pid)["claude"]["wake"], self.agents(pid)["gemini"]["wake"]), ("watcher", "self"))

    def test_every_file_counts_in_a_big_project(self):
        for i in range(210):
            os.makedirs(os.path.join(self.tmp.name, "big", str(i), "node_modules"))
            for j in range(100):
                open(os.path.join(self.tmp.name, "big", str(i), f"{j}.txt"), "w").close()
        self.assertEqual(len(files.walk(os.path.join(self.tmp.name, "big"))), 21000)


if __name__ == "__main__":
    unittest.main()
