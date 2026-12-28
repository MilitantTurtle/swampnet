"""A tray icon on Linux without any library: the two D-Bus interfaces the desktops' trays go by
(org.kde.StatusNotifierItem for the icon, com.canonical.dbusmenu for its menu), spoken over the session bus.

  - Bus: just enough of a D-Bus client. It connects to this user's session bus only (a socket on this PC).
  - Item: the icon. run() registers it with the desktop's tray and answers what the tray asks. When the tray comes
    later (GNOME's extension switched on, the panel started again), the icon is registered then.

lintray.py uses it; the menu's lines and what they do are its Tray's.
"""
import os
import socket
import struct
import threading
import urllib.parse
import zlib

WATCHER, WATCHER_PATH = "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
ITEM, ITEM_PATH = "org.kde.StatusNotifierItem", "/StatusNotifierItem"
MENU, MENU_PATH = "com.canonical.dbusmenu", "/MenuBar"
DBUS, DBUS_PATH = "org.freedesktop.DBus", "/org/freedesktop/DBus"
PROPS = "org.freedesktop.DBus.Properties"
MOST = 16 * 1024 * 1024         # bytes in a message
CALL_SECS = 5
CALL, REPLY, ERROR, SIGNAL = 1, 2, 3, 4


class BusError(OSError):
    pass


# ---------------------------------------------------------------- D-Bus values
# As Python: numbers, str, bytes for ay, list for other arrays, dict for a{..}, tuple for (..), (signature, value) for v

_NUM = {"y": ("B", 1), "n": ("h", 2), "q": ("H", 2), "i": ("i", 4), "u": ("I", 4), "x": ("q", 8), "t": ("Q", 8), "d": ("d", 8)}
_ALIGN = {"y": 1, "g": 1, "v": 1, "n": 2, "q": 2, "x": 8, "t": 8, "d": 8, "(": 8, "{": 8}


def split(sig):
    """A signature's complete types: "a{sv}(ii)s" -> ["a{sv}", "(ii)", "s"]."""
    out, i = [], 0
    while i < len(sig):
        start = i
        while i < len(sig) and sig[i] == "a":
            i += 1
        if i >= len(sig):
            raise ValueError("a D-Bus signature stops halfway")
        if sig[i] in "({":
            deep = 0
            while True:
                deep += (sig[i] in "({") - (sig[i] in ")}")
                i += 1
                if not deep:
                    break
                if i >= len(sig):
                    raise ValueError("a D-Bus signature stops halfway")
        else:
            i += 1
        out.append(sig[start:i])
    return out


def _pad(out, n):
    out.extend(b"\0" * (-len(out) % n))


def _put(out, t, v):
    c = t[0]
    if c in _NUM:
        fmt, n = _NUM[c]
        _pad(out, n)
        out += struct.pack("<" + fmt, v)
    elif c == "b":
        _pad(out, 4)
        out += struct.pack("<I", bool(v))
    elif c in "so":
        b = v.encode("utf-8", "replace").replace(b"\0", b"")
        _pad(out, 4)
        out += struct.pack("<I", len(b)) + b + b"\0"
    elif c == "g":
        out += bytes([len(v)]) + v.encode() + b"\0"
    elif c == "v":
        _put(out, "g", v[0])
        _put(out, v[0], v[1])
    elif c == "(":
        _pad(out, 8)
        for x, y in zip(split(t[1:-1]), v):
            _put(out, x, y)
    elif c == "a":
        inner = t[1:]
        _pad(out, 4)
        at = len(out)
        out += b"\0\0\0\0"
        _pad(out, _ALIGN.get(inner[0], 4))
        start = len(out)
        if inner == "y":
            out += v
        elif inner[0] == "{":
            k, w = split(inner[1:-1])
            for x, y in v.items():
                _pad(out, 8)
                _put(out, k, x)
                _put(out, w, y)
        else:
            for x in v:
                _put(out, inner, x)
        struct.pack_into("<I", out, at, len(out) - start)
    else:
        raise ValueError(f"a D-Bus type Swampnet doesn't know: {t}")


def pack(sig, values):
    out = bytearray()
    for t, v in zip(split(sig), values):
        _put(out, t, v)
    return bytes(out)


