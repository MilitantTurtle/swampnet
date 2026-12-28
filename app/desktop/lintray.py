"""The Linux tray icon, with the same face as wintray.Tray.

lindbus.py speaks the trays' own D-Bus interfaces, with nothing to install: KDE,
COSMIC, Xfce, Cinnamon, and GNOME with its AppIndicator extension. On X11 without
such a tray it uses whichever tray toolkit is there: AppIndicator, Qt, or pystray.
Without a desktop, start() returns False and `why` says so.
"""

import json
import os
import shutil
import subprocess
import sys
import threading

from . import lindbus

ID_QUIT = 901

_TK_ASK = r"""
import sys
try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    sys.exit(3)
r = tk.Tk()
r.withdraw()
r.attributes("-topmost", True)
ok = messagebox.askyesno(sys.argv[1], sys.argv[2], icon=("warning" if sys.argv[3] == "1" else "question"), parent=r)
sys.exit(0 if ok else 1)
"""

_TK_MSG = r"""
import sys
try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    sys.exit(3)
r = tk.Tk()
r.withdraw()
r.attributes("-topmost", True)
fn = messagebox.showerror if sys.argv[3] == "1" else messagebox.showinfo
fn(sys.argv[1], sys.argv[2], parent=r)
sys.exit(0)
"""


def has_desktop():
    """True when a graphical X11 or Wayland desktop session is active."""
    return bool((os.environ.get("DISPLAY") or "").strip() or (os.environ.get("WAYLAND_DISPLAY") or "").strip())


