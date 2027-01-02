import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
from app import autostart, core, server, swamp  # noqa: E402

PKILL = shutil.which("pkill")             # the tests may run without the folder it is in

# Stands in for `agy` and `claude`: notes how it was started, then does one job.
STAND_IN = """import json, os, subprocess, sys
if sys.argv[1:] == ["--help"]:
    print('  --permission-mode <mode>  Mode (choices: "acceptEdits",\\n     "auto", "plan")\\n  --effort <level>  Effort')
    sys.exit()
with open(os.environ["STARTS"], "a") as f:
    f.write(json.dumps({"args": sys.argv[1:], "folder": os.getcwd()}) + "\\n")
prompt = sys.argv[sys.argv.index("-p") + 1]
if os.environ.get("NO_AUTO") and "auto" in sys.argv:
    print(json.dumps({"type": "system", "subtype": "init", "permissionMode": "default"}) if "stream-json" in sys.argv else "", flush=True)
    print("Warning: auto mode is unavailable, using default", file=sys.stderr, flush=True)
    __import__("time").sleep(60)
if "stream-json" in sys.argv:
    print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": 0.4, "resetsAt": 4e9}}}}))
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "on it"}]}}), flush=True)
text = subprocess.run(prompt.split("The command is: ")[1].split(), capture_output=True, text=True).stdout
if "take your time" in text:
    subprocess.Popen([sys.executable, "-c", "import time, os\\nwhile True: open(os.environ['STARTS'] + '.beat', 'a').write('x'); time.sleep(0.1)"]).wait()
"""


