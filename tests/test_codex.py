"""Agents that Swampnet starts in Codex. What the stand-in prints is what Codex 0.180 printed."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
import test_watcher  # noqa: E402
from app import appmodels, autostart, core, swamp  # noqa: E402

CODEX = """import json, os, subprocess, sys, time
a, signed = sys.argv[1:], os.path.exists(os.environ["STARTS"] + ".signed-in")
say = lambda **k: print(json.dumps(k), flush=True)
if "--help" in a:
    sys.exit(print("Commands:\\n  login   Manage login\\n  status  Show login status\\n      --approve-for-me\\n      --effort <LEVEL>"))
if any("max_concurrent" in x for x in a):
    sys.exit("Error loading config.toml: invalid type")
if a[-2:] == ["login", "status"]:
    print("WARNING: something else first\\n" + ("Logged in using ChatGPT" if signed else "Not logged in"), file=sys.stderr)
    sys.exit(0 if signed else 1)
if a == ["app-server"]:
    print("not json")
    for line in sys.stdin:
        ask = json.loads(line)
        levels = [{"reasoningEffort": x} for x in ("low", "medium", "high", "ultra")]
        model = lambda name, **k: dict(model=name.lower(), displayName=name, supportedReasoningEfforts=levels, description="About it.", **k)
        answer = {"initialize": {}, "account/read": {"account": {"type": "chatgpt", "planType": "plus"} if signed else None, "requiresOpenaiAuth": not os.environ.get("OTHER_PROVIDER")},
            "model/list": {"data": [model("GPT-6.3-Astra"), model("GPT-6.2-Sol"), model("GPT-6.1-Sol"), model("GPT-5-Luna", upgrade="x"), model("GPT-6-Secret", hidden=True)]}}
        if signed:
            answer["account/rateLimits/read"] = {"rateLimits": {}, "rateLimitsByLimitId": {"codex": {
                "primary": {"usedPercent": 30, "windowDurationMins": 300, "resetsAt": 4000000000}, "secondary": {"usedPercent": 45, "windowDurationMins": 10080, "resetsAt": None}}}}
        if "id" in ask:
            say(id=ask["id"], **({"result": answer[ask["method"]]} if ask["method"] in answer else {"error": {"code": -32600}}))
    sys.exit()
with open(os.environ["STARTS"], "a") as f:
    f.write(json.dumps({"args": a, "folder": os.getcwd()}) + "\\n")
print("Reading additional input from stdin. Close stdin to start the turn.", file=sys.stderr, flush=True)
if os.path.exists(os.environ["STARTS"] + ".gone") and "resume" in a:
    sys.exit("Error: thread/resume: thread/resume failed: no rollout found for thread id x (code -32600)")
if not signed:
    sys.exit("Error: Not logged in. Run `codex login` or set CODEX_API_KEY.")
say(type="thread.started", thread_id="t-1")
say(type="turn.started")
prompt = next(x for x in a if "The command is: " in x)
command = prompt.split("The command is: ")[1]
say(type="item.started", item={"id": "1", "type": "command_execution", "command": "/bin/bash -lc '" + command + "'"})
text = subprocess.run(command.split(), capture_output=True, text=True).stdout
if "take your time" in text:
    time.sleep(60)
