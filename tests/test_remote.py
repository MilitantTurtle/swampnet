import http.client
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, remote, server  # noqa: E402


class Remote(unittest.TestCase):
    """The remote listener, run on a loopback address standing in for ZeroTier."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        for patch in (mock.patch.object(server, "HOME", self.tmp.name), mock.patch.object(remote, "ROUNDS", 1000),
                      mock.patch.object(remote, "addresses", lambda: [("127.0.0.2", "ZeroTier")])):
            patch.start()
            self.addCleanup(patch.stop)
        probe = server.Server(("127.0.0.2", 0), None)
        self.port = probe.server_address[1]
        probe.server_close()
        self.app = server.App(self.port)
        self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"))

    def tearDown(self):
        self.app.set_remote({"on": False})
        self.app.hub.db.close()
        self.tmp.cleanup()

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.2", self.port, timeout=5)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        out = r.status, r.read().decode(), r.getheader("Set-Cookie")
        c.close()
        return out

    def on(self):
        self.app.set_remote({"on": True, "address": "127.0.0.2", "password": "a long password"})

    def log_in(self, password="a long password"):
        return self.ask("POST", "/login", "password=" + password.replace(" ", "+"), Content_Type="application/x-www-form-urlencoded")

    def test_off_until_turned_on(self):
        self.app.start_remote()
        with self.assertRaises(OSError):
            self.ask("GET", "/")

    def test_needs_a_real_password(self):
        for password in ("", "short"):
            with self.assertRaises(core.Oops):
                self.app.set_remote({"on": True, "address": "127.0.0.2", "password": password})
        with self.assertRaises(core.Oops):
            self.app.set_remote({"on": True, "address": "0.0.0.0", "password": "a long password"})

    def test_nothing_without_login(self):
        self.on()
        self.assertNotIn(self.app.key, self.ask("GET", "/")[1])
        self.assertEqual(self.ask("GET", "/api/state", X_Swampnet_Key=self.app.key)[0], 403)
        for path in ("/api/do", "/agent"):
            self.assertEqual(self.ask("POST", path, "{}", Content_Type="application/json", X_Swampnet_Key=self.app.key)[0], 403)

    def test_login_works_but_not_for_agents_or_remote_settings(self):
        self.on()
        status, _, cookie = self.log_in()
        self.assertEqual(status, 303)
        self.assertIn("HttpOnly; SameSite=Strict", cookie)
        cookie = cookie.split(";")[0]
        self.assertIn(self.app.key, self.ask("GET", "/", Cookie=cookie)[1])
        ok = dict(Cookie=cookie, Content_Type="application/json", X_Swampnet_Key=self.app.key)
        self.assertEqual(self.ask("GET", "/api/state", **ok)[0], 200)
        self.assertEqual(self.ask("POST", "/agent", json.dumps(dict(badge="x", cmd="next")), **ok)[0], 404)
        self.assertEqual(self.ask("POST", "/api/do", json.dumps(dict(action="set_remote", on=True)), **ok)[0], 400)
        self.assertEqual(self.ask("POST", "/api/do", json.dumps(dict(action="set_option", name="any_command", on=True)), **ok)[0], 400)
        self.assertEqual(self.app.options(), {"any_command": False, "antigravity_usage": False, "look_for_updates": False})
        self.assertFalse(json.loads(self.ask("GET", "/api/state", **ok)[1])["any_asked"])      # until the owner chooses, also when that is no
        self.app.save(any_command=False)
        self.assertTrue(json.loads(self.ask("GET", "/api/state", **ok)[1])["any_asked"])
        self.assertEqual(self.ask("GET", "/", Host="evil.test", Cookie=cookie)[0], 403)

    def test_guessing_is_slowed_down(self):
        self.on()
        for _ in range(remote.MAX_TRIES):
            self.assertEqual(self.log_in("wrong")[0], 401)
        self.assertEqual(self.log_in()[0], 401)

    def test_password_is_not_stored(self):
        self.on()
        with open(os.path.join(self.tmp.name, "settings.json")) as f:
            self.assertNotIn("a long password", f.read())


if __name__ == "__main__":
    unittest.main()
