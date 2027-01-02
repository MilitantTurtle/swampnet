"""What happens when an agent, or its model's safety check, won't do something."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
import test_swampnet as base  # noqa: E402
import test_watcher  # noqa: E402
from app import refusals, swamp  # noqa: E402

# Stands in for Claude Code: reads its job, and is then stopped the way version 2.1.358 reports it. It would go on for a minute.
STOPPED = """import json, os, subprocess, sys, time
if sys.argv[1:] == ["--help"]:
    print("  --settings <file-or-json>  Settings")
    sys.exit()
with open(os.environ["STARTS"], "a") as f:
    f.write(json.dumps({"args": sys.argv[1:], "folder": os.getcwd()}) + "\\n")
prompt = sys.argv[sys.argv.index("-p") + 1]
subprocess.run(prompt.split("The command is: ")[1].split(), capture_output=True)
say = lambda **e: print(json.dumps(dict(e, session_id="s1")), flush=True)
for parent in ("toolu_1", None):
    say(type="assistant", parent_tool_use_id=parent, message=dict(model="<synthetic>", stop_reason="refusal", content=[dict(type="text", text="API Error: flagged")],
        stop_details=dict(type="refusal", category="cyber", explanation="Declined.") if parent is None else None))
    time.sleep(0.5)
    if parent:
        open(os.environ["STARTS"] + ".helper", "w").close()
