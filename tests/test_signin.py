"""Which account Antigravity is signed in with, its usage, and the small limits that Claude and GPT models have there."""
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
from app import appmodels, signin, swamp  # noqa: E402

ONE, TWO = "one@example.com", "two@example.com"


def bucket(id, window, left, reset=None):
    return dict({"id": id, "window": window, "remaining_fraction": left}, **({"reset_time": reset} if reset else {}))


def usage(gemini, other=None):
    groups = [{"name": "Gemini Models", "buckets": [bucket("gemini-weekly", "weekly", gemini, "2099-01-06T18:13:45Z"), bucket("gemini-5h", "5h", 0.67, "2099-01-01T17:40:30Z")]}]
    if other is not None:
        groups.append({"name": "Claude and GPT models", "buckets": [bucket("3p-weekly", "weekly", other), bucket("3p-5h", "5h", 1)]})
    return {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}


# An `agy` whose account and usage come from a file, so that a test can switch it
AGY = """import json, os, subprocess, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "account.json")) as f:
    now = json.load(f)
if sys.argv[1:] == ["--help"]:
    print("  --output-format  Format\\n\\nAvailable subcommands:\\n  login           Sign in\\n  models          List\\n  usage           Show")
elif sys.argv[1:] == ["login", "--status"]:
    with open(os.environ["STARTS"] + ".looks", "a") as f:
        f.write("x")
    print("Signed in as " + now["login"] + " (Google OAuth).")
elif sys.argv[1:] == ["usage", "--json"]:
    with open(os.environ["STARTS"] + ".usage", "a") as f:
        f.write("x")
    print(json.dumps(now["usage"]))
elif sys.argv[1:] == ["models"]:
    print("Fetching available models...\\ngemini-helium-high\\tGemini Helium (High)\\nclaude-opus-5-5-low\\tClaude Opus 5.5 (Low)\\nclaude-opus-5-5-medium\\tClaude Opus 5.5 (Medium)")
else:
""" + "".join("    " + line + "\n" for line in test_watcher.STAND_IN.splitlines()[1:])


class Reading(unittest.TestCase):
    def test_limits(self):
        got = swamp.antigravity_limits("Some notice\n" + json.dumps(usage(0.26725683, 1)) + "\n")
        self.assertEqual(got["main"]["seven_day"][0], 26.7)
        self.assertEqual(got["main"]["five_hour"], [67, 4070972430])
        self.assertEqual(got["other"], {"seven_day": [100, None], "five_hour": [100, None]})

    def test_anything_unexpected_is_ignored(self):
        for text in ("", "no", "{}", "[1]", '{"command": null}', '{"command": {"data": {"groups": [{"buckets": [{"window": "weekly"}, 3]}]}}}'):
            self.assertEqual(swamp.antigravity_limits(text), {})

    def test_models(self):
        listed = ("Fetching available models...\ngemini-helium-high\tGemini Helium (High)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\n"
                  "claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)\nclaude-opus-5-5-high\tClaude Opus 5.5 (High)\ngemini-pro-orchestrator\tOrchestrator (Carbon)\n")
        for model, effort, name in (("Claude Opus 5.5", "", "claude-opus-5-5-medium"), ("opus 5.5", "high", "claude-opus-5-5-high"), ("Claude Opus 5.5 (Low)", "", "claude-opus-5-5-low"),
                                    ("claude-opus-5-5-low", "", "claude-opus-5-5-low"), ("Gemini Helium", "low", "gemini-helium-high"), ("Opus", "xhigh", "claude-opus-5-5-high"),
                                    ("Helium", "", "gemini-helium-high"), ("Claude Opus 4", "", ""), ("Claude Opus 5", "", ""), ("Carbon", "", ""), ("Gemini", "", ""), ("", "", "")):
            self.assertEqual((swamp.antigravity_model(listed, model, effort) or ("",))[0], name, model)
        self.assertEqual(swamp.antigravity_model("gemini-4-neon-xhigh\tGemini Neon (XHigh)\ngemini-4-neon-low\tGemini Neon (Low)", "Gemini 4 Neon", "high"),
                         ("gemini-4-neon-low", "Gemini Neon", "low"))
        self.assertEqual(swamp.antigravity_models("claude-sonnet-5-5  Claude Sonnet 5.5 (Thinking)\nnot a model"), [("Claude Sonnet 5.5", {"": "claude-sonnet-5-5"})])

    def test_an_older_version_is_not_asked(self):
        self.assertFalse(swamp.has_commands("Usage of agy:\n  --login  Sign in\n  --usage  Show usage\n", "login", "usage"))
        self.assertTrue(swamp.has_commands("Available subcommands:\r\n  login   Sign in\r\n  usage   Show\r\n", "login", "usage"))


