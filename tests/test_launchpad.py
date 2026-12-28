import http.server
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, launchpad, server  # noqa: E402


class FakeLaunchpad(http.server.BaseHTTPRequestHandler):
    """Behaves as Launchpad's own code does, and plays the model server too."""
    running, last, healthy, posts = None, None, False, []

    def log_message(self, *args):
        pass

    def reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        c = type(self)
        self.reply(*{
            "/api/session": (200, {"token": "secret"}),
            "/api/catalog": (200, [{"id": "bonsai", "family": "Bonsai", "name": "Bonsai"}, {"id": "q", "family": "Qwen 4", "name": "Qwen 4"}]),
            "/api/status": (200, c.running or {"status": "idle", "last": c.last}),
            "/health": (200, {"status": "ok"}) if c.healthy else (503, {"status": "loading"}),
        }[self.path])

    def do_POST(self):
        c = type(self)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("X-Launcher-Token") != "secret":
            return self.reply(403, {"error": "bad token"})
        c.posts.append((self.path, body))
        if self.path == "/api/launch":
            if c.running:
                return self.reply(409, {"error": "busy"})
            c.running = {"status": "running", "id": body["id"], "name": "Qwen 4", "port": self.server.server_address[1], "started_at": "t1"}
            return self.reply(202, c.running)
        c.running, c.last = None, {"status": "stopped"}
        self.reply(200, {"status": "idle"})


class StartQwen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patch = mock.patch.object(server, "HOME", self.tmp.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.fake = type("Fake", (FakeLaunchpad,), {"posts": []})
        self.web = server.Server(("127.0.0.1", 0), self.fake)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.app = server.App(0)
        self.pad = self.app.launchpad = launchpad.Launchpad(self.app, self.web.server_address[1])
        self.hub = self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"), human="Sam", wait_seconds=0)
        self.hub.start_model = self.pad.start
        self.opened = []
        self.pad._open_watcher = lambda agent: self.opened.append(agent["name"]) or ""
        pid = self.hub.human_call("create_project", dict(name="P", folder=self.tmp.name, agents=[dict(name="claude"), dict(name="qwen")]))["id"]
        self.hub.db.execute("UPDATE agents SET runs_on='launchpad' WHERE name='qwen'")
        self.claude, self.qwen = self.hub.state(pid)["agents"]

    def tearDown(self):
        self.pad.run = None
        self.web.shutdown()
        self.web.server_close()
        self.hub.db.close()
        self.tmp.cleanup()

    def until(self, state):
        end = time.time() + 6
        while time.time() < end and (self.pad.summary() or {}).get("state") != state:
            time.sleep(0.05)
        self.assertEqual(self.pad.summary()["state"], state)

    def start(self):
        self.app.model("model_start", dict(agent=self.qwen["id"], profile="q", watch="opencode", agents=False))

    def test_watcher_opens_only_once_the_model_is_ready(self):
        self.start()
        self.assertEqual(self.pad.summary()["state"], "loading")
        time.sleep(0.3)
        self.assertEqual(self.opened, [])
        self.fake.healthy = True
        self.until("ready")
        self.assertEqual(self.opened, ["qwen"])

    def test_qwen_is_listed_first(self):
        self.assertEqual([p["id"] for p in self.pad.choices(self.qwen)["profiles"]], ["q", "bonsai"])

    def test_only_the_loaded_models_agent_works(self):
        pid = self.hub.state()["projects"][0]["id"]
        self.hub.human_call("add_agent", dict(project=pid, name="dory", family="dory"))
        self.hub.db.execute("UPDATE agents SET runs_on='launchpad', wake='watcher' WHERE name='dory'")
        self.hub.human_call("update_agent", dict(id=self.qwen["id"], family="qwen", wake="watcher"))
        qwen, dory = (next(a for a in self.hub.state(pid)["agents"] if a["name"] == n) for n in ("qwen", "dory"))
        for a, card in ((qwen, "q"), (dory, "dory2-4b")):
            self.hub.set_local(a["id"], card, card)
            self.hub.agent_call(a["badge"], "next", [])
            self.hub.human_call("say", dict(project=pid, to=a["name"], body="hello"))
        due = lambda a: self.hub._pending(self.hub.agent_row(a["id"]), self.hub._project(pid))  # noqa: E731
        go = lambda a: self.hub.agent_call(a["badge"], "watching", ["opencode", "start"])["text"]  # noqa: E731
        self.assertEqual((due(qwen), due(dory)), ("", ""))                   # nothing is loaded
        self.assertEqual([a["parked"] for a in self.hub.state(pid)["agents"]], [False, True, True])
        self.fake.running = {"status": "running", "id": "q", "name": "Qwen 4", "started_at": "t1", "port": self.web.server_address[1],
                             "resolved_options": {"context": 131072}}
        self.pad.look()
        self.assertEqual(due(qwen), "")                                      # still loading
        self.fake.healthy = True
        self.pad.look()
        self.assertTrue(due(qwen))
        self.assertEqual(due(dory), "")
        self.assertEqual(json.loads(go(qwen)), {"model": "launchpad/current", "context": 131072, "port": self.web.server_address[1]})
        self.assertEqual(go(dory), "")
        self.assertEqual([self.hub.agent_call(a["badge"], "running", [])["text"] for a in (qwen, dory)], ["", "stop"])
        self.fake.healthy = False                                            # too busy to answer: not a reason to stop
        self.pad.look()
        self.assertTrue(due(qwen))

    def test_an_agent_nobody_set_up_avoids_the_other_family(self):
        a = self.hub.agent_row(self.qwen["id"])
        self.assertTrue(self.hub._model_ready(a))
        for about, ready in (("qwen 4 q", True), ("dory2 4b", False)):
            self.hub.model_changed(dict(card="x", name="x", about=about, context=0, port=1, ready=True))
            self.assertEqual(self.hub._model_ready(a), ready)

    def test_another_model_is_left_alone(self):
        self.fake.running = {"status": "running", "id": "bonsai", "name": "Bonsai", "started_at": "t0"}
        with self.assertRaisesRegex(core.Oops, "Bonsai is already running"):
            self.start()
        with self.assertRaises(core.Oops):
            self.app.model("model_stop", {})
        self.assertEqual(self.fake.posts, [])

    def test_stop_what_was_started_here(self):
        self.start()
        self.app.model("model_stop", {})
        self.assertEqual(self.fake.posts[-1], ("/api/stop", {}))

    def test_crash_while_loading_is_reported(self):
        self.start()
        self.fake.running, self.fake.last = None, {"status": "exited"}
        self.until("failed")

    def test_launchpad_closed(self):
        self.web.shutdown()
        self.web.server_close()
        with self.assertRaisesRegex(core.Oops, "not answering"):
            self.pad.choices(self.qwen)

    def test_agents_need_permission(self):
        ask = lambda: self.hub.agent_call(self.claude["badge"], "startmodel", ["qwen"])  # noqa: E731
        self.assertIn("Only Sam", ask()["text"])
        self.assertEqual(self.fake.posts, [])
        self.app.model("model_save", dict(profile="q", agents=True))
        self.assertTrue(ask()["ok"])
        self.assertEqual(self.fake.posts, [("/api/launch", {"id": "q"})])


if __name__ == "__main__":
    unittest.main()
