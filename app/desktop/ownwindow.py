"""Swampnet in a window of its own. On Windows it is pywebview showing the page
in WebView2. On Linux it is WebKitGTK, which the system itself has: see linwindow.py. What's said below about parts,
pins and events is Windows'.

Two halves:
  - OwnWindow (in Swampnet's own process): says whether it can work here, downloads the window's
    parts when asked, and opens, focuses or closes the window.
  - main() (`python ownwindow.py --show ...`, a process of its own): the window. Swampnet itself never
    loads .NET or the parts, and closing the window stops nothing.

The parts are pinned: exact files from files.pythonhosted.org (where PyPI keeps its files), each with
its size and SHA-256. They're downloaded only on a press in Settings. pip is never run. They go into
window-<id> in the data folder, which only the window's process puts on its path; the id changes with
the pins and the Python version, so new pins never overwrite files an open window is using.

The window is found again through named events ("Local\\SwampnetWindow-<data folder's id>-show"), not
by its title: an Explorer window on the swampnet folder has the same one.
"""
import ctypes
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile

try:
    from . import linwindow as LW
except ImportError:             # run as a program of its own
    import linwindow as LW

USER_AGENT = "Swampnet"
HOST = "files.pythonhosted.org"
BASE = "https://" + HOST + "/packages/"
TIMEOUT = 60
MAX_SECS = 900                      # one part taking longer than this is given up
MAX_UNPACKED = 40 * 1024 * 1024
MARKER = ".swampnet-window.json"    # in each folder Swampnet made: only those are used or removed
TITLE = "Swampnet"

# (file, size, SHA-256, path under BASE); the newest of each on PyPI, 2026-12-22
PARTS = (
    ("pywebview-6.2.1-py3-none-any.whl", 525463, "9d07275f53894ab4d5e2e0e996227193e7187dec276d9b624dccbce029216b46",
     "3d/25/9491695c22c4842c5b3903b4dc172e0eecf67a27c0af34a71512c9b76a0a/"),
    ("pythonnet-3.2.1-cp311.cp312.cp313.cp314.cp315-none-any.whl", 222572,
     "dd5668b74b0c903d9a24e1ba86f728fc490f8e919d56b3c24bf06739b9ee2b7f",
     "d8/dc/c96a542079a69d3d091e91808fc8aaf9a0d5e2f8e73a63560e4379134bb6/"),
    ("clr_loader-0.3.1-py3-none-any.whl", 55730, "cbad189de20d202a7d621956b0fc38049e13c9bf7ca2923441eff725cd121aa1",
     "5e/da/ec1a6e36624000b6df0dd61183c42342ee5814c073315e802cadaad04d2f/"),
    ("pycparser-3.12-py3-none-any.whl", 62600, "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
     "b6/ae/315bbeee126a769cbde43cf4908acb4b40408d8bf8bbf334dd7368d8dadf/"),
    ("bottle-0.13.5-py2.py3-none-any.whl", 104846, "34b4b21ca35a387d7870a5d05550620eb4eedc19210b8746040f809358f7ffa8",
     "e2/6c/8c8b179c5056c278d83fa087cb1b0eec264ee3c9b8dfe374038ea75b79fb/"),
    ("typing_extensions-4.16.0-py3-none-any.whl", 45571, "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
     "49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/"),
    ("proxy_tools-0.1.0.tar.gz", 2978, "ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010",
     "f2/cf/77d3e19b7fabd03895caca7857ef51e4c409e0ca6b37ee6e9f7daa50b642/"),
)
# cffi is built per Python version (64-bit Windows)
CFFI = {
    (3, 11): ("cffi-2.1.1-cp311-cp311-win_amd64.whl", 185096, "42f6930c31dc7f50732c9ae793c2786c7b6b044195967bbdde40bb9be81c4cc0",
              "73/c0/77ba02423c2f7d7091143c45cd49e0e6575c4c1967394bb542bd923a9b74/"),
    (3, 12): ("cffi-2.1.1-cp312-cp312-win_amd64.whl", 185919, "f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a",
              "d9/79/615cc094e2fb508cade7de88d3b4f6c4ec2bab695c97bce9153dc65aadf5/"),
    (3, 13): ("cffi-2.1.1-cp313-cp313-win_amd64.whl", 185688, "1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d",
              "60/a6/8b149b2c3f2e11aaa1618ef64500b45f50f22c57a977a4dff1aff1f91042/"),
    (3, 14): ("cffi-2.1.1-cp314-cp314-win_amd64.whl", 187949, "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48",
              "a7/06/1c3e01e3ba14c39f6d10bfbac52753b7e22259e38088e5cfe1d704918690/"),
}
SDIST_KEEP = {"proxy_tools-0.1.0/proxy_tools/__init__.py": "proxy_tools/__init__.py"}
NEEDED = ("webview/__init__.py", "clr.py", "clr_loader/__init__.py", "cffi/__init__.py", "bottle.py",
          "typing_extensions.py", "proxy_tools/__init__.py", "pycparser/__init__.py",
          "webview/lib/Microsoft.Web.WebView2.Core.dll", "webview/lib/Microsoft.Web.WebView2.WinForms.dll",
          "webview/lib/runtimes/win-x64/native/WebView2Loader.dll", "pythonnet/runtime/Python.Runtime.dll",
          "clr_loader/ffi/dlls/amd64/ClrLoader.dll")