class Accounts(base.Project):
    """Agents that are tied to one account each."""

    def setUp(self):
        super().setUp()
        for name, account, model in (("gem-one", "Google", ""), ("gem-two", "Google 2", ""), ("opus-two", "Google 2", "Claude Opus 5.5")):
            self.hub.human_call("add_agent", dict(project=self.pid, name=name, family="gemini", account=account, model=model, wake="watcher", own_account="1"))
        self.badges = {a["name"]: a["badge"] for a in self.state()["agents"]}

    def signed(self, who, login, gemini=0.5, other=None):
        return self.run_as(who, "signed", login, json.dumps(swamp.antigravity_limits(json.dumps(usage(gemini, other)))))

    def acc(self, name):
        return next(a for a in self.state()["accounts"] if a["name"] == name)

    def out(self, who):
        return next(a for a in self.state()["agents"] if a["name"] == who)["out"]

    def both(self):
        """The owner has used both accounts, and is signed in with the second."""
        self.assertEqual(self.signed("gem-one", ONE, 0.27), "")
        self.assertEqual(self.signed("gem-one", TWO, 0.9, 1), "wait")      # not an account that Swampnet knows yet
        self.assertEqual(self.signed("gem-two", TWO, 0.9, 1), "")

    def test_each_account_is_learned_and_counted_apart(self):
        self.assertEqual(self.out("gem-one"), "")                  # nothing is held back before it is known
        self.both()
        self.assertEqual([(self.acc(n)["login"], self.acc(n)["left_pct"]) for n in ("Google", "Google 2")], [(ONE, 27), (TWO, 90)])
        self.assertEqual(self.acc("Google")["short_left"], 67)
        self.assertEqual([self.out(n) for n in ("gem-one", "gem-two", "opus-two", "claude")], ["login", "", "", ""])
        self.assertEqual(self.signed("gem-two", ONE, 0.2), "wait")      # switched during its run: counted on the right one
        self.assertEqual([self.acc(n)["left_pct"] for n in ("Google", "Google 2")], [20, 90])
        self.assertEqual([self.out(n) for n in ("gem-one", "gem-two", "opus-two")], ["", "login", "login"])

    def test_the_address_stays_out_of_the_conversation(self):
        self.both()
        self.assertNotIn("example.com", json.dumps(self.state()["messages"]))

    def test_an_unreadable_account_changes_nothing(self):
        self.both()
        self.assertEqual(self.run_as("gem-two", "signed", "", "{}"), "")
        self.assertEqual(self.run_as("gem-one", "signed", "", "{}"), "wait")
        self.assertEqual(self.acc("Google 2")["left_pct"], 90)

    def test_one_you_paste_into_is_not_held_back(self):
        self.both()
        a = next(a for a in self.state()["agents"] if a["name"] == "gem-one")
        self.hub.human_call("update_agent", dict(id=a["id"], family="gemini", account="Google", wake="self"))
        self.assertEqual(self.out("gem-one"), "")

    def test_it_looks_again_now_and_then_only_while_it_waits(self):
        self.both()
        one, two = (self.hub._one("SELECT * FROM agents WHERE name=?", n) for n in ("gem-one", "gem-two"))
        self.assertFalse(self.hub._look_again(one))
        with mock.patch("time.time", lambda now=time.time(): now + signin.LOOK_AGAIN + 1):
            self.assertTrue(self.hub._look_again(one))
            self.assertFalse(self.hub._look_again(two))
            self.run_as("gem-one", "signed", "")                    # it couldn't be read, so not at once again
            self.assertFalse(self.hub._look_again(one))
        self.hub.human_call("check_login", dict(id=one["id"]))
        self.assertTrue(self.hub._look_again(one))

    def test_claude_models_have_their_own_limit(self):
        self.both()
        part = self.acc("Google 2: Claude and GPT")
        self.assertEqual((part["left_pct"], part["up_to"], part["part_of"]), (100, 2, self.acc("Google 2")["id"]))
        self.assertEqual(self.signed("gem-two", TWO, 0.004, 1), "wait")
        self.assertEqual([self.out(n) for n in ("gem-two", "opus-two")], ["week", ""])      # out of Gemini, not of Claude
        self.assertEqual(self.signed("opus-two", TWO, 0.004, 0.01), "wait")
        self.assertEqual(self.out("opus-two"), "week")

    def test_they_get_only_easy_work_unless_the_owner_says_more(self):
        self.both()
        rank = lambda need: {x[1]["name"] for x in self.hub._rank(self.hub._agents(self.pid), need)}
        self.assertIn("opus-two", rank(2))
        self.assertNotIn("opus-two", rank(3))
        self.assertNotIn("opus-two", {a["name"] for a in self.hub._planners(self.hub._project(self.pid))})
        self.hub.human_call("update_account", dict(id=self.acc("Google 2: Claude and GPT")["id"], up_to="3"))
        self.assertIn("opus-two", rank(3))
        self.assertNotIn("opus-two", rank(4))
        self.hub.human_call("update_account", dict(id=self.acc("Google 2: Claude and GPT")["id"], up_to=""))
        self.assertIn("opus-two", rank(6))

    def test_a_task_finished_during_a_run_asks_for_one_reading(self):
        a = self.hub._one("SELECT * FROM agents WHERE name='gem-one'")
        beat = lambda: self.hub.agent_call(a["badge"], "running", [])["text"]  # noqa: E731

        def work():
            with self.hub.lock:
                self.hub._spend(a, 2)
        self.both()
        work()
        self.assertEqual(beat(), "")
        self.hub.options = lambda: {"antigravity_usage": True}
        work()
        self.assertEqual([beat(), beat()], ["usage", ""])
        work()
        self.signed("gem-one", ONE, 0.2)                            # read meanwhile
        self.assertEqual(beat(), "")

    def test_running_out_does_not_end_the_task_it_is_on(self):
        self.both()
        self.signed("gem-two", TWO, 0)
        self.assertEqual(self.out("gem-two"), "week")
        for who in ("gem-one", "gem-two"):                          # one has the wrong account now, the other none left
            self.assertEqual(self.run_as(who, "running"), "")

    def test_forgetting_an_address(self):
        self.both()
        self.hub.human_call("forget_login", dict(id=self.acc("Google")["id"]))
        self.assertEqual(self.signed("gem-one", "three@example.com", 0.4), "")
        self.assertEqual(self.acc("Google")["login"], "three@example.com")


