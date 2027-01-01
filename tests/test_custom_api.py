"""Tests for custom OpenAI-compatible API providers, proxy isolation, and free-llm Watch out caveats."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import core, custom_api, ratings, swamp  # noqa: E402


class FakeApp:
    def __init__(self, hub):
        self.hub = hub
        self.settings = {}

    def save(self, **changes):
        self.settings.update(changes)


class CustomAPITests(unittest.TestCase):
    def test_slug_and_url_validation(self):
        self.assertEqual(custom_api.slugify("Uncensored Labs!"), "uncensored-labs")
        for bad in ("", "openrouter", "launchpad", "local", "custom", "!!!"):
            with self.assertRaises(core.Oops):
                custom_api.slugify(bad)
        self.assertEqual(custom_api.validate_base_url("https://api.example.com/v1/"), "https://api.example.com/v1")
        self.assertEqual(custom_api.validate_base_url("http://127.0.0.1:8080/v1"), "http://127.0.0.1:8080/v1")
        for bad in ("http://example.com/v1", "file:///etc/passwd", "https://example.com/v1?x=1"):
            with self.assertRaises(core.Oops):
                custom_api.validate_base_url(bad)

    def test_save_key_isolation_add_and_forward_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = core.Hub(os.path.join(tmp, "swampnet.db"))
            try:
                app = FakeApp(hub)
                custom = custom_api.CustomAPIs(app)
                hub.custom_apis = lambda slug: next((x for x in custom.list() if x["slug"] == slug), None)

                res = custom.save("UncensoredLabs", "https://uncensoredlabs.dev/v1/", "sk-secret-1234", fl_slug="uncensoredlabs")
                self.assertEqual(res["slug"], "uncensoredlabs")
                listed = custom.list()
                self.assertEqual(len(listed), 1)
                self.assertTrue(listed[0]["has_key"])
                self.assertNotIn("sk-secret-1234", json.dumps(listed))

                # Updating URL without re-entering key keeps existing key.
                custom.save("UncensoredLabs", "https://uncensoredlabs.dev/v1", "", slug="uncensoredlabs")
                self.assertEqual(custom.get("uncensoredlabs")["key"], "sk-secret-1234")

                added = custom.add_agent(0, "uncensoredlabs", "qwen4-35b-a3b-abliterated:free", context=256000, strength=3, cost="free")
                a = hub._one("SELECT * FROM agents WHERE project_id=0 AND name=?", added["name"])
                self.assertEqual(a["runs_on"], "custom:uncensoredlabs")
                self.assertEqual(a["model"], "uncensoredlabs/qwen4-35b-a3b-abliterated:free")
                self.assertEqual(core.watcher_app(a), "opencode")
                self.assertFalse(core.is_local(a))

                # _do_watching returns localhost proxy metadata with badge only (never the API key).
                pid = hub.human_call("create_project", dict(name="P", folder=tmp))["id"]
                hub.human_call("pick", dict(project=pid, members=[a["id"]]))
                pa = hub._one("SELECT * FROM agents WHERE project_id=? AND name=?", pid, added["name"])
                with hub.lock:
                    reply = hub._do_watching(pa, hub._project(pid), ["opencode", "start"])
                info = json.loads(reply)
                self.assertEqual(info["custom"], "uncensoredlabs")
                self.assertEqual(info["via"], pa["badge"])
                self.assertNotIn("sk-secret-1234", reply)

                # swamp.chosen_model uses localhost /custom/<slug>/v1 and badge as apiKey.
                with mock.patch.object(swamp, "config", return_value={"port": 4747}):
                    args, env = swamp.chosen_model(reply, [], {})
                cfg = json.loads(env["OPENCODE_CONFIG_CONTENT"])
                prov = cfg["provider"]["swampnet-uncensoredlabs"]
                self.assertEqual(prov["options"]["baseURL"], "http://127.0.0.1:4747/custom/uncensoredlabs/v1")
                self.assertEqual(prov["options"]["apiKey"], pa["badge"])
                self.assertEqual(args, ["--model", "swampnet-uncensoredlabs/qwen4-35b-a3b-abliterated:free"])

                # forward refuses wrong badge, wrong slug, or wrong model.
                with self.assertRaises(core.Oops):
                    custom.forward("uncensoredlabs", "bad-badge", json.dumps({"model": "qwen4-35b-a3b-abliterated:free"}).encode())
                with self.assertRaises(core.Oops):
                    custom.forward("uncensoredlabs", pa["badge"], json.dumps({"model": "other-model"}).encode())
                fake_resp = mock.MagicMock()
                with mock.patch.object(custom_api.urllib.request, "urlopen", return_value=fake_resp) as m_open:
                    got = custom.forward("uncensoredlabs", pa["badge"], json.dumps({"model": "qwen4-35b-a3b-abliterated:free"}).encode())
                    self.assertIs(got, fake_resp)
                    req = m_open.call_args[0][0]
                    self.assertEqual(req.full_url, "https://uncensoredlabs.dev/v1/chat/completions")
                    self.assertEqual(req.headers["Authorization"], "Bearer sk-secret-1234")

                custom.remove("uncensoredlabs")
                self.assertEqual(custom.list(), [])
            finally:
                hub.db.close()

    def test_watch_out_parser_and_cache(self):
        html = '<div><h3>Watch out</h3><p>Logs chats &amp; <b>temporary</b> free tier.</p></div>'
        self.assertEqual(ratings.parse_watch_out(html), "Logs chats & temporary free tier.")
        self.assertEqual(ratings.parse_watch_out("<div>No warnings here.</div>"), "")
        with tempfile.TemporaryDirectory() as tmp:
            db = ratings.ModelRatings(tmp)
            resp = mock.MagicMock()
            resp.__enter__.return_value = resp
            resp.headers = {}
            resp.read.return_value = html.encode("utf-8")
            with mock.patch.object(ratings.urllib.request, "urlopen", return_value=resp) as m_open:
                first = db.watch_out("uncensoredlabs")
                second = db.watch_out("uncensoredlabs")
            self.assertEqual(first["text"], "Logs chats & temporary free tier.")
            self.assertEqual(second["text"], first["text"])
            self.assertEqual(m_open.call_count, 1)  # served from 7-day cache
            # Bad slug is ignored without hitting the network.
            self.assertEqual(db.watch_out("../admin")["text"], "")


if __name__ == "__main__":
    unittest.main()
