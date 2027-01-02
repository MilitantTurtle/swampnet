"""Usage limits, undo, review passes, the scoreboard and the handover file."""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import core, handover, routing, swamp, undo  # noqa: E402


def job(n, **more):
    return dict(dict(title=f"T{n}", details=f"Edit f{n}", files=[f"src/f{n}.py"], difficulty="easy", owner="qwen"), **more)


class Results(base.Project):
    def read(self, path):
        with open(os.path.join(self.dir, path), "rb") as f:
            return f.read()

    def raw(self, path, data):
        with open(os.path.join(self.dir, path), "wb") as f:
            f.write(data)

    def do(self, who, n, *extra, path=None, text=None):
        self.run_as(who, "next")
        self.write(path or f"src/f{n}.py", text or f"v = {n}\n")
        return self.run_as(who, "done", str(n), f"did {n}", *extra)

    def trust(self, name, n=3, bad=0):
        """Give an agent's model a record, as if from earlier projects."""
        a = self.hub._badge(self.badges[name])
        for i in range(n):
            self.hub.db.execute("INSERT INTO reviews(project_id,task_id,reviewer,author,reviewer_family,author_family,verdict,notes,at,author_model,"
                                "reviewer_model) VALUES(0,?,'x','y','gpt',?,?,'',0,?,'gpt')",
                                (-1 - i - 100 * a["id"], a["family"], "reject" if i < bad else "approve", core.model_of(a)))

    def account(self, name, **values):
        acc = next(a for a in self.state()["accounts"] if a["name"] == name)
        self.hub.human_call("update_account", dict(id=acc["id"], **values))

    def with_accounts(self):
        for name in ("claude", "gemini"):
            a = next(x for x in self.state()["agents"] if x["name"] == name)
            self.hub.human_call("update_agent", dict(id=a["id"], family=a["family"], account=name.title()))

    def undo(self, n, **more):
        return self.hub.human_call("undo", dict(id=self.task(n)["id"], **more))

    # ---- limits

    def test_limit_stops_an_agent_and_passes_its_work_on(self):
        self.with_accounts()
        self.build(job(1, owner="claude"), job(2, owner="claude"), job(3, owner="claude", difficulty="hard"), job(4, owner="claude", difficulty="hard"))
        self.assertIn("YOUR TASK: 1", self.run_as("claude", "next"))
        self.account("Claude", stop_at=30)
        self.run_as("claude", "usage", "31")
        self.assertFalse(self.hub._badge(self.badges["claude"])["out"])
        self.run_as("claude", "usage", "29", str(time.time() + 3600))
        owners = {t["num"]: t["owner_id"] for t in self.state()["tasks"]}
        self.assertEqual(owners[1], self.id("claude"))                # it may finish this one
        self.assertNotIn(self.id("claude"), (owners[2], owners[3], owners[4]))
        self.assertEqual(owners[3], self.id("gemini"))                # qwen isn't strong enough
        self.assertIn("YOUR TASK: 1", self.run_as("claude", "next"))
        self.do("claude", 1)
        self.assertIn("usage limit", self.run_as("claude", "next"))
        self.hub.human_call("say", dict(project=self.pid, to="all", body="hello"))
        a = self.hub._badge(self.badges["claude"])
        self.assertEqual(self.hub._pending(a, self.hub._project(self.pid)), "")      # nothing wakes it
        with open(os.path.join(self.dir, "HANDOVER.md")) as f:
            self.assertIn("claude reached a usage limit", f.read())
        self.run_as("claude", "usage", "29", str(time.time() - 1))    # the reset has passed
        self.assertFalse(next(x for x in self.state()["agents"] if x["name"] == "claude")["out"])

    def test_unfinished_work_moves_only_once_the_agent_has_stopped(self):
        self.with_accounts()
        self.build(job(1, owner="claude"))
        self.run_as("claude", "next")
        self.run_as("claude", "note", "1", "half done")
        self.account("Claude", left_pct=1)
        self.assertEqual(self.task(1)["owner_id"], self.id("claude"))
        self.hub.polling[self.id("claude")] = 1
        self.assertNotEqual(self.task(1)["owner_id"], self.id("claude"))
        new = next(a["name"] for a in self.state()["agents"] if a["id"] == self.task(1)["owner_id"])
        text = self.run_as(new, "next")
        self.assertIn("part way through", text)
        self.assertIn("half done", text)

    def test_your_own_choice_of_agent_is_kept(self):
        self.with_accounts()
        self.build(job(1, owner="claude"))
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="owner", agent=self.id("claude")))
        self.account("Claude", left_pct=1)
        self.assertEqual(self.task(1)["owner_id"], self.id("claude"))

    def test_speed_counts_only_time_that_an_agent_could_work(self):
        t = lambda n: dict(title=f"T{n}", details="x", files=[f"src/{n}.py"], difficulty="medium", owner="claude")  # noqa: E731
        self.build(t(1))
        now, clock = time.time(), mock.patch("time.time", lambda: now)
        with clock:
            self.run_as("claude", "next")
            now += 100
            self.hub.human_call("pause", dict(project=self.pid, paused=True))
            now += 5000                                                         # stopped by Sam
            self.hub.human_call("pause", dict(project=self.pid, paused=False))
            self.run_as("claude", "next")
            now += 50
            self.run_as("claude", "failed", "busy")
            now += 3000                                                         # its app wasn't running
            self.run_as("claude", "note", "1", "half way")
            now += 10
            os.makedirs(os.path.join(self.dir, "src"), exist_ok=True)
            with open(os.path.join(self.dir, "src", "1.py"), "w") as f:
                f.write("x\n" * 150)
            self.run_as("claude", "done", "1", "did it")
        r = dict(self.hub._all("SELECT * FROM results")[0])
        self.assertEqual((round(r["seconds"]), r["size"]), (160, 2.5))
        self.assertEqual(self.agent("claude")["speed"], dict(n=1, minutes=2.7, ratio=None))

    def test_changing_the_priority_moves_waiting_tasks(self):
        t = lambda n, o: dict(title=f"T{n}", details="x", files=[f"src/{n}.py"], difficulty="medium", owner=o)  # noqa: E731
        self.build(t(1, "auto"), t(2, "gemini"))
        for i, (model, seconds) in enumerate((("claude", 900), ("gemini", 100)) * 2):
            self.hub.db.execute("INSERT INTO results(task_id,model,family,seconds,size) VALUES(?,?,?,?,1)", (-1 - i, model, model, seconds))
        self.hub.human_call("update_project", dict(project=self.pid, prefer="fast"))
        self.assertEqual(self.task(1)["owner_id"], self.id("gemini"))
        self.assertIn("fast", self.task(1)["why"])
        self.assertEqual(self.task(2)["why"], "chosen by the lead")

    def test_planning_goes_on_without_an_agent_at_its_limit(self):
        self.with_accounts()
        for who in self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))
        lead = next(a["name"] for a in self.state()["agents"] if a["id"] == self.state()["project"]["lead_id"])
        for who in self.badges:
            if who != lead:
                self.run_as(who, "propose", "me")
        self.account(lead.title(), left_pct=0)
        s = self.state()
        self.assertEqual(s["project"]["phase"], "drafting")
        self.assertNotEqual(s["project"]["lead_id"], self.id(lead))

    def test_stop_all(self):
        self.build(job(1))
        self.run_as("qwen", "next")
        other = self.hub.human_call("create_project", dict(name="Q", folder=self.dir))["id"]
        self.assertEqual(self.run_as("qwen", "running"), "")
        self.hub.human_call("pause", dict(project=self.pid, paused=True))
        self.assertEqual(self.run_as("qwen", "running"), "stop")
        self.assertIn("Stop now", self.run_as("qwen", "note", "1", "half"))
        self.assertTrue(self.hub.state(other)["project"]["paused"])
        self.hub.human_call("pause", dict(project=self.pid, paused=False))
        self.assertIn("YOUR TASK: 1", self.run_as("qwen", "next"))

    # ---- undo

    def test_undo_restores_exact_bytes_and_leaves_the_rest(self):
        self.trust("qwen")
        old = b"\x00\xff binary \r\n"
        self.raw("src/f1.py", old)
        self.raw("mine.txt", b"uncommitted")
        self.build(job(1, files=["src/f1.py", "src/new/**"]), job(2))
        self.run_as("qwen", "next")
        self.write("src/new/x.py", "n = 1\r\n")
        self.do("qwen", 1)
        self.raw("mine.txt", b"edited by Sam")
        self.assertEqual(self.undo(1), {})
        self.assertEqual(self.read("src/f1.py"), old)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "src/new/x.py")))
        self.assertEqual(self.read("mine.txt"), b"edited by Sam")
        self.assertEqual(self.task(1)["status"], "undone")
        self.hub.human_call("redo", dict(id=self.task(1)["id"]))
        self.assertEqual(self.read("src/f1.py"), b"v = 1\n")
        self.assertEqual(self.read("src/new/x.py"), b"n = 1\r\n")
        self.assertEqual((self.task(1)["status"], self.task(1)["checked"]), ("done", 0))

    def test_big_files_are_saved_before_the_task_starts(self):
        big = os.path.join(self.dir, "src", "big.bin")
        os.makedirs(os.path.dirname(big), exist_ok=True)
        with open(big, "wb") as f:
            f.write(b"a" * 2_000_000)
        p, t = dict(self.hub._project(self.pid), points="off"), dict(id=999, num=1, files='["src/**"]')
        with mock.patch.object(undo, "AHEAD", 1_000_000):
            with self.hub.lock:
                self.assertFalse(self.hub._saved_ahead(p, t))             # not yet: they are being saved
            for _ in range(100):
                if self.hub._saved_ahead(p, t):
                    break
                time.sleep(0.05)
            self.assertIn(999, self.hub.ready)
        kept = self.hub._keep(self.dir, "src/big.bin")
        self.assertEqual(os.listdir(self.hub.store), [kept])
        with open(big, "wb") as f:
            f.write(b"b" * 2_000_000)
        self.hub._put(p, "src/big.bin", kept)
        with open(big, "rb") as f:
            self.assertEqual(f.read(3), b"aaa")
        with mock.patch.object(undo, "MAX_STORE", 1), open(big, "wb") as f:
            f.write(b"c" * 2_000_000)
            f.flush()
            self.assertEqual(self.hub._keep(self.dir, "src/big.bin"), undo.TOO_BIG)

    def test_undo_warns_when_a_later_task_changed_the_file(self):
        self.trust("qwen")
        self.raw("src/f1.py", b"start\n")
        self.build(job(1, files=["src/f1.py", "src/only1.py"]), job(2, files=["src/f1.py"]), job(3))
        self.run_as("qwen", "next")
        self.write("src/only1.py", "a\n")
        self.do("qwen", 1)
        self.do("qwen", 2, path="src/f1.py", text="two\n")
        asked = self.undo(1)
        self.assertEqual(asked["later"], [{"path": "src/f1.py", "tasks": [2]}])
        self.assertEqual(self.read("src/f1.py"), b"two\n")               # nothing happened yet
        self.undo(1, mode="safe")
        self.assertEqual(self.read("src/f1.py"), b"two\n")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "src/only1.py")))
        self.hub.human_call("redo", dict(id=self.task(1)["id"]))
        self.undo(1)                                                     # f1.py is no longer part of it
        self.assertEqual(self.read("src/f1.py"), b"two\n")

    def test_undo_everything_can_itself_be_put_back(self):
        self.trust("qwen")
        self.build(job(1), job(2, files=["src/f1.py"]), job(3))
        self.do("qwen", 1)
        self.do("qwen", 2, path="src/f1.py", text="two\n")
        self.undo(1, mode="all")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "src/f1.py")))
        self.hub.human_call("redo", dict(id=self.task(1)["id"]))
        self.assertEqual(self.read("src/f1.py"), b"two\n")

    def test_undo_waits_for_a_task_using_the_file(self):
        self.trust("qwen")
        self.build(job(1), job(2, files=["src/f1.py"], owner="gemini"))
        self.do("qwen", 1)
        self.run_as("gemini", "next")
        with self.assertRaisesRegex(core.Oops, "Task 2 is using"):
            self.undo(1)
        with self.assertRaisesRegex(core.Oops, "working on this"):
            self.undo(2)

    def test_undone_task_can_be_done_again(self):
        self.trust("qwen")
        self.build(job(1), job(2, after=[1], owner="gemini"))
        self.do("qwen", 1)
        self.undo(1)
        self.assertIn("undone", self.task(2)["blocked"])
        self.hub.human_call("again", dict(id=self.task(1)["id"], note="use a list"))
        self.assertIn("use a list", self.run_as("qwen", "next"))
        self.do("qwen", 1)
        self.assertEqual(self.task(1)["status"], "review")
        self.assertEqual(next(m for m in self.state()["scoreboard"]["authors"] if m["family"] == "qwen")["undone"], 1)

    # ---- reviews now and then

    def finished(self, n):
        return [t["num"] for t in self.state()["tasks"] if t["status"] == "done"][:n]

    def test_trusted_work_is_checked_together(self):
        self.trust("qwen")
        self.raw("src/f1.py", b"zero\n")
        self.hub.human_call("update_project", dict(project=self.pid, review_every=3))
        self.build(job(1), job(2), job(3, files=["src/f1.py"]), job(4, risky=True))
        self.do("qwen", 1)
        self.do("qwen", 2)
        self.assertEqual(self.state()["passes"], [])
        self.do("qwen", 3, path="src/f1.py", text="three\n")
        r = self.state()["passes"][0]
        self.assertEqual(r["tasks"], [1, 2, 3])
        who = next(a["name"] for a in self.state()["agents"] if a["id"] == r["reviewer_id"])
        self.assertNotEqual(who, "qwen")
        self.assertIn("review", self.hub._pending(self.hub._badge(self.badges[who]), self.hub._project(self.pid)))
        text = self.run_as(who, "next")
        self.assertIn("-zero\n+three", text)                             # only the net change
        self.assertNotIn("v = 1", text)
        self.assertIn("number", self.run_as(who, "reject", "R1", "bad", ok=False))
        self.run_as(who, "reject", "2", "v should be 22")
        self.run_as(who, "reject", "2", "and it needs a comment")         # joins the same fix
        self.assertEqual([t["title"] for t in self.state()["tasks"] if t["title"].startswith("Fix")], ["Fix: T2"])
        self.run_as(who, "approve", "R1", "read it all")
        s = self.state()
        self.assertEqual(s["passes"], [])
        self.assertTrue(all(t["checked"] for t in s["tasks"]))
        fix = self.task(5)
        self.assertEqual(fix["owner_id"], self.id("qwen"))
        self.assertIn("needs a comment", fix["details"])
        self.assertEqual([(r["verdict"]) for r in s["reviews"]], ["reject", "approve", "approve"])
        self.do("qwen", 5, path="src/f2.py", text="v = 22  # yes\n")          # fixes go first, because other tasks wait for them
        self.assertEqual(self.task(5)["status"], "review")
        self.do("qwen", 4)
        self.assertIn("risky", self.task(4)["check_why"])

    def test_a_task_gets_what_its_prerequisite_found(self):
        self.hub.human_call("update_project", dict(project=self.pid, ask_other=False))
        self.build(job(1, owner="qwen"), job(2, after=[1], owner="qwen"))
        self.run_as("qwen", "next")
        self.write("src/f1.py", "v = 1\n")
        self.run_as("qwen", "done", "1", "boiii.exe is the legitimate client, not a virus")
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="approve"))
        self.assertEqual(self.task(1)["status"], "done")
        prompt = self.run_as("qwen", "next")                              # task 2 depends on task 1
        self.assertIn("YOUR TASK: 2", prompt)
        self.assertIn("WHAT EARLIER TASKS FOUND", prompt)
        self.assertIn("finished by you", prompt)
        self.assertIn("not a virus", prompt)
        self.assertNotIn("WHAT EARLIER TASKS FOUND", self.run_as("gemini", "next"))     # nothing it depends on

    def sent_back(self):
        """Claude's task, sent back by the agent that checks it. Returns that agent."""
        self.build(job(1, difficulty="medium", owner="claude"))
        self.do("claude", 1)
        checker = self.names([self.task(1)["reviewer_id"]])[0]
        self.run_as(checker, "next")
        self.run_as(checker, "reject", "1", "broken")
        return checker

    def checked_by_another(self, checker):
        """The checker took the task over and finishes it. Someone else has to check it now."""
        self.assertEqual(self.names([self.task(1)["owner_id"]]), [checker])
        self.do(checker, 1, text="v = 99\n")
        t = self.task(1)
        self.assertEqual(t["status"], "review")
        self.assertNotIn(t["reviewer_id"], (None, t["owner_id"]))
        self.assertIn("yourself", self.run_as(checker, "approve", "1", "fine", ok=False))
        self.assertEqual(self.task(1)["status"], "review")
        other = self.names([t["reviewer_id"]])[0]
        self.run_as(other, "next")
        self.run_as(other, "approve", "1", "read it")
        self.assertEqual(self.task(1)["status"], "done")

    def test_checker_who_is_given_the_task_does_not_check_it(self):
        checker = self.sent_back()
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="owner", agent=self.id(checker)))
        self.checked_by_another(checker)

    def test_checker_who_is_passed_the_task_does_not_check_it(self):
        checker = self.sent_back()
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="pass"))
        self.checked_by_another(checker)

    def test_checker_who_replaces_a_failed_agent_does_not_check_it(self):
        checker = self.sent_back()
        self.hub.human_call("set_aside", dict(id=self.id("claude")))
        self.checked_by_another(checker)

    def test_checker_who_takes_a_refused_task_does_not_check_it(self):
        checker = self.sent_back()
        self.hub.human_call("update_project", dict(project=self.pid, ask_other=True))
        self.run_as("claude", "next")
        self.run_as("claude", "refuse", "1", "no thanks")
        self.run_as(checker, "next")
        self.run_as(checker, "take", "1", "it is fine")
        self.checked_by_another(checker)

    def test_own_work_waits_for_you_when_nobody_else_can_check_it(self):
        checker = self.sent_back()
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="owner", agent=self.id(checker)))
        for name in self.badges:
            if name != checker:
                self.hub.human_call("set_aside", dict(id=self.id(name)))
        self.do(checker, 1, text="v = 99\n")
        self.assertEqual((self.task(1)["status"], self.task(1)["reviewer_id"]), ("review", None))
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="approve"))
        self.assertEqual(self.task(1)["status"], "done")

    def test_nobody_approves_its_own_part_of_a_shared_review(self):
        team = ("claude", "gemini", "qwen")
        for name in team:
            self.trust(name)
        self.build(*(job(n, owner=name) for n, name in enumerate(team, 1)))
        for n, name in enumerate(team, 1):
            self.do(name, n)
        r = self.state()["passes"][0]
        first = self.names([r["reviewer_id"]])[0]
        mine = team.index(first) + 1
        text = self.run_as(first, "next")
        self.assertIn(f"you did task {mine} yourself", text)
        self.assertNotIn(f"TASK {mine}:", text)
        self.assertNotIn(f"v = {mine}", text)
        self.run_as(first, "approve", "R1", "read them")
        r = self.state()["passes"][0]
        self.assertEqual((r["num"], r["tasks"]), (2, [mine]))
        for name in team:
            if name != first:
                self.hub.human_call("set_aside", dict(id=self.id(name)))
        self.assertIsNone(self.state()["passes"][0]["reviewer_id"])       # nobody else is free, so it is yours
        for name in team:
            if name != first:
                self.hub.human_call("bring_back", dict(id=self.id(name)))
        r = self.state()["passes"][0]
        second = self.names([r["reviewer_id"]])[0]
        self.assertNotEqual(second, first)
        with self.assertRaises(core.Oops):
            self.hub.human_call("pass", dict(id=r["id"], do="reviewer", agent=self.id(first)))
        self.run_as(second, "next")
        self.run_as(second, "approve", "R2", "read it")
        s = self.state()
        self.assertEqual(s["project"]["phase"], "finished")
        self.assertTrue(all(t["checked"] for t in s["tasks"]))
        self.assertEqual(len(s["reviews"]), 3)
        self.assertFalse([x for x in s["reviews"] if x["reviewer"] == x["author"]])

    def test_what_is_left_is_checked_at_the_end(self):
        self.trust("qwen")
        self.hub.human_call("update_project", dict(project=self.pid, review_every=0))
        self.build(job(1), job(2))
        self.do("qwen", 1)
        self.do("qwen", 2)
        s = self.state()
        self.assertEqual((s["project"]["phase"], s["passes"][0]["tasks"]), ("building", [1, 2]))
        who = next(a["name"] for a in s["agents"] if a["id"] == s["passes"][0]["reviewer_id"])
        self.run_as(who, "unsure", "R1", "cannot run it")
        self.assertEqual(self.state()["passes"][0]["status"], "human")
        self.hub.human_call("pass", dict(id=self.state()["passes"][0]["id"], do="approve"))
        self.assertEqual(self.state()["project"]["phase"], "finished")

    def test_new_or_failing_models_are_checked_at_once(self):
        self.trust("qwen", 5, bad=2)
        self.trust("gemini", 2)
        self.build(job(1), job(2, owner="gemini"))
        self.run_as("gemini", "next")
        self.do("qwen", 1)
        self.write("src/f2.py", "v = 2\n")
        self.run_as("gemini", "done", "2", "did 2")
        self.assertIn("sent back", self.task(1)["check_why"])
        self.assertIn("only 2", self.task(2)["check_why"])

    def test_undoing_everything_in_a_review_closes_it(self):
        self.trust("qwen")
        self.build(job(1))
        self.do("qwen", 1)
        self.assertEqual(len(self.state()["passes"]), 1)
        self.undo(1)
        self.assertEqual((self.state()["passes"], self.state()["project"]["phase"]), ([], "finished"))

    # ---- scoreboard

    def test_scoreboard_counts_first_tries_and_overruled_reviews(self):
        self.build(job(1))
        self.do("qwen", 1)
        who = next(a["name"] for a in self.state()["agents"] if a["id"] == self.task(1)["reviewer_id"])
        self.run_as(who, "reject", "1", "wrong")
        self.run_as("qwen", "next")
        self.write("src/f1.py", "v = 5\n")
        self.run_as("qwen", "done", "1", "fixed")
        self.run_as(who, "approve", "1", "ok")
        board = self.state()["scoreboard"]
        self.assertEqual((board["authors"][0]["good"], board["authors"][0]["n"]), (0, 1))
        self.assertEqual((board["reviewers"][0]["found"], board["reviewers"][0]["overruled"]), (1, 0))
        self.hub.human_call("add_task", dict(project=self.pid, title="X", details="x", files=["src/f2.py"], owner_id=self.id("qwen")))
        self.do("qwen", 2)
        who = next(a["name"] for a in self.state()["agents"] if a["id"] == self.task(2)["reviewer_id"])
        self.run_as(who, "reject", "2", "wrong")
        self.hub.human_call("task", dict(id=self.task(2)["id"], do="approve"))
        board = self.state()["scoreboard"]
        self.assertEqual((board["authors"][0]["good"], board["authors"][0]["n"]), (1, 2))
        self.assertEqual(sum(r["overruled"] for r in board["reviewers"]), 1)

    def test_results_change_who_gets_the_work(self):
        a = base.agent(1, "gemini", 4, "medium")
        points = [routing.score(dict(a, record=r), None, 4)[0] for r in (None, (1, 2), (10, 10), (2, 10))]
        self.assertEqual(points[0], points[1])
        self.assertGreater(points[2], points[0])
        self.assertLess(points[3], points[0])

    # ---- handover

    def test_handover_never_replaces_your_own_file(self):
        self.write("HANDOVER.md", "Sam's notes\n")
        self.hub.human_call("update_project", dict(project=self.pid, handover_mine=True))
        self.build(job(1))
        self.run_as("qwen", "next")
        self.run_as("qwen", "note", "1", "header left")
        self.assertEqual(self.hub.human_call("handover", dict(project=self.pid))["name"], "HANDOVER-swampnet.md")
        self.assertEqual(self.read("HANDOVER.md"), b"Sam's notes\n")
        text = self.read("HANDOVER-swampnet.md").decode()
        self.assertIn("header left", text)
        self.assertFalse(any(b in text for b in self.badges.values()))
        self.do("qwen", 1)
        self.assertEqual(self.task(1)["strays"], [])
        self.write("HANDOVER-swampnet.md", "mine too")
        with self.assertRaises(core.Oops):
            self.hub.human_call("handover", dict(project=self.pid))
        self.assertFalse(handover.ours(self.dir, "HANDOVER-swampnet.md"))

    def test_handover_can_be_switched_off(self):
        self.trust("qwen")
        self.hub.human_call("update_project", dict(project=self.pid, handover=False))
        self.build(job(1))
        self.do("qwen", 1)
        self.hub.human_call("pass", dict(id=self.state()["passes"][0]["id"], do="skip"))
        self.assertEqual(self.state()["project"]["phase"], "finished")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "HANDOVER.md")))