LEFTOVER = re.compile(r"window-[0-9a-f]{10}\.(new|old)-\d+")      # half-made or replaced sets
FELL_BACK = 3                       # the window's exit code when it opened Swampnet another way itself
STARTED = "Swampnet's window is open"        # its log's line once the page is asked for
START_SECS = 40
HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = sys.platform.startswith("linux")


def why_not():
    """Why this PC can't have the window ("" = it can)."""
    if LINUX:
        return LW.why_not()
    if sys.platform != "win32":
        return "Swampnet's own window is for Windows and Linux."
    if platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize <= 2 ** 32:
        return "Swampnet's own window needs 64-bit (x64) Windows and Python."
    if sys.version_info[:2] not in CFFI or getattr(sys, "_is_gil_enabled", lambda: True)() is False:
        return "Swampnet's own window needs Python 3.11 to 3.14 (this is %d.%d)." % sys.version_info[:2]
    return ""


def pins():
    return PARTS + (CFFI[sys.version_info[:2]],)


def check_url(url):
    """Raises ValueError for any address the parts mustn't come from."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or (u.hostname or "").lower() != HOST or u.port not in (None, 443) or u.username or u.password:
        raise ValueError(f"not where the window's parts are downloaded from: {(u.hostname or url)[:60]}")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.build_opener(_Redirects()).open(req, timeout=TIMEOUT)


def _safe_member(name):
    """A package's member as path parts, or ValueError for one that would land elsewhere."""
    parts = name.split("/")
    if "\\" in name or ":" in name or "\x00" in name or not all(parts) or any(p in (".", "..") for p in parts):
        raise ValueError(f"a part holds an odd path: {name[:80]}")
    return parts