say(type="item.completed", item={"id": "2", "type": "agent_message", "text": "on it"})
say(type="turn.completed", usage={"input_tokens": 1})
"""


class Codex(test_watcher.Watcher):
    """The real watcher, with a stand-in for Codex."""

    def setUp(self):
        super().setUp()
        stand_ins.stand_in(self.bin, "codex", CODEX)
        self.hub.human_call("add_agent", dict(project=self.pid, name="codex", family="gpt", model="GPT-6.2 Sol", effort="max", account="OpenAI", wake="watcher"))

    def sign_in(self):
        open(self.starts + ".signed-in", "w").close()

    def row(self):
        return self.hub._one("SELECT * FROM agents WHERE name='codex' AND project_id=?", self.pid)

    def test_it_starts_with_its_model_and_its_usage_is_read(self):
        self.sign_in()
        self.watch("codex")
        self.say("codex", "hello")
        args = self.started(1)["args"]
        self.assertEqual((args[args.index("--model") + 1], args[args.index("--effort") + 1]), ("gpt-6.2-sol", "high"))      # it has no "max"
        self.assertIn("--approve-for-me", args)
        self.assertNotIn("--sandbox", args)                       # Codex refuses both together
        self.assertIn("sandbox_workspace_write.network_access=true", args)
        self.assertIn("agents.max_threads=1", args)               # this stand-in is as old as the ones that call it that
        self.assertFalse([x for x in args if "dangerously" in x or "danger-full" in x])
        self.until(lambda: [(a["short_left"], a["left_pct"]) for a in self.hub.state(self.pid)["accounts"] if a["name"] == "OpenAI"] == [(70, 55)])
        self.assertEqual([a["plan"] for a in self.hub.state(self.pid)["accounts"] if a["name"] == "OpenAI"], ["plus"])
        self.assertEqual((self.row()["now_model"], self.row()["now_effort"]), ("GPT 6.2 Sol", "high"))
        self.assertIn("on it", [m["body"] for m in self.hub.state(self.pid)["messages"] if m["kind"] == "output"])

    def test_without_ordinary_commands_it_stays_in_its_sandbox(self):
        self.sign_in()
        self.hub.human_call("update_project", dict(project=self.pid, commands=False))
        self.watch("codex")
        self.say("codex", "hello")
        args = self.started(1)["args"]
        self.assertNotIn("--approve-for-me", args)
        self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
        self.assertIn("approval_policy=never", args)

    def test_send_now_goes_on_in_the_same_conversation(self):
        self.sign_in()
        self.watch("codex")
        self.say("codex", "take your time")
        self.until(lambda: self.row()["talk"] == "t-1" and self.row()["read_upto"])
        self.hub.human_call("send_now", dict(project=self.pid, to="codex", body="use blue"))
        args = self.started(2)["args"]
        at = args.index("resume")
        self.assertEqual(args[at + 1], "t-1")
        self.assertIn("You were stopped", args[at + 2])
        self.assertLess(args.index("--approve-for-me"), at)       # Codex only takes that one in front

    def test_a_conversation_that_is_gone_starts_a_new_one(self):
        self.sign_in()
        open(self.starts + ".gone", "w").close()
        self.watch("codex")
        self.say("codex", "take your time")
        self.until(lambda: self.row()["talk"] == "t-1" and self.row()["read_upto"])
        self.hub.human_call("send_now", dict(project=self.pid, to="codex", body="use blue"))
        args = self.started(3)["args"]
        self.assertNotIn("resume", args)
        self.assertEqual(self.row()["fails"], 0)

    def test_nobody_signed_in(self):
        with mock.patch.dict(os.environ, stand_ins.only(self.bin, self.home, STARTS=self.starts)):
            self.assertTrue(autostart.signed_out("codex"))
            self.assertEqual(autostart.how_to_sign_in("codex")["command"], "codex login")
            with mock.patch.dict(os.environ, OTHER_PROVIDER="1"):
                self.assertFalse(autostart.signed_out("codex"))
            self.sign_in()
            self.assertFalse(autostart.signed_out("codex"))
            os.remove(self.starts + ".signed-in")
        self.watch("codex")                                       # the sign-in ended after the watcher had looked
        self.say("codex", "hello")
        self.until(lambda: self.row()["aside"])
        self.assertIn("sign-in", self.row()["aside"])

    def test_models_to_tick(self):
        with mock.patch.dict(os.environ, stand_ins.only(self.bin, self.home, STARTS=self.starts)):
            found = appmodels.codex()
        self.assertEqual([(m["name"], m["model"], m["effort"], m["levels"]) for m in found["models"]],
                         [("astra", "GPT-6.3-Astra", "high", ["low", "medium", "high"]), ("sol", "GPT-6.2-Sol", "high", ["low", "medium", "high"])])
        with mock.patch.object(appmodels, "find", lambda name: None):
            self.assertIn("isn't installed", appmodels.codex()["problem"])


class Words(unittest.TestCase):
    def test_settings_for_this_version(self):
        with mock.patch.object(swamp, "quick", lambda *a: (0, "Logged in")):
            self.assertEqual(swamp.codex_settings("codex", False), ["-c", "agents.max_concurrent_threads_per_session=1"])
            self.assertEqual(swamp.codex_settings("codex", True)[:2], ["-c", "windows.sandbox=unelevated"])

    def test_model_names(self):
        models = [("gpt-6.3-astra", "", ["low"], "", False), ("gpt-6.2-sol", "", ["low", "high"], "", False), ("gpt-6.1-sol", "", [], "", False)]
        for said, name in (("GPT-6.1-Sol", "gpt-6.1-sol"), ("GPT 6.2 Sol", "gpt-6.2-sol"), ("sol", "gpt-6.2-sol"), ("gpt-9-new", "gpt-9-new")):
            self.assertEqual(swamp.codex_model(said, models), name)
        self.assertEqual(swamp.codex_options("", ["codex"], "sol", "xhigh", models), ["--model", "gpt-6.2-sol", "-c", "model_reasoning_effort=high"])
        self.assertEqual(swamp.codex_options("--effort", ["codex", "-m", "x", "--effort", "low"], "sol", "high", models), [])

    def test_who_starts_in_codex(self):
        agent = lambda **k: core.watcher_app(dict(dict(family="gpt", model="", runs_on="", machine=""), **k))  # noqa: E731
        self.assertEqual((agent(), agent(model="GPT-6.2-Sol"), agent(model="openrouter/openai/gpt-6.2-sol"), agent(model="openai/gpt-6.2-sol"), agent(runs_on="http://x")),
                         ("codex", "codex", "opencode", "opencode", "opencode"))

    def test_its_safety_check(self):
        said = [("This request has been flagged for possible cybersecurity risk.", "cyber"), ("This content was flagged for possible biological risk.", "bio"),
                ("Invalid prompt: we've limited access to this content for safety reasons.", ""),
                ("Reconnecting... 1/5 (stream disconnected before completion: Incomplete response returned, reason: content_filter)", "")]
        for text, category in said:
            for event in ({"type": "error", "message": text}, {"type": "turn.failed", "error": {"message": text}}):
                with mock.patch.object(swamp, "tell") as told, mock.patch("builtins.print"):
                    try:
                        swamp.CodexOutput("b").show(json.dumps(event))
                        self.assertEqual([b[0] for b in swamp.BLOCKED], [category])
                        told.assert_not_called()      # `run` tells it, once the app has ended
                    finally:
                        for x in (swamp.BLOCKED, swamp.ENDING, swamp.MIDWAY, swamp.GOING):
                            x.clear()
        self.assertIsNone(swamp.codex_blocked("You've hit your usage limit."))

    def test_what_it_reports(self):
        told = []
        lines = [{"type": "thread.started", "thread_id": "t"}, {"type": "error", "message": "Reconnecting... 1/5 (unexpected status 500: x)"},
                 {"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": "a.py", "kind": "add"}]}},
                 {"type": "item.completed", "item": {"type": "collab_tool_call", "id": "h", "tool": "spawn_agent", "prompt": "look at it"}}]
        errors = [("You’ve hit your usage limit. Upgrade to Plus to continue.", ""), ("unexpected status 401 Unauthorized: bad token, url: http://x/v1", 401),
                  ('{"detail": "The gpt-9 model is not supported when using Codex with a ChatGPT account."}', 404)]
        with mock.patch.object(swamp, "tell", lambda *a: told.append(a[1:]) or True), mock.patch("builtins.print"):
            swamp.TALK[0] = ""
            out = swamp.CodexOutput("b")
            for x in lines:
                out.show(json.dumps(x))
            self.assertTrue(swamp.MIDWAY.is_set())
            for text, _ in errors:
                out.show(json.dumps({"type": "turn.failed", "error": {"message": text}}))
        self.assertFalse(swamp.MIDWAY.is_set())
        self.assertEqual(told[:2], [("talk", "t"), ("helper", "h", "", "", "look at it")])
        self.assertEqual([t[2] for t in told[2:]], [code for _, code in errors])
        self.assertIn("bad token", told[3][1])
        self.assertNotIn("http", told[3][1])
        self.assertIn("account can't use this model", told[4][1])
        for flag in (swamp.MIDWAY, swamp.GOING, swamp.FAILED):
            flag.clear()
        swamp.TALK[0] = ""
        for shell in ("/bin/bash -lc 'ls -la'", '"C:\\\\Program Files\\\\PowerShell\\\\7\\\\pwsh.exe" -NoProfile -Command \'ls -la\'', "ls -la"):
            self.assertEqual(swamp.CodexOutput.command(shell), "ls -la")

    def test_limits(self):
        self.assertEqual(swamp.codex_limits({"rateLimits": {"primary": {"usedPercent": 20, "windowDurationMins": 43200, "resetsAt": 5}, "secondary": None}}), {"43200_minutes": [80, 5]})
        self.assertEqual(swamp.codex_limits({}), {})


# only what is new here, not the tests it builds on
for name in dir(test_watcher.Watcher):
    if name.startswith("test_") and name not in Codex.__dict__:
        setattr(Codex, name, None)


if __name__ == "__main__":
    unittest.main()