class Following(base.Project):
    """One agent for every account, which is the default."""
    signed = Accounts.signed
    acc, out = Accounts.acc, Accounts.out

    def setUp(self):
        super().setUp()
        for name, model in (("anti", ""), ("opus", "Claude Opus 5.5")):
            self.hub.human_call("add_agent", dict(project=self.pid, name=name, family="gemini", account="Google", model=model, wake="watcher"))
        self.badges = {a["name"]: a["badge"] for a in self.state()["agents"]}

    def on(self, who):
        """The names of its account and of what its work is counted on."""
        names, a = {x["id"]: x["name"] for x in self.state()["accounts"]}, self.agent(who)
        return names[a["account_id"]], names[a["counts_on"]]

    def test_it_goes_on_with_the_account_that_is_signed_in(self):
        self.assertEqual(self.signed("anti", ONE, 0.27), "")
        self.hub._set("agents", self.agent("anti")["id"], talk="s-1")
        self.assertEqual(self.signed("anti", TWO, 0.9, 1), "new")
        self.assertEqual(self.signed("anti", TWO, 0.9, 1), "")
        self.assertEqual([(self.acc(n)["login"], self.acc(n)["left_pct"]) for n in ("Google", "Google 2")], [(ONE, 27), (TWO, 90)])
        self.assertEqual((self.on("anti"), self.on("opus")), (("Google 2",) * 2, ("Google 2", "Google 2: Claude and GPT")))
        self.assertEqual(self.hub._one("SELECT talk FROM agents WHERE name='anti'")["talk"], "")      # the other account may not open it
        self.assertEqual(self.signed("anti", ONE, 0.2), "new")
        self.assertEqual((self.on("anti")[0], self.acc("Google")["left_pct"], self.acc("Google 2")["left_pct"]), ("Google", 20, 90))
        said = [m["body"] for m in self.state()["messages"] if "another account now" in m["body"]]
        self.assertEqual(len(said), 2)
        self.assertNotIn("example.com", json.dumps(self.state()["messages"]))

    def test_an_account_that_ran_out(self):
        self.signed("anti", TWO, 0.9)
        self.assertEqual(self.signed("anti", ONE, 0.004), "wait")
        a = self.agent("anti")
        self.assertEqual((a["out"], a["another"], a["follows"]), ("week", "Google", True))
        row = self.hub._one("SELECT * FROM agents WHERE name='anti'")
        self.assertFalse(self.hub._look_again(row))
        self.hub.human_call("check_login", dict(id=a["id"]))
        self.assertTrue(self.hub._look_again(row))
        self.assertEqual(self.signed("anti", TWO), "new")                      # the owner has switched
        self.assertEqual((self.out("anti"), self.on("anti")[0]), ("", "Google"))
        self.assertFalse(self.hub._look_again(self.hub._one("SELECT * FROM agents WHERE name='anti'")))

    def test_it_looks_who_is_signed_in_when_its_old_number_says_it_ran_out(self):
        self.hub.human_call("update_account", dict(id=self.acc("Google")["id"], left_pct=0))      # from before Swampnet could see it
        row = self.hub._one("SELECT * FROM agents WHERE name='anti'")
        self.assertTrue(self.hub._look_again(row))
        self.assertEqual(self.run_as("anti", "signed", ""), "wait")            # an older agy can't say, so not at once again
        self.assertFalse(self.hub._look_again(row))

    def test_agents_it_does_not_count_for(self):
        self.hub.human_call("add_agent", dict(project=0, name="mate", family="gemini", account="Google", wake="watcher"))
        for name, more in (("tied", dict(own_account="1")), ("pasted", dict(wake="self")), ("far", {})):
            self.hub.human_call("add_agent", dict(dict(project=self.pid, name=name, family="gemini", account="Google", wake="watcher"), **more))
        self.hub.db.execute("UPDATE agents SET machine='laptop' WHERE name='far'")
        self.signed("anti", ONE)
        self.signed("anti", TWO)
        self.assertEqual([self.on(n)[0] for n in ("anti", "tied", "pasted", "far")], ["Google 2", "Google", "Google", "Google"])
        self.assertEqual([self.out(n) for n in ("anti", "tied", "pasted", "far")], ["", "login", "", ""])
        self.assertEqual(self.hub.state(self.pid)["team"][-1]["account_id"], self.acc("Google 2")["id"])
        self.hub.human_call("update_agent", dict(id=self.agent("tied")["id"], family="gemini", account="Google", wake="watcher", own_account=""))
        self.assertEqual(self.out("tied"), "")


