import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
from app import core, openrouter, server  # noqa: E402


def model(name, price_in="0.0000001", price_out="0.0000003", tools=True, **more):
    return dict(id=name, name=name.title(), context_length=200000, created=1, expiration_date=None,
                pricing={"prompt": price_in, "completion": price_out}, supported_parameters=["tools"] if tools else [], **more)


def score(n):
    return {"artificial_analysis": {"intelligence_index": n}}


MODELS = [model("deepseek/deepseek-v9-flash", reasoning={"supported_efforts": ["high", "low"], "default_effort": "high"}), model("z-ai/glm-9:free", "0", "0"), model("nvidia/nano-1b:free", "0", "0"),
          model("a/no-tools", tools=False), model("a/router", "-1", "-1"), model("a/bulk:batch")]


class FakeOpenRouter(http.server.BaseHTTPRequestHandler):
    left = {}

    def log_message(self, *args):
        pass

    def do_POST(self):
        type(self).asked = (self.headers.get("Authorization"), json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(429 if type(self).asked[1].get("busy") else 200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: hello\n\ndata: [DONE]\n\n")

    def do_GET(self):
        good = self.headers.get("Authorization") == "Bearer sk-or-good"
        data = {"/key": type(self).left, "/models": MODELS}[self.path.split("?")[0]]
        raw = json.dumps({"data": data} if good else {"error": "no"}).encode()
        self.send_response(200 if good else 401)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Key(unittest.TestCase):
    def test_a_locked_key_opens_again(self):
        with mock.patch.object(openrouter.os, "name", "nt"), mock.patch.object(openrouter, "_windows_lock", lambda data, lock: data[::-1]):
            kept = openrouter.lock("sk-or-x")
            self.assertNotIn("sk-or-x", kept)
            self.assertEqual((openrouter.unlock(kept), openrouter.lock(kept)), ("sk-or-x", kept))
        with mock.patch.object(openrouter.os, "name", "nt"), mock.patch.object(openrouter, "_windows_lock", mock.Mock(side_effect=OSError)):
            self.assertEqual(openrouter.lock("sk-or-x"), "sk-or-x")           # better kept as it is than lost


class OpenRouter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home, self.dir, self.bin = (os.path.join(self.tmp.name, d) for d in ("home", "proj", "bin"))
        for d in (self.home, self.dir, self.bin):
            os.makedirs(d)
        patch = mock.patch.object(server, "HOME", self.home)
        patch.start()
        self.addCleanup(patch.stop)
        FakeOpenRouter.left = {"usage_daily": 0.25, "limit": None, "limit_remaining": None, "is_free_tier": False, "effective_budget": None,
                               "free_model_daily_requests": {"used": 10, "limit": 50, "remaining": 40}}
        self.fake = server.Server(("127.0.0.1", 0), FakeOpenRouter)
        self.web = server.Server(("127.0.0.1", 0), None)
        self.web.handle_error = lambda *a: None
        port = self.web.server_address[1]
        self.app = server.App(port)
        shutil.copy(os.path.join(ROOT, "app", "swamp.py"), self.home)
        self.client = os.path.join(self.home, "swamp.py")
        self.hub = self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"), f"{sys.executable} {self.client}", "Sam", wait_seconds=0)
        self.web.RequestHandlerClass = server.make_handler(self.hub, port, "key", self.app)
        for s in (self.fake, self.web):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        with open(os.path.join(self.home, "server.json"), "w") as f:
            json.dump({"port": port, "command": self.hub.command}, f)
        self.router = self.app.openrouter
        self.router.base = f"http://127.0.0.1:{self.fake.server_address[1]}"
        self.hub.openrouter_key = lambda: self.router.settings["key"]
        self.pid = self.hub.human_call("create_project", dict(name="P", folder=self.dir, agents=[]))["id"]
        self.windows = []

    def tearDown(self):
        for w in self.windows:
            w.kill()
            w.communicate()
        for s in (self.web, self.fake):
            s.shutdown()
            s.server_close()
        self.hub.db.close()
        self.tmp.cleanup()

    def agent(self, name):
        return next(a for a in self.hub.state(self.pid)["agents"] if a["name"] == name)

    def account(self, name):
        return next(a for a in self.hub.state(self.pid)["accounts"] if a["name"] == name)

    def test_a_wrong_key_is_not_kept(self):
        with self.assertRaises(core.Oops):
            self.router.save_key("sk-or-wrong")
        self.assertFalse(self.router.status()["on"])
        self.router.save_key("sk-or-good")
        self.assertTrue(self.router.status()["on"])
        self.assertNotIn("sk-or-good", json.dumps([self.router.status(), self.hub.state(self.pid)]))
        if os.name != "nt":
            self.assertEqual(os.stat(os.path.join(self.home, "settings.json")).st_mode & 0o77, 0)

    def test_only_models_that_can_work_are_offered(self):
        self.router.save_key("sk-or-good")
        self.assertEqual([m["id"] for m in self.router.choices()["models"]], ["z-ai/glm-9:free", "nvidia/nano-1b:free", "deepseek/deepseek-v9-flash"])

    def test_adding_one_fills_in_the_agent_and_its_usage(self):
        self.router.save_key("sk-or-good")
        self.assertEqual(self.router.add(self.pid, "deepseek/deepseek-v9-flash")["name"], "deepseek-v9-flash")
        self.assertEqual(self.router.add(self.pid, "deepseek/deepseek-v9-flash")["name"], "deepseek-v9-flash-2")
        self.router.add(self.pid, "z-ai/glm-9:free")
        a, g = self.agent("deepseek-v9-flash"), self.agent("glm-9")
        self.assertEqual((a["family"], a["cost"], a["wake"], a["context"]), ("deepseek", "low", "watcher", 200000))
        self.assertTrue(a["watch"].endswith("watch opencode"))
        self.assertEqual((g["family"], g["cost"]), ("glm", "free"))
        self.assertEqual((self.account(openrouter.PAID)["left_pct"], self.account(openrouter.FREE)["left_pct"]), (75, 80))
        self.assertEqual(self.account(openrouter.FREE)["resets_at"] % 86400, 0)

    def test_adding_one_with_a_thinking_level(self):
        self.router.save_key("sk-or-good")
        for effort, strength in (("low", 2), ("max", 0)):          # the second isn't one of its levels
            self.router.add(self.pid, "deepseek/deepseek-v9-flash", effort, strength)
        a, b = self.agent("deepseek-v9-flash"), self.agent("deepseek-v9-flash-2")
        self.assertEqual((a["effort"], a["strength"], b["effort"]), ("low", 2, ""))
        self.assertGreater(b["strength"], 0)

    def test_levels_come_from_the_score_or_are_a_guess(self):
        raw = [model("a/best", benchmarks=score(60)), model("a/good:batch", benchmarks=score(42)), model("a/good:free", "0", "0"), model("a/fine", benchmarks=score(25)),
               model("a/weak", benchmarks=score(5)), model("a/new", benchmarks={"artificial_analysis": None}), model("a/new-mini")]
        got = openrouter.rated([m for m in map(openrouter.tidy, raw) if m], raw)
        self.assertEqual([(m["id"][2:], m["score"], m["strength"]) for m in got],
                         [("best", 60, 6), ("good:free", 42, 4), ("fine", 25, 3), ("weak", 5, 1), ("new", None, 3), ("new-mini", None, 2)])

    def test_the_tightest_limit_counts(self):
        self.router.save_key("sk-or-good")
        self.router.add(self.pid, "deepseek/deepseek-v9-flash")
        FakeOpenRouter.left.update(limit=10, limit_remaining=1)
        self.router.refresh()
        self.assertEqual(self.account(openrouter.PAID)["left_pct"], 10)
        self.router.save_daily("0.25")
        self.assertEqual(self.account(openrouter.PAID)["left_pct"], 0)
        self.assertTrue(self.agent("deepseek-v9-flash")["out"])
        self.router.save_daily("")
        self.assertEqual(self.account(openrouter.PAID)["left_pct"], 10)

    def test_a_spent_day_ends_the_run_until_midnight(self):
        self.router.save_key("sk-or-good")
        self.router.add(self.pid, "z-ai/glm-9:free")
        badge = self.agent("glm-9")["badge"]
        self.assertEqual(self.hub.agent_call(badge, "running", [])["text"], "")
        FakeOpenRouter.left["free_model_daily_requests"] = {"used": 50, "limit": 50, "remaining": 0}
        self.router.refresh()
        self.assertEqual(self.hub.agent_call(badge, "running", [])["text"], "stop")
        with mock.patch.object(core.time, "time", lambda now=time.time(): openrouter.midnight(now) + 1):
            self.assertEqual(self.hub.agent_call(badge, "running", [])["text"], "")

    def test_the_watcher_hands_opencode_the_model_and_key(self):
        self.router.save_key("sk-or-good")
        self.router.add(self.pid, "deepseek/deepseek-v9-flash")
        a = self.agent("deepseek-v9-flash")
        self.hub.human_call("update_agent", dict(id=a["id"], family="deepseek", model=a["model"], effort="low", wake="watcher"))
        self.hub.human_call("update_agent", dict(id=a["id"], family="deepseek", model=a["model"], wake="watcher"))       # says nothing about it
        a, seen = self.agent("deepseek-v9-flash"), os.path.join(self.tmp.name, "seen")
        code = ("import json, os, sys, subprocess\nif '--help' in sys.argv: sys.exit(print('  --standalone  private'))\njson.dump([sys.argv[1:], os.environ.get('OPENROUTER_API_KEY', ''), json.loads(os.environ['OPENCODE_CONFIG_CONTENT'])],"
                "open(os.environ['SEEN'] + '.part', 'w'))\nos.replace(os.environ['SEEN'] + '.part', os.environ['SEEN'])\n"
                "subprocess.run([a for a in sys.argv if 'The command is: ' in a][0].split('The command is: ')[1].split())\n")
        stand_ins.stand_in(self.bin, "opencode", code)
        w = subprocess.Popen([sys.executable, self.client, a["badge"], "watch", "opencode"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             env=dict(os.environ, **stand_ins.only(self.bin, self.home, SEEN=seen)))
        self.windows.append(w)
        end = time.time() + 15
        while time.time() < end and self.agent(a["name"])["state"] != "waiting":
            time.sleep(0.05)
        self.hub.human_call("say", dict(project=self.pid, to=a["name"], body="hello"))
        while time.time() < end and not os.path.exists(seen):
            time.sleep(0.05)
        with open(seen) as f:
            args, key, config = json.load(f)
        self.assertIn("--standalone", args)
        self.assertEqual(args[args.index("--title") + 1], f"Swampnet {a['name']}")
        self.assertEqual(args[-2:], ["--model", "swampnet-openrouter/deepseek/deepseek-v9-flash"])
        self.assertEqual(key, "")
        self.assertNotIn("sk-or-good", json.dumps([args, key, config]))       # Swampnet passes requests on, so only it has the key
        way = config["provider"]["swampnet-openrouter"]["options"]

        def ask(model, token=way["apiKey"], **more):
            req = urllib.request.Request(way["baseURL"] + "/chat/completions", json.dumps(dict(more, model=model)).encode(),
                                         {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()
        mine = "deepseek/deepseek-v9-flash"
        self.assertEqual(ask(mine), (200, "data: hello\n\ndata: [DONE]\n\n"))
        self.assertEqual(FakeOpenRouter.asked, ("Bearer sk-or-good", {"model": mine}))
        self.assertEqual(ask(mine, busy=True)[0], 429)
        code, body = ask("a/expensive")
        self.assertEqual(code, 403)
        self.assertIn("not a/expensive", body)
        code, body = ask(mine, token="someone-else")
        self.assertEqual(code, 403)
        self.assertIn("token", body)
        self.assertEqual(config["provider"]["swampnet-openrouter"]["models"]["deepseek/deepseek-v9-flash"]["limit"]["context"], 200000)
        self.assertEqual(config["provider"]["swampnet-openrouter"]["models"]["deepseek/deepseek-v9-flash"]["options"], {"reasoning": {"effort": "low"}})
        self.assertEqual(config["small_model"], args[-1])


if __name__ == "__main__":
    unittest.main()