class Other(unittest.TestCase):
    def test_what_matters_most_decides_who_gets_a_task(self):
        slow = dict(id=1, family="a", strength=3, cost="free", pace=3)
        quick = dict(id=2, family="b", strength=3, cost="medium", pace=0.5)
        weak = dict(id=3, family="c", strength=2, cost="free", pace=0.3)
        order = lambda prefer, awaited=False, need=3: [a["id"] for _, a, _ in routing.rank(  # noqa: E731
            [(x, None, 0) for x in (slow, quick, weak)], need, now=1000, job=dict(prefer=prefer, awaited=awaited))]
        self.assertEqual(order("value"), [1, 2, 3])
        self.assertEqual(order("fast"), [2, 1, 3])                             # quick, but too weak, so still last
        self.assertEqual(order("fast", True, 4)[2], 3)
        self.assertEqual(order("balanced", need=1)[0], 3)

    def test_the_real_reason_of_a_failure_is_found(self):
        body = {"error": {"message": "Provider returned error", "code": 429, "metadata": {"raw": "x is rate-limited upstream", "provider_name": "Host"}}}
        said = ("The model is busy or out of requests for now. Host said: x is rate-limited upstream", 429)
        self.assertEqual(swamp.why_failed({"type": "provider.rate-limit", "message": "Provider returned error", "status": 200, "response": {"body": json.dumps(body)}}), said)
        self.assertEqual(swamp.why_failed({"name": "APIError", "data": {"message": "Provider returned error", "statusCode": 429, "responseBody": json.dumps(body)}}), said)
        self.assertEqual(swamp.why_failed({"message": "No such file"}), ("No such file", ""))
        self.assertEqual(swamp.why_failed({"data": {"message": "odd", "responseBody": "<html>"}})[0], "odd")
        self.assertEqual(swamp.why_failed({"data": {"message": "No endpoints found that support image input", "statusCode": 404}}),
                         ("This model can't read images. No endpoints found that support image input", 404))
        self.assertEqual(swamp.why_failed({"data": {"message": "No endpoints found that support tool use", "statusCode": 404}}),
                         ("No provider endpoint supports that request. No endpoints found that support tool use", 404))
        self.assertEqual(swamp.why_failed({"data": {"message": "Model not found", "statusCode": 404}}),
                         ("The provider doesn't have this model. Model not found", 404))

    def test_claude_usage_keeps_each_limit(self):
        event = {"rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.2, "resetsAt": 5}, "seven_day": {"utilization": 0.83, "resetsAt": 9}}}}
        self.assertEqual(swamp.claude_usage(event), {"five_hour": [80.0, 5], "seven_day": [17.0, 9]})
        for odd in ({}, {"rate_limit_info": None}, {"rate_limit_info": {"unifiedWindows": {"x": 1, "y": {"utilization": "?"}}}}):
            self.assertFalse(swamp.claude_usage(odd))

    def test_a_database_from_an_older_version_still_opens(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "db")
            db = sqlite3.connect(path)
            for line in core.SCHEMA.split("CREATE TABLE IF NOT EXISTS ")[1:]:
                if line.split("(")[0] in ("accounts", "projects", "agents", "tasks", "reviews"):
                    db.execute("CREATE TABLE " + line.split(";")[0])
            db.execute("INSERT INTO projects(code,name,folder) VALUES('c','Old','.')")
            db.commit()
            db.close()
            hub = core.Hub(path)
            self.assertEqual(hub.state(1)["project"]["review_every"], 4)
            hub.db.close()


if __name__ == "__main__":
    unittest.main()