HELIUM = "gemini-helium-medium\tGemini Helium (Medium)\ngemini-helium-high\tGemini Helium (High)\n"
NEON = HELIUM + "gemini-4-neon-high\tGemini Neon (High)\n"


class ModelsOfAccounts(base.Project):
    """Not every account has every model."""
    acc, out = Accounts.acc, Accounts.out

    def setUp(self):
        super().setUp()
        for name, model in (("neon", "Gemini Neon"), ("helium", "Gemini Helium"), ("anti", "")):
            self.hub.human_call("add_agent", dict(project=self.pid, name=name, family="gemini", account="Google", model=model, wake="watcher", strength=5))
        self.badges = {a["name"]: a["badge"] for a in self.state()["agents"]}

    def sees(self, who, login, listed):
        """Its watcher looks who is signed in, and which models there are if it's asked to."""
        first = self.run_as(who, "signed", login, "{}", "?").split()
        return (first, self.run_as(who, "signed", login, "{}", listed)) if "models" in first else (first, None)

    def test_it_waits_for_an_account_that_has_its_model(self):
        self.assertEqual(self.sees("neon", ONE, NEON), (["models"], ""))
        self.assertEqual(self.sees("helium", ONE, ""), ([], None))               # not asked again so soon
        self.assertEqual(self.sees("neon", TWO, HELIUM), (["new", "models"], "wait"))
        self.assertEqual([self.out(n) for n in ("neon", "helium", "anti")], ["model", "", ""])
        self.assertEqual(self.agent("neon")["has_model"], ["Google"])
        self.assertNotIn("neon", {a["name"] for a in self.hub._team(self.hub._project(self.pid))})
        self.assertEqual(self.sees("neon", ONE, NEON), (["new"], None))           # remembered
        self.assertEqual(self.out("neon"), "")

    def test_its_waiting_task_goes_to_someone_else(self):
        self.sees("neon", ONE, NEON)
        neon = self.agent("neon")["id"]
        self.hub.db.execute("UPDATE projects SET phase='building' WHERE id=?", (self.pid,))
        self.hub.db.execute("INSERT INTO tasks(project_id,round,num,title,files,difficulty,status,owner_id) VALUES(?,1,1,'T','[]','hard','todo',?)", (self.pid, neon))
        self.sees("helium", TWO, HELIUM)
        t = self.state()["tasks"][0]
        self.assertNotIn(t["owner_id"], (neon, None))
        self.assertIn("doesn't have Gemini Neon", t["why"])

    def test_a_list_that_cannot_be_read_holds_nobody_back(self):
        self.assertEqual(self.sees("neon", ONE, "no internet"), (["models"], ""))
        self.assertEqual(self.sees("neon", ONE, ""), ([], None))
        with mock.patch("time.time", lambda now=time.time(): now + signin.LOOK_AGAIN + 1):
            self.assertEqual(self.sees("neon", ONE, HELIUM), (["models"], "wait"))
            self.hub.human_call("check_login", dict(id=self.agent("neon")["id"]))     # the owner says that something changed
            self.assertEqual(self.sees("neon", ONE, NEON), (["wait", "models"], ""))

    def test_an_account_without_the_model_is_not_the_one_to_switch_to(self):
        self.sees("neon", TWO, HELIUM)
        self.sees("neon", ONE, NEON)
        self.hub.human_call("update_account", dict(id=self.agent("neon")["account_id"], left_pct=0))
        self.assertEqual([self.agent(n)["another"] for n in ("neon", "helium")], ["", "Google"])

    def test_the_list_to_tick(self):
        self.assertEqual(self.hub.saw_models(ONE, NEON), "Google")
        self.assertEqual(self.hub.saw_models(TWO, HELIUM + "claude-opus-5-5-high\tClaude Opus 5.5 (High)\ngemini-pro-orchestrator\tOrchestrator (Carbon)\n"), "Google 2")
        got = appmodels.antigravity(self.hub, look=False)["models"]
        self.assertEqual([(m["model"], m["name"], m["accounts"], m["effort"], m["small"]) for m in got],
                         [("Gemini Neon", "neon", ["Google"], "high", False), ("Gemini Helium", "helium", ["Google", "Google 2"], "high", False),
                          ("Claude Opus 5.5", "google-opus", ["Google 2"], "high", True)])
        self.assertNotIn("gemini-4-neon", json.dumps(self.state()))

    def test_what_is_suggested_fits_the_thinking_level(self):
        every = list(swamp.LEVELS)
        got = {n: appmodels.suggest(n, every) for n in ("Gemini Helium", "Haiku", "Opus", "Something new")}
        self.assertEqual({n: (s["effort"], s["strength"]) for n, s in got.items()},
                         {"Gemini Helium": ("high", 5), "Haiku": ("medium", 2), "Opus": ("high", 6), "Something new": ("medium", 4)})
        for words, strengths, cost in appmodels.SUGGEST:
            self.assertEqual(list(strengths), sorted(strengths), words)
        self.assertEqual(appmodels.suggest("Opus", ["low"])["effort"], "")


