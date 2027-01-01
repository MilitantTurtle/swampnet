import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, files, routing  # noqa: E402


class Scopes(unittest.TestCase):
    def test_overlap(self):
        yes = [("src/a.py", "src/a.py"), ("src/**", "src/a.py"), ("src", "src/a.py"), ("src/**", "src/ui/**"),
               ("SRC/A.py", "src/a.py"), ("**", "x/y.txt"), ("src/*.py", "src/a.py"), ("**/*.py", "src/**")]
        no = [("src/a.py", "src/b.py"), ("src/**", "tests/**"), ("*.md", "src/**"), ("src/*.py", "src/*.css"), ("src/a", "src/ab.py")]
        for a, b in yes:
            self.assertTrue(files.overlap(a, b) and files.overlap(b, a), (a, b))
        for a, b in no:
            self.assertFalse(files.overlap(a, b) or files.overlap(b, a), (a, b))

    def test_paths_outside_are_refused(self):
        for bad in ("../x", "/etc/passwd", "C:\\x", "a/../../b", ""):
            with self.assertRaises(ValueError):
                files.clean_scope(bad)
        self.assertEqual(files.clean_scope(".\\src\\ui\\"), "src/ui/**")


def agent(id, family, strength, cost):
    return dict(id=id, family=family, strength=strength, cost=cost)


def account(left=None, hours=None, policy="normal"):
    return dict(left_pct=left, resets_at=1000 + hours * 3600 if hours else None, policy=policy)


class Routing(unittest.TestCase):
    claude, gemini, qwen = agent(1, "claude", 5, "high"), agent(2, "gemini", 4, "medium"), agent(3, "qwen", 2, "free")

    def best(self, need, accounts=(None, None), **kw):
        team = [(self.claude, accounts[0], 0), (self.gemini, accounts[1], 0), (self.qwen, None, 0)]
        return routing.rank(team, need, now=1000, **kw)[0][1]["family"]

    def test_easy_work_goes_to_the_free_model(self):
        self.assertEqual(self.best(1), "qwen")

    def test_hard_work_does_not(self):
        self.assertEqual(self.best(4), "gemini")

    def test_usage_about_to_reset_gets_spent(self):
        self.assertEqual(self.best(4, (account(80, 5), account(80, 24 * 6))), "claude")

    def test_save_and_spend(self):
        self.assertEqual(self.best(4, (account(60, policy="spend"), account(60))), "claude")
        self.assertEqual(self.best(4, (account(60), account(60, policy="save"))), "claude")

    def test_empty_account_gets_nothing(self):
        self.assertEqual(self.best(4, (None, account(2, 48))), "claude")
        self.assertEqual(self.best(4, (None, account(2, -1))), "gemini")   # already reset

    def test_same_family_on_two_accounts(self):
        twin = dict(self.gemini, id=4)
        ranked = routing.rank([(self.gemini, account(2, 48), 0), (twin, account(90, 48), 0), (self.claude, None, 0)], 4, now=1000)
        self.assertNotIn(2, [a["id"] for _, a, _ in ranked])      # only the empty account is left out
        self.assertIn(4, [a["id"] for _, a, _ in ranked])
        review = routing.rank([(twin, account(90, 48), 0), (self.claude, account(30, 48), 0)], 4, avoid_family="gemini", now=1000)
        self.assertEqual(review[0][1]["family"], "claude")

    def test_reviewer_is_another_family(self):
        self.assertNotEqual(self.best(4, avoid_family="gemini"), "gemini")


