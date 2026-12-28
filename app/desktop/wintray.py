"""The Windows tray icon, with nothing to install.

It opens Swampnet, stops the agents, shows or hides the black log window, and
quits Swampnet. Win32 is only loaded when start() runs on Windows.
"""

import ctypes
import os
import sys
import threading

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_COMMAND = 0x0111
WM_CONTEXTMENU = 0x007B
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_APP = 0x8000
WM_TRAY = WM_APP + 1

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
IDI_APPLICATION = 32512
SM_CXSMICON = 49
SM_CYSMICON = 50

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

MB_OK = 0x00000000
MB_YESNO = 0x00000004
MB_ICONERROR = 0x00000010
MB_ICONQUESTION = 0x00000020
MB_ICONWARNING = 0x00000030
MB_ICONINFORMATION = 0x00000040
MB_DEFBUTTON2 = 0x00000100
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
IDYES = 6

CTRL_C_EVENT = 0
CTRL_BREAK_EVENT = 1
CTRL_CLOSE_EVENT = 2
CTRL_LOGOFF_EVENT = 5
CTRL_SHUTDOWN_EVENT = 6

ID_TOGGLE = 900
ID_QUIT = 901

_W32 = None


def _win32():
    """Lazily bind Win32 structures and functions on Windows."""
    global _W32
    if _W32 is not None:
        return _W32
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    CTRL_HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    s32 = ctypes.WinDLL("shell32", use_last_error=True)

    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetConsoleWindow.argtypes = []
    k32.GetConsoleWindow.restype = wintypes.HWND
    k32.SetConsoleCtrlHandler.argtypes = [CTRL_HANDLER, wintypes.BOOL]
    k32.SetConsoleCtrlHandler.restype = wintypes.BOOL

    u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    u32.RegisterClassExW.restype = wintypes.ATOM
    u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    u32.UnregisterClassW.restype = wintypes.BOOL
    u32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    u32.CreateWindowExW.restype = wintypes.HWND
    u32.DestroyWindow.argtypes = [wintypes.HWND]
    u32.DestroyWindow.restype = wintypes.BOOL
    u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u32.GetMessageW.restype = ctypes.c_int
    u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u32.TranslateMessage.restype = wintypes.BOOL
    u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u32.DispatchMessageW.restype = LRESULT
    u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u32.PostMessageW.restype = wintypes.BOOL
    u32.PostQuitMessage.argtypes = [ctypes.c_int]
    u32.PostQuitMessage.restype = None
    u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u32.DefWindowProcW.restype = LRESULT
    u32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    u32.RegisterWindowMessageW.restype = wintypes.UINT
    u32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    u32.LoadImageW.restype = wintypes.HANDLE
    u32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    u32.LoadIconW.restype = wintypes.HICON
    u32.DestroyIcon.argtypes = [wintypes.HICON]
    u32.DestroyIcon.restype = wintypes.BOOL
    u32.GetSystemMetrics.argtypes = [ctypes.c_int]
    u32.GetSystemMetrics.restype = ctypes.c_int
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.ShowWindow.restype = wintypes.BOOL
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [wintypes.HWND]
    u32.IsIconic.restype = wintypes.BOOL
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.SetForegroundWindow.restype = wintypes.BOOL
    u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u32.GetCursorPos.restype = wintypes.BOOL
    u32.CreatePopupMenu.argtypes = []
    u32.CreatePopupMenu.restype = wintypes.HMENU
    u32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    u32.AppendMenuW.restype = wintypes.BOOL
    u32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    u32.SetMenuDefaultItem.restype = wintypes.BOOL
    u32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
    ]
    u32.TrackPopupMenu.restype = ctypes.c_int
    u32.DestroyMenu.argtypes = [wintypes.HMENU]
    u32.DestroyMenu.restype = wintypes.BOOL
    u32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    u32.MessageBoxW.restype = ctypes.c_int

    s32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    s32.Shell_NotifyIconW.restype = wintypes.BOOL

    class _NS:
        pass

    ns = _NS()
    ns.wintypes = wintypes
    ns.WNDPROC = WNDPROC
    ns.CTRL_HANDLER = CTRL_HANDLER
    ns.WNDCLASSEXW = WNDCLASSEXW
    ns.NOTIFYICONDATAW = NOTIFYICONDATAW
    ns.k32 = k32
    ns.u32 = u32
    ns.s32 = s32
    _W32 = ns
    return ns