class _Reader:
    def __init__(self, data, order="<"):
        self.b, self.at, self.o = data, 0, order

    def take(self, n):
        if n > len(self.b) - self.at:
            raise ValueError("a D-Bus message stops halfway")
        self.at += n
        return self.b[self.at - n:self.at]

    def pad(self, n):
        self.take(-self.at % n)

    def u32(self):
        self.pad(4)
        return struct.unpack(self.o + "I", self.take(4))[0]

    def one(self, t, deep=0):
        if deep > 32:
            raise ValueError("a D-Bus value is nested too deep")
        c = t[0]
        if c in _NUM:
            fmt, n = _NUM[c]
            self.pad(n)
            return struct.unpack(self.o + fmt, self.take(n))[0]
        if c == "b":
            return bool(self.u32())
        if c in "so":
            s = self.take(self.u32())
            self.take(1)
            return s.decode("utf-8", "replace")
        if c == "g":
            s = self.take(self.take(1)[0])
            self.take(1)
            return s.decode("ascii", "replace")
        if c == "h":
            return self.u32()
        if c == "v":
            sig = self.one("g")
            if len(split(sig)) != 1:
                raise ValueError("a D-Bus variant without one type")
            return sig, self.one(sig, deep + 1)
        if c == "(":
            self.pad(8)
            return tuple(self.one(x, deep + 1) for x in split(t[1:-1]))
        if c == "a":
            inner, n = t[1:], self.u32()
            self.pad(_ALIGN.get(inner[0], 4))
            if inner == "y":
                return bytes(self.take(n))
            end = self.at + n
            if end > len(self.b):
                raise ValueError("a D-Bus message stops halfway")
            if inner[0] == "{":
                k, w = split(inner[1:-1])
                out = {}
                while self.at < end:
                    self.pad(8)
                    key = self.one(k, deep + 1)
                    out[key] = self.one(w, deep + 1)
                return out
            out = []
            while self.at < end:
                was = self.at
                out.append(self.one(inner, deep + 1))
                if self.at == was:
                    raise ValueError("a D-Bus array of nothing")
            return out
        raise ValueError(f"a D-Bus type Swampnet doesn't know: {t}")

    def all(self, sig):
        return [self.one(t) for t in split(sig)]


_FIELDS = {"path": (1, "o"), "interface": (2, "s"), "member": (3, "s"), "error": (4, "s"), "reply_to": (5, "u"),
           "destination": (6, "s"), "sender": (7, "s"), "signature": (8, "g")}
_NAMES = {n: k for k, (n, _) in _FIELDS.items()}


def message(kind, serial, sig="", body=(), flags=0, **fields):
    data = pack(sig, body)
    if sig:
        fields["signature"] = sig
    out = bytearray(pack("yyyyuua(yv)", (ord("l"), kind, flags, 1, len(data), serial,
                                        [(_FIELDS[k][0], (_FIELDS[k][1], v)) for k, v in fields.items() if v])))
    _pad(out, 8)
    return bytes(out) + data


def parse(head, rest, order):
    """A message from its first 16 bytes and the rest, as a dict."""
    r = _Reader(head + rest, order)
    _, kind, flags, _, size, serial, fields = r.all("yyyyuua(yv)")
    r.pad(8)
    m = dict(kind=kind, flags=flags, serial=serial, path="", interface="", member="", error="", reply_to=0,
             destination="", sender="", signature="")
    for n, (_, v) in fields:
        if n in _NAMES:
            m[_NAMES[n]] = v
    m["body"] = _Reader(r.take(size), order).all(m["signature"])
    return m


# ---------------------------------------------------------------- the bus

def address():
    """Where this user's session bus is, for a socket."""
    for a in (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or "").split(";"):
        kind, _, rest = a.partition(":")
        d = dict(x.split("=", 1) for x in rest.split(",") if "=" in x)
        if kind == "unix" and d.get("path"):
            return urllib.parse.unquote(d["path"])
        if kind == "unix" and d.get("abstract"):
            return "\0" + urllib.parse.unquote(d["abstract"])
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "bus")


