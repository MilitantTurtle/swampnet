"""Swampnet's own window on Linux: the page in WebKitGTK, through the Python bindings the system has.

ownwindow.py is the front for both systems; this is what differs on Linux:
  - Nothing is downloaded. The window needs two of the system's own packages (GTK 4's WebKit and PyGObject).
    python() looks for a Python that has them, how_to() says how to install them.
  - The window is found again through a socket without a file ("abstract"), named after the data folder. It ends with
    its window, as Windows' named events do. Both ends check that the other is the same user.
  - main() (`python -I linwindow.py --show ...`, a process of its own) is the window.
"""
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = "swampnet"            # the window's name for the desktop: its app menu entry is swampnet.desktop, whose icon it gets
PROBE = ("import gi; gi.require_version('Gtk', '4.0'); gi.require_version('WebKit', '6.0'); "
         "from gi.repository import GLib")
PROBE_SECS = 15
LOOK_AGAIN = 3              # s a "not there" is good for
MOST = 4096                 # bytes in a message to the window


# ---------------------------------------------------------------- what the system has

_LOCK = threading.Lock()
_FOUND = [None]             # the Python that can show the window, "" for none, None: not looked yet
_LOOKED = [0.0]


def why_not():
    """Why this system can't have the window ("" = it can, once its packages are there)."""
    if not (os.environ.get("XDG_RUNTIME_DIR") or has_display()):
        return "Swampnet's own window needs a desktop, and this Swampnet runs without one."
    return ""


def has_display():
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))


def _has_parts(program):
    try:
        return subprocess.run([program, "-I", "-B", "-c", PROBE], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=PROBE_SECS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def python():
    """The Python that has what the window needs, or "". Swampnet's own first, else the system's: the packages
    come for that one. A Yes is kept; a No is looked at again, as they may be installed meanwhile."""
    with _LOCK:
        if _FOUND[0] or (_FOUND[0] == "" and time.monotonic() - _LOOKED[0] < LOOK_AGAIN):
            return _FOUND[0]
        tried, found = set(), ""
        for p in (sys.executable, "/usr/bin/python3", shutil.which("python3")):
            if p and p not in tried and os.path.isfile(p):
                tried.add(p)
                if _has_parts(p):
                    found = p
                    break
        _FOUND[0], _LOOKED[0] = found, time.monotonic()
        return found


def known():
    """python()'s last answer as yes, no or None (not looked yet), without looking."""
    return None if _FOUND[0] is None else bool(_FOUND[0])


COMMANDS = (                # (the system's ID or ID_LIKE in os-release, the command)
    ("arch", "sudo pacman -S --needed python-gobject webkitgtk-6.0"),
    ("debian", "sudo apt install python3-gi gir1.2-webkit-6.0"),
    ("ubuntu", "sudo apt install python3-gi gir1.2-webkit-6.0"),
    ("fedora", "sudo dnf install python3-gobject webkitgtk6.0"),
    ("suse", "sudo zypper install python3-gobject typelib-1_0-WebKit-6_0"),
    ("opensuse", "sudo zypper install python3-gobject typelib-1_0-WebKit-6_0"),
)


def how_to(release=None):
    """The command that installs the packages here, "" where Swampnet doesn't know it."""
    if release is None:
        release = ""
        for p in ("/etc/os-release", "/usr/lib/os-release"):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    release = f.read(65536)
                break
            except OSError:
                continue
        if os.path.exists("/run/ostree-booted"):
            return ""       # (a system whose own files can't be changed that way)
    got = {}
    for line in release.splitlines():
        k, eq, v = line.partition("=")
        if eq:
            got[k.strip()] = v.strip().strip("\"'").lower()
    if got.get("ID") == "steamos":
        return ""           # (the same)
    ids = [got.get("ID", "")] + got.get("ID_LIKE", "").split()
    return next((c for i in ids for name, c in COMMANDS if i == name), "")


# ---------------------------------------------------------------- between the two

def _name(data_dir):
    import hashlib
    ident = hashlib.sha256(os.path.realpath(data_dir).encode("utf-8", "surrogateescape")).hexdigest()[:12]
    return f"\0SwampnetWindow-{os.getuid()}-{ident}"


def _socket():
    return socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)