def unpack(name, data, out):
    """One checked package into the folder `out`. Returns {path: size} of what it wrote."""
    total, wrote = 0, {}

    def put(rel, blob):
        nonlocal total
        total += len(blob)
        if total > MAX_UNPACKED:
            raise ValueError("a part unpacks to too much")
        dest = os.path.join(out, *_safe_member(rel))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(blob)
        wrote[rel] = len(blob)
    if name.endswith(".whl"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                if i.file_size > MAX_UNPACKED:
                    raise ValueError("a part unpacks to too much")
                put(i.filename, z.read(i))
    else:                               # (proxy_tools has no wheel: its one module, nothing of its set-up run)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
            for src, rel in SDIST_KEEP.items():
                f = t.extractfile(src)
                put(rel, f.read(MAX_UNPACKED + 1))
    return wrote


class OwnWindow:
    """Swampnet's side: the parts, and opening the window."""

    def __init__(self, data_dir, log=print):
        self.data_dir, self.log = data_dir, log
        self.lock = threading.Lock()
        self.job = None             # {state running|done|failed, got, size, error}
        self.proc = None            # the window, when this Swampnet opened it

    # ------------------------------------------------------------ the parts

    def folder(self):
        ident = hashlib.sha256(json.dumps([p[2] for p in pins()]).encode()).hexdigest()[:10]
        return os.path.join(self.data_dir, "window-" + ident)

    def installed(self):
        """Every file as it was put there (an antivirus may take a DLL away: then they're offered again)."""
        if why_not():
            return False
        if LINUX:
            return bool(LW.python())
        d = self.folder()
        try:
            with open(os.path.join(d, MARKER), encoding="utf-8") as f:
                files = json.load(f)["files"]
            return bool(files) and all(os.path.getsize(os.path.join(d, *n.split("/"))) == size for n, size in files.items())
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def info(self, look=False):
        """look (Linux): find out what the system has, which takes a moment; else installed is None until
        something has (the settings mustn't wait for it)."""
        why = why_not()
        if LINUX:
            if look and not why:
                LW.python()
            return dict(supported=not why, why=why, system=True, installed=False if why else LW.known(), job=None, host="", size=0,
                        command=LW.how_to())
        with self.lock:
            job = dict(self.job) if self.job else None
        return dict(supported=not why, why=why, installed=self.installed(), job=job, host=HOST,
                    size=0 if why else sum(p[1] for p in pins()))

    def get(self, on_done=None):
        """Download the parts in the background. on_done(error or "") when finished."""
        why = why_not()
        if why:
            raise ValueError(why)
        if LINUX:
            raise ValueError("on Linux the window's parts are packages of your system")
        with self.lock:
            if self.job and self.job["state"] == "running":
                raise ValueError("The window's parts are already downloading.")
            size = sum(p[1] for p in pins())
            have = self.installed()     # (pressed on a page that didn't know yet: an open window uses them)
            job = self.job = dict(state="done" if have else "running", got=size if have else 0, size=size, error=None)
        if have:
            if on_done:
                on_done("")
            return dict(job)
        threading.Thread(target=self._get, args=(job, on_done), daemon=True, name="window-parts").start()
        return dict(job)

    def _get(self, job, on_done):
        final = self.folder()
        work = f"{final}.new-{os.getpid()}"
        error = ""
        try:
            shutil.rmtree(work, ignore_errors=True)
            os.makedirs(work)
            files = {}
            self.log(f"Own window: downloading its parts from {HOST}")
            for name, size, digest, where in pins():
                data = self._fetch(BASE + where + urllib.parse.quote(name), size, job)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(f"{name} isn't the file Swampnet knows (its SHA-256 differs): not used")
                files.update(unpack(name, data, work))
            missing = [n for n in NEEDED if n not in files]
            if missing:
                raise ValueError(f"the parts lack {missing[0]}")
            with open(os.path.join(work, MARKER), "w", encoding="utf-8") as f:
                json.dump(dict(parts=[p[0] for p in pins()], when=int(time.time()), files=files), f)
            if os.path.isdir(final):            # (an incomplete one: aside whole, or not at all)
                old = f"{final}.old-{os.getpid()}"
                shutil.rmtree(old, ignore_errors=True)
                os.rename(final, old)
                try:
                    os.rename(work, final)
                except OSError:
                    os.rename(old, final)
                    raise
            else:
                os.rename(work, final)
            self._prune(final)
            job.update(state="done")
            self.log("Own window: its parts are ready")
        except Exception as e:  # noqa: BLE001 - every failure is the job's, said on the page
            error = str(getattr(e, "reason", None) or e or e.__class__.__name__)[:300]
            job.update(state="failed", error=error)
            self.log(f"Own window: its parts weren't installed: {error}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if on_done:
            on_done(error)

    def _fetch(self, url, size, job):
        out, t0 = bytearray(), time.time()
        with _open(url) as r:
            while True:
                if time.time() - t0 > MAX_SECS:
                    raise ValueError("the download took too long: given up")
                b = r.read(65536)
                if not b:
                    break
                out += b
                if len(out) > size:
                    raise ValueError("a file is bigger than it should be: not used")
                job["got"] += len(b)
        if len(out) != size:
            raise ValueError(f"the download stopped at {len(out)} of {size} bytes")
        return bytes(out)

    def _prune(self, keep):
        """Older parts Swampnet made (another version's) and leftovers, unless a window is open: it may
        use them (an update leaves it open). Then they go after the next download."""
        if is_open(self.data_dir):
            return
        try:
            entries = [e for e in os.scandir(self.data_dir) if e.is_dir(follow_symlinks=False)]
        except OSError:
            return
        for e in entries:
            if LEFTOVER.fullmatch(e.name):
                shutil.rmtree(e.path, ignore_errors=True)
            elif re.fullmatch(r"window-[0-9a-f]{10}", e.name) and e.path != keep and os.path.isfile(os.path.join(e.path, MARKER)):
                old = f"{e.path}.old-{os.getpid()}"
                try:
                    os.rename(e.path, old)      # (Windows refuses while a file in it is in use)
                except OSError:
                    continue
                shutil.rmtree(old, ignore_errors=True)

    # ------------------------------------------------------------ the window

    def open(self, url, icon="", reload=False):
        """Open the window, or bring the open one to the front. False when it can't (no parts)."""
        if LINUX:
            return self._open_linux(url, reload)
        if not self.installed():
            return False
        note_url(self.data_dir, url)
        if signal(self.data_dir, "reload" if reload else "show"):
            return True
        logs = os.path.join(self.data_dir, "logs")
        os.makedirs(logs, exist_ok=True)
        out_path = os.path.join(logs, "window.log")
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYWEBVIEW_LOG="warning",
                   PYTHONIOENCODING="utf-8:backslashreplace")
        env.pop("PYTHONPATH", None)
        with open(out_path, "wb") as out:
            proc = subprocess.Popen(
                [sys.executable, "-u", os.path.abspath(__file__), "--show", "--url", url, "--data", self.data_dir,
                 "--parts", self.folder(), "--icon", icon],
                cwd=self.data_dir, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.proc = proc
        threading.Thread(target=self._watch, args=(proc, out_path, url), daemon=True, name="own-window").start()
        return True

    def _open_linux(self, url, reload):
        """The same with linwindow.py, in a Python that has the system's GTK and WebKit."""
        if why_not():
            return False
        env = dict(os.environ)
        # (the desktop's word that the user just started something, for one window: the one opened or shown now)
        token = env.get("XDG_ACTIVATION_TOKEN") or env.get("DESKTOP_STARTUP_ID") or ""
        note_url(self.data_dir, url)
        if not signal(self.data_dir, "reload" if reload else "show", token):
            python = LW.python() if LW.has_display() else ""
            if not python:
                return False
            logs = os.path.join(self.data_dir, "logs")
            os.makedirs(logs, exist_ok=True)
            out_path = os.path.join(logs, "window.log")
            with open(out_path, "wb") as out:
                # (a session of its own: Ctrl+C in Swampnet's terminal is for Swampnet, which then closes the window)
                proc = subprocess.Popen(
                    [python, "-I", "-B", "-u", os.path.join(HERE, "linwindow.py"), "--show", "--url", url, "--data", self.data_dir],
                    cwd=self.data_dir, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True,
                    start_new_session=True)
            self.proc = proc
            threading.Thread(target=self._watch, args=(proc, out_path, url), daemon=True, name="own-window").start()
        for k in ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID"):
            os.environ.pop(k, None)
        return True

    def stay(self, secs=START_SECS + 5):
        """For a program that ends once it has opened the window (opener.py): waits until it's up, or has ended."""
        proc, end = self.proc, time.monotonic() + secs
        while proc and time.monotonic() < end:
            if proc.poll() is not None:
                time.sleep(1)       # (_watch opens the browser, if need be)
                return
            try:
                with open(os.path.join(self.data_dir, "logs", "window.log"), encoding="utf-8", errors="replace") as f:
                    if STARTED in f.read().splitlines():
                        return
            except OSError:
                pass
            time.sleep(0.2)

    def _watch(self, proc, out_path, url):
        """Say why the window ended, when it wasn't closed; and open Swampnet another way when it never
        came up (.NET can end the process without the window's own code getting to that)."""
        code = proc.wait()
        if not code or self.proc is not proc:
            return
        try:
            with open(out_path, encoding="utf-8", errors="replace") as f:
                lines = [x.strip() for x in f.read().splitlines() if x.strip()]
        except OSError:
            lines = []
        if STARTED in lines:
            return self.log(f"Own window: it stopped by itself (exit code {code}); {out_path} may say why")
        self.log("Own window: it couldn't open, so Swampnet opened another way: " + (lines[-1] if lines else f"exit code {code}"))
        if code != FELL_BACK:
            fallback(url)

    def close(self):
        """Ask the window to close (Swampnet is stopping); one still starting gets 2 seconds."""
        proc, self.proc = self.proc, None
        try:
            for _ in range(20):
                if signal(self.data_dir, "close") or proc is None or proc.poll() is not None:
                    return
                time.sleep(0.1)
            proc.terminate()
        except Exception:  # noqa: BLE001 - never in the way of stopping
            pass


# ---------------------------------------------------------------- between the two (Win32; Linux: linwindow.signal)

EVENTS = ("show", "reload", "close")


def event_name(data_dir, what):
    ident = hashlib.sha256(os.path.normcase(os.path.abspath(data_dir)).encode("utf-8")).hexdigest()[:12]
    return f"Local\\SwampnetWindow-{ident}-{what}"


def _k32():
    from ctypes import wintypes as wt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.argtypes, k.CreateEventW.restype = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR], wt.HANDLE
    k.OpenEventW.argtypes, k.OpenEventW.restype = [wt.DWORD, wt.BOOL, wt.LPCWSTR], wt.HANDLE
    k.SetEvent.argtypes, k.SetEvent.restype = [wt.HANDLE], wt.BOOL
    k.CloseHandle.argtypes, k.CloseHandle.restype = [wt.HANDLE], wt.BOOL
    k.WaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD]
    k.WaitForMultipleObjects.restype = wt.DWORD
    return k