class Switching(test_watcher.Watcher):
    """The real watcher, with an app that tells which account it has."""

    def setUp(self):
        super().setUp()
        self.switch(ONE, 0.5, 1)
        self.hub.options = lambda: {"antigravity_usage": True}
        stand_ins.stand_in(self.bin, "agy", AGY)
        self.wake("antigravity", "watcher")

    def switch(self, login, gemini, other=None):
        with open(os.path.join(self.bin, "account.json"), "w") as f:
            json.dump({"login": login, "usage": usage(gemini, other)}, f)

    def left(self, name="Antigravity"):
        return next((a["left_pct"] for a in self.hub.state(self.pid)["accounts"] if a["name"] == name), None)

    def until(self, what):
        end = time.time() + 20
        while time.time() < end and not what():
            time.sleep(0.05)
        self.assertTrue(what())

    def test_usage_is_read_and_a_switch_is_noticed(self):
        self.watch("antigravity")
        self.say("antigravity", "hello")
        self.started(1)
        self.until(lambda: self.left() == 50)
        self.quiet("antigravity")
        a = self.agent("antigravity")
        self.hub.human_call("update_agent", dict(id=a["id"], family="gemini", wake="watcher", account="Antigravity", own_account="1"))
        self.switch(TWO, 0.9)
        # another agent has that account, so this one waits
        self.hub.human_call("add_agent", dict(project=self.pid, name="second", family="gemini", account="Second", wake="watcher"))
        self.hub.db.execute("UPDATE accounts SET login=? WHERE name='Second'", (TWO,))
        self.say("antigravity", "again")
        self.until(lambda: self.agent("antigravity")["out"] == "login")
        self.until(lambda: self.left("Second") == 90)
        self.assertEqual(self.left(), 50)
        time.sleep(1)
        self.started(1)                                             # it wasn't started for that
        self.switch(ONE, 0.45)
        self.hub.human_call("check_login", dict(id=self.agent("antigravity")["id"]))
        self.started(2)
        self.until(lambda: self.left() == 45)

    def test_the_same_agent_goes_on_after_a_switch(self):
        self.watch("antigravity")
        self.say("antigravity", "hello")
        self.started(1)
        self.until(lambda: self.left() == 50)
        self.quiet("antigravity")
        self.switch(TWO, 0.9)
        self.hub.db.execute("UPDATE agents SET talk='s-1' WHERE name='antigravity'")
        self.say("antigravity", "again")
        self.assertNotIn("--conversation", self.started(2)["args"])            # a new conversation
        self.until(lambda: self.left("Google") == 90)
        self.assertEqual((self.left(), self.agent("antigravity")["out"]), (50, ""))

    def test_usage_is_not_read_unless_the_owner_chose_that(self):
        self.hub.options = lambda: {}
        self.watch("antigravity")
        self.say("antigravity", "hello")
        self.started(1)
        self.quiet("antigravity")
        self.until(lambda: os.path.getsize(self.starts + ".looks") >= 2)       # the account is still looked at
        self.assertFalse(os.path.exists(self.starts + ".usage"))
        self.assertIsNone(self.left())

    def test_one_reading_serves_the_end_of_a_task_and_the_start_of_the_next(self):
        reads = lambda: os.path.getsize(self.starts + ".usage")  # noqa: E731
        self.watch("antigravity")
        self.say("antigravity", "hello")
        self.started(1)
        self.until(lambda: reads() == 2)
        self.say("antigravity", "again")
        self.started(2)
        self.until(lambda: reads() == 3)
        time.sleep(1)
        self.assertEqual(reads(), 3)

    def test_a_claude_model_is_started_by_its_name(self):
        a = self.agent("antigravity")
        self.hub.human_call("update_agent", dict(id=a["id"], family="gemini", wake="watcher", account="Antigravity", model="Claude Opus 5.5"))
        self.watch("antigravity")
        self.say("antigravity", "hello")
        args = self.started(1)["args"]
        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-5-medium")

    def test_a_model_it_does_not_have_is_not_swapped_for_another(self):
        a = self.agent("antigravity")
        self.hub.human_call("update_agent", dict(id=a["id"], family="gemini", wake="watcher", account="Antigravity", model="Claude Opus 4"))
        self.watch("antigravity")
        self.say("antigravity", "hello")
        self.until(lambda: self.agent("antigravity")["out"] == "model")
        time.sleep(1)
        self.assertFalse(os.path.exists(self.starts))
        self.assertEqual((self.agent("antigravity")["aside"], self.agent("antigravity")["has_model"]), ("", []))

    def test_what_it_was_started_with_is_known(self):
        a = self.agent("antigravity")
        self.hub.human_call("update_agent", dict(id=a["id"], family="gemini", wake="watcher", account="Antigravity", model="Helium", effort="low"))
        self.watch("antigravity")
        self.say("antigravity", "hello")
        args = self.started(1)["args"]
        self.assertEqual(args[args.index("--model") + 1], "gemini-helium-high")
        a = self.agent("antigravity")
        self.assertEqual((a["now_model"], a["now_effort"], a["now_model_by"]), ("Gemini Helium", "high", "app"))


for cls, parent in ((Accounts, base.Project), (Following, base.Project), (ModelsOfAccounts, base.Project), (Switching, test_watcher.Watcher)):
    for name in dir(parent):
        if name.startswith("test_") and name not in cls.__dict__:
            setattr(cls, name, None)
del cls, parent                           # or unittest would run the parent's tests too


if __name__ == "__main__":
    unittest.main()