def _same_user(s):
    pid, uid, gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid == os.getuid()


def signal(data_dir, what, token=""):
    """Tell the open window to show, reload or close ("" = only ask whether there is one). False when there's none.
    token: the desktop's word that the user just started something; without it a window may not come to the front."""
    s = _socket()
    try:
        s.settimeout(2)
        s.connect(_name(data_dir))
        if not _same_user(s):
            return False
        s.sendall(json.dumps(dict(what=what, token=token[:1000])).encode())
        return True
    except OSError:
        return False
    finally:
        s.close()


def listen_at(data_dir):
    """The window's end, or None when another window has it."""
    s = _socket()
    try:
        s.bind(_name(data_dir))
        s.listen(8)
        return s
    except OSError:
        s.close()
        return None


def hear(s, on_message):
    """Waits for messages (a thread of the window's process): on_message(what, token)."""
    while True:
        try:
            c, _ = s.accept()
        except OSError:
            return
        with c:
            try:
                c.settimeout(2)
                if not _same_user(c):
                    continue
                got = b""
                while len(got) <= MOST:
                    b = c.recv(MOST)
                    if not b:
                        break
                    got += b
                d = json.loads(got)
                what, token = d.get("what"), d.get("token")
            except (OSError, ValueError, AttributeError):
                continue
        if what in ("show", "reload", "close"):
            on_message(what, token if isinstance(token, str) else "")


# ---------------------------------------------------------------- the window

SAFE = ("http", "https", "mailto")       # what a link may hand to the desktop
INSIDE = ("http", "https", "about", "blob", "data")         # what the window itself may show


def scheme(uri):
    return uri.partition(":")[0].lower() if ":" in uri else ""


def origin(uri):
    import urllib.parse
    try:
        u = urllib.parse.urlsplit(uri)
        return u.scheme.lower(), (u.hostname or "").lower(), u.port
    except ValueError:
        return None