def note_url(data_dir, url):
    """Swampnet's address for a window that's open already (the port may have changed since)."""
    path = os.path.join(data_dir, "webview", "address.txt")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(url)
    except OSError:
        pass


def noted_url(data_dir, url):
    try:
        with open(os.path.join(data_dir, "webview", "address.txt"), encoding="utf-8") as f:
            got = f.read(300).strip()
    except (OSError, ValueError):
        return url
    return got if got.startswith("http://") else url


def is_open(data_dir):
    if LINUX:
        return LW.signal(data_dir, "")
    if sys.platform != "win32":
        return False
    k = _k32()
    h = k.OpenEventW(0x0002, False, event_name(data_dir, "show"))
    if h:
        k.CloseHandle(h)
    return bool(h)


def signal(data_dir, what, token=""):
    """Tell the open window to show, reload or close. False when there's none."""
    if LINUX:
        return LW.signal(data_dir, what, token)
    if sys.platform != "win32":
        return False
    k = _k32()
    h = k.OpenEventW(0x0002, False, event_name(data_dir, what))          # EVENT_MODIFY_STATE
    if not h:
        return False
    try:
        if what != "close":     # (Windows lets only the program you just used hand the front over)
            ctypes.WinDLL("user32").AllowSetForegroundWindow(ctypes.c_uint32(0xFFFFFFFF))
        return bool(k.SetEvent(h))
    finally:
        k.CloseHandle(h)