def _dialog_ask(message, title="Swampnet", warning=True):
    """Show a native Linux Yes/No dialog via zenity, kdialog, or tkinter. Returns bool."""
    if not has_desktop():
        return False
    msg, ttl = str(message), str(title or "Swampnet")
    if shutil.which("zenity"):
        cmd = ["zenity", "--question", "--title=" + ttl, "--text=" + msg, "--no-markup"]
        if warning:
            cmd.append("--default-cancel")
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=3600)
            if r.returncode in (0, 1):
                return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("kdialog"):
        flag = "--warningyesno" if warning else "--yesno"
        try:
            r = subprocess.run(["kdialog", flag, msg, "--title=" + ttl], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
            if r.returncode in (0, 1):
                return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _TK_ASK, ttl, msg, "1" if warning else "0"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
        if r.returncode in (0, 1):
            return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _dialog_info(message, title="Swampnet", error=False):
    """Show a native Linux info/error dialog via zenity, kdialog, or tkinter, else a notification."""
    if not has_desktop():
        return
    msg, ttl = str(message), str(title or "Swampnet")
    if shutil.which("zenity"):
        flag = "--error" if error else "--info"
        try:
            r = subprocess.run(["zenity", flag, "--title=" + ttl, "--text=" + msg, "--no-markup"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
            if r.returncode in (0, 1):
                return
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("kdialog"):
        flag = "--error" if error else "--msgbox"
        try:
            r = subprocess.run(["kdialog", flag, msg, "--title=" + ttl], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
            if r.returncode in (0, 1):
                return
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _TK_MSG, ttl, msg, "1" if error else "0"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
        if r.returncode == 0:
            return
    except (OSError, subprocess.SubprocessError):
        pass
    _notify(ttl, msg)


def _notify(title, message):
    """A desktop without any of those (COSMIC as it comes): a notification that stays until it's closed."""
    body = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    try:
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                        "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
                        '"Swampnet"', "0", '""', json.dumps(title, ensure_ascii=False), json.dumps(body, ensure_ascii=False), "[]", "{'urgency': <byte 2>}", "0"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass


def detect_backend():
    """Return the first available Linux tray backend name ('dbus', 'gi', 'qt', 'pystray'), or None."""
    if (os.environ.get("WAYLAND_DISPLAY") or "").strip() or lindbus.has_tray():
        return "dbus"
    return _detect_toolkit() or "dbus"


def _detect_toolkit():
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # noqa: F401
        for mod in ("AyatanaAppIndicator3", "AppIndicator3"):
            try:
                gi.require_version(mod, "0.1")
                __import__("gi.repository." + mod)
                return "gi"
            except (ValueError, ImportError):
                continue
    except Exception:  # noqa: BLE001
        pass
    for pkg in ("PyQt6", "PySide6", "PyQt5"):
        try:
            __import__(pkg + ".QtWidgets")
            return "qt"
        except Exception:  # noqa: BLE001
            continue
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        return "pystray"
    except Exception:  # noqa: BLE001
        pass
    return None


class Tray:
    """Linux system tray icon controller with the same interface as wintray.Tray."""

    def __init__(self, icon_path, actions, on_quit, confirm_quit=None, tooltip="Swampnet", ask_fn=None, info_fn=None, backend=None):
        """actions: [(id, label, fn(tray))]; a click runs the first. confirm_quit: () -> a question, or ""."""
        self.icon_path, self.tooltip = icon_path, tooltip[:127]
        self._actions, self._on_stop, self._confirm_stop = actions, on_quit, confirm_quit
        self._ask_fn, self._info_fn = ask_fn, info_fn
        self._explicit_backend = backend
        self.backend = None
        self.why = ""
        self._added = False
        self._confirming = False
        self._stopping = False
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._stop_cb = None
        self._thread = None
        self._item = None           # (lindbus.Item, for the dbus backend)

    def menu_items(self):
        """[(command, label)], or (None, "") for a line between."""
        return [(i, label) for i, label, _ in self._actions] + [(None, ""), (ID_QUIT, "Quit Swampnet")]

    def shown(self):
        """Is there an icon on the screen? (dbus: only while the desktop has a tray that draws it.)"""
        return self._added and (self._item.shown if self._item else True)

    def click_id(self):
        """What a click on the icon itself does."""
        return self._actions[0][0]

    def is_stopping(self):
        with self._lock:
            return self._stopping

    def handle_command(self, cmd_id):
        if cmd_id == ID_QUIT:
            self._request_stop()
        for i, _, fn in self._actions:
            if i == cmd_id:
                self._spawn(lambda: fn(self))

    def _spawn(self, fn):
        def run():
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=run, daemon=True).start()

    def ask_yes_no(self, message, title="Swampnet", warning=True):
        """Ask a Yes/No question using a native Linux dialog or an injected test callback."""
        if self._ask_fn is not None:
            return bool(self._ask_fn(message, title))
        return _dialog_ask(message, title, warning=warning)

    def show_message(self, message, title="Swampnet", error=False):
        """Show an info or error dialog using a native Linux dialog or an injected test callback."""
        if self._info_fn is not None:
            self._info_fn(message, title, error)
            return
        _dialog_info(message, title, error=error)

    def _finish_stop(self):
        cb = self._stop_cb
        if cb:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
        if self._on_stop:
            self._spawn(self._on_stop)

    def _request_stop(self):
        with self._lock:
            if self._stopping or self._confirming:
                return
            self._confirming = True
        self._spawn(self._run_stop)

    def _run_stop(self):
        do_stop = False
        try:
            if self._confirm_stop:
                msg = self._confirm_stop()
                if msg and not self.ask_yes_no(msg, "Quit Swampnet", warning=True):
                    return
            with self._lock:
                self._stopping = True
            do_stop = True
        finally:
            with self._lock:
                self._confirming = False
        if do_stop:
            self._finish_stop()

    def start(self, timeout=5.0):
        """Start the Linux tray backend on a background thread; return True if added."""
        if self._explicit_backend is None:
            if not sys.platform.startswith("linux"):
                self.why = "not Linux"
                return False
            if not has_desktop():
                self.why = "no desktop session (headless)"
                return False
            be = detect_backend()
            if not be:
                self.why = "no Linux tray library found (install python3-gi + gir1.2-ayatanaappindicator3-0.1, PyQt, or pystray)"
                return False
        else:
            be = self._explicit_backend
        self.backend = be
        if callable(be):
            self._thread = threading.Thread(target=self._run_custom, args=(be,), name="lintray", daemon=True)
        elif be == "dbus":
            self._thread = threading.Thread(target=self._run_dbus, name="lintray", daemon=True)
        elif be == "gi":
            self._thread = threading.Thread(target=self._run_gi, name="lintray", daemon=True)
        elif be == "qt":
            self._thread = threading.Thread(target=self._run_qt, name="lintray", daemon=True)
        elif be == "pystray":
            self._thread = threading.Thread(target=self._run_pystray, name="lintray", daemon=True)
        else:
            self.why = f"unknown tray backend: {be}"
            return False
        self._thread.start()
        self._ready.wait(timeout)
        # (a desktop that's slow at login: the icon comes when its tray answers, and stop() still ends it)
        return self._added or (be == "dbus" and not self._ready.is_set())

    def stop(self):
        """Stop the tray icon and backend loop (idempotent)."""
        with self._lock:
            self._stopping = True
        cb = self._stop_cb
        self._stop_cb = None
        if cb:
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)

    def _run_custom(self, fn):
        try:
            stop_ev = threading.Event()
            self._stop_cb = stop_ev.set
            ok = bool(fn(self, stop_ev))
            self._added = ok
            self._ready.set()
            if ok:
                stop_ev.wait()
        except Exception as e:  # noqa: BLE001
            self.why = str(e)
            self._added = False
            self._ready.set()

    def _run_dbus(self):
        try:
            pics = lindbus.pictures(self.icon_path)
            item = lindbus.Item("Swampnet", self.tooltip, pics, self.menu_items, self.click_id, self.handle_command, self._pressed)
            item.connect()
        except Exception as e:  # noqa: BLE001 - an icon less, never more
            self.why = f"no session bus to show it through: {e}"
            self._ready.set()
            return
        self._item, self._stop_cb = item, item.stop
        self._added = True

        def looked():
            if not item.shown:
                self.why = "this desktop has no tray (it's shown as soon as there is one)"
            self._ready.set()
        if self._stopping:
            item.stop()
        item.run(looked)

    @staticmethod
    def _pressed(token):
        """The desktop's word that the user just pressed the icon: what it opens may come to the front."""
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token[:1000]

    def _run_gi(self):
        try:
            import gi
            gi.require_version("Gtk", "3.0")
            from gi.repository import GLib, Gtk
            appind = None
            for mod in ("AyatanaAppIndicator3", "AppIndicator3"):
                try:
                    gi.require_version(mod, "0.1")
                    appind = getattr(__import__("gi.repository", fromlist=[mod]), mod)
                    break
                except (ValueError, ImportError, AttributeError):
                    continue
            if appind is None:
                self.why = "AppIndicator3 unavailable"
                self._ready.set()
                return
            icon = os.path.abspath(self.icon_path) if self.icon_path and os.path.isfile(self.icon_path) else "applications-development"
            ind = appind.Indicator.new("swampnet", icon, appind.IndicatorCategory.APPLICATION_STATUS)
            ind.set_status(appind.IndicatorStatus.ACTIVE)
            if hasattr(ind, "set_title"):
                ind.set_title(self.tooltip)
            menu = Gtk.Menu()
            for cmd_id, label in self.menu_items():
                if cmd_id is None:
                    menu.append(Gtk.SeparatorMenuItem())
                else:
                    it = Gtk.MenuItem(label=label)
                    it.connect("activate", lambda _w, c=cmd_id: self.handle_command(c))
                    menu.append(it)
            menu.show_all()
            ind.set_menu(menu)
            self._stop_cb = lambda: GLib.idle_add(Gtk.main_quit)
            self._added = True
            self._ready.set()
            Gtk.main()
        except Exception as e:  # noqa: BLE001
            self.why = str(e)
            self._added = False
            self._ready.set()

    def _run_qt(self):
        try:
            QtCore = QtGui = QtWidgets = None
            for pkg in ("PyQt6", "PySide6", "PyQt5"):
                try:
                    mod = __import__(pkg, fromlist=["QtCore", "QtGui", "QtWidgets"])
                    QtCore, QtGui, QtWidgets = mod.QtCore, mod.QtGui, mod.QtWidgets
                    break
                except Exception:  # noqa: BLE001
                    continue
            if QtWidgets is None:
                self.why = "Qt unavailable"
                self._ready.set()
                return
            app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["swampnet"])
            if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
                self.why = "system tray not available in this session"
                self._ready.set()
                return
            icon = QtGui.QIcon(self.icon_path) if self.icon_path and os.path.isfile(self.icon_path) else QtGui.QIcon()
            tray = QtWidgets.QSystemTrayIcon(icon)
            tray.setToolTip(self.tooltip)
            menu = QtWidgets.QMenu()
            actions = []
            for cmd_id, label in self.menu_items():
                if cmd_id is None:
                    menu.addSeparator()
                else:
                    act = menu.addAction(label)
                    act.triggered.connect(lambda _checked=False, c=cmd_id: self.handle_command(c))
                    actions.append(act)
            tray.setContextMenu(menu)
            tray.activated.connect(lambda reason: self.handle_command(self.click_id())
                                   if getattr(reason, "value", reason) in (2, 3) else None)
            tray.show()
            self._stop_cb = lambda: QtCore.QTimer.singleShot(0, lambda: (tray.hide(), app.quit()))
            self._added = True
            self._ready.set()
            (app.exec if hasattr(app, "exec") else app.exec_)()
        except Exception as e:  # noqa: BLE001
            self.why = str(e)
            self._added = False
            self._ready.set()

    def _run_pystray(self):
        try:
            import pystray
            from PIL import Image
            img = Image.open(self.icon_path) if self.icon_path and os.path.isfile(self.icon_path) else Image.new("RGBA", (64, 64), (56, 189, 248, 255))
            items = []
            for cmd_id, label in self.menu_items():
                if cmd_id is None:
                    items.append(pystray.Menu.SEPARATOR)
                else:
                    items.append(pystray.MenuItem(label, lambda _i, _it, c=cmd_id: self.handle_command(c),
                                                  default=(cmd_id == self.click_id())))
            icon = pystray.Icon("swampnet", img, self.tooltip, pystray.Menu(*items))
            self._stop_cb = icon.stop

            def setup(ic):
                ic.visible = True
                self._added = True
                self._ready.set()

            icon.run(setup=setup)
        except Exception as e:  # noqa: BLE001
            self.why = str(e)
            self._added = False
            self._ready.set()