class Project(unittest.TestCase):
    """A project with three agents, and shortcuts for driving them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "proj")
        os.makedirs(os.path.join(self.dir, "src"))
        self.write("src/a.py", "x = 1\n")
        self.hub = core.Hub(os.path.join(self.tmp.name, "db"), "swamp", "Sam", wait_seconds=0)
        self.pid = self.hub.human_call("create_project", dict(name="P", folder=self.dir, brief="Make it", agents=[
            dict(name="claude"), dict(name="gemini"), dict(name="qwen")]))["id"]
        self.badges = {a["name"]: a["badge"] for a in self.state()["agents"]}

    def tearDown(self):
        self.hub.db.close()
        self.tmp.cleanup()

    def write(self, path, text):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", newline="\n") as f:                # exactly this text, also on Windows
            f.write(text)

    def state(self):
        return self.hub.state(self.pid)

    def task(self, n):
        return next(t for t in self.state()["tasks"] if t["num"] == n)

    def run_as(self, who, cmd, *args, ok=True):
        r = self.hub.agent_call(self.badges[who], cmd, list(args))
        self.assertEqual(r["ok"], ok, r["text"])
        if r.get("ack"):
            self.hub.agent_call(self.badges[who], "ack", [r["ack"]])
        return r["text"]

    def agent(self, name):
        return next(a for a in self.state()["agents"] if a["name"] == name)

    def names(self, ids):
        return [a["name"] for a in self.state()["agents"] if a["id"] in ids]

    def plan(self, tasks, votes=("agree", "agree")):
        for who in self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))
        for who in self.names(self.state()["planning"]):
            self.assertIn("propose", self.run_as(who, "next"))
            self.run_as(who, "propose", "I could do some")
        self.lead = next(a["name"] for a in self.state()["agents"] if a["id"] == self.state()["project"]["lead_id"])
        self.assertIn("You are the lead", self.run_as(self.lead, "next"))
        self.run_as(self.lead, "plan", json.dumps(tasks))
        for who, v in zip([w for w in self.names(self.state()["planning"]) if w != self.lead], votes):
            self.run_as(who, *v.split("|"))

    def build(self, *tasks, test_cmd=""):
        self.hub.human_call("update_project", dict(project=self.pid, test_cmd=test_cmd))
        self.plan(list(tasks))
        self.hub.human_call("decide_plan", dict(project=self.pid, ok=True))

    T1 = dict(title="A", details="Edit a", files=["src/a.py"], difficulty="easy", owner="qwen")
    T2 = dict(title="B", details="Edit b", files=["src/b.py"], difficulty="medium", owner="gemini")

    def id(self, name):
        return next(a["id"] for a in self.state()["agents"] if a["name"] == name)


class Planning(Project):
    """Who plans, and what happens when one of them fails or goes silent."""

    def start(self, *here):
        for who in here or self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))

    def phase(self):
        return self.state()["project"]["phase"]

    def said(self):
        return [m["body"] for m in self.state()["messages"]]

    def pass_time(self, seconds):
        """As if everything so far had happened earlier."""
        self.hub.began -= seconds
        for d in (self.hub.left, self.hub.answered_at, self.hub.goal_at):
            for k in d:
                d[k] -= seconds
        for c in ("last_seen", "trouble_at", "retry_at", "heard_at", "ran_at"):
            self.hub.db.execute(f"UPDATE agents SET {c}={c}-?", (seconds,))

    def test_strong_agents_plan_and_the_rest_builds(self):
        self.start()
        self.assertEqual(sorted(self.names(self.state()["planning"])), ["claude", "gemini"])
        self.assertIn("claude, gemini", self.run_as("qwen", "next"))
        self.run_as("claude", "propose", "x")
        self.run_as("gemini", "propose", "y")
        self.assertEqual(self.phase(), "drafting")

    def test_the_strongest_of_a_weak_team_plans_alone(self):
        self.hub.db.execute("UPDATE agents SET strength=2")
        self.hub.db.execute("UPDATE agents SET strength=3 WHERE name='qwen'")
        self.start()
        self.assertEqual(self.names(self.state()["planning"]), ["qwen"])
        self.assertIn("You are the lead", self.run_as("qwen", "next"))

    def test_sam_can_pick_who_plans(self):
        self.hub.human_call("update_project", dict(project=self.pid, planners=[self.id("qwen"), self.id("gemini")]))
        self.start()
        self.assertIn("propose", self.run_as("qwen", "next"))
        self.assertNotIn("propose", self.run_as("claude", "next"))
        self.assertNotEqual(self.state()["project"]["lead_id"], self.id("claude"))

    def test_a_failing_agent_is_retried_then_set_aside(self):
        self.start()
        self.run_as("claude", "failed", "The model is busy", "429")
        a = self.state()["agents"][0]
        self.assertEqual((a["trouble"], a["aside"], a["fails"]), ("The model is busy.", "", 1))
        self.assertEqual(self.hub.agent_call(self.badges["claude"], "peek", [])["text"], "")      # not before its next try
        self.pass_time(70)
        self.assertIn("proposing", self.hub.agent_call(self.badges["claude"], "peek", [])["text"])
        self.run_as("claude", "failed", "Busy")
        self.run_as("gemini", "propose", "y")
        self.assertEqual(self.phase(), "proposing")
        self.run_as("claude", "failed", "Busy")                                # the third time
        s = self.state()
        self.assertEqual((s["agents"][0]["state"], s["project"]["phase"], s["project"]["lead_id"]), ("aside", "drafting", self.id("gemini")))
        self.assertTrue(any("without claude" in x for x in self.said()))
        self.pass_time(1000)
        self.run_as("gemini", "next")
        self.assertEqual(self.agent("claude")["aside"], "")                    # it may show whether it works again
        self.assertEqual(self.agent("claude")["fails"], 3)

    def test_what_a_retry_cannot_mend_waits_for_sam(self):
        self.start()
        self.run_as("claude", "failed", "No credit", "402")
        a = self.agent("claude")
        self.assertEqual((a["state"], a["retry_at"]), ("aside", None))
        self.assertNotIn("", self.said())
        self.hub.human_call("bring_back", dict(id=a["id"]))
        self.assertIn("propose", self.run_as("claude", "next"))

    def test_image_input_404_retries_instead_of_setting_aside(self):
        self.build(dict(self.T1, owner="qwen", difficulty="medium"))
        self.run_as("qwen", "next")
        self.run_as("qwen", "failed", "This model can't read images. No endpoints found that support image input", "404")
        a = self.agent("qwen")
        self.assertEqual((a["aside"], a["fails"]), ("", 1))
        self.assertIsNotNone(a["retry_at"])
        self.assertTrue(any("read images" in x for x in self.said()))
        self.pass_time(120)
        prompt = self.run_as("qwen", "next")
        self.assertIn("IMAGES: You can't read images directly.", prompt)
        self.assertIn("say claude", prompt)
        self.run_as("gemini", "failed", "The provider doesn't have this model. Model not found", "404")
        g = self.agent("gemini")
        self.assertEqual((g["state"], g["retry_at"]), ("aside", None))

    def test_an_aside_agent_gives_its_tasks_to_others(self):
        self.build(dict(self.T1, owner="auto", difficulty="hard"), dict(self.T2, owner="auto", difficulty="hard"))
        t = self.task(1)
        who = self.names([t["owner_id"]])[0]
        self.run_as(who, "next")
        self.run_as(who, "gaveup", "3")
        self.run_as("qwen", "next")
        self.assertNotEqual(self.task(2)["owner_id"], t["owner_id"])
        self.hub.human_call("set_aside", dict(id=self.id("qwen")))
        self.assertEqual(self.agent("qwen")["state"], "aside")

    def test_planning_goes_on_after_five_minutes_of_silence(self):
        self.start()
        self.run_as("gemini", "propose", "y")
        self.hub.db.execute("UPDATE agents SET asleep=0, last_seen=?, heard_at=? WHERE name='claude'", (time.time(), time.time()))
        self.pass_time(200)
        self.run_as("qwen", "next")
        self.assertEqual(self.phase(), "proposing")
        self.hub.human_call("update_project", dict(project=self.pid, go_on=0))
        self.pass_time(200)
        self.run_as("qwen", "next")
        self.assertEqual(self.phase(), "proposing")
        self.hub.human_call("update_project", dict(project=self.pid, go_on=5))
        self.run_as("qwen", "next")
        self.assertEqual((self.phase(), self.state()["project"]["lead_id"]), ("drafting", self.id("gemini")))

    def test_nothing_goes_on_without_any_answer(self):
        self.start()
        self.pass_time(9000)
        self.hub.agent_call(self.badges["qwen"], "peek", [])
        self.assertIn(self.phase(), ("proposing", "drafting"))
        self.assertFalse(any("Proposals are in" in x for x in self.said()))


class Flow(Project):
    def test_no_code_before_agreement(self):
        self.plan([self.T1])
        self.assertEqual(self.state()["project"]["phase"], "approval")
        self.assertIn("nothing for you", self.run_as("qwen", "next"))
        self.run_as("qwen", "done", "1", "did it", ok=False)

    def test_two_rounds_of_objections_go_to_sam(self):
        self.plan([self.T1], ("object|bad", "agree"))
        self.assertEqual(self.state()["project"]["phase"], "drafting")
        self.assertIn("bad", self.run_as(self.lead, "next"))
        self.run_as(self.lead, "plan", json.dumps([self.T1]))
        for who, v in zip([w for w in self.names(self.state()["planning"]) if w != self.lead], ("object|split it",)):
            self.run_as(who, *v.split("|"))
        self.assertEqual(self.state()["project"]["phase"], "approval")
        self.assertIn("nothing for you", self.run_as(self.lead, "next"))
        self.hub.human_call("decide_plan", dict(project=self.pid, ok=False))
        self.assertIn("split it", self.run_as(self.lead, "next"))

    def peek_quick(self, who):
        a = self.hub._badge(self.badges[who])
        return self.hub._pending(a, self.hub._project(self.pid))

    def test_a_question_everyone_likes_is_settled(self):
        self.build(self.T1)
        self.run_as("claude", "suggest", "use sqlite")
        for who in ("gemini", "qwen"):
            self.assertIn("QUESTION 1", self.run_as(who, "next"))
            self.run_as(who, "yes", "1")
        self.assertEqual(self.state()["questions"], [])
        self.assertIn("Everyone agreed", self.run_as("claude", "next"))

    def test_a_setting_can_settle_a_disagreement(self):
        self.build(self.T1)
        self.run_as("claude", "suggest", "dark mode only")
        self.run_as("gemini", "no", "1", "light is easier to read")
        self.run_as("qwen", "yes", "1")
        self.assertIn("could be a setting", self.run_as("claude", "next"))
        self.run_as("claude", "revise", "1", "--setting", "theme setting, follows the system by default")
        for who in ("gemini", "qwen"):
            self.assertIn("instead of choosing", self.run_as(who, "next"))
            self.run_as(who, "yes", "1")
        self.assertEqual(self.state()["decisions"][0]["decision"], "Made it a setting")

    def refused(self, ask_other=True, why="It breaks the layout"):
        self.build(self.T1)
        self.hub.human_call("update_project", dict(project=self.pid, ask_other=ask_other))
        self.assertIn("refuse 1", self.run_as("qwen", "next"))
        self.run_as("qwen", "refuse", "1", why)
        return self.task(1)

    def said(self, text):
        return any(text in m["body"] for m in self.state()["messages"])

    def test_another_agent_takes_a_declined_task(self):
        t = self.refused()
        self.assertEqual(t["status"], "refused")
        self.assertTrue(self.said("Refusal: It breaks the layout"))
        self.assertNotIn("YOUR TASK", self.run_as("qwen", "next"))
        other = next(a["name"] for a in self.state()["agents"] if a["id"] == t["asked_id"])
        self.assertNotEqual(other, "qwen")
        self.assertTrue(self.hub.agent_call(self.badges[other], "peek", [])["text"])
        self.assertIn("It breaks the layout", self.run_as(other, "next"))
        third = ({"claude", "gemini"} - {other}).pop()
        self.run_as(third, "take", "1", "me first", ok=False)            # only the one that was asked
        self.run_as(other, "take", "1", "It only edits a comment")
        self.assertTrue(self.said(f"{other} takes over task 1, which qwen declined"))
        self.assertIn("YOUR TASK: 1", self.run_as(other, "next"))
        self.run_as(other, "refuse", "1", "On second thought, no")        # nobody else is asked after that
        self.assertEqual((self.task(1)["status"], self.task(1)["asked_id"]), ("stuck", None))
        self.assertEqual(self.state()["scoreboard"]["authors"], [])

    def test_a_valid_concern_waits_for_the_human(self):
        t = self.refused()
        other = next(a["name"] for a in self.state()["agents"] if a["id"] == t["asked_id"])
        self.run_as(other, "concern", "1", "The reason holds")
        t = self.task(1)
        self.assertEqual(t["status"], "stuck")
        self.assertIn("It breaks the layout", t["note"])
        self.assertIn("The reason holds", t["note"])
        self.hub.human_call("task", dict(id=t["id"], do="edit", details="Only edit the comment"))
        self.assertIn("Only edit the comment", self.run_as("qwen", "next"))
        self.assertEqual(self.task(1)["refusals"], [])

    def test_declined_goes_to_the_human_when_nobody_may_be_asked_or_answers(self):
        self.assertEqual(self.refused(ask_other=False)["status"], "stuck")
        g = next(a for a in self.state()["agents"] if a["name"] == "gemini")
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="owner", agent=g["id"]))
        self.assertIn("Sam read that and gives this task to you", self.run_as("gemini", "next"))
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="drop"))
        self.assertFalse([t for t in self.state()["tasks"] if t["num"] == 1])

    def test_possible_damage_is_never_passed_on(self):
        t = self.refused(why="It deletes user data")
        self.assertEqual((t["status"], t["asked_id"]), ("stuck", None))

    def test_no_answer_about_a_declined_task(self):
        t = self.refused()
        self.hub.db.execute("UPDATE tasks SET sent_at=sent_at-? WHERE id=?", (core.OPINION_TIME + 1, t["id"]))
        self.hub.db.execute("UPDATE agents SET asleep=1 WHERE id=?", (t["asked_id"],))
        self.assertEqual(self.task(1)["status"], "stuck")
        self.assertIn("didn't answer", self.task(1)["note"])

    def test_disagreement_waits_for_sam_and_wakes_nobody(self):
        self.build(self.T1, self.T2)
        self.run_as("qwen", "next")
        self.run_as("claude", "suggest", "use sqlite")
        for turn in range(2):
            self.run_as("gemini", "no", "1", "json is enough")
            self.run_as("qwen", "yes", "1")
            if not turn:
                self.assertIn("json is enough", self.run_as("claude", "next"))
                self.run_as("claude", "revise", "1", "use one sqlite file")
                self.assertIn("one sqlite file", self.run_as("gemini", "next"))
        self.assertEqual(self.state()["questions"][0]["status"], "human")
        self.run_as("qwen", "yes", "1", ok=False)
        self.run_as("gemini", "no", "1", "again", ok=False)
        self.run_as("claude", "suggest", "sqlite again", ok=False)
        self.assertEqual(self.peek_quick("claude"), "")
        self.assertIn("YOUR TASK: 2", self.run_as("gemini", "next"))     # other work carries on
        self.hub.human_call("question", dict(id=self.state()["questions"][0]["id"], ok=False, note="json"))
        self.assertTrue(self.peek_quick("claude").startswith("message"))
        self.assertIn("json", self.run_as("claude", "next"))

    def test_agents_cannot_keep_each_other_awake(self):
        self.build(self.T2)
        for _ in range(2):
            self.run_as("claude", "say", "qwen", "tabs or spaces?")
            self.run_as("qwen", "next")
            self.run_as("qwen", "say", "claude", "tabs")
            self.run_as("claude", "next")
        self.assertIn("Sam will decide", self.run_as("claude", "say", "qwen", "are you sure?"))
        self.assertEqual(self.peek_quick("qwen"), "")
        self.run_as("claude", "say", "qwen", "really?", ok=False)
        self.assertEqual(len(self.state()["questions"]), 1)

    def test_sam_can_send_the_plan_back(self):
        self.plan([self.T1])
        self.hub.human_call("decide_plan", dict(project=self.pid, ok=False, note="smaller please"))
        text = self.run_as(self.lead, "next")
        self.assertIn("smaller please", text)
        self.assertIn("YOUR LAST PLAN", text)

    def test_bad_plans_are_explained(self):
        self.plan([self.T1])
        self.hub.human_call("decide_plan", dict(project=self.pid, ok=False, note="x"))
        for bad in ("nope", "[]", json.dumps([dict(self.T1, files=["../x"])]), json.dumps([dict(self.T1, owner="bob")]),
                    json.dumps([dict(self.T1, after=[1])]), json.dumps([dict(self.T1, difficulty="epic")])):
            self.assertIn("did not work", self.run_as(self.lead, "plan", bad, ok=False))

    def test_whole_job(self):
        self.build(self.T1, self.T2)
        self.assertIn("YOUR TASK: 1", self.run_as("qwen", "next"))
        self.assertIn("None of the task's files", self.run_as("qwen", "done", "1", "did it", ok=False))
        self.run_as("gemini", "next")
        self.write("src/a.py", "x = 2\n")
        self.write("src/b.py", "y = 1\n")
        self.write("notes.txt", "oops")
        self.run_as("qwen", "done", "1", "changed x")
        t = self.task(1)
        self.assertIn("-x = 1\n+x = 2", t["diff"])
        self.assertEqual(t["strays"], ["notes.txt"])          # b.py belongs to gemini's live task
        reviewer = next(a["name"] for a in self.state()["agents"] if a["id"] == t["reviewer_id"])
        self.assertNotEqual(reviewer, "qwen")
        self.assertIn("REVIEW TASK 1", self.run_as(reviewer, "next"))
        self.run_as(reviewer, "reject", "1", "should be 3")
        self.assertIn("should be 3", self.run_as("qwen", "next"))
        self.write("src/a.py", "x = 3\n")
        self.run_as("qwen", "done", "1", "now 3")
        self.run_as(reviewer, "approve", "1", "ok")
        self.run_as("gemini", "done", "2", "b")
        self.hub.human_call("task", dict(id=self.task(2)["id"], do="approve"))
        s = self.state()
        self.assertEqual(s["project"]["phase"], "finished")
        self.assertEqual(sum(x["caught"] for x in s["pairings"]), 1)

    def test_two_rejections_go_to_sam(self):
        self.build(self.T1)
        self.run_as("qwen", "next")
        for i in range(2):
            self.write("src/a.py", f"x = {i + 5}\n")
            self.run_as("qwen", "done", "1", "try")
            t = self.task(1)
            who = next(a["name"] for a in self.state()["agents"] if a["id"] == t["reviewer_id"])
            self.run_as(who, "reject", "1", "no")
        self.assertEqual(self.task(1)["status"], "stuck")

    def test_same_files_never_run_together(self):
        self.build(self.T1, dict(self.T2, files=["src/**"]))
        self.run_as("qwen", "next")
        self.assertIn("same files", self.run_as("gemini", "next"))
        self.assertEqual(self.task(2)["status"], "todo")
        self.assertIn("with qwen", self.run_as("gemini", "ask", "qwen"))

    def test_grow_is_refused_when_taken(self):
        self.build(self.T1, self.T2)
        self.run_as("qwen", "next")
        self.run_as("gemini", "next")
        self.run_as("qwen", "grow", "1", "src/b.py", ok=False)
        self.run_as("qwen", "grow", "1", "src/c.py")

    def test_failing_tests_come_back(self):
        self.write("check.py", "import sys; sys.path.insert(0,'src'); import a; sys.exit(a.x != 9)")
        self.build(self.T1, test_cmd=f'"{sys.executable}" -B check.py')
        self.run_as("qwen", "next")
        for value, status in (("8", "changes"), ("9", "review")):
            self.write("src/a.py", f"x = {value}\n")
            self.run_as("qwen", "done", "1", "x")
            for _ in range(100):
                if self.task(1)["status"] != "testing":
                    break
                time.sleep(0.05)
            self.assertEqual(self.task(1)["status"], status)

    def test_context_is_restored_after_compaction(self):
        self.build(self.T1)
        self.run_as("qwen", "next")
        self.hub.human_call("say", dict(project=self.pid, to="all", body="use tabs"))
        self.assertIn("use tabs", self.run_as("qwen", "note", "1", "half done, header left"))
        text = self.run_as("qwen", "next")
        self.assertIn("half done, header left", text)
        self.assertIn("YOUR TASK: 1", text)

    def test_poller_wakes_only_for_news(self):
        self.build(self.T2)
        self.run_as("gemini", "next")
        got = []
        w = threading.Thread(target=lambda: got.append(self.hub.agent_call(self.badges["qwen"], "peek", [])))
        w.start()
        time.sleep(0.2)
        self.run_as("gemini", "say", "all", "just chatting")
        time.sleep(0.2)
        self.assertEqual(got, [])
        self.hub.human_call("say", dict(project=self.pid, to="all", body="status?"))
        w.join(3)
        self.assertIn("message", got[0]["text"])

    def test_lost_reply_is_sent_again(self):
        self.build(self.T2)
        self.hub.human_call("say", dict(project=self.pid, to="qwen", body="hello"))
        for _ in range(2):      # never acknowledged, as if the harness killed the command
            self.assertIn("hello", self.hub.agent_call(self.badges["qwen"], "next", [])["text"])

    def test_one_subagent_at_a_time(self):
        self.build(self.T1)
        self.run_as("claude", "sub", "start", "haiku", "summarise the logs")
        self.assertIn("Only one", self.run_as("claude", "sub", "start", "sonnet", "more", ok=False))
        self.run_as("gemini", "sub", "start", "flash", "its own helper")
        self.run_as("claude", "sub", "done")
        self.run_as("claude", "sub", "start", "sonnet", "more")

    def test_preferences_are_read_before_proposing(self):
        self.hub.preferences_path = os.path.join(self.tmp.name, "prefs.md")
        self.hub.human_call("preferences", dict(text="Simple over clever"))
        for who in self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))
        self.assertIn("WHAT SAM PREFERS\nSimple over clever", self.run_as("gemini", "next"))

    def test_miscopied_badge_is_corrected(self):
        badge = self.badges["qwen"]
        self.badges["qwen"] = badge[:-1]
        self.assertIn(badge, self.run_as("qwen", "next", ok=False))

    def test_pause(self):
        self.build(self.T1)
        self.hub.human_call("pause", dict(project=self.pid, paused=True))
        self.assertIn("paused", self.run_as("qwen", "next"))
        self.assertEqual(self.task(1)["status"], "todo")

    def test_pause_one_and_agent_pause_and_reply_hint(self):
        other = self.hub.human_call("create_project", dict(name="Other", folder=self.tmp.name, agents=[]))["id"]
        self.hub.human_call("pause", dict(project=self.pid, paused=True, one=True))
        self.assertTrue(self.hub.state(self.pid)["project"]["paused"])
        self.assertFalse(self.hub.state(other)["project"]["paused"])
        self.hub.human_call("pause", dict(project=self.pid, paused=False))
        self.build(self.T1)
        self.hub.human_call("say", dict(project=self.pid, to="qwen", body="Please pause and reply"))
        told = self.run_as("qwen", "next")
        self.assertIn("say Sam", told)
        self.assertIn("pause \"why\"", told)
        self.assertIn("Add the reason", self.run_as("qwen", "pause", ok=False))     # an agent that only tries the command stops nobody
        self.assertFalse(self.hub.state(self.pid)["project"]["paused"])
        paused = self.run_as("qwen", "pause", "waiting for user")
        self.assertIn("paused", paused)
        self.assertTrue(self.hub.state(self.pid)["project"]["paused"])
        self.assertFalse(self.hub.state(other)["project"]["paused"])

    def test_output_and_note_stay_human_only(self):
        self.build(self.T1)
        self.run_as("qwen", "next")
        self.run_as("qwen", "note", "1", "halfway done")
        self.run_as("qwen", "output", "just thinking out loud for the user")
        msgs = self.hub.state(self.pid)["messages"]
        self.assertTrue(any(m["kind"] == "event" and "halfway done" in m["body"] for m in msgs))
        self.assertTrue(any(m["kind"] == "output" and m["body"] == "just thinking out loud for the user" for m in msgs))
        with self.hub.lock:
            unread = self.hub._unread(self.hub._agent(self.id("claude")))
        self.assertEqual(unread, [])
        self.run_as("qwen", "trouble", "429 busy")
        self.assertTrue(self.hub.agent_row(self.id("qwen"))["trouble"])
        self.run_as("qwen", "output", "back again")
        self.assertEqual(self.hub.agent_row(self.id("qwen"))["trouble"], "")

    def test_unsure_goes_to_someone_stronger(self):
        self.build(dict(self.T1, owner="claude"))
        self.run_as("claude", "next")
        self.write("src/a.py", "x = 7\n")
        self.run_as("claude", "done", "1", "x")
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="reviewer", agent=self.id("qwen")))
        self.run_as("qwen", "unsure", "1", "too deep")
        self.assertEqual(self.task(1)["reviewer_id"], self.id("gemini"))

    def test_removed_agent_leaves_the_rest_working(self):
        self.build(self.T1, self.T2)
        self.hub.human_call("remove_agent", dict(id=self.id("qwen")))
        self.assertIn(self.task(1)["owner_id"], (self.id("claude"), self.id("gemini")))
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="owner", agent=self.id("claude")))
        del self.badges["qwen"]
        self.assertIn("YOUR TASK: 1", self.run_as("claude", "next"))


class NameOfTheOwner(unittest.TestCase):
    def test_what_was_said_under_the_old_name_stays_the_owners(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "db")
            hub = core.Hub(db, human="Sam", wait_seconds=0)
            pid = hub.human_call("create_project", dict(name="P", folder=tmp, brief="Build it", agents=[dict(name="claude"), dict(name="gemini")]))["id"]
            hub.human_call("say", dict(project=pid, to="claude", body="Sam likes blue"))
            hub.human_call("pause", dict(project=pid, paused=True))
            hub._post(pid, "Swampnet", "The plan is ready and waiting for Sam.", kind="event")
            hub._post(pid, "claude", "claude finished task 1: greets Sam", "Sam", kind="event")
            hub.db.commit()
            hub.db.close()
            hub = core.Hub(db, human="User", wait_seconds=0)
            hub.rename_human("Sam")
            said = {(m["sender"], m["recipient"], m["body"]) for m in hub.state(pid)["messages"]}
            hub.db.close()
        self.assertLessEqual({("User", "claude", "Sam likes blue"), ("User", "all", "Stopped all work."),
                              ("Swampnet", "all", "The plan is ready and waiting for User."),
                              ("claude", "User", "claude finished task 1: greets Sam")}, said)
        self.assertNotIn("Sam", {who for m in said for who in m[:2]})


if __name__ == "__main__":
    unittest.main()