# ---------------------------------------------------------------- the window's own process

def webview2_there():
    """Is Microsoft's WebView2 Runtime installed? (Without it pywebview would fall back to
    Internet Explorer's engine, which can't show Swampnet.)"""
    import winreg
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node" + "\\" + key),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key), (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + key)):
        try:
            with winreg.OpenKey(root, path) as k:
                if str(winreg.QueryValueEx(k, "pv")[0] or "0.0.0.0") != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def own_url(url, again=0):
    """Swampnet's address as its own window opens it.
    again: a number that makes it a new address, as WebView2 does nothing when sent where it already is."""
    return url.rstrip("/") + "/?window=own" + (f"&again={again}" if again else "")


def app_url(url):
    """The same for an Edge or Chrome window without tabs, which closes itself when a newer one or the own window opens."""
    return url.rstrip("/") + "/?window=app"


def fallback(url):
    """Without WebView2: an Edge window without tabs, else the browser."""
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        edge = os.path.join(base or "", "Microsoft", "Edge", "Application", "msedge.exe")
        if base and os.path.isfile(edge):
            subprocess.Popen([edge, "--app=" + app_url(url)], close_fds=True)
            return
    import webbrowser
    webbrowser.open(url)


def _windows(ours):
    """The visible windows called exactly Swampnet whose process id passes ours()."""
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    u.EnumWindows.argtypes = [proc, wt.LPARAM]
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [wt.HWND]
    found = []

    def each(hwnd, _):
        pid, text = wt.DWORD(), ctypes.create_unicode_buffer(64)
        if u.IsWindowVisible(hwnd):
            u.GetWindowTextW(hwnd, text, 64)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if text.value == TITLE and ours(pid.value):
                found.append(hwnd)
        return True
    u.EnumWindows(proc(each), 0)
    return found