class Bus:
    def __init__(self, where=None):
        self.serial, self.buf, self.waiting = 0, b"", []
        self.lock = threading.Lock()
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.s.settimeout(CALL_SECS)
            self.s.connect(where or address())
            self.s.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n")
            while b"\r\n" not in self.buf:
                self._more(4096)
            line, self.buf = self.buf.split(b"\r\n", 1)
            if not line.startswith(b"OK "):
                raise BusError("the session bus refused Swampnet")
            self.s.sendall(b"BEGIN\r\n")
            self.name = self.call(DBUS, DBUS_PATH, DBUS, "Hello")[0]
        except BaseException:
            self.s.close()
            raise

    def _more(self, n=65536):
        b = self.s.recv(n)
        if not b:
            raise BusError("the session bus hung up")
        self.buf += b

    def _exactly(self, n):
        while len(self.buf) < n:
            self._more()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, kind, sig="", body=(), flags=0, **fields):
        with self.lock:
            self.serial += 1
            self.s.sendall(message(kind, self.serial, sig, body, flags, **fields))
            return self.serial

    def read(self):
        """The next message (one that came while a call waited for its answer goes first)."""
        return self.waiting.pop(0) if self.waiting else self._read()

    def _read(self):
        head = self._exactly(16)
        order = {b"l": "<", b"B": ">"}.get(head[:1])
        if not order:
            raise BusError("the session bus sent something odd")
        size, _, fields = struct.unpack(order + "III", head[4:])
        if size > MOST or fields > MOST:
            raise BusError("the session bus sent too much")
        try:
            return parse(head, self._exactly(fields + -fields % 8 + size), order)
        except (ValueError, TypeError) as e:
            raise BusError(str(e)) from None

    def call(self, to, path, interface, member, sig="", *body):
        """A call and its answer's values."""
        was = self.s.gettimeout()
        self.s.settimeout(CALL_SECS)
        try:
            n = self.send(CALL, sig, body, path=path, interface=interface, member=member, destination=to)
            while True:
                m = self._read()
                if m["kind"] in (REPLY, ERROR) and m["reply_to"] == n:
                    if m["kind"] == ERROR:
                        raise BusError(f"{m['error']}: {m['body'][0] if m['body'] else ''}")
                    return m["body"]
                self.waiting.append(m)
        finally:
            self.s.settimeout(was)

    def close(self):
        try:
            self.s.shutdown(socket.SHUT_RDWR)       # (a read in another thread ends)
        except OSError:
            pass
        self.s.close()


def has_tray(bus=None):
    """Is there a desktop's tray on the session bus now?"""
    try:
        b = bus or Bus()
        try:
            return bool(b.call(DBUS, DBUS_PATH, DBUS, "NameHasOwner", "s", WATCHER)[0])
        finally:
            if not bus:
                b.close()
    except (OSError, ValueError, IndexError):
        return False


# ---------------------------------------------------------------- the icon's pictures

def argb(png):
    """(width, height, ARGB bytes) of a plain PNG with 8 bits a colour, as the tray wants them; ValueError for another kind."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    at, data = 8, b""
    w = h = kind = 0
    while at + 8 <= len(png):
        n, name = struct.unpack(">I4s", png[at:at + 8])
        part = png[at + 8:at + 8 + n]
        at += 12 + n
        if name == b"IHDR":
            w, h, bits, kind, _, _, laced = struct.unpack(">IIBBBBB", part)
            if bits != 8 or kind not in (2, 6) or laced or not 0 < w <= 512 or not 0 < h <= 512:
                raise ValueError("a PNG of another kind")
        elif name == b"IDAT":
            data += part
    bpp = 4 if kind == 6 else 3
    line, out = w * bpp, bytearray()
    raw = zlib.decompressobj().decompress(data, (line + 1) * h)
    if not w or len(raw) != (line + 1) * h:
        raise ValueError("the PNG stops halfway")
    before = bytearray(line)
    for y in range(h):
        f, row = raw[y * (line + 1)], bytearray(raw[y * (line + 1) + 1:(y + 1) * (line + 1)])
        for i in range(line):
            a, b = row[i - bpp] if i >= bpp else 0, before[i]
            if f == 1:
                row[i] = (row[i] + a) & 255
            elif f == 2:
                row[i] = (row[i] + b) & 255
            elif f == 3:
                row[i] = (row[i] + (a + b) // 2) & 255
            elif f == 4:
                c = before[i - bpp] if i >= bpp else 0
                p = a + b - c
                da, db, dc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if da <= db and da <= dc else b if db <= dc else c)) & 255
        for i in range(0, line, bpp):
            out.append(row[i + 3] if bpp == 4 else 255)
            out += row[i:i + 3]
        before = row
    return w, h, bytes(out)


def pictures(ico):
    """The .ico file's pictures of up to 64 dots, for the tray to pick from."""
    out = []
    try:
        with open(ico, "rb") as f:
            b = f.read(1024 * 1024)
        for i in range(struct.unpack_from("<H", b, 4)[0]):
            w, size, at = b[6 + 16 * i], *struct.unpack_from("<II", b, 6 + 16 * i + 8)
            if 0 < w <= 64:
                try:
                    out.append(argb(b[at:at + size]))
                except (ValueError, zlib.error):
                    continue
    except (OSError, IndexError, struct.error):
        pass
    return out