def ask_app(url, path, body=None):
    """Swampnet's answer as a dict; None when nothing is there (it has stopped), {} when it can't say just now."""
    import re
    import urllib.request
    # (never through a proxy: it's this PC)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=3) as r:          # the page carries the key that its own requests need
            key = re.search(r'name="swampnet-key" content="([^"]+)"', r.read(65536).decode()).group(1)
        req = urllib.request.Request(url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-Swampnet-Key": key})
        with opener.open(req, timeout=3) as r:
            d = json.loads(r.read(65536))
        return d if isinstance(d, dict) else {}
    except Exception as e:  # noqa: BLE001 - whatever comes back, the window must still close
        return None if isinstance(getattr(e, "reason", e), ConnectionRefusedError) else {}


def show(OW, url, data_dir):
    """OW: ownwindow.py. Returns the exit code."""
    s = listen_at(data_dir)
    if s is None:
        if signal(data_dir, "show"):        # opened twice at once
            return 0
        raise RuntimeError("something else has the window's name")
    try:
        return _window(OW, url, data_dir, s)
    finally:
        s.close()


def _window(OW, url, data_dir, sock):
    import gi
    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    gi.require_version("WebKit", "6.0")
    from gi.repository import GLib
    GLib.set_prgname(APP)                   # (before GTK starts: the desktop knows the window by it)
    GLib.set_application_name(OW.TITLE)
    from gi.repository import Gdk, Gio, Gtk, WebKit
    if not Gtk.init_check():
        raise RuntimeError("there's no desktop to show the window on")
    loop, code, at, started, crashes = GLib.MainLoop(), [0], [url], [False], [0]

    def give_up(why):
        OW.fallback(at[0])
        print(why)
        code[0] = OW.FELL_BACK
        loop.quit()

    def outside(uri):
        """A link to somewhere else: the desktop's browser has it."""
        if scheme(uri) not in SAFE:
            return

        def done(_source, result):
            try:
                Gio.AppInfo.launch_default_for_uri_finish(result)
            except GLib.Error as e:
                print(f"a link couldn't be opened: {e.message}")
        Gio.AppInfo.launch_default_for_uri_async(uri, win.get_display().get_app_launch_context(), None, done)

    home = os.path.join(data_dir, "webview", "webkit")
    session = WebKit.NetworkSession.new(home, os.path.join(home, "cache"))
    settings = WebKit.Settings()
    settings.set_javascript_can_access_clipboard(True)
    settings.set_javascript_can_open_windows_automatically(True)    # (they all go to the browser)
    view = WebKit.WebView(network_session=session, settings=settings, vexpand=True)
    back = Gdk.RGBA()
    back.parse("#e4ece9")
    view.set_background_color(back)

    win = Gtk.Window(title=OW.TITLE)
    win.set_default_size(1280, 860)
    win.set_size_request(420, 480)

    # ---- find on the page (Ctrl+F)
    entry = Gtk.SearchEntry(hexpand=True)
    bar = Gtk.SearchBar(child=entry)
    bar.connect_entry(entry)
    finder = view.get_find_controller()
    ways = WebKit.FindOptions.CASE_INSENSITIVE | WebKit.FindOptions.WRAP_AROUND

    def look(_e):
        text = entry.get_text()
        if text:
            finder.search(text, ways, 1000)
        else:
            finder.search_finish()
    entry.connect("search-changed", look)
    entry.connect("activate", lambda _e: finder.search_next())
    entry.connect("next-match", lambda _e: finder.search_next())
    entry.connect("previous-match", lambda _e: finder.search_previous())

    def bar_moved(*_a):
        if not bar.get_search_mode():
            finder.search_finish()
            view.grab_focus()
    bar.connect("notify::search-mode-enabled", bar_moved)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(bar)
    box.append(view)
    win.set_child(box)

    # ---- where links and downloads go
    def decide(_view, decision, kind):
        if kind == WebKit.PolicyDecisionType.RESPONSE:
            if decision.is_mime_type_supported():
                return False
            decision.download()
            return True
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri() or ""
        if kind == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION:
            outside(uri)
        elif scheme(uri) not in INSIDE:
            outside(uri)
        elif (action.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED and scheme(uri) in ("http", "https")
              and origin(uri) != origin(at[0])):
            outside(uri)
        else:
            return False
        decision.ignore()
        return True
    view.connect("decide-policy", decide)

    def opened(_view, action):              # (window.open: it never comes to decide)
        outside(action.get_request().get_uri() or "")
        return None
    view.connect("create", opened)

    def downloading(_session, d):
        def where(d, name):
            if not hasattr(Gtk, "FileDialog"):      # (GTK before 4.10: into Downloads)
                return False
            dialog = Gtk.FileDialog(initial_name=name or "download")

            def picked(_dialog, result):
                try:
                    path = dialog.save_finish(result).get_path()
                except GLib.Error:                  # (closed without a choice)
                    path = None
                if path:
                    d.set_allow_overwrite(True)     # (the box has asked)
                    d.set_destination(path)
                else:
                    d.cancel()
            dialog.save(win, None, picked)
            return True
        d.connect("decide-destination", where)
        d.connect("failed", lambda _d, e: print(f"a download failed: {e.message}"))
    session.connect("download-started", downloading)

    # ---- the page is there, or it went
    def loading(_view, event):
        if event == WebKit.LoadEvent.COMMITTED and not started[0]:
            started[0] = True
            print(OW.STARTED)
            sys.stdout.flush()
    view.connect("load-changed", loading)

    def crashed(_view, reason):
        crashes[0] += 1
        print(f"the page's process ended ({reason.value_nick})")
        if crashes[0] > 2 or not started[0]:
            give_up("WebKitGTK can't show the page here")
        else:
            view.load_uri(OW.own_url(at[0], again=time.time_ns()))
    view.connect("web-process-terminated", crashed)

    def late():
        if not started[0] and loop.is_running():
            give_up(f"WebKitGTK didn't start within {OW.START_SECS} seconds")
        return False
    GLib.timeout_add_seconds(OW.START_SECS, late)

    # ---- keys a browser has
    def key(_c, val, _code, mods):
        ctrl = mods & Gdk.ModifierType.CONTROL_MASK and not mods & Gdk.ModifierType.ALT_MASK
        name = (Gdk.keyval_name(val) or "").lower()
        if name == "f5" or (ctrl and name == "r"):
            view.reload()
        elif name == "f11":
            win.unfullscreen() if win.is_fullscreen() else win.fullscreen()
        elif ctrl and name == "f":
            bar.set_search_mode(True)
            entry.grab_focus()
        elif ctrl and name in ("plus", "equal", "kp_add"):
            view.set_zoom_level(min(3.0, view.get_zoom_level() + 0.1))
        elif ctrl and name in ("minus", "kp_subtract"):
            view.set_zoom_level(max(0.4, view.get_zoom_level() - 0.1))
        elif ctrl and name in ("0", "kp_0"):
            view.set_zoom_level(1.0)
        else:
            return False
        return True
    keys = Gtk.EventControllerKey()
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", key)
    win.add_controller(keys)

    # ---- what Swampnet tells the window
    def told(what, token):
        if what == "close":
            loop.quit()
            return False
        now = OW.noted_url(data_dir, url)
        if what == "reload" or now != at[0]:
            at[0] = now
            view.load_uri(OW.own_url(now, again=time.time_ns()))
        if token:
            win.set_startup_id(token)
        win.present()
        return False
    threading.Thread(target=hear, args=(sock, lambda *a: GLib.idle_add(told, *a)), daemon=True).start()

    closing = [False]

    def stop_or_not(d):
        """Without a tray icon nothing would show that Swampnet goes on: ask. Escape leaves the window open."""
        if d is None or d.get("ask", True) is not True:     # (too busy to say: ask)
            loop.quit()
            return False
        busy = str(d.get("busy") or "")
        box = Gtk.MessageDialog(transient_for=win, modal=True, message_type=Gtk.MessageType.QUESTION, text="Keep Swampnet running?",
                                secondary_text="The agents need it to talk and to get work. Start Swampnet again to see this window."
                                + (f"\n\n{busy}" if busy else ""))
        box.add_button("Quit Swampnet", Gtk.ResponseType.REJECT)
        box.add_button("Keep running", Gtk.ResponseType.ACCEPT)
        box.set_default_response(Gtk.ResponseType.ACCEPT)

        def answered(_box, answer):
            box.destroy()
            closing[0] = False
            if answer not in (Gtk.ResponseType.REJECT, Gtk.ResponseType.ACCEPT):
                return
            win.set_visible(False)
            if answer == Gtk.ResponseType.REJECT:
                ask_app(at[0], "/api/do", {"action": "quit"})
            loop.quit()
        box.connect("response", answered)
        box.present()
        return False

    def closed(_win):
        if not closing[0]:
            closing[0] = True
            threading.Thread(target=lambda: GLib.idle_add(stop_or_not, ask_app(at[0], "/api/closing")), daemon=True).start()
        return True
    win.connect("close-request", closed)
    view.load_uri(OW.own_url(url))
    win.present()
    loop.run()
    return code[0]


def main(argv):
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--show", action="store_true", required=True)
    for a in ("--url", "--data"):
        p.add_argument(a, required=True)
    a = p.parse_args(argv)
    # (only for this import: GTK's bindings mustn't find Swampnet's modules)
    sys.path.insert(0, HERE)
    import ownwindow as OW
    sys.path.remove(HERE)
    try:
        code = show(OW, a.url, a.data)
    except Exception as e:  # noqa: BLE001 - whatever is wrong, Swampnet still opens
        OW.fallback(a.url)
        print(f"{e.__class__.__name__}: {e}")
        code = OW.FELL_BACK
    sys.stdout.flush()
    os._exit(code)          # (WebKit's threads mustn't keep the process after its window)


if __name__ == "__main__":
    main(sys.argv[1:])