def _to_front(ours=lambda pid: pid == os.getpid()):
    """A window, this process's own unless told otherwise, restored and brought to the front. False when there's none."""
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    for f in (u.IsIconic, u.SetForegroundWindow):
        f.argtypes = [wt.HWND]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    for hwnd in _windows(ours)[:1]:
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)       # SW_RESTORE
        u.SetForegroundWindow(hwnd)
        return True
    return False


def program_of(pid):
    """The file name of a process's program, in lowercase, or ""."""
    from ctypes import wintypes as wt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        path, size = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        return path.value.rpartition("\\")[2].lower() if k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(h)


def browser_to_front():
    """Bring Swampnet's Edge or Chrome window to the front. False when there's none. (A tab's window has a longer title.)"""
    return sys.platform == "win32" and _to_front(lambda pid: program_of(pid) in ("msedge.exe", "chrome.exe"))


def close_browser():
    """Close Swampnet's Edge or Chrome app window(s) when quitting. (A tab's window has a longer title.)"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    found = _windows(lambda pid: program_of(pid) in ("msedge.exe", "chrome.exe"))
    for hwnd in found:
        u.PostMessageW(hwnd, 0x0010, 0, 0)       # WM_CLOSE
    return bool(found)


TITLE_BAR = {True: ("#f4f8f6", "#1e2a26"), False: ("#192220", "#d6e0dd")}      # --panel and --ink in style.css, light and dark


def _color(html):
    return int(html[5:7] + html[3:5] + html[1:3], 16)       # Windows wants blue, green, red


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_uint32)]


class _WinAPI:
    """JS bridge for Swampnet's integrated frameless title bar on Windows."""
    def __init__(self):
        self._win = None
        self._saved = None

    def _hwnd(self):
        try:
            if self._win is not None and getattr(self._win, "native", None) is not None:
                h = int(self._win.native.Handle.ToInt64())
                if h:
                    return h
        except Exception:  # noqa: BLE001 - fall back to enumerating this process's windows
            pass
        found = _windows(lambda pid: pid == os.getpid())
        return found[0] if found else None

    def minimize(self):
        if self._win:
            self._win.minimize()

    def close(self):
        if self._win:
            self._win.destroy()

    def is_maximized(self):
        return self._saved is not None

    def get_rect(self):
        hwnd = self._hwnd()
        if not hwnd:
            return None
        u = ctypes.WinDLL("user32", use_last_error=True)
        rc = _RECT()
        u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
        if not u.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        return {"x": rc.left, "y": rc.top, "w": rc.right - rc.left, "h": rc.bottom - rc.top}

    def set_pos(self, x, y):
        hwnd = self._hwnd()
        if not hwnd or self._saved is not None:
            return
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos(hwnd, None, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE

    def set_rect(self, x, y, w, h):
        hwnd = self._hwnd()
        if not hwnd or self._saved is not None:
            return
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos(hwnd, None, int(x), int(y), max(420, int(w)), max(480, int(h)), 0x0004 | 0x0010)  # SWP_NOZORDER | SWP_NOACTIVATE

    def toggle_maximize(self):
        hwnd = self._hwnd()
        if not hwnd:
            return False
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        if self._saved is not None:
            x, y, w, h = self._saved
            self._saved = None
            u.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x0020)
            return False
        cur = self.get_rect()
        u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        mon = u.MonitorFromWindow(hwnd, 2)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
        if cur and mon and u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            self._saved = (cur["x"], cur["y"], cur["w"], cur["h"])
            wk = mi.rcWork
            u.SetWindowPos(hwnd, None, wk.left, wk.top, wk.right - wk.left, wk.bottom - wk.top, 0x0004 | 0x0020)
            return True
        return False


