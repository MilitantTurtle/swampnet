import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, launchpad, localmodels, server, swamp  # noqa: E402

CATALOG = [{"id": "q-chat", "model_id": "q", "family": "Qwen 4", "group": "Qwen 4 35B GSQ", "name": "Qwen 4 35B GSQ — Chat", "recommended": {"context": 32768}},
           {"id": "q-agent", "model_id": "q", "family": "Qwen 4", "group": "Qwen 4 35B GSQ", "name": "Qwen 4 35B GSQ — Agent", "recommended": {"context": 131072}},
           {"id": "d", "model_id": "dory2-4b", "family": "Nemotron", "group": "NVIDIA Dory2.0 4B", "name": "NVIDIA Dory2.0 4B — Agent 64K", "recommended": {"context": 65536}}]


class Fake(http.server.BaseHTTPRequestHandler):
    """Plays both Launchpad and Ollama."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = {"/api/catalog": CATALOG, "/v1/models": {"data": [{"id": "gemma4:12b"}, {"id": "nomic-embed-text"}]}}.get(self.path)
        raw = json.dumps(body).encode()
        self.send_response(200 if body else 404)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class LocalModels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patch = mock.patch.object(server, "HOME", self.tmp.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.web = server.Server(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        port = self.web.server_address[1]
        self.app = server.App(0)
        self.app.launchpad = launchpad.Launchpad(self.app, port)
        self.local = self.app.local = localmodels.LocalModels(self.app, (("Ollama", port), ("Closed", 1)))
        self.url = f"http://127.0.0.1:{port}/v1"
        self.hub = self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"), human="Sam", wait_seconds=0)
        self.pid = self.project()

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()
        self.hub.db.close()
        self.tmp.cleanup()

    def project(self, name="P"):
        return self.hub.human_call("create_project", dict(name=name, folder=self.tmp.name, agents=[dict(name="claude")]))["id"]

    def agent(self, name, pid=None):
        return next(a for a in self.hub.state(pid or self.pid)["agents"] if a["name"] == name)

    def test_finds_launchpads_models_and_servers(self):
        found = self.local.look()
        self.assertEqual([(m["card"], m["name"], m["profile"], m["context"]) for m in found["launchpad"]["models"]],
                         [("q", "Qwen 4 35B GSQ", "q-agent", 131072), ("dory2-4b", "NVIDIA Dory2.0 4B", "d", 65536)])
        self.assertEqual(found["servers"], [dict(name="Ollama", url=self.url, models=["gemma4:12b"])])
        self.app.launchpad.base = "http://127.0.0.1:1"
        again = self.local.look()["launchpad"]
        self.assertEqual((again["on"], len(again["models"])), (False, 2))       # remembered

    def test_launchpad_model_joins(self):
        r = self.local.add(dict(project=self.pid, card="dory2-4b"))
        a = self.agent(r["name"])
        self.assertEqual((a["family"], a["strength"], a["cost"], a["runs_on"], a["profile"]), ("nemotron", 1, "free", "launchpad", "d"))
        self.assertTrue(core.is_local(self.hub.agent_row(a["id"])))
        self.assertEqual(self.local.add(dict(project=self.pid, card="dory2-4b"))["name"], r["name"] + "-2")

    def test_recommends_a_preset_and_remembers_the_one_you_pick(self):
        def preset(pid, name, context, thinks, engine="llama.cpp", **more):
            return dict(id=pid, model_id="m", group="M 35B", name="M 35B — " + name, recommended={"context": context}, generation={"reasoning": thinks},
                        vision=False, engine=engine, model_engine="fast", **more)
        items = [preset("a", "Thinking", 65536, "on"), preset("b", "Big", 262144, "on"), dict(preset("c", "Fast Image 128K", 131072, "on", "fast"), vision=True),
                 preset("d", "Fast 64K", 65536, "on", "fast"), preset("e", "Fast 128K", 131072, "on", "fast"), preset("f", "Fast Instruct 128K", 131072, "off", "fast"),
                 dict(id="t", model_id="small", group="Bonsai 27B", name="Bonsai 27B — Thinking", recommended={"context": 32768})]
        with mock.patch.dict(globals(), CATALOG=items):
            big, small = self.local.look()["launchpad"]["models"]
            self.assertEqual((big["profile"], big["presets"][0]), ("e", dict(id="e", short="Fast 128K", about="remembers 128K, thinks first", vision=False)))
            self.assertEqual((big["strength"], big["tight"], small["strength"], small["tight"]), (2, False, 1, True))
            self.assertIn("Tight fit: it remembers only 32K", small["why"])
            r = self.local.add(dict(project=0, card="m", profile="f", strength=3))
            m = next(x for x in self.hub.state(None)["team"] if x["name"] == r["name"])
            self.assertEqual((m["profile"], m["strength"]), ("f", 3))
            self.hub.human_call("pick", dict(project=self.pid, members=[m["id"]]))
            self.assertEqual(self.agent(r["name"])["profile"], "f")
            self.local.preset(dict(id=m["id"], profile="d"))               # changed on the team, so in its projects too
            self.assertEqual(self.agent(r["name"])["profile"], "d")
            for bad in ("t", "gone"):
                with self.assertRaises(core.Oops):
                    self.local.preset(dict(id=m["id"], profile=bad))
            with self.assertRaises(core.Oops):
                self.local.add(dict(project=0, card="m", profile="gone"))

    def test_server_model_is_given_to_opencode(self):
        r = self.local.add(dict(project=self.pid, server=self.url, model="gemma4:12b", context=131072))
        a = self.agent(r["name"])
        reply = self.hub.agent_call(a["badge"], "watching", ["opencode", "start"])["text"]
        more, env = swamp.chosen_model(reply, [], {})
        self.assertEqual(more, ["--model", "local/gemma4:12b"])
        p = json.loads(env["OPENCODE_CONFIG_CONTENT"])["provider"]["local"]
        self.assertEqual((p["options"]["baseURL"], p["models"]["gemma4:12b"]["limit"]["context"]), (self.url, 131072))
        with self.assertRaisesRegex(core.Oops, "Add that server first"):
            self.local.add(dict(project=self.pid, server="http://127.0.0.1:2", model="x"))

    def test_plan_model_needs_only_its_name(self):
        self.hub.human_call("add_agent", dict(project=self.pid, name="glm", family="glm", model="zai-coding-plan/glm-5.3", wake="watcher"))
        reply = self.hub.agent_call(self.agent("glm")["badge"], "watching", ["opencode", "start"])["text"]
        more, env = swamp.chosen_model(reply, [], {})
        self.assertEqual(more, ["--model", "zai-coding-plan/glm-5.3"])
        self.assertEqual(json.loads(env["OPENCODE_CONFIG_CONTENT"]), {"small_model": "zai-coding-plan/glm-5.3"})

    def test_addresses(self):
        self.assertEqual(localmodels.clean_address("192.168.1.5:1234/"), "http://192.168.1.5:1234/v1")
        for bad in ("", "ftp://x", "http://me:secret@x", "http://x:notaport"):
            with self.assertRaises(core.Oops):
                localmodels.clean_address(bad)

    def test_older_agents_and_their_name_carry_over(self):
        """A database from before: Launchpad's agents were told by their family."""
        for n, f in (("qwen", "qwen"), ("dory", "dory")):
            self.hub.human_call("add_agent", dict(project=self.pid, name=n, family="qwen", cost="free"))
            self.hub.db.execute("UPDATE agents SET family=?, strength=3 WHERE name=?", (f, n))
        self.hub.db.commit()
        self.hub.db.execute("ALTER TABLE agents DROP COLUMN runs_on")
        self.hub.db.close()
        self.hub = self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"), human="Sam", wait_seconds=0)
        self.assertEqual([self.agent(n)["runs_on"] for n in ("claude", "qwen", "dory")], ["", "launchpad", "launchpad"])
        self.hub.human_call("update_agent", dict(id=self.agent("dory")["id"], family="dory", cost="free", strength=3))
        self.assertEqual(self.agent("dory")["family"], "dory")
        pid = self.project("Second")
        self.assertEqual(self.local.add(dict(project=pid, card="dory2-4b"))["name"], "dory")
        new = self.agent("dory", pid)
        self.assertEqual((new["family"], new["strength"], new["card"]), ("dory", 3, "dory2-4b"))
        self.assertEqual(core.model_of(new), core.model_of(self.agent("dory")))      # so its score is the same one

    def test_opencode_models_filters_and_handles_missing(self):
        with mock.patch.object(localmodels, "find", return_value=None):
            res = self.local.opencode_models("zai-coding-plan/")
            self.assertEqual((res["found"], res["models"]), (False, []))
        fake = mock.Mock(returncode=0, stdout="openrouter/a/b\nzai-coding-plan/glm-5.3\nzai-coding-plan/glm-5.3-flash\n", stderr="")
        with mock.patch.object(localmodels, "find", return_value="opencode"), mock.patch.object(localmodels.subprocess, "run", return_value=fake):
            res = self.local.opencode_models("zai-coding-plan/")
            self.assertEqual(res, {"found": True, "models": ["zai-coding-plan/glm-5.3", "zai-coding-plan/glm-5.3-flash"],
                                   "providers": {"openrouter": 1, "zai-coding-plan": 2}, "error": ""})


if __name__ == "__main__":
    unittest.main()