time.sleep(60)
"""


class Stopped(base.Project):
    def row(self, name):
        return self.hub._one("SELECT * FROM agents WHERE project_id=? AND name=?", self.pid, name)

    def start(self, name):
        """Its watcher starts its app, which asks for work."""
        self.hub._set("agents", self.row(name)["id"], wake="watcher", ran_at=time.time() - 0.01)
        self.hub.began = 0
        return self.run_as(name, "next")

    def blocked(self, name, *args):
        return self.hub.agent_call(self.badges[name], "blocked", list(args))

    def choose(self, other):
        self.hub.human_call("update_project", dict(project=self.pid, ask_other=other))

    def stop(self, other=False, task=None, said=("cyber", "It could enable harm.")):
        self.build(task or self.T1)
        self.choose(other)
        self.assertIn("YOUR TASK: 1.", self.start("qwen"))
        self.blocked("qwen", *said)
        return self.task(1)

    def test_it_comes_to_the_human_and_the_agent_goes_on(self):
        t = self.stop()
        self.assertEqual((t["status"], t["asked_id"]), ("stuck", None))
        self.assertIn("(cyber). It said: It could enable harm.", t["note"])
        a, p = self.row("qwen"), self.hub._project(self.pid)
        self.assertEqual((a["aside"], a["trouble"], a["fails"], a["retry_at"], a["talk"]), ("", "", 0, None, ""))
        self.assertEqual(self.hub._due(a, p), "")                  # the same request isn't sent again
        self.hub.human_call("add_task", dict(project=self.pid, title="Other", details="x", files=["src/z.py"], difficulty="easy", owner_id=a["id"]))
        self.assertIn("YOUR TASK: 2.", self.start("qwen"))

    def test_without_a_reason_it_says_so(self):
        self.assertIn("why isn't known", self.stop(said=("", ""))["note"])

    def test_another_kind_of_agent_is_asked_with_a_warning(self):
        t = self.stop(other=True)
        self.assertEqual(t["status"], "refused")
        other = next(a for a in self.state()["agents"] if a["id"] == t["asked_id"])
        self.assertNotEqual(other["family"], self.row("qwen")["family"])
        said = self.run_as(other["name"], "next")
        self.assertIn("It could enable harm.", said)
        self.assertIn("damage Sam's files, settings or computer", said)
        self.run_as(other["name"], "take", "1", "fine")
        said = self.run_as(other["name"], "next")
        self.assertIn("It could enable harm.", said)
        self.assertIn("damage Sam's files, settings or computer", said)

    def test_the_other_one_is_stopped_too(self):
        t = self.stop(other=True)
        other = next(a["name"] for a in self.state()["agents"] if a["id"] == t["asked_id"])
        self.start(other)
        self.blocked(other, "", "")
        self.assertEqual((self.task(1)["status"], self.task(1)["asked_id"]), ("stuck", None))
        self.assertIn(f"{other} was asked too, but was stopped", self.task(1)["note"])

    def test_same_family_is_not_asked(self):
        self.hub.db.execute("UPDATE agents SET family='qwen'")
        self.assertEqual(self.stop(other=True)["status"], "stuck")

    def test_possible_damage_always_comes_to_the_human(self):
        t = self.stop(other=True, task=dict(self.T1, details="Delete the old build folder"))
        self.assertEqual(t["status"], "stuck")
        self.assertIn("No other agent was asked", t["note"])

    def test_what_counts_as_possible_damage(self):
        for text in ("This would wipe the disk", "it deletes everything", "rm -rf build", "overwrites their photos", "You could lose your files", "It may harm the user's PC",
                     "Removes all user data", "could brick the phone", "drop the users table", "format the drive"):
            self.assertTrue(refusals.HARM.search(text), text)
        for text in ("It could enable cyber harm.", "Edit a", "Make the format nicer", "Remove the blue button", "I don't agree with the design"):
            self.assertFalse(refusals.HARM.search(text), text)

    def test_stopped_before_it_got_work(self):
        self.build(self.T1)
        self.hub.began = 0
        self.hub._set("agents", self.row("qwen")["id"], wake="watcher", ran_at=time.time() + 1)
        self.blocked("qwen", "", "")
        self.assertIn("before it got any work", self.row("qwen")["aside"])
        self.assertEqual(self.task(1)["refusals"], [])

    def test_a_resumed_one_was_on_its_task(self):
        self.build(self.T1)
        self.start("qwen")
        self.hub._set("agents", self.row("qwen")["id"], ran_at=time.time() + 1, talk="s1")
        self.blocked("qwen", "", "", "resumed")
        self.assertEqual((self.task(1)["status"], self.row("qwen")["talk"]), ("stuck", ""))

    def test_three_in_a_row_set_it_aside(self):
        self.build(self.T1)
        for n in (1, 2, 3):
            if n > 1:
                self.hub.human_call("add_task", dict(project=self.pid, title="M", details="x", files=[f"src/m{n}.py"], difficulty="easy", owner_id=self.row("qwen")["id"]))
            self.assertEqual(self.row("qwen")["aside"], "")
            self.assertIn(f"YOUR TASK: {n}.", self.start("qwen"))
            self.blocked("qwen", "", "")
        self.assertIn("3 times in a row", self.row("qwen")["aside"])
        self.hub.human_call("bring_back", dict(id=self.row("qwen")["id"]))
        self.assertEqual(self.row("qwen")["blocks"], 0)

    def test_while_checking(self):
        self.build(dict(self.T1, risky=True))
        self.start("qwen")
        self.write("src/a.py", "x = 2\n")
        self.run_as("qwen", "done", "1", "did it")
        t = self.task(1)
        checker = next(a["name"] for a in self.state()["agents"] if a["id"] == t["reviewer_id"])
        self.assertIn("REVIEW", self.start(checker))
        self.blocked(checker, "", "")
        t = self.task(1)
        self.assertEqual((t["status"], t["refusals"]), ("stuck", []))
        self.assertIn("was stopped while checking", t["note"])
        self.hub.human_call("task", dict(id=t["id"], do="approve"))
        self.assertEqual(self.task(1)["status"], "done")

    def test_editing_a_refused_task_keeps_the_reason(self):
        self.build(self.T1)                                            # ask_other is off, so a refusal comes straight to Sam
        self.assertIn("YOUR TASK: 1.", self.start("qwen"))
        self.run_as("qwen", "refuse", "1", "antivirus evasion on an unverifiable binary")
        self.assertEqual(self.task(1)["status"], "stuck")
        self.hub.human_call("task", dict(id=self.task(1)["id"], do="edit", details="Build it from the safe source you already checked."))
        t = self.task(1)
        self.assertEqual((t["status"], t["refusals"]), ("changes", []))
        self.assertIn("antivirus evasion on an unverifiable binary", t["note"])
        self.assertIn("refuse again", t["note"])
        said = self.start("qwen")
        self.assertIn("IT CAME BACK", said)
        self.assertIn("antivirus evasion on an unverifiable binary", said)

    def test_while_planning_the_others_go_on(self):
        for who in self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))
        self.start("claude")
        self.blocked("claude", "", "")
        self.assertIn("safety check", self.row("claude")["aside"])

    def test_new_projects_ask_the_human_first(self):
        self.assertEqual(self.hub._project(self.pid)["ask_other"], 0)


class StoppedWatcher(test_watcher.Watcher):
    """Only what is below; the tests of Watcher itself run in their own file."""

    def test_the_app_is_ended_once_and_not_started_again(self):
        stand_ins.stand_in(self.bin, "claude", STOPPED)
        self.hub._set("projects", self.pid, phase="building")
        self.hub.human_call("add_task", dict(project=self.pid, title="Scan", details="x", files=["src/a.py"], difficulty="easy", owner_id=self.agent("claude")["id"]))
        w = self.watch("claude")
        task = lambda: self.hub.state(self.pid)["tasks"][0]  # noqa: E731
        end = time.time() + 20
        while task()["status"] != "stuck" and time.time() < end:
            time.sleep(0.1)
        self.assertIn("(cyber). It said: Declined.", task()["note"])
        self.assertTrue(os.path.exists(self.starts + ".helper"))   # a helper that was stopped didn't end it
        self.quiet("claude")
        time.sleep(1)
        with open(self.starts) as f:
            starts = f.read().splitlines()
        self.assertEqual(len(starts), 1)
        self.assertIsNone(w.poll())
        self.assertEqual(self.agent("claude")["aside"], "")
        path = next(x for x in json.loads(starts[0])["args"] if x.startswith("--settings=")).split("=", 1)[1]
        with open(path) as f:
            self.assertEqual(json.load(f), {"switchModelsOnFlag": False})

    def test_settings_of_the_owner_win(self):
        with mock.patch.object(swamp, "HOME", self.home):
            self.assertEqual(swamp.claude_keeps_model("", []), [])
            self.assertEqual(swamp.claude_keeps_model("--settings <x>", ["--settings=mine"]), [])


for name in [n for n in dir(test_watcher.Watcher) if n.startswith("test_")]:
    setattr(StoppedWatcher, name, None)
del name

if __name__ == "__main__":
    unittest.main()