def _match_title_bar():
    """The title bar in the page's own colors, so the two look like one. Windows 11 only; also ensures taskbar minimize works."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            light = bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        light = True
    back, ink = TITLE_BAR[light]
    u = ctypes.WinDLL("user32", use_last_error=True)
    get_long = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
    set_long = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
    get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t
    dwm = ctypes.WinDLL("dwmapi")
    dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    for hwnd in _windows(lambda pid: pid == os.getpid()):
        style = get_long(hwnd, -16)             # GWL_STYLE
        if not (style & 0x00020000):            # WS_MINIMIZEBOX (lets taskbar click minimize/restore frameless windows)
            set_long(hwnd, -16, style | 0x00020000)
        # dark buttons (20), border (34), title bar (35) and its text (36)
        for what, value in ((20, int(not light)), (34, _color(back)), (35, _color(back)), (36, _color(ink))):
            dwm.DwmSetWindowAttribute(hwnd, what, ctypes.byref(ctypes.c_uint32(value)), 4)


def show(url, data_dir, parts, icon):
    k = _k32()
    first = k.CreateEventW(None, False, False, event_name(data_dir, EVENTS[0]))
    if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS: opened twice at once
        signal(data_dir, "show")
        return 0
    from ctypes import wintypes as wt
    handles = (wt.HANDLE * len(EVENTS))(first, *[k.CreateEventW(None, False, False, event_name(data_dir, e)) for e in EVENTS[1:]])
    try:
        if not webview2_there():
            raise RuntimeError("Microsoft's WebView2 Runtime isn't installed on this PC")
        # (the parts mustn't find Swampnet's own modules)
        sys.path[:] = [parts] + [p for p in sys.path if p and os.path.abspath(p) != HERE]
        ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p("Swampnet.Window"))
        import webview
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True              # (a Save As box, for any the page doesn't hand over)
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
        webview.settings["ALLOW_FILE_URLS"] = False
        api = _WinAPI()
        window = webview.create_window(TITLE, own_url(url), width=1280, height=860, min_size=(420, 480),
                                       background_color="#111817", text_select=True, zoomable=True,
                                       frameless=True, easy_drag=False, js_api=api)
        api._win = window
        engine = []

        def only_webview2(renderer):        # (pywebview's own check is stricter: never Internet Explorer's engine)
            engine.append(renderer)
            return renderer == "edgechromium"
        window.events.initialized += only_webview2

        def started():
            if window.events.request_sent.wait(START_SECS):     # WebView2 runs: it has asked for the page
                print(STARTED)
            elif not window.events.closed.is_set():
                fallback(url)
                print(f"WebView2 didn't start within {START_SECS} seconds")
                sys.stdout.flush()
                os._exit(FELL_BACK)
        threading.Thread(target=started, daemon=True).start()

        def listen():
            window.events.shown.wait(60)
            try:
                _match_title_bar()
            except Exception as e:  # noqa: BLE001 - only looks
                print(e)
            at = url
            while True:
                n = k.WaitForMultipleObjects(len(EVENTS), handles, False, 0xFFFFFFFF)
                if n >= len(EVENTS):
                    return
                try:
                    if EVENTS[n] == "close":
                        window.destroy()
                        return
                    now = noted_url(data_dir, url)
                    if EVENTS[n] == "reload" or now != at:
                        at = now
                        window.load_url(own_url(at, again=time.time_ns()))
                    _to_front()
                except Exception as e:  # noqa: BLE001 - a window that's closing
                    print(e)
        threading.Thread(target=listen, daemon=True).start()
        # debug: what gives the window the right-click menu, F5 and Ctrl+F (pywebview turns them off otherwise)
        webview.start(gui="edgechromium", debug=True, private_mode=False, storage_path=os.path.join(data_dir, "webview"),
                      icon=icon)
        if engine != ["edgechromium"]:
            raise RuntimeError("WebView2 or .NET Framework 4.6.2 is missing or too old on this PC")
        return 0
    except Exception as e:  # noqa: BLE001 - whatever is wrong, Swampnet still opens
        fallback(url)
        print(f"{e.__class__.__name__}: {e}")
        return FELL_BACK
    finally:
        for h in handles:
            if h:
                k.CloseHandle(h)


def main(argv):
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--show", action="store_true", required=True)
    for a in ("--url", "--data", "--parts"):
        p.add_argument(a, required=True)
    p.add_argument("--icon", default="")
    a = p.parse_args(argv)
    code = show(a.url, a.data, a.parts, a.icon)
    sys.stdout.flush()
    os._exit(code)          # (.NET's threads mustn't keep the process after its window)


if __name__ == "__main__":
    main(sys.argv[1:])
