"""The own window and tray icon: everything that can be checked without a desktop."""
import hashlib
import io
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
import zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import desktop  # noqa: E402
from app.desktop import lindbus, lintray, linwindow, ownwindow, wintray  # noqa: E402

LINUX = sys.platform.startswith("linux")


def wait_for(check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.05)
    raise AssertionError("it never happened")


class Parts(unittest.TestCase):
    """The window's parts on Windows, with the downloads faked."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as z:
            for name in ownwindow.NEEDED:
                z.writestr(name, "x")
        self.data = blob.getvalue()
        pin = ("a.whl", len(self.data), hashlib.sha256(self.data).hexdigest(), "aa/")
        for name, value in (("LINUX", False), ("why_not", lambda: ""), ("pins", lambda: (pin,)), ("is_open", lambda _: False)):
            p = mock.patch.object(ownwindow, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.window = ownwindow.OwnWindow(self.home, log=lambda _: None)

    def download(self, data):
        done = []
        with mock.patch.object(ownwindow, "_open", lambda url: io.BytesIO(data)):
            self.window.get(done.append)
            wait_for(lambda: done)
        return done[0]

    def test_a_right_download_is_installed(self):
        self.assertFalse(self.window.installed())
        self.assertEqual(self.download(self.data), "")
        self.assertTrue(self.window.installed())
        os.remove(os.path.join(self.window.folder(), "clr.py"))
        self.assertFalse(self.window.installed())

    def test_a_changed_download_is_refused(self):
        self.assertIn("SHA-256", self.download(self.data[:-1] + b"!"))
        self.assertFalse(self.window.installed())
        self.assertEqual(os.listdir(self.home), [])

    def test_only_from_the_package_site(self):
        for url in ("http://files.pythonhosted.org/x", "https://example.com/x", "https://files.pythonhosted.org@example.com/x"):
            with self.assertRaises(ValueError):
                ownwindow.check_url(url)

    def test_no_file_lands_outside(self):
        for name in ("../x", "/x", "a/../../x", "C:/x"):
            blob = io.BytesIO()
            with zipfile.ZipFile(blob, "w") as z:
                z.writestr(name, "x")
            with self.assertRaises(ValueError):
                ownwindow.unpack("a.whl", blob.getvalue(), self.home)


class Trays(unittest.TestCase):
    def make(self, kind, **more):
        self.did = []
        actions = [(101, "Open", lambda t: self.did.append("open")), (103, "Stop all agents", lambda t: self.did.append("stop"))]
        return kind.Tray(desktop.ICON, actions, lambda: self.did.append("quit"), **more)

    def test_quit_asks_only_while_agents_work(self):
        for kind in (wintray, lintray):
            question, answers = [""], []
            tray = self.make(kind, confirm_quit=lambda: question[0], ask_fn=lambda m, t: answers.append(m) or False)
            self.assertEqual(tray.menu_items()[-1], (wintray.ID_QUIT, "Quit Swampnet"))
            tray.handle_command(103)
            wait_for(lambda: self.did == ["stop"])
            question[0] = "Still working: Claude"
            tray.handle_command(wintray.ID_QUIT)
            wait_for(lambda: answers)
            self.assertFalse(tray.is_stopping())
            question[0] = ""
            wait_for(lambda: not tray._confirming)
            tray.handle_command(wintray.ID_QUIT)
            wait_for(lambda: self.did == ["stop", "quit"])

    def test_icon_has_pictures_for_the_tray(self):
        self.assertIn((32, 32), [p[:2] for p in lindbus.pictures(desktop.ICON)])

    @unittest.skipUnless(LINUX and shutil.which("dbus-daemon"), "needs dbus-daemon")
    def test_a_linux_tray_shows_it_and_runs_its_menu(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        where = os.path.join(folder, "bus")
        daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", f"--address=unix:path={where}"], stderr=subprocess.DEVNULL)
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.terminate)
        wait_for(lambda: os.path.exists(where))
        with mock.patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS=f"unix:path={where}"):
            panel, registered = lindbus.Bus(), []
            self.addCleanup(panel.close)
            panel.call(lindbus.DBUS, lindbus.DBUS_PATH, lindbus.DBUS, "RequestName", "su", lindbus.WATCHER, 4)

            def serve():        # a desktop's panel, as far as the icon talks to it
                while len(registered) < 2:
                    m = panel.read()
                    if m["kind"] != lindbus.CALL:
                        continue
                    to = dict(destination=m["sender"], reply_to=m["serial"])
                    if m["member"] == "RegisterStatusNotifierItem":
                        registered.append(m["body"][0])
                        panel.send(lindbus.REPLY, **to)
                    else:
                        registered.append(m["body"])
                        panel.send(lindbus.REPLY, "v", (("b", True),), **to)
            panel.s.settimeout(8)
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            tray = self.make(lintray, backend="dbus")
            self.assertTrue(tray.start())
            self.addCleanup(tray.stop)
            thread.join(8)
            self.assertTrue(tray.shown())
            icon = registered[0]
            layout = panel.call(icon, lindbus.MENU_PATH, lindbus.MENU, "GetLayout", "iias", 0, -1, [])
            self.assertEqual([row[1][1].get("label", ("s", "-"))[1] for row in layout[1][2]], ["Open", "Stop all agents", "-", "Quit Swampnet"])
            panel.call(icon, lindbus.MENU_PATH, lindbus.MENU, "Event", "isvu", 103, "clicked", ("i", 0), 0)
            panel.call(icon, lindbus.ITEM_PATH, lindbus.ITEM, "Activate", "ii", 0, 0)
            wait_for(lambda: sorted(self.did) == ["open", "stop"])


class Rest(unittest.TestCase):
    @unittest.skipUnless(LINUX, "Linux only")
    def test_a_second_start_finds_the_open_window(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        self.assertFalse(ownwindow.signal(home, "show"))
        s, heard = linwindow.listen_at(home), []
        self.addCleanup(s.close)
        threading.Thread(target=linwindow.hear, args=(s, lambda *a: heard.append(a)), daemon=True).start()
        self.assertIsNone(linwindow.listen_at(home))
        self.assertTrue(ownwindow.signal(home, "show", "word"))
        wait_for(lambda: heard == [("show", "word")])

    def test_menu_entry_takes_odd_folder_names(self):
        self.assertIn('Exec=sh "/a b/100%%/swampnet.sh"', desktop.menu_text("/a b/100%"))
        with self.assertRaises(ValueError):
            desktop.menu_text("/a\nExec=evil")

    def desk(self, choice):
        d = desktop.Desktop(tempfile.gettempdir(), "http://localhost:1/", hub=mock.Mock(), choice=lambda: choice)
        d.window = mock.Mock()
        d.window.info.return_value = dict(supported=True, why="", installed=True, job=None, size=1)
        return d

    def test_windows_hear_of_the_one_that_replaces_them(self):
        d = self.desk("own")
        d.seen("app", 5)
        d.seen("app", 9)
        d.seen("app", 5)                                 # the older one, still there
        self.assertEqual((d.info()["newest"], d.info()["own"], d.hub.touch.call_count), (9, False, 2))
        d.seen("own", 11)
        d.seen("own", 11)
        self.assertEqual((d.info()["own"], d.hub.touch.call_count), (True, 3))
        d.seen("", 12)                                   # a browser tab is left alone
        with mock.patch("time.monotonic", lambda now=desktop.time.monotonic(): now + 60):
            self.assertFalse(d.own_open())

    def test_windows_uses_the_browser_until_the_own_window_is_chosen(self):
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(desktop, "open_page") as page, \
                mock.patch.object(ownwindow, "browser_to_front", return_value=False) as front:
            d = self.desk(None)
            d.open()
            self.assertTrue(page.called)
            front.return_value = True
            with mock.patch.object(d, "_alive", return_value=True):
                d.open()                                 # one is open already
                self.settle()
            self.assertEqual((page.call_count, d.window.open.called), (1, False))
            d.seen("own", 1)
            d.seen("app", 2)                             # switched to the browser: the own window goes
            self.assertTrue(d.window.close.called)
            d = self.desk("own")
            d.open()
            self.assertTrue(d.window.open.called)

    def settle(self):
        for t in threading.enumerate():
            if t.name == "window check":
                t.join(5)

    def test_a_window_that_stopped_working_is_replaced(self):
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(desktop, "open_page") as page, \
                mock.patch.object(ownwindow, "browser_to_front", return_value=True), mock.patch.object(desktop, "WAKE_SECS", 0.1):
            d = self.desk(None)
            with mock.patch.object(d, "_alive", return_value=False):
                d.open()
                self.settle()
            self.assertEqual(page.call_count, 1)
            self.assertFalse(d.app_open())
            d.seen("app", 1)
            self.assertTrue(d.app_open())

    def test_without_a_window_it_leaves_those_of_another_swampnet_alone(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        with mock.patch.object(ownwindow, "close_browser") as closes:
            for windows, times in ((False, 0), (True, 2)):
                d = desktop.Desktop(home, "http://localhost:1/")
                d.windows = windows
                d.restart()
                d.close()
                self.assertEqual(closes.call_count, times)

    def test_title_bar_colors_are_the_pages(self):
        with open(os.path.join(ROOT, "app", "web", "style.css"), encoding="utf-8") as f:
            css = f.read()
        for back, ink in ownwindow.TITLE_BAR.values():
            self.assertRegex(css, f"--panel: {back}; --raised: #[0-9a-f]+;(?: --well: #[0-9a-f]+;)? --ink: {ink}")
        self.assertEqual(ownwindow._color("#0b6250"), 0x50620b)

    def test_the_window_can_ask_and_quit(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        port = 4991
        url = f"http://127.0.0.1:{port}/"    # on Windows `localhost` can take 2 seconds longer
        server = subprocess.Popen([sys.executable, "-m", "app.server", "--port", str(port), "--no-window"], cwd=ROOT,
                                  env=dict(os.environ, SWAMPNET_HOME=home), stdout=subprocess.DEVNULL)
        self.addCleanup(server.kill)
        wait_for(lambda: linwindow.ask_app(url, "/ping"))
        self.assertEqual(linwindow.ask_app(url, "/api/closing"), {"ask": True, "busy": ""})
        req = urllib.request.Request(url + "api/do", json.dumps({"action": "quit"}).encode(), {"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError):      # without the page's key
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req)
        self.assertIsNone(server.poll())
        linwindow.ask_app(url, "/api/do", {"action": "quit"})
        self.assertEqual(server.wait(8), 0)


if __name__ == "__main__":
    unittest.main()
