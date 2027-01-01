"""Swampnet's own window and tray icon, on Windows and Linux.

The modules beside this one know nothing about agents. This one joins them to Swampnet.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import lintray, ownwindow, wintray

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
ICON = os.path.join(WEB, "icon.ico")
OWN_SECS = 25                             # its page asks at least every 20 seconds
WAKE_SECS = 6                             # a page that lost Swampnet looks for it every 2 seconds
OPEN, BROWSER, STOP, RESTART = 101, 102, 103, 104  # small numbers are the menu lines in lindbus.py


def browsers():
    """Edge, then Chrome: the ones that are installed, as (name, program)."""
    for base in filter(None, map(os.environ.get, ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"))):
        for name, exe in (("Edge", r"Microsoft\Edge\Application\msedge.exe"), ("Chrome", r"Google\Chrome\Application\chrome.exe")):
            if os.path.isfile(os.path.join(base, exe)):
                yield name, os.path.join(base, exe)


def open_page(url):
    """An Edge or Chrome window without tabs where one of them is around, else a browser tab."""
    for _, exe in browsers() if os.name == "nt" else ():
        subprocess.Popen([exe, f"--app={ownwindow.app_url(url)}", "--window-size=1440,920"])
        return
    webbrowser.open(url)


class Desktop:
    def __init__(self, home, url, hub=None, on_quit=None, choice=lambda: None, choose=lambda c: None, on_restart=None):
        """choice() is the kind of window that was picked in Settings, and choose() saves it."""
        self.url, self.hub, self.on_quit, self.on_restart = url, hub, on_quit, on_restart
        self.choice, self.choose = choice, choose
        self.window = ownwindow.OwnWindow(home)
        self.tray = None
        self.windows = True                # False when it was started without a window
        self.shown = 0                     # when the page in the own window last asked for news
        self.heard = 0                     # when a page in an Edge or Chrome window last did
        self.newest = 0                    # the Edge or Chrome window opened last, by when its page started

    def kind(self):
        """"own", or on Windows "browser" until the own window is chosen."""
        return "own" if sys.platform != "win32" or self.choice() == "own" else "browser"

    def seen(self, window, started):
        """A page asks for news. Only one window should be left, so an Edge or Chrome window closes itself when it
        hears of a newer one or of the own window, and the own window is closed when Edge or Chrome was chosen."""
        if window == "own":
            news = not self.own_open()
            self.shown = time.monotonic()
        elif window == "app":
            news = started > self.newest
            self.heard = time.monotonic()
            self.newest = max(self.newest, started)
            if self.kind() == "browser" and self.own_open():
                self.shown = 0
                self.window.close()
        else:
            return
        if news:
            self.hub.touch()

    def own_open(self):
        return bool(self.shown) and time.monotonic() - self.shown < OWN_SECS

    def app_open(self):
        return bool(self.heard) and time.monotonic() - self.heard < OWN_SECS

    def _alive(self):
        """Is a page in an Edge or Chrome window in touch with Swampnet? Asked over the web, since a second start is
        another program."""
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(self.url.replace("localhost", "127.0.0.1") + "ping", timeout=2) as r:
                return bool(json.load(r).get("window"))
        except (OSError, ValueError):
            return False

    def _open_if_dead(self):
        """The window that came to the front may show a page that has stopped working. Then a new one replaces it."""
        end = time.monotonic() + WAKE_SECS
        while time.monotonic() < end:
            if self._alive():
                return
            time.sleep(0.5)
        open_page(self.url)

    def open(self, *_):
        """Bring the window up: the kind that was chosen when it can, else the browser."""
        try:
            if self.kind() == "own" and self.window.open(self.url, ICON):
                return
            if self.kind() == "browser" and ownwindow.browser_to_front():
                threading.Thread(target=self._open_if_dead, name="window check").start()
                return
        except OSError as e:
            print(f"Swampnet's window couldn't be brought up: {e}")
        open_page(self.url)

    def switch(self, kind):
        self.choose(kind)
        self.open()

    def info(self):
        """For the Settings page."""
        i = self.window.info()
        return dict({k: i[k] for k in ("supported", "why", "installed", "job", "size")}, command=i.get("command", ""), system="system" in i,
                    own=self.own_open(), kind=self.kind(), newest=self.newest, browser=next((n for n, _ in browsers()), ""))

    def get(self):
        """Download the window's parts, and open it once they are there."""
        def done(error):
            if not error:
                self.switch("own")
            self.hub.touch()
        self.window.get(done)
        self.hub.touch()

    def busy(self):
        names = self.hub.busy()
        return f"Still working: {', '.join(names)}. They stop at their next step and carry on when Swampnet runs again." if names else ""

    def closing(self):
        """For the Linux window: without a tray icon it has to ask whether Swampnet should go on."""
        return {"ask": not (self.tray and self.tray.shown()), "busy": self.busy()}

    def stop_agents(self, tray):
        self.hub.human_call("pause", {"paused": True})
        tray.show_message("All agents are told to stop. To carry on, open Swampnet and press Resume.", "Swampnet")

    def start_tray(self):
        kind = wintray if sys.platform == "win32" else lintray
        actions = [(OPEN, "Open Swampnet", self.open), (BROWSER, "Open in browser", lambda _: webbrowser.open(self.url)),
                   (STOP, "Stop all agents", self.stop_agents)]
        if self.on_restart:
            actions.append((RESTART, "Restart Swampnet", self.restart))
        self.tray = kind.Tray(ICON, actions, self.quit, lambda: self.busy() and self.busy() + "\n\nQuit anyway?")
        return self.tray.start()

    def _close_browser(self):
        if self.windows:                   # without one of its own, the window it finds is another Swampnet's
            ownwindow.close_browser()

    def restart(self, *_, **how):
        """Close the window and restart Swampnet in place after releasing the port. An update says how."""
        self.window.close()
        self._close_browser()
        if self.on_restart:
            self.on_restart(**how)

    def quit(self):
        """The window goes first: when Windows closes the log window, it ends the program right after this."""
        self.window.close()
        self._close_browser()
        self.on_quit()

    def close(self):
        """Swampnet is stopping: its window and icon go too."""
        self.window.close()
        self._close_browser()
        if self.tray:
            self.tray.stop()


def quit_later(server):
    """Stop the server from one of its own requests or the tray."""
    threading.Thread(target=server.shutdown, daemon=True).start()


# ---------------------------------------------------------------- Linux: an entry in the app menu

def menu_path():
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "applications", "swampnet.desktop")


def menu_text(folder):
    if re.search(r"[\x00-\x1f]", folder):
        raise ValueError("Swampnet's folder has a name the app menu can't take.")
    plain = folder.replace("\\", "\\\\")
    quoted = re.sub(r'(["`$\\])', r"\\\1", folder + "/swampnet.sh").replace("%", "%%").replace("\\", "\\\\")
    return f"""[Desktop Entry]
Type=Application
Name=Swampnet
Comment=Where your AI agents work together
Exec=sh "{quoted}"
Path={plain}
Icon={plain}/app/web/icon.svg
Terminal=false
Categories=Development;
StartupNotify=true
StartupWMClass=swampnet
"""


def add_to_menu():
    folder = os.path.dirname(os.path.dirname(WEB))
    path = menu_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(menu_text(folder))
    return path
