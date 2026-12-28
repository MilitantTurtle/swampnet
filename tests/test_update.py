import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import core, server  # noqa: E402


class UpdatedWhileRunning(unittest.TestCase):
    def test_page_stays_the_one_it_started_with_and_says_to_restart(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "HOME", tmp):
            app = server.App(0)
            hub = app.hub = app.desktop.hub = core.Hub(os.path.join(tmp, "db"), human="Sam", wait_seconds=0)
            web = server.Server(("127.0.0.1", 0), None)
            port = web.server_address[1]
            web.RequestHandlerClass = server.make_handler(hub, port, "key", app)
            threading.Thread(target=web.serve_forever, daemon=True).start()
            get = lambda path: urllib.request.urlopen(urllib.request.Request(  # noqa: E731
                f"http://127.0.0.1:{port}{path}", headers={"X-Swampnet-Key": "key"})).read().decode()
            try:
                self.assertTrue(re.search('swampnet-served" content="yes"', get("/")))
                self.assertIn('"window": false', get("/ping"))
                get("/api/state?window=app&started=5")
                self.assertIn('"window": true', get("/ping"))
                self.assertIn('"updated": false', get("/api/state"))
                with mock.patch.object(server, "WEB", tmp), mock.patch.object(server, "changed_at", dict):
                    self.assertIn("drawAgents", get("/app.js"))
                    self.assertIn('"updated": true', get("/api/state"))
                for path in ("/../server.py", "/..%2fserver.py"):
                    with self.assertRaises(urllib.error.HTTPError):
                        get(path)
            finally:
                web.shutdown()
                web.server_close()
                hub.db.close()

    def test_preferences_beside_the_app_move_to_the_data_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server, "HOME", os.path.join(tmp, "data")):
            os.mkdir(server.HOME)
            beside = os.path.join(tmp, "preferences.md")
            for text, kept in (("old", "old"), ("newer", "old")):              # what is in the data folder already stays
                with open(beside, "w") as f:
                    f.write(text)
                with open(server.keep_preferences(beside)) as f:
                    self.assertEqual(f.read(), kept)
                self.assertEqual(os.path.exists(beside), text == "newer")


if __name__ == "__main__":
    unittest.main()
