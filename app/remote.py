"""Opening Swampnet from another device. Off until someone turns it on.

Listens on one chosen address only, such as this computer's ZeroTier address,
and needs a password: whoever gets in can direct agents that run code here.
The agents' own commands are never available this way.
"""
import hashlib
import hmac
import http.cookies
import os
import re
import secrets
import socket
import subprocess
import threading
import time

ROUNDS = 400_000
SESSION_DAYS = 30
MIN_PASSWORD = 10
MAX_TRIES, LOCKOUT = 5, 300

LOGIN = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Swampnet</title><link rel="stylesheet" href="/style.css"><form class="empty" method="post" action="/login">
<h1>Swampnet</h1><label class="field" style="width:260px;text-align:left"><span>Password</span><input type="password" name="password" autofocus required autocomplete="current-password"></label>
<p role="alert">%s</p><button class="primary">Log in</button></form></html>"""


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt, hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ROUNDS).hex()


def addresses():
    """[(address, network name)] this computer has, ZeroTier first."""
    found = {}
    if os.name == "nt":
        out = subprocess.run(["ipconfig"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("mbcs", "replace")
        name = ""
        for line in out.splitlines():
            if line and not line[0].isspace() and line.rstrip().endswith(":"):
                name = line.strip().rstrip(":")
            m = re.search(r"IPv4[^:]*:\s*([\d.]+)", line)
            if m:
                found[m.group(1)] = name
    else:
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True).stdout
            for m in re.finditer(r"^\d+: (\S+)\s+inet ([\d.]+)", out, re.M):
                found[m.group(2)] = m.group(1)
        except OSError:
            pass
    if not found:                       # ask the system which address it would use; nothing is sent
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("192.0.2.1", 9))
                found[probe.getsockname()[0]] = ""
            except OSError:
                pass
    usable = [(ip, name) for ip, name in found.items() if not ip.startswith(("127.", "169.254."))]
    return sorted(usable, key=lambda x: (not re.search(r"zerotier|^zt", x[1], re.I), x[1]))


class Door:
    """Password check and sessions for the remote listener."""

    def __init__(self, salt, digest):
        self.salt, self.digest = salt, digest
        self.sessions, self.tries, self.lock = {}, [], threading.Lock()

    def log_in(self, password):
        """Returns (session, message)."""
        with self.lock:                 # one guess at a time, and few of them
            now = time.time()
            self.tries = [t for t in self.tries if now - t < LOCKOUT]
            if len(self.tries) >= MAX_TRIES:
                return None, "Too many tries. Wait five minutes."
            if not hmac.compare_digest(hash_password(password, self.salt)[1], self.digest):
                self.tries.append(now)
                return None, "That password is not right."
            self.tries = []
            session = secrets.token_urlsafe(32)
            self.sessions[session] = now + SESSION_DAYS * 86400
            return session, ""

    def knows(self, cookie_header):
        try:
            c = http.cookies.SimpleCookie(cookie_header or "").get("swampnet")
        except http.cookies.CookieError:
            return False
        return bool(c) and self.sessions.get(c.value, 0) > time.time()