class Watcher(unittest.TestCase):
    """The real client, started against the real server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home, self.bin = os.path.join(self.tmp.name, "home"), os.path.join(self.tmp.name, "bin")
        self.dir, self.starts = os.path.join(self.tmp.name, "proj"), os.path.join(self.tmp.name, "starts")
        for d in (self.home, self.bin, self.dir):
            os.makedirs(d)
        self.client = os.path.join(self.home, "swamp.py")
        shutil.copy(os.path.join(ROOT, "app", "swamp.py"), self.client)
        self.stand_in("agy")
        self.stand_in("claude")
        command = f"{sys.executable} {self.client}".replace("\\", "/")
        self.hub = core.Hub(os.path.join(self.tmp.name, "db"), command, "Sam", wait_seconds=0)
        self.web = server.Server(("127.0.0.1", 0), None)
        self.web.handle_error = lambda *a: None      # a held call ends badly once the test is over
        port = self.web.server_address[1]
        self.web.RequestHandlerClass = server.make_handler(self.hub, port, "key")
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        with open(os.path.join(self.home, "server.json"), "w") as f:
            json.dump({"port": port, "command": command}, f)
        self.pid = self.hub.human_call("create_project", dict(name="P", folder=self.dir, agents=[
            dict(name="claude", account="Claude"), dict(name="antigravity")]))["id"]
        self.windows, self.auto = [], None

    def tearDown(self):
        if self.auto:
            self.auto.close()
        for w in self.windows:
            if w.poll() is None:
                w.kill()
                w.communicate()
        self.web.shutdown()
        self.web.server_close()
        self.hub.db.close()
        for left in range(20, -1, -1):       # on Windows an app that is just ending still holds its folder for a moment
            try:
                self.tmp.cleanup()
                break
            except OSError:
                if not left:
                    raise
                time.sleep(0.25)

    def stand_in(self, name):
        stand_ins.stand_in(self.bin, name, STAND_IN)

    def agent(self, name):
        return next(a for a in self.hub.state(self.pid)["agents"] if a["name"] == name)

    def wake(self, name, how):
        a = self.agent(name)
        self.hub.human_call("update_agent", dict(id=a["id"], family=a["family"], wake=how, account=name.title()))

    def watch(self, name):
        app = self.agent(name)["watch"].split()[-1]
        env = dict(os.environ, **stand_ins.only(self.bin, self.home, STARTS=self.starts))
        w = subprocess.Popen([sys.executable, self.client, self.agent(name)["badge"], "watch", app], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.windows.append(w)
        return w

    def quiet(self, name):
        """Wait until the watcher is listening and earlier messages were read."""
        end = time.time() + 15
        while time.time() < end:
            a, seen = self.agent(name), [m for m in self.hub.state(self.pid)["messages"] if m["sender"] == "Sam" and m["kind"] == "chat"]
            if a["state"] == "waiting" and (not seen or a["read_upto"] >= seen[-1]["id"]):
                return
            time.sleep(0.05)

    def say(self, name, text):
        self.quiet(name)
        self.hub.human_call("say", dict(project=self.pid, to=name, body=text))

    def started(self, times):
        end, lines = time.time() + 15, []
        while time.time() < end and len(lines) < times:
            time.sleep(0.05)
            if os.path.exists(self.starts):
                with open(self.starts) as f:
                    lines = f.read().splitlines()
        self.assertEqual(len(lines), times)
        return json.loads(lines[-1])

    def test_claude_is_started_with_its_own_model(self):
        a = self.agent("claude")
        set_to = lambda **more: self.hub.human_call("update_agent", dict(dict(id=a["id"], family="claude", wake="watcher", account="Claude"), **more))  # noqa: E731
        self.watch("claude")
        self.say("claude", "hello")
        args = self.started(1)["args"]
        self.assertFalse({"--model", "--effort"} & set(args))                   # as before, when none was chosen
        set_to(model="Opus", effort="high")
        self.say("claude", "again")
        args = self.started(2)["args"]
        self.assertEqual((args[args.index("--model") + 1], args[args.index("--effort") + 1]), ("opus", "high"))

    def test_claude_model_names(self):
        for said, name in (("Opus", "opus"), ("Claude Sonnet", "sonnet"), ("Opus 5.6", "claude-opus-5-6"), ("claude-haiku-4-5", "claude-haiku-4-5"), ("Fable 5 [1m]", "claude-fable-5[1m]"),
                           ("opusplan", "opusplan"), ("Max plan", ""), ("", "")):
            self.assertEqual(swamp.claude_model(said), name, said)
        more, env = swamp.claude_options("", ["claude", "--model", "x"], "Opus", "high", {"CLAUDE_CODE_EFFORT_LEVEL": "low"})
        self.assertEqual((more, env), ([], {"CLAUDE_CODE_EFFORT_LEVEL": "low"}))      # the owner's own options stay, and an old version isn't given ones it lacks

    def test_antigravity_is_off_until_chosen(self):
        w = self.watch("antigravity")
        self.assertIn("is off", w.communicate(timeout=15)[0])
        self.assertEqual(w.returncode, 1)
        self.assertFalse(os.path.exists(self.starts))

    def test_antigravity_starts_only_for_work_and_can_be_switched_off(self):
        own = os.path.join(self.home, ".gemini", "antigravity-cli", "settings.json")
        os.makedirs(os.path.dirname(own))
        with open(own, "w") as f:
            json.dump({"permissions": {"deny": ["command(git push)"], "allow": ["command(ls)"]}}, f)
        self.wake("antigravity", "watcher")
        w = self.watch("antigravity")
        while self.agent("antigravity")["state"] != "waiting":
            time.sleep(0.05)
        time.sleep(0.5)
        self.assertFalse(os.path.exists(self.starts))            # nothing to do, so nothing started
        self.say("antigravity", "hello")
        run = self.started(1)
        self.assertEqual(os.path.realpath(run["folder"]), os.path.realpath(self.dir))
        with open(run["args"][run["args"].index("--settings") + 1]) as f:
            rules = json.load(f)["permissions"]
        self.assertEqual(rules["deny"], ["command(git push)"])   # the owner's rules still count
        self.assertEqual(rules["allow"][0], "command(ls)")
        self.assertEqual(len(rules["allow"]), 2)
        self.assertNotIn("--dangerously-skip-permissions", run["args"])
        self.say("antigravity", "again")
        self.started(2)
        self.wake("antigravity", "self")
        self.say("antigravity", "and again")
        self.assertIn("is off", w.communicate(timeout=15)[0])
        self.started(2)

    def test_claude_is_allowed_only_the_swampnet_command(self):
        self.assertEqual(self.agent("claude")["wake"], "self")
        self.wake("claude", "watcher")
        w = self.watch("claude")
        self.say("claude", "hello")
        args = self.started(1)["args"]
        self.quiet("claude")
        w.kill()
        self.assertIn("on it", w.communicate()[0])
        with open(os.path.join(self.home, "logs", swamp.log_name(self.agent("claude")["badge"])), encoding="utf-8") as f:
            self.assertIn("on it", f.read())                     # also when its window is closed
        a = self.agent("claude")
        self.assertLess(time.time() - a["ran_at"], 60)
        self.hub.agent_call(a["badge"], "running", ["400"])
        self.assertGreater(time.time() - self.agent("claude")["heard_at"], 399)
        self.assertEqual([(a["short_left"], a["left_pct"]) for a in self.hub.state(self.pid)["accounts"] if a["name"] == "Claude"], [(60, None)])
        mine = f"{self.hub.command} {self.agent('claude')['badge']}"
        self.assertEqual(args[args.index("--allowedTools") + 1], f"Bash({mine}:*),Bash({mine} next)")
        self.assertEqual(args[args.index("--permission-mode") + 1], "auto")
        self.assertNotIn("--bare", args)

    def test_commands_switched_off_or_no_auto_mode(self):
        starts = 0
        for name, flag, edits in (("claude", "--permission-mode", "acceptEdits"), ("antigravity", "--mode", "accept-edits")):
            self.wake(name, "watcher")
            with mock.patch.dict(os.environ, NO_AUTO="1"):
                w = self.watch(name)
            self.say(name, "hello")                               # it says it has no auto mode, so it is started again
            starts += 2 if name == "claude" or swamp.has_auto("agy", "agy") else 1      # on older Windows that is known beforehand
            args = self.started(starts)["args"]
            self.assertEqual(args[args.index(flag) + 1], edits)
            self.quiet(name)
            w.kill()
            w.communicate()
        self.hub.human_call("update_project", dict(project=self.pid, commands=False))
        self.watch("claude")
        self.say("claude", "once more")
        args = self.started(starts + 1)["args"]
        self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn(",", args[args.index("--allowedTools") + 1])

    def test_says_where_there_is_no_auto_mode(self):
        self.wake("claude", "watcher")
        w = self.watch("claude")
        self.quiet("claude")
        self.assertFalse(self.agent("claude")["no_auto"])            # it has one, as far as its help says
        w.kill()
        w.communicate()
        with mock.patch.dict(os.environ, NO_AUTO="1"):
            self.watch("claude")
        self.say("claude", "hello")
        end = time.time() + 15
        while time.time() < end and not self.agent("claude")["no_auto"]:
            time.sleep(0.05)
        self.assertTrue(self.agent("claude")["no_auto"])             # the app itself says that it doesn't work here
        self.assertFalse(self.agent("antigravity")["no_auto"])

    def test_a_refused_command_is_told(self):
        a = self.agent("antigravity")
        step = {"event": "step_update", "step_update": {"step_index": 2, "state": "ERROR", "step_type": "tool", "tool_name": "run_command", "tool_info": {
            "parameters": {"CommandLine": "npm  test"}, "error": {"type": "TOOL_ERROR", "message": "permission check failed: user denied permission to run command:\nnpm test"}}}}
        end = {"event": "result", "result": {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "command", "display_name": "Bash"}]}}

        def refuse():
            out = swamp.AntigravityOutput(a["badge"])
            with mock.patch.object(swamp, "tell", lambda badge, cmd, *args: self.hub.agent_call(badge, cmd, list(args))["ok"]), mock.patch("builtins.print"):
                out.show(json.dumps(step))
                out.show(json.dumps(end))
        self.hub.agent_call(a["badge"], "join", [])
        refuse()
        self.assertIsNone(self.agent("antigravity")["denied"])       # it had no work left, so nothing was lost
        self.hub.human_call("say", dict(project=self.pid, to="antigravity", body="run the tests"))
        refuse()
        self.assertEqual(self.agent("antigravity")["denied"]["command"], "npm test")
        self.hub.agent_call(a["badge"], "gaveup", ["3"])
        self.assertIn("refused to run a command: npm test", self.agent("antigravity")["aside"])
        self.hub.human_call("update_project", dict(project=self.pid, commands=False))
        self.hub.commands_allowed()
        self.assertTrue(self.agent("antigravity")["aside"])          # this project still forbids it
        self.hub.human_call("update_project", dict(project=self.pid, commands=True))
        self.hub.commands_allowed()
        self.assertFalse(self.agent("antigravity")["aside"])
        self.assertIsNone(self.agent("antigravity")["denied"])

    def test_any_command_where_there_is_no_auto_mode(self):
        self.hub.options = lambda: {"any_command": True}
        own = os.path.join(self.home, ".gemini", "antigravity-cli", "settings.json")
        os.makedirs(os.path.dirname(own))
        with open(own, "w") as f:
            json.dump({"permissions": {"deny": ["command(git push)"]}}, f)
        for name in ("claude", "antigravity"):
            self.wake(name, "watcher")
            with mock.patch.dict(os.environ, NO_AUTO="1"):
                w = self.watch(name)
            self.say(name, "hello")
            before = 0 if name == "claude" else 2
            args = self.started(before + (2 if name == "claude" or swamp.has_auto("agy", "agy") else 1))["args"]
            self.quiet(name)
            w.kill()
            w.communicate()
            if name == "claude":
                self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
                self.assertTrue(args[args.index("--allowedTools") + 1].endswith(":*),Bash,PowerShell"))
                continue
            self.assertNotIn("--dangerously-skip-permissions", args)
            with open(next(a for a in args if a.endswith(".antigravity.json"))) as f:
                rules = json.load(f)["permissions"]
            self.assertEqual(rules["deny"], ["command(git push)"])
            self.assertIn("command(*)", rules["allow"])
        with open(own) as f:
            self.assertEqual(json.load(f), {"permissions": {"deny": ["command(git push)"]}})      # the owner's file stays as it was
        self.hub.human_call("update_project", dict(project=self.pid, commands=False))       # not in a project that forbids commands
        self.assertFalse(self.hub.agent_call(self.agent("claude")["badge"], "peek", []).get("any"))

    def test_stop_ends_the_run_and_everything_it_started(self):
        self.wake("claude", "watcher")
        self.watch("claude")
        self.say("claude", "take your time")
        beat = self.starts + ".beat"
        end = time.time() + 15
        while time.time() < end and not os.path.exists(beat):
            time.sleep(0.05)
        self.hub.human_call("pause", dict(project=self.pid, paused=True))
        self.quiet("claude")
        size = os.path.getsize(beat)
        time.sleep(0.5)
        self.assertEqual(os.path.getsize(beat), size)

    def test_windows_rule_covers_the_command_and_nothing_else(self):
        with mock.patch.object(swamp, "HOME", self.home), mock.patch.object(swamp, "command", lambda: "C:/Py/python.exe C:/s/swamp.py"), \
                mock.patch.dict(os.environ, HOME=self.home, USERPROFILE=self.home):
            with open(swamp.antigravity_settings("a-b", windows=True)) as f:
                rule = json.load(f)["permissions"]["allow"][0]
        pattern = re.fullmatch(r"command\(regex:(.*)\)", rule)[1]
        self.assertTrue(re.fullmatch(pattern, "C:/Py/python.exe C:/s/swamp.py a-b next"))
        self.assertTrue(re.fullmatch(pattern, "C:/Py/python.exe C:/s/swamp.py a-b"))
        self.assertFalse(re.fullmatch(pattern, "C:/Py/python.exe C:/other.py a-b next"))

    def automatic(self):
        """Swampnet itself, with the stand-ins as the only agents it can find."""
        with mock.patch.object(server, "HOME", self.home):
            app = server.App(0)
        app.hub, app.client = self.hub, [sys.executable, self.client]
        for patch in (mock.patch.dict(os.environ, stand_ins.only(self.bin, self.home, STARTS=self.starts)),
                      mock.patch.object(autostart, "EVERY", 0.05)):
            patch.start()
            self.addCleanup(patch.stop)
        threading.Thread(target=app.auto.keep_going, daemon=True).start()
        self.auto = app.auto
        return app.auto

    def until(self, true):
        end = time.time() + 15
        while time.time() < end and not true():
            time.sleep(0.05)
        self.assertTrue(true())

    def test_automatic_mode_starts_everyone_and_ends_with_swampnet(self):
        auto = self.automatic()
        time.sleep(0.4)
        self.assertEqual(auto.status(), {"running": [], "manual": [], "shown": [], "problems": {}, "missing": {}})      # off, as in projects from before
        self.hub.human_call("update_project", dict(project=self.pid, auto=True))
        self.until(lambda: all(a["joined_at"] for a in self.hub.state(self.pid)["agents"]))      # nothing was pasted
        self.assertEqual(len(auto.status()["running"]), 2)
        self.assertFalse(os.path.exists(self.starts))                          # and nothing was spent yet
        self.say("claude", "hello")
        self.until(lambda: "on it" in auto.log(self.agent("claude")["id"]))
        self.say("claude", "take your time")
        beat = self.starts + ".beat"
        self.until(lambda: os.path.exists(beat))
        auto.close()
        size = os.path.getsize(beat)
        time.sleep(0.5)
        self.assertEqual(os.path.getsize(beat), size)                          # the agent's app ended too

    def test_automatic_mode_says_what_is_wrong(self):
        for name in ("agy", "claude"):
            os.remove(stand_ins.path_of(self.bin, name))
        stand_ins.stand_in(self.bin, "claude", "print('Please run /login')\n")
        auto = self.automatic()
        claude, gem = self.agent("claude")["id"], self.agent("antigravity")["id"]
        self.hub.human_call("update_project", dict(project=self.pid, auto=True))
        self.say("claude", "hello")
        self.until(lambda: self.agent("claude")["aside"] and auto.status()["problems"])
        self.assertIn("wasn't found on this computer", auto.status()["problems"][gem])
        self.assertIn("Please run /login", self.agent("claude")["aside"])
        self.assertEqual(list(auto.status()["missing"]), [gem])                # only what isn't installed gets the install command
        self.assertIn("https://antigravity.google/cli/install.", auto.status()["missing"][gem]["command"])
        self.stand_in("agy")                                                   # installed while Swampnet is open
        auto.again(gem)
        self.until(lambda: gem in auto.status()["running"])
        self.assertEqual(auto.status()["missing"], {})
        self.stand_in("claude")
        self.hub.human_call("bring_back", dict(id=claude))                     # its watcher is still there
        self.until(lambda: os.path.exists(self.starts))
        watchers = list(auto.running.values())
        self.hub.human_call("update_project", dict(project=self.pid, auto=False))
        self.until(lambda: auto.status() == {"running": [], "manual": [], "shown": [], "problems": {}, "missing": {}})
        self.until(lambda: all(w.poll() is not None for w in watchers))        # they really end, and let go of their logs
        self.assertEqual(self.agent("claude")["wake"], "self")

    def test_signing_in(self):
        """Apps that say nobody is signed in. They show how, and go on by themselves."""
        account = os.path.join(self.bin, "signed-in")
        answer = ("import os, sys\nIN = os.path.exists(" + repr(account) + ")\n"
                  "if sys.argv[-1] == '--help':\n    print('Commands:\\n  auth  Manage\\n  login  Sign in\\n  status  Show\\n  --status  Check')\n    sys.exit()\n"
                  "if sys.argv[1:] == ['auth', 'status']:\n    print('{\\n  \"loggedIn\": ' + ('true' if IN else 'false') + '\\n}')\n    sys.exit(not IN)\n"
                  "if sys.argv[1:] == ['login', '--status']:\n    print('Signed in as a@example.com' if IN else 'Error: not signed in; run agy login')\n    sys.exit(not IN)\n")
        for name in ("agy", "claude"):
            stand_ins.stand_in(self.bin, name, answer + STAND_IN)
        claude, gem = self.agent("claude")["id"], self.agent("antigravity")["id"]
        with mock.patch.object(autostart, "OFTEN", 0.2):
            auto = self.automatic()
            self.hub.human_call("update_project", dict(project=self.pid, auto=True))
            self.until(lambda: len(auto.status()["missing"]) == 2)
            self.assertEqual({aid: how["command"] for aid, how in auto.status()["missing"].items()}, {claude: "claude auth login", gem: "agy login"})
            self.assertIn("nobody is signed in to the claude command", auto.status()["problems"][claude])
            self.assertEqual(auto.status()["running"], [])
            open(account, "w").close()
            self.until(lambda: sorted(auto.status()["running"]) == sorted([claude, gem]))
            self.assertEqual((auto.status()["missing"], auto.status()["problems"]), ({}, {}))

    def test_only_a_clear_answer_means_signed_out(self):
        no_net = "Error: could not verify saved credentials: dial tcp: connect failed"
        for program, about, code, said, out in (
                ("claude", "  auth   Manage\n  status  Show", 1, '{"loggedIn": false}', True), ("claude", "  auth   Manage\n  status  Show", 0, '{"loggedIn": true}', False),
                ("claude", "  mcp   Manage", 1, '{"loggedIn": false}', False), ("agy", "  login   Sign in\n  --status  Check", 1, "Error: not signed in; run 'agy login'", True),
                ("agy", "  login   Sign in\n  --status  Check", 1, no_net, False), ("agy", "  --login  Sign in", 1, "not signed in", False), ("opencode", "", 1, "not signed in", False)):
            with mock.patch.object(autostart, "find", lambda name: name), \
                    mock.patch.object(autostart, "quick", lambda exe, *args, wait: (0, about) if "--help" in args else (code, said)):
                self.assertEqual(autostart.signed_out(program), out, (program, about, said))

    def test_the_sign_in_command_has_the_path_where_it_is_needed(self):
        with mock.patch.object(autostart, "find", lambda name: os.path.join("x", "It's here", "claude.exe")), mock.patch.object(autostart.shutil, "which", lambda name: None):
            self.assertEqual(autostart.how_to_sign_in("claude", windows=True)["command"], "& '" + os.path.join("x", "It''s here", "claude.exe") + "' auth login")
        with mock.patch.object(autostart, "find", lambda name: "/home/sam/my apps/agy"), mock.patch.object(autostart.shutil, "which", lambda name: None):
            self.assertEqual(autostart.how_to_sign_in("agy", windows=False)["command"], "'/home/sam/my apps/agy' login")

    def test_finds_what_was_installed_since_it_was_opened(self):
        with tempfile.TemporaryDirectory() as new:
            exe = os.path.join(new, "brand-new.exe" if os.name == "nt" else "brand-new")
            open(exe, "w").close()
            os.chmod(exe, 0o755)
            with mock.patch.dict(os.environ), mock.patch.object(swamp, "new_places", lambda: [new]):
                os.environ.pop("SWAMPNET_PATH_ONLY", None)
                self.assertIsNone(swamp.find("not-there"))
                with mock.patch.object(swamp, "os", mock.Mock(wraps=os, environ=os.environ, path=os.path, pathsep=os.pathsep)) as fake:
                    fake.name = "nt"
                    self.assertEqual(os.path.normcase(swamp.find("brand-new")), os.path.normcase(exe))      # Windows may say .EXE

    def test_only_the_path_counts_when_asked(self):
        real = os.path.join(self.tmp.name, "real")                             # where its installer put it
        open(real, "w").close()
        with mock.patch.dict(os.environ, PATH=self.home), mock.patch.object(swamp, "new_places", lambda: [self.bin]), \
                mock.patch.dict(swamp.INSTALLED, claude=[real]):
            os.environ.pop("SWAMPNET_PATH_ONLY", None)
            self.assertTrue(swamp.find("claude"))
            os.environ.update(PATH=self.home, SWAMPNET_PATH_ONLY="1")
            self.assertIsNone(swamp.find("claude"))
            os.environ["PATH"] = self.bin
            self.assertTrue(swamp.find("claude"))

    def test_open_watcher_button(self):
        with mock.patch.object(server, "HOME", self.home):
            app = server.App(0)
        app.hub = self.hub
        opened = []
        app.open_watcher = lambda agent, name: opened.append((agent["name"], name)) or ""
        with self.assertRaises(core.Oops):
            app.watch({"id": self.agent("antigravity")["id"]})
        for name in ("antigravity", "claude"):
            self.wake(name, "watcher")
            app.watch({"id": self.agent(name)["id"]})
        self.assertEqual(opened, [("antigravity", "antigravity"), ("claude", "claude")])
        self.hub.waiting[self.agent("claude")["id"]] = 1
        self.assertIn("running already", app.watch({"id": self.agent("claude")["id"]})["said"])

    def test_a_watcher_started_by_hand_runs_out_of_sight(self):
        auto = self.automatic()
        self.wake("claude", "watcher")
        claude = self.agent("claude")["id"]
        auto.app.watch({"id": claude})
        self.until(lambda: self.agent("claude")["state"] == "waiting")
        self.assertEqual((auto.status()["running"], auto.status()["manual"]), ([claude], [claude]))
        self.assertIn("out of sight", auto.app.watch({"id": claude})["said"])
        first = auto.running[claude]
        self.hub.human_call("pause", dict(project=self.pid, paused=True))
        self.until(lambda: first.poll() is not None and self.agent("claude")["state"] == "away")
        self.assertEqual(auto.status()["running"], [])
        self.hub.human_call("pause", dict(project=self.pid, paused=False))     # and it comes back
        self.until(lambda: self.agent("claude")["state"] == "waiting")
        auto.shut(claude)
        self.until(lambda: self.agent("claude")["state"] == "away")
        self.assertEqual((auto.status()["running"], auto.status()["manual"]), ([], []))
        time.sleep(0.5)                          # its last call has ended
        with mock.patch.object(autostart, "find", lambda name: None), self.assertRaises(core.Oops) as e:
            auto.app.watch({"id": claude})
        self.assertIn("wasn't found on this computer", str(e.exception))
        self.assertIn(claude, auto.status()["problems"])                       # and it stays on the page

    @unittest.skipIf(os.name == "nt", "ends the app with a signal")
    def test_an_app_that_was_ended_by_hand_stays_stopped(self):
        auto = self.automatic()
        self.wake("claude", "watcher")
        claude = self.agent("claude")["id"]
        auto.app.watch({"id": claude})
        self.say("claude", "take your time")
        self.until(lambda: os.path.exists(self.starts + ".beat"))
        subprocess.run([PKILL, "-KILL", "-f", os.path.join(self.bin, "claude_stand_in.py")], check=True)
        self.until(lambda: "Task Manager" in self.agent("claude")["aside"])
        self.hub.human_call("say", dict(project=self.pid, to="claude", body="more work"))
        time.sleep(1.5)
        self.started(1)
        self.assertEqual(auto.status()["running"], [claude])                   # its watcher only waits
        self.hub.human_call("bring_back", dict(id=claude))
        self.started(2)

    def test_what_counts_as_ended_by_hand(self):
        swamp.MIDWAY.clear()                     # other tests read reports too
        self.addCleanup(swamp.MIDWAY.clear)
        with mock.patch.object(swamp, "os", mock.Mock(wraps=os)) as fake, mock.patch.object(swamp, "tell", lambda *a: True):
            fake.name = "nt"
            self.assertFalse(swamp.ended_by_hand(1))                           # it never got going
            swamp.show('{"type": "system"}', "b")
            self.assertTrue(swamp.ended_by_hand(1))
            self.assertFalse(swamp.ended_by_hand(0))
            swamp.show('{"type": "result"}', "b")
            self.assertFalse(swamp.ended_by_hand(1))                           # it was done
            opencode = swamp.OpenCodeOutput("b", {})
            opencode.show('{"type": "step_start"}')
            self.assertTrue(swamp.ended_by_hand(1))
            opencode.show('{"type": "error", "error": {}}')
            self.assertFalse(swamp.ended_by_hand(1))                           # an error of its own is tried again
        swamp.FAILED.clear()

    def test_windows_can_be_shown_and_hidden(self):
        auto = self.automatic()
        self.wake("claude", "watcher")
        claude = self.agent("claude")["id"]
        with mock.patch.object(auto, "windows_here", lambda: True):
            auto.app.watch({"id": claude})
            self.until(lambda: self.agent("claude")["state"] == "waiting")
            self.assertEqual(auto.status()["shown"], [])
            auto.show([claude], True)
            w = auto.windows[claude]
            self.assertEqual(auto.status()["shown"], [claude])
            auto.show([claude], False)
            self.assertEqual(w.wait(10), 0)
            self.assertEqual(self.agent("claude")["state"], "waiting")         # hiding stops nothing
            auto.show([claude], True)
            auto.windows[claude].kill()                                        # its owner closed it
            self.until(lambda: not auto.windows)
            time.sleep(0.3)
            self.assertEqual((auto.status()["shown"], auto.status()["running"]), ([], [claude]))
            auto.show([claude], True)
            w = auto.windows[claude]
            self.hub.human_call("pause", dict(project=self.pid, paused=True))
            self.assertEqual(w.wait(10), 0)                                    # stopping closes it

    def test_a_closed_watcher_shows_and_ctrl_c_is_quick(self):
        self.wake("claude", "watcher")
        for how in (signal.SIGKILL, signal.SIGINT) if os.name != "nt" else (signal.SIGTERM,):
            w = subprocess.Popen([sys.executable, self.client, self.agent("claude")["badge"], "watch", "claude"],
                                 env=dict(os.environ, **stand_ins.only(self.bin, self.home)), stdout=subprocess.PIPE, text=True)
            self.windows.append(w)
            self.until(lambda: self.agent("claude")["state"] == "waiting")
            time.sleep(0.5)
            began = time.monotonic()
            w.send_signal(how)
            w.wait(3)
            self.until(lambda: self.agent("claude")["state"] == "away")
            self.assertLess(time.monotonic() - began, 6)


if __name__ == "__main__":
    unittest.main()