class Tray:
    """Windows system tray icon and console window visibility controller."""

    def __init__(self, icon_path, actions, on_quit, confirm_quit=None, tooltip="Swampnet", console_hwnd=None,
                 ask_fn=None, info_fn=None, notify_fn=None):
        """actions: [(id, label, fn(tray))]; a double-click runs the first. confirm_quit: () -> a question, or ""."""
        self.icon_path, self.tooltip = icon_path, tooltip[:127]
        self._actions, self._on_stop, self._confirm_stop = actions, on_quit, confirm_quit
        self._explicit_console = console_hwnd
        self._ask_fn, self._info_fn, self._notify_fn = ask_fn, info_fn, notify_fn
        self._console = None
        self._w32 = None
        self._hwnd = None
        self._hinst = None
        self._hicon = None
        self._own_icon = False
        self._cls_name = f"SwampnetTray_{id(self)}"
        self._taskbar_msg = 0
        self._wndproc = None
        self._ctrl_cb = None
        self._added = False
        self._confirming = False
        self._stopping = False
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread = None

    def start(self, timeout=5.0):
        """Start the Win32 tray message loop thread; return True if the tray icon was added."""
        if sys.platform != "win32":
            return False
        w32 = _win32()
        self._w32 = w32
        self._console = self._explicit_console if self._explicit_console is not None else w32.k32.GetConsoleWindow()
        if self._explicit_console is None:
            self._ctrl_cb = w32.CTRL_HANDLER(self._on_ctrl)
            w32.k32.SetConsoleCtrlHandler(self._ctrl_cb, True)
        self._thread = threading.Thread(target=self._run, name="wintray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self._added

    def stop(self):
        """Remove the tray icon and stop the Win32 message loop (idempotent)."""
        w32 = self._w32
        if not w32:
            return
        with self._lock:
            self._stopping = True
        self._remove_icon()
        hwnd = self._hwnd
        if hwnd:
            w32.u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.0)
        if self._ctrl_cb is not None:
            w32.k32.SetConsoleCtrlHandler(self._ctrl_cb, False)
            self._ctrl_cb = None

    def console_visible(self):
        """Return True when the managed console window is currently visible."""
        if not self._w32 or not self._console:
            return False
        return bool(self._w32.u32.IsWindowVisible(self._console))

    def show_console(self):
        """Show and focus the managed console window."""
        if not self._w32 or not self._console:
            return False
        u32 = self._w32.u32
        cmd = SW_RESTORE if u32.IsIconic(self._console) else SW_SHOW
        u32.ShowWindow(self._console, cmd)
        u32.SetForegroundWindow(self._console)
        return True

    def hide_console(self):
        """Hide the managed console window."""
        if not self._w32 or not self._console:
            return False
        self._w32.u32.ShowWindow(self._console, SW_HIDE)
        return True

    def toggle_console(self):
        """Toggle console visibility and return the new visible state."""
        if self.console_visible():
            self.hide_console()
            return False
        self.show_console()
        return True

    def is_stopping(self):
        """Return True once the tray has started shutting down."""
        with self._lock:
            return self._stopping

    def shown(self):
        """Is the icon there?"""
        return self._added

    def menu_items(self):
        """[(command, label)], or (None, "") for a line between."""
        toggle = "Hide log window" if self.console_visible() else "Show log window"
        return [(i, label) for i, label, _ in self._actions] + [(ID_TOGGLE, toggle), (None, ""), (ID_QUIT, "Quit Swampnet")]

    def handle_command(self, cmd_id):
        if cmd_id == ID_TOGGLE:
            self.toggle_console()
        elif cmd_id == ID_QUIT:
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

    def ask_yes_no(self, message, title, warning=True):
        """Ask a Yes/No question using MessageBoxW or an injected test callback."""
        if self._ask_fn is not None:
            return bool(self._ask_fn(message, title))
        icon = MB_ICONWARNING if warning else MB_ICONQUESTION
        btn2 = MB_DEFBUTTON2 if warning else 0
        flags = MB_YESNO | icon | btn2 | MB_SETFOREGROUND | MB_TOPMOST
        return self._w32.u32.MessageBoxW(None, message, title, flags) == IDYES

    def show_message(self, message, title="Swampnet", error=False):
        """Show an informational or error dialog using MessageBoxW or an injected test callback."""
        if self._info_fn is not None:
            self._info_fn(message, title, error)
            return
        icon = MB_ICONERROR if error else MB_ICONINFORMATION
        flags = MB_OK | icon | MB_SETFOREGROUND | MB_TOPMOST
        self._w32.u32.MessageBoxW(None, message, title, flags)

    def _finish_stop(self):
        self._remove_icon()
        if self._hwnd:
            self._w32.u32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._on_stop:
            self._spawn(self._on_stop)

    def _request_stop(self):
        with self._lock:
            if self._stopping or self._confirming:
                return
            self._confirming = True
        try:
            if self._confirm_stop:
                msg = self._confirm_stop()
                if msg and not self.ask_yes_no(msg, "Quit Swampnet"):
                    return
            with self._lock:
                self._stopping = True
        finally:
            with self._lock:
                self._confirming = False
        self._finish_stop()

    def _on_ctrl(self, ctrl_type):
        if ctrl_type in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT):
            self._remove_icon()
            with self._lock:
                already = self._stopping
                self._stopping = True
            if not already and self._on_stop:
                try:
                    self._on_stop()
                except Exception:  # noqa: BLE001
                    pass
            return False
        if ctrl_type in (CTRL_C_EVENT, CTRL_BREAK_EVENT):
            self._remove_icon()
            return False
        return False

    def _nid(self):
        w32 = self._w32
        nid = w32.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(w32.NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.tooltip
        return nid

    def _notify(self, msg, nid):
        if self._notify_fn is not None:
            return bool(self._notify_fn(msg, nid))
        return bool(self._w32.s32.Shell_NotifyIconW(msg, ctypes.byref(nid)))

    def _add_icon(self):
        if not self._hwnd or not self._hicon:
            return False
        ok = self._notify(NIM_ADD, self._nid())
        if ok:
            self._added = True
        return ok

    def _remove_icon(self):
        with self._lock:
            if not self._added or not self._hwnd:
                return
            self._added = False
            hwnd = self._hwnd
        nid = self._w32.NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(self._w32.NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        self._notify(NIM_DELETE, nid)

    def _load_icon(self):
        u32 = self._w32.u32
        cx = u32.GetSystemMetrics(SM_CXSMICON) or 16
        cy = u32.GetSystemMetrics(SM_CYSMICON) or 16
        if self.icon_path and os.path.isfile(self.icon_path):
            h = u32.LoadImageW(None, self.icon_path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            if h:
                self._hicon = h
                self._own_icon = True
                return
        self._hicon = u32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, self._w32.wintypes.LPCWSTR))
        self._own_icon = False

    def _create_menu(self):
        u32 = self._w32.u32
        menu = u32.CreatePopupMenu()
        if not menu:
            return None
        for cid, label in self.menu_items():
            if cid is None:
                u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            else:
                u32.AppendMenuW(menu, MF_STRING, cid, label)
        u32.SetMenuDefaultItem(menu, self._actions[0][0], 0)
        return menu

    def _show_menu(self):
        with self._lock:
            if self._stopping or self._confirming:
                return
        u32 = self._w32.u32
        menu = self._create_menu()
        if not menu:
            return
        try:
            pt = self._w32.wintypes.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            u32.SetForegroundWindow(self._hwnd)
            cmd = u32.TrackPopupMenu(
                menu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD,
                pt.x, pt.y, 0, self._hwnd, None,
            )
            u32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
            if cmd:
                self.handle_command(cmd)
        finally:
            u32.DestroyMenu(menu)

    def _proc(self, hwnd, msg, wparam, lparam):
        u32 = self._w32.u32
        if msg == WM_TRAY:
            ev = lparam & 0xFFFF
            if ev == WM_LBUTTONDBLCLK:
                self.handle_command(self._actions[0][0])
            elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_menu()
            return 0
        if msg == WM_COMMAND:
            self.handle_command(wparam & 0xFFFF)
            return 0
        if self._taskbar_msg and msg == self._taskbar_msg:
            self._add_icon()
            return 0
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg == WM_ENDSESSION:
            if wparam:
                self._remove_icon()
                with self._lock:
                    already = self._stopping
                    self._stopping = True
                if not already and self._on_stop:
                    self._spawn(self._on_stop)
            return 0
        if msg == WM_CLOSE:
            self._remove_icon()
            u32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            u32.PostQuitMessage(0)
            return 0
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        w32 = self._w32
        u32 = w32.u32
        self._hinst = w32.k32.GetModuleHandleW(None)
        self._taskbar_msg = u32.RegisterWindowMessageW("TaskbarCreated")
        self._wndproc = w32.WNDPROC(self._proc)
        wc = w32.WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(w32.WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self._hinst
        wc.lpszClassName = self._cls_name
        atom = u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return
        try:
            self._hwnd = u32.CreateWindowExW(
                0, self._cls_name, "Swampnet Tray", 0,
                0, 0, 0, 0, None, None, self._hinst, None,
            )
            if not self._hwnd:
                self._ready.set()
                return
            self._load_icon()
            added = self._add_icon()
            if added and self._console:
                self.hide_console()
            self._ready.set()
            if not added:
                u32.DestroyWindow(self._hwnd)
                return
            msg = w32.wintypes.MSG()
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._remove_icon()
            self._hwnd = None
            if self._own_icon and self._hicon:
                u32.DestroyIcon(self._hicon)
                self._hicon = None
            u32.UnregisterClassW(self._cls_name, self._hinst)
            self._ready.set()
