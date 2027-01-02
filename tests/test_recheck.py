"""Checking finished work again, and what a fix means for the tasks after it."""
import json
import os
import sqlite3
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import core, recheck  # noqa: E402


def job(n, after=(), files=None, owner="qwen", **more):
    return dict(dict(title=f"T{n}", details=f"Edit f{n}", files=files or [f"src/f{n}.py"], difficulty="easy", owner=owner, after=list(after)), **more)


class Recheck(base.Project):
    def reviewer(self, n):
        return self.names([self.task(n)["reviewer_id"]])[0]

    def work(self, n, text, path=None, who=None):
        who = who or self.names([self.task(n)["owner_id"]])[0]
        self.assertIn(f"YOUR TASK: {n}.", self.run_as(who, "next"))
        self.write(path or f"src/f{n}.py", text)
        self.run_as(who, "done", str(n), f"did {n}")

    def finish(self, n, text=None, path=None):
        """Do a task and have it approved."""
        self.work(n, text or f"v = {n}\n", path)
        if self.task(n)["status"] == "review":
            self.run_as(self.reviewer(n), "approve", str(n), "ok")
        self.assertEqual(self.task(n)["status"], "done")

    def again(self, n, **more):
        self.hub.human_call("recheck", dict(id=self.task(n)["id"], **more))

    def break_and_fix(self, n, text="fixed = 1\n", path=None):
        """Task n is checked again, has a mistake, and is fixed. Returns the number of the fix."""
        self.again(n)
        self.run_as(self.reviewer(n), "reject", str(n), "wrong {value}")
        fix = self.task(n)["fix_num"]
        self.finish(fix, text, path or f"src/f{n}.py")
        return fix

    def asked(self, n):
        return self.names([self.task(n)["owner_id"]])[0]

    def every(self):
        self.hub.human_call("update_project", dict(project=self.pid, review_every=1))

    def said(self):
        return "\n".join(m["body"] for m in self.state()["messages"])

    # ---- nothing changes

    def test_tasks_that_build_on_it_wait_and_nothing_else_changes(self):
        self.build(job(1), job(2, [1]), job(3, [2]), job(4))
        self.finish(1)
        self.again(1, agent=self.id("claude"), note="look at the edges")
        self.assertEqual((self.reviewer(1), self.task(1)["review_why"]), ("claude", "chosen by you"))
        self.assertIn("task 1, which is being checked again", self.task(2)["blocked"])
        self.assertEqual(self.task(4)["blocked"], "")                       # it has nothing to do with it
        text = self.run_as("claude", "next")
        self.assertIn("CHECK TASK 1 AGAIN", text)
        self.assertIn("look at the edges", text)
        self.assertIn("v = 1", text)
        before = self.task(1)["done_at"]
        self.run_as("claude", "approve", "1", "fine")
        self.assertEqual((self.task(1)["status"], self.task(1)["recheck"], self.task(1)["done_at"]), ("done", None, before))
        self.assertEqual((self.task(2)["blocked"], self.state()["followups"]), ("", []))

    def test_an_approval_counts_once_the_earlier_task_proves_right(self):
        self.every()
        self.build(job(1), job(2, [1]))
        self.finish(1)
        self.work(2, "v = 2\n")
        second = self.reviewer(2)
        self.again(1)
        self.assertIn("checked again", self.task(2)["blocked"])
        self.assertIn("counts if nothing changes", self.run_as(second, "approve", "2", "good"))
        self.assertEqual(self.task(2)["status"], "review")
        self.assertNotIn("REVIEW TASK 2", self.run_as(second, "next"))
        self.run_as(self.reviewer(1), "approve", "1", "fine")
        self.run_as("qwen", "next")
        self.assertEqual((self.task(2)["status"], self.state()["project"]["phase"]), ("done", "finished"))
        self.assertEqual([r["verdict"] for r in self.state()["reviews"]], ["approve"] * 3)

    def test_a_finished_project_goes_on_while_a_task_is_checked(self):
        self.build(job(1))
        self.finish(1)
        self.assertEqual(self.state()["project"]["phase"], "finished")
        self.again(1)
        self.assertEqual(self.state()["project"]["phase"], "building")
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="approve"))
        self.assertEqual(self.state()["project"]["phase"], "finished")

    def test_what_can_not_be_checked_again(self):
        self.build(job(1), job(2))
        self.finish(1)
        for n, more in ((2, {}), (1, dict(agent=self.id("qwen")))):
            with self.assertRaises(core.Oops):
                self.again(n, **more)
        self.again(1)
        for do in ("drop", "owner", "pass", "edit"):
            with self.assertRaises(core.Oops):
                self.hub.human_call("task", dict(id=self.task(1)["id"], do=do, agent=self.id("claude"), details="x"))

    def test_undo_still_works_while_it_is_checked_again(self):
        self.write("src/other.py", "mine\n")
        self.build(job(1, files=["src/**"]))
        self.finish(1)
        for status in ("review", "stuck"):
            self.again(1)
            self.hub.db.execute("UPDATE tasks SET status=? WHERE num=1", (status,))
            self.hub.human_call("task", dict(id=self.task(1)["id"], do="approve"))
        self.again(1)
        self.hub.human_call("undo", dict(id=self.task(1)["id"]))
        self.assertEqual((self.task(1)["status"], self.task(1)["recheck"]), ("undone", None))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "src/f1.py")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "src/other.py")))      # not this task's, so it stays

    # ---- a fix

    def test_the_fixer_says_what_it_affects(self):
        self.every()
        self.build(job(1), job(2, [1]), job(3, [1]), job(4, [1]), job(5, [1]), job(6))
        for n in (1, 2, 3, 4):
            self.finish(n)
        fix = self.break_and_fix(1)
        self.assertEqual((self.task(fix)["fixes"], self.task(fix)["title"]), (1, "Fix: T1"))
        self.assertIn("{value}", self.task(fix)["details"])
        self.assertIn(f"what task {fix} changes", self.task(5)["blocked"])
        who = self.asked(fix)
        a = self.hub._badge(self.badges[who])
        self.assertEqual(self.hub._pending(a, self.hub._project(self.pid)), f"effects of task {fix}")      # it is started for this
        text = self.run_as(who, "next")
        for x in ("fixed = 1", "TASK 2: T2 (finished, builds on task 1)", "TASK 5: T5 (not started", f"affects {fix} 2=ANSWER 3=ANSWER 4=ANSWER 5=ANSWER"):
            self.assertIn(x, text)
        self.assertNotIn("TASK 6", text)
        self.assertIn("task 3, 4, 5".replace("task", "tasks"), self.run_as(who, "affects", str(fix), "2=fine", "3=maybe", ok=False))
        self.assertIn("in quotes", self.run_as(who, "affects", str(fix), "2=fine", "3=check", "4=redo", "5=check", ok=False))
        self.run_as(who, "affects", str(fix), "2=fine", "3=check", "4=redo", "5=check", "v is now called fixed")
        self.assertEqual((self.task(2)["status"], self.task(2)["fix_num"]), ("done", None))
        self.assertNotEqual(self.reviewer(3), who)
        text = self.run_as(self.reviewer(3), "next")
        for x in ("CHECK TASK 3 AGAIN", "v is now called fixed", "fixed = 1", "still right after those changes"):
            self.assertIn(x, text)
        update = self.task(4)["fix_num"]
        t = self.task(update)
        self.assertEqual((t["title"], t["owner_id"], t["fixes"]), ("Update: T4", self.task(4)["owner_id"], 4))
        self.assertIn("v is now called fixed", t["details"])
        self.assertIn("v is now called fixed", self.task(5)["details"])
        self.assertEqual(self.task(5)["blocked"], "")
        self.run_as(self.reviewer(3), "approve", "3", "ok")
        self.work(update, "v = 44\n", "src/f4.py")
        self.assertEqual(self.task(update)["status"], "review")           # somebody else checks the result
        self.run_as(self.reviewer(update), "approve", str(update), "ok")
        self.assertEqual(self.state()["followups"], [])                   # nothing builds on task 4

    def test_all_fine_is_not_believed_for_a_shared_file(self):
        self.build(job(1, files=["src/a.py"]), job(2, files=["src/a.py"]), job(3, [1]), job(4, files=["src/b.py"]))
        for n, path in ((1, "src/a.py"), (2, "src/a.py"), (3, "src/f3.py")):
            self.finish(n, f"v = {n}\n", path)
        fix = self.break_and_fix(1, path="src/a.py")
        self.assertEqual([(i["num"], i["builds"], i["shares"]) for i in self.state()["followups"][0]["items"]], [(2, False, ["src/a.py"]), (3, True, [])])
        self.run_as(self.asked(fix), "affects", str(fix), "2=fine", "3=fine")
        self.assertEqual((self.task(2)["status"], self.task(3)["status"]), ("review", "done"))

    def test_the_second_time_it_is_yours(self):
        self.build(job(1), job(2, [1]), job(3))
        self.finish(1), self.finish(2)
        fix = self.break_and_fix(1)
        self.run_as(self.asked(fix), "affects", str(fix), "2=check", "one")
        self.run_as(self.reviewer(2), "approve", "2", "ok")
        fix = self.break_and_fix(1, "fixed = 2\n")
        self.run_as(self.asked(fix), "affects", str(fix), "2=redo", "two")
        t = self.task(2)
        self.assertEqual(t["status"], "stuck")
        self.assertIn("opened again before", t["note"])
        self.hub.human_call("task", dict(id=t["id"], do="back", note="use fixed"))
        self.assertEqual((self.task(2)["status"], self.task(2)["reopened"]), ("done", 0))
        self.assertIn("use fixed", self.task(self.task(2)["fix_num"])["details"])

    def test_without_an_answer_everything_is_checked(self):
        self.build(job(1), job(2, [1]), job(3))
        self.finish(1), self.finish(2)
        fix = self.break_and_fix(1)
        self.assertEqual(self.task(2)["status"], "done")
        past = time.time() - recheck.ANSWER_TIME - 5
        self.hub.began = past
        self.hub.db.execute("UPDATE followups SET at=?", (past,))
        self.assertEqual(self.task(2)["status"], "done")                  # its agent is still at it
        self.hub.polling[self.task(fix)["owner_id"]] = 1                  # now it only waits
        self.state()
        self.assertEqual((self.task(2)["status"], self.state()["followups"]), ("review", []))
        self.assertIn("Nobody said what task", self.said())

    def test_a_paused_agent_keeps_its_time_to_answer(self):
        self.build(job(1), job(2, [1]), job(3))
        self.finish(1), self.finish(2)
        owner = self.task(self.break_and_fix(1))["owner_id"]
        past = time.time() - recheck.ANSWER_TIME - 5
        self.hub.began = past
        self.hub.polling[owner] = 1
        self.hub.human_call("hold", dict(project=self.pid, agents=[owner]))
        self.hub.db.execute("UPDATE followups SET at=?", (past,))
        self.assertEqual([f["status"] for f in self.state()["followups"]], ["open"])
        self.hub.human_call("release", dict(project=self.pid, agents=[owner]))
        self.assertEqual([f["status"] for f in self.state()["followups"]], ["open"])      # with the full time again
        self.hub.db.execute("UPDATE followups SET at=?", (past,))
        self.assertEqual((self.state()["followups"], self.task(2)["status"]), ([], "review"))

    def test_a_fix_that_changed_nothing_asks_nothing(self):
        self.build(job(1), job(2, [1]), job(3))
        self.finish(1), self.finish(2)
        self.again(1)
        self.run_as(self.reviewer(1), "reject", "1", "wrong")
        fix = self.task(1)["fix_num"]
        who = self.asked(fix)
        self.run_as(who, "next")
        self.run_as(who, "done", str(fix), "it was right", "--no-change")
        self.run_as(self.reviewer(fix), "approve", str(fix), "ok")
        self.assertEqual(self.state()["followups"], [])

    def test_undoing_the_fix_ends_the_question(self):
        self.build(job(1), job(2, [1]), job(3, [1]))
        self.finish(1), self.finish(2)
        fix = self.break_and_fix(1)
        self.hub.human_call("undo", dict(id=self.task(fix)["id"]))
        self.assertEqual((self.state()["followups"], self.task(3)["blocked"]), ([], ""))

    # ---- fixes and reviews that share files don't wait for each other forever

    def test_a_held_review_lets_the_fix_go_first(self):
        self.every()
        self.build(job(1, files=["src/a.py"]), job(2, [1], files=["src/a.py"]))
        self.finish(1, "one\n", "src/a.py")
        self.work(2, "one\ntwo\n", "src/a.py")
        second = self.reviewer(2)
        self.again(1)
        self.run_as(self.reviewer(1), "reject", "1", "wrong")
        fix = self.task(1)["fix_num"]
        self.assertEqual(self.task(fix)["blocked"], "")
        who = self.asked(fix)
        self.run_as(who, "next")
        self.assertIn("with your notes", self.run_as(second, "reject", "2", "two is missing a comma"))
        self.write("src/a.py", "ONE\ntwo\n")
        self.run_as(who, "done", str(fix), "capitals")
        self.run_as(self.reviewer(fix), "approve", str(fix), "ok")
        self.run_as(who, "affects", str(fix), "2=check", "capitals now")
        text = self.run_as(self.reviewer(2), "next")
        for x in ("REVIEW TASK 2", "missing a comma", "capitals now"):
            self.assertIn(x, text)
        self.run_as(self.reviewer(2), "approve", "2", "ok")
        self.assertEqual(self.state()["project"]["phase"], "finished")

    def test_several_fixes_lead_to_one_check(self):
        self.build(*(job(n, files=["src/a.py"]) for n in (1, 2, 3)))
        for n in (1, 2, 3):
            self.finish(n, "line\n" * n, "src/a.py")
        self.again(1), self.again(2)
        for n in (1, 2):
            self.run_as(self.reviewer(n), "reject", str(n), "wrong")
        for n in (1, 2):
            fix = self.task(n)["fix_num"]
            self.assertEqual(self.task(fix)["blocked"], "")
            self.finish(fix, f"fixed {n}\n", "src/a.py")
            self.run_as(self.asked(fix), "affects", str(fix), "3=check", f"note {n}")
            self.assertEqual(bool(self.task(3)["blocked"]), n == 1)
        t = self.task(3)
        self.assertEqual((t["status"], t["reopened"], len(t["recheck"]["fixes"])), ("review", 1, 2))
        text = self.run_as(self.reviewer(3), "next")
        self.assertIn("note 1", text)
        self.assertIn("note 2", text)

    def test_a_shared_review_leaves_out_what_builds_on_a_mistake(self):
        for i, name in enumerate(self.badges):                             # models with a good record, so nothing is checked at once
            a = self.hub._badge(self.badges[name])
            for k in range(3):
                self.hub.db.execute("INSERT INTO reviews(project_id,task_id,reviewer,author,reviewer_family,author_family,verdict,notes,at,author_model,"
                                    "reviewer_model) VALUES(0,?,'x','y','gpt',?,'approve','',0,?,'gpt')", (-1 - k - 10 * i, a["family"], core.model_of(a)))
        self.build(job(1), job(2, [1]), job(3))
        for n in (1, 2, 3):
            self.work(n, f"v = {n}\n")
        who = self.names([self.state()["passes"][0]["reviewer_id"]])[0]
        self.run_as(who, "reject", "1", "wrong")
        self.run_as(who, "approve", "R1", "read")
        self.assertEqual([self.task(n)["checked"] for n in (1, 2, 3)], [1, 0, 1])
        fix = self.task(1)["fix_num"]
        self.finish(fix, "v = 11\n", "src/f1.py")
        self.assertEqual(self.state()["passes"], [])
        self.run_as(self.asked(fix), "affects", str(fix), "2=check", "v is 11")
        r = self.state()["passes"][0]
        self.assertEqual((r["num"], r["tasks"]), (2, [2]))
        self.assertIn("v is 11", self.run_as(self.names([r["reviewer_id"]])[0], "next"))

    # ---- the task list

    def proposed(self):
        self.build(job(1), job(2, [1]), job(3, [1]), job(4))
        self.finish(1)
        fix = self.break_and_fix(1)
        who = self.asked(fix)
        self.assertIn("has started or doesn't exist", self.run_as(who, "replan", str(fix), json.dumps(dict(drop=[1])), ok=False))
        self.run_as(who, "replan", str(fix), json.dumps(dict(drop=[2], change=[dict(num=3, details="Use fixed")], add=[
            dict(title="New", details="Make it", files=["src/new.py"], difficulty="easy", after=[3])])))
        self.run_as(who, "affects", str(fix), "2=fine", "3=fine")
        f = self.state()["followups"][0]
        self.assertEqual(f["status"], "human")
        self.assertIn("Sam decides", self.task(2)["blocked"])
        self.assertEqual(self.task(4)["blocked"], "")
        return f

    def test_you_decide_about_the_task_list(self):
        f = self.proposed()
        self.hub.human_call("followup", dict(id=f["id"], ok=True))
        tasks = {t["title"]: t for t in self.state()["tasks"]}
        self.assertNotIn("T2", tasks)
        self.assertEqual((tasks["T3"]["details"], tasks["T3"]["blocked"], tasks["New"]["after"]), ("Use fixed", "", [3]))
        with self.assertRaises(core.Oops):
            self.hub.human_call("followup", dict(id=f["id"], ok=True))

    def test_you_can_leave_the_task_list_alone(self):
        f = self.proposed()
        self.hub.human_call("followup", dict(id=f["id"], ok=False))
        self.assertEqual((self.task(2)["blocked"], self.task(3)["details"], len(self.state()["tasks"])), ("", "Edit f3", 5))

    # ---- upgrading

    def test_fixes_from_before_this_version_are_known(self):
        self.build(job(1), job(2))
        self.hub.db.execute("UPDATE tasks SET fix_num=2 WHERE num=1")
        for _, c, _ in recheck.COLUMNS:
            self.hub.db.execute(f"ALTER TABLE tasks DROP COLUMN {c}")
        self.hub.db.commit()
        self.hub.db.close()
        self.hub = core.Hub(os.path.join(self.tmp.name, "db"), "swamp", "Sam", wait_seconds=0)
        self.assertEqual([self.task(n)["fixes"] for n in (1, 2)], [None, 1])


if sqlite3.sqlite_version_info < (3, 35):                                  # no DROP COLUMN
    del Recheck.test_fixes_from_before_this_version_are_known

if __name__ == "__main__":
    unittest.main()