# ---------------------------------------------------------------- the icon

_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>%s</node>"""


class Item:
    """lines: () -> [(command, label) or (None, "") for a line between]; click: () -> the command of a click on the
    icon; do: called with a command; token: called with the desktop's word that the user just pressed something."""

    def __init__(self, title, tooltip, pixmaps, lines, click, do, token=lambda t: None):
        self.title, self.tooltip, self.pixmaps = title, tooltip, pixmaps
        self.lines, self.click, self.do, self.token = lines, click, do, token
        self.bus, self.shown, self._stop = None, False, False

    # ---- what the tray asks

    def _item_props(self):
        return {"Category": ("s", "ApplicationStatus"), "Id": ("s", "swampnet"), "Title": ("s", self.title), "Status": ("s", "Active"),
                "WindowId": ("i", 0), "IconName": ("s", ""), "IconThemePath": ("s", ""), "IconPixmap": ("a(iiay)", self.pixmaps),
                "OverlayIconName": ("s", ""), "OverlayIconPixmap": ("a(iiay)", []), "AttentionIconName": ("s", ""),
                "AttentionIconPixmap": ("a(iiay)", []), "AttentionMovieName": ("s", ""),
                "ToolTip": ("(sa(iiay)ss)", ("", [], self.tooltip, "")), "ItemIsMenu": ("b", False), "Menu": ("o", MENU_PATH)}

    @staticmethod
    def _menu_props():
        return {"Version": ("u", 3), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"), "IconThemePath": ("as", [])}

    def _rows(self):
        """{id: its properties}, in order. A command's id is the command; a line between gets a small one."""
        out = {}
        for i, (cmd, label) in enumerate(self.lines(), 1):
            if cmd is None:
                out[i] = {"type": ("s", "separator"), "visible": ("b", True)}
            else:
                out[cmd] = {"label": ("s", label.replace("_", "__")), "enabled": ("b", True), "visible": ("b", True)}
        return out

    def _event(self, what, kind):
        if kind == "clicked" and what in {c for c, _ in self.lines() if c is not None}:
            self.do(what)

    def answer(self, m):
        """(signature, values) for a call, None when it's not something the icon has."""
        path, face, name, a = m["path"], m["interface"], m["member"], m["body"]
        if face == "org.freedesktop.DBus.Peer" and name == "Ping":
            return "", ()
        if face == "org.freedesktop.DBus.Introspectable" and name == "Introspect":
            inside = {ITEM_PATH: f'<interface name="{ITEM}"/>', MENU_PATH: f'<interface name="{MENU}"/>',
                      "/": f'<node name="{ITEM_PATH[1:]}"/><node name="{MENU_PATH[1:]}"/>'}.get(path)
            return None if inside is None else ("s", (_XML % inside,))
        if face == PROPS:
            props = {(ITEM_PATH, ITEM): self._item_props, (MENU_PATH, MENU): self._menu_props}.get((path, a[0] if a else ""))
            if props and name == "GetAll" and m["signature"] == "s":
                return "a{sv}", (props(),)
            if props and name == "Get" and m["signature"] == "ss" and a[1] in props():
                return "v", (props()[a[1]],)
            return None
        if path == ITEM_PATH and face in (ITEM, ""):
            if name == "Activate":
                self.do(self.click())
                return "", ()
            if name == "ProvideXdgActivationToken" and m["signature"] == "s":
                self.token(a[0])
                return "", ()
            return ("", ()) if name in ("SecondaryActivate", "ContextMenu", "Scroll") else None
        if path == MENU_PATH and face in (MENU, ""):
            return self._menu(name, m["signature"], a)
        return None

    def _menu(self, name, sig, a):
        rows = self._rows()
        if name == "GetLayout" and sig == "iias":
            if a[0] == 0:
                kids = [] if a[1] == 0 else [("(ia{sv}av)", (i, p, [])) for i, p in rows.items()]
                return "u(ia{sv}av)", (1, (0, {"children-display": ("s", "submenu")}, kids))
            return ("u(ia{sv}av)", (1, (a[0], rows[a[0]], []))) if a[0] in rows else None
        if name == "GetGroupProperties" and sig == "aias":
            return "a(ia{sv})", ([(i, p) for i, p in rows.items() if not a[0] or i in a[0]],)
        if name == "GetProperty" and sig == "is":
            v = rows.get(a[0], {}).get(a[1])
            return ("v", (v,)) if v else None
        if name == "Event" and sig == "isvu":
            self._event(a[0], a[1])
            return "", ()
        if name == "EventGroup" and sig == "a(isvu)":
            for e in a[0]:
                self._event(e[0], e[1])
            return "ai", ([e[0] for e in a[0] if e[0] and e[0] not in rows],)
        if name == "AboutToShow" and sig == "i":
            return "b", (False,)
        if name == "AboutToShowGroup" and sig == "ai":
            return "aiai", ([], [])
        return None

    # ---- running

    def _register(self):
        """Tell the desktop's tray about the icon, and find out whether anything draws it."""
        self.shown = False
        try:
            if has_tray(self.bus):
                self.bus.call(WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem", "s", self.name)
                got = self.bus.call(WATCHER, WATCHER_PATH, PROPS, "Get", "ss", WATCHER, "IsStatusNotifierHostRegistered")
                self.shown = got[0][1] is True
        except (TimeoutError, LookupError, TypeError):
            pass                # (a tray that's starting: it says so when it's there; or its answer made no sense)
        except BusError as e:
            if "hung up" in str(e):
                raise

    def connect(self):
        """On the bus, ready for run(). OSError when there's no session bus."""
        self.bus = Bus()
        try:
            self.name = f"{ITEM}-{os.getpid()}-1"
            self.bus.call(DBUS, DBUS_PATH, DBUS, "RequestName", "su", self.name, 4)
            for rule in (f"type='signal',sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{WATCHER}'",
                         f"type='signal',interface='{WATCHER}',path='{WATCHER_PATH}'"):
                self.bus.call(DBUS, DBUS_PATH, DBUS, "AddMatch", "s", rule)
        except BaseException:
            self.bus.close()
            raise

    def run(self, looked=lambda: None):
        """Shows the icon if there's a tray (then looked(): shown says whether), and answers the tray until stop(),
        or until the bus goes (the user logged out)."""
        try:
            self.bus.s.settimeout(None)
            self._register()
            looked()
            while not self._stop:
                m = self.bus.read()
                if m["kind"] == SIGNAL and (m["member"] == "NameOwnerChanged" and m["sender"] == DBUS
                                            or m["member"] in ("StatusNotifierHostRegistered", "StatusNotifierHostUnregistered")):
                    self._register()
                elif m["kind"] == CALL:
                    self._reply(m)
        except (OSError, ValueError):
            pass
        finally:
            self.shown = False
            self.bus.close()

    def _reply(self, m):
        try:
            got = self.answer(m)
        except Exception:  # noqa: BLE001 - whatever was asked, the icon stays
            got = None
        if m["flags"] & 1:      # (no answer wanted)
            return
        to = dict(destination=m["sender"], reply_to=m["serial"])
        if got is None:
            self.bus.send(ERROR, "s", ("Swampnet's tray icon doesn't have that",), 1, error=DBUS + ".Error.UnknownMethod", **to)
        else:
            self.bus.send(REPLY, got[0], got[1], 1, **to)

    def stop(self):
        self._stop = True
        if self.bus:
            self.bus.close()
