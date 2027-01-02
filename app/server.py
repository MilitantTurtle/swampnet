"""Starts Swampnet: a small web server that only this computer can reach."""
import argparse
import contextlib
import getpass
import http.server
import json
import mimetypes
import os
import re
import secrets
import select
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from . import appmodels
from . import data as data_folder
from . import files, places, projects, remote, swap
from .autostart import AutoStart
from .core import Hub, Oops, is_local, watcher_app
from .custom_api import CustomAPIs
from .desktop import Desktop, add_to_menu, quit_later
from .launchpad import Launchpad
from .localmodels import LocalModels
from .openrouter import OpenRouter, lock, unlock
from .ratings import ModelRatings, fetch_aa_free
from .swamp import has_auto
from .updates import Updates

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
HOME = os.environ.get("SWAMPNET_HOME") or data_folder.DEFAULT
MAX_BODY = 5_000_000
MAX_REQUEST = 100_000_000     # what an agent may send a model: a whole conversation, perhaps with pictures
SYNC = {"about", "jobs", "moved", "files", "getfile", "mayput", "putfile", "dropfile"}


def changed_at():
    """When each of Swampnet's own files was last changed."""
    out = {}
    for root, dirs, names in os.walk(HERE):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in names:
            try:
                out[os.path.join(root, n)] = os.stat(os.path.join(root, n)).st_mtime
            except OSError:
                pass                         # being replaced right now
    return out


def web_files():
    out = {}
    for root, _, names in os.walk(WEB):
        for n in names:
            with open(os.path.join(root, n), "rb") as f:
                out[os.path.relpath(f.name, WEB).replace(os.sep, "/")] = f.read()
    return out


# Read once: after an update the page must still fit the server that is running, until that is started again.
STARTED_WITH, PAGES = changed_at(), web_files()


def plain_path(path):
    """A path with no spaces or backslashes, so one command works unquoted in
    cmd, PowerShell and bash."""
    path = os.path.abspath(path)
    if os.name == "nt" and " " in path:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024):
            path = buf.value
    return path.replace("\\", "/")


def make_handler(hub, port, key, app=None, address=None, door=None):
    """The request handler. With `door` it serves other devices: login first,
    and none of the agents' commands."""
    hosts = {f"{address}:{port}"} if door else {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _login_page(self, message="", status=200):
            self._send(status, (remote.LOGIN % message).encode(), "text/html; charset=utf-8")

        def _log_in(self, size):
            form = urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8", "replace"))
            session, message = door.log_in(form.get("password", [""])[0])
            if not session:
                return self._login_page(message, 401)
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"swampnet={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age={remote.SESSION_DAYS * 86400}")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send(self, status, body, kind="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _local(self):
            """Refuse other websites open in the browser. Host stops DNS tricks,
            Origin and the JSON type stop cross-site posts."""
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (not origin or origin.split("://")[-1] in hosts)

        def _hung_up(self):
            """Has the caller gone, while it waited for an answer?"""
            try:
                return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
            except (OSError, ValueError):
                return True

        def _keyed(self):
            return secrets.compare_digest(self.headers.get("X-Swampnet-Key", ""), key)

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if not self._local():
                return self._send(403, {"error": "Refused."})
            if door and url.path == "/client" and app.agent_key_ok(self.headers.get("X-Swampnet-Agent")):
                with open(os.path.join(HERE, "swamp.py"), "rb") as f:
                    return self._send(200, f.read(), "text/x-python")
            if door and not door.knows(self.headers.get("Cookie")) and url.path != "/style.css" and not url.path.startswith("/fonts/"):
                return self._login_page() if url.path == "/" else self._send(403, {"error": "Log in again."})
            if url.path == "/ping":
                return self._send(200, dict({"app": "swampnet"}, **({} if door or not app else {"window": app.desktop.app_open()})))
            if url.path == "/api/state":
                if not self._keyed():
                    return self._send(403, {"error": "Reload this page."})
                q = dict(urllib.parse.parse_qsl(url.query))
                if not door:
                    app.desktop.seen(q.get("window"), int(q.get("started") or 0))
                state = hub.state(int(q.get("project") or 0) or None, int(q.get("since") or 0), 20)
                return self._send(200, dict(state, remote=None if door else app.remote_status(), window=None if door else app.desktop.info(), openrouter=None if door else app.openrouter.status(), custom_apis=None if door else app.custom.list(), model=app.launchpad.summary(), auto=app.auto.status(), options=app.options(), any_asked="any_command" in app.settings, no_auto=[] if has_auto("agy", "agy") else ["gemini"], update=None if door else app.updates.status(), updated=changed_at() != STARTED_WITH, setup=not door and not app.settings.get("setup_done"), windows=sys.platform == "win32", home=app.settings.get("projects_home") or ""))
            if url.path == "/api/closing" and not door:
                return self._send(200 if self._keyed() else 403, app.desktop.closing() if self._keyed() else {"error": "Refused."})
            name = "index.html" if url.path == "/" else url.path.lstrip("/")
            body = PAGES.get(name)
            if body is None:
                return self._send(404, {"error": "Not found."})
            if name == "index.html":
                body = body.replace(b"__KEY__", key.encode()).replace(b"__SERVED__", b"yes")
            kind = "font/woff2" if name.endswith(".woff2") else "text/javascript" if name.endswith(".js") else mimetypes.guess_type(name)[0]
            self._send(200, body, kind or "application/octet-stream")

        def _stream_proxy(self, size, label, forward_fn):
            self.close_connection = True     # the end of an answer that comes bit by bit is the end of the connection
            badge = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if not self._local() or self.headers.get("Origin") or size > MAX_REQUEST:
                return self._send(403, {"error": {"message": "Refused.", "code": 403}})
            try:
                answer = forward_fn(badge, self.rfile.read(size))
            except (Oops, ValueError, AttributeError) as e:
                code = getattr(e, "code", 403)
                return self._send(code, {"error": {"message": str(e), "code": code}})
            except OSError:
                return self._send(502, {"error": {"message": f"{label} can't be reached right now.", "code": 502}})
            with answer:
                self.send_response(answer.status or 502)
                for h in ("Content-Type", "Retry-After"):
                    if answer.headers.get(h):
                        self.send_header(h, answer.headers[h])
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    while True:
                        part = answer.read1(65536)
                        if not part:
                            return
                        self.wfile.write(part)
                        self.wfile.flush()
                except OSError:
                    pass                     # one of the two has hung up

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if door and self.path == "/login" and self._local() and size < 2000:
                return self._log_in(size)
            if self.path == "/openrouter/v1/chat/completions" and not door and app:
                return self._stream_proxy(size, "OpenRouter", app.openrouter.forward)
            m_custom = re.fullmatch(r"/custom/([a-z0-9][a-z0-9-]{0,31})/v1/chat/completions", self.path)
            if m_custom and not door and app:
                slug = m_custom.group(1)
                return self._stream_proxy(size, slug, lambda badge, body: app.custom.forward(slug, badge, body))
            away = bool(door) and self.path == "/agent" and app.agent_key_ok(self.headers.get("X-Swampnet-Agent"))
            if door and not away and not door.knows(self.headers.get("Cookie")):
                self.close_connection = True
                return self._send(403, {"error": "Log in again."})
            if not self._local() or not self.headers.get("Content-Type", "").startswith("application/json") or size > MAX_BODY:
                self.close_connection = True
                return self._send(403, {"error": "Refused."})
            try:
                data = json.loads(self.rfile.read(size))
                if self.path == "/agent" and (away or not door):
                    if data["cmd"] in SYNC:
                        try:
                            return self._send(200, hub.sync_call(str(data["badge"]), data["cmd"], data.get("args") or []))
                        except Oops as e:
                            return self._send(200, {"ok": False, "text": str(e)})
                    return self._send(200, hub.agent_call(str(data["badge"]), str(data["cmd"]), data.get("args") or [], self._hung_up))
                if self.path == "/api/do":
                    if not self._keyed():
                        return self._send(403, {"error": "Reload this page."})
                    if data["action"] in ("pick_folder", "remote_choices", "set_remote", "get_window", "open_window", "use_browser", "quit",
                                          "openrouter_key", "openrouter_daily", "openrouter_models", "openrouter_add",
                                          "recycle_project", "show_windows", "local_models", "local_add", "local_preset", "local_server", "local_forget", "opencode_models", "app_models", "model_ratings", "aa_key", "open_url", "custom_save", "custom_remove", "custom_add", "watch_out", "set_option", "update_check", "update_start", "update_go", "update_cancel", "update_seen") and door:
                        raise Oops("Do this on the computer that runs Swampnet.")
                    if data["action"] in ("model_choices", "model_save", "model_start", "model_stop"):
                        return self._send(200, app.model(data["action"], data) or {})
                    if data["action"] == "setup_done":
                        app.save(setup_done=True)
                        hub.touch()
                        return self._send(200, {})
                    if data["action"] == "set_option":
                        if data["name"] not in OPTIONS:
                            raise Oops("Unknown setting.")
                        app.save(**{data["name"]: bool(data["on"])})
                        if data["name"] == "any_command" and data["on"]:
                            hub.commands_allowed()
                        hub.touch()
                        return self._send(200, {})
                    if data["action"].startswith("update_") and data["action"][7:] in ("check", "start", "go", "cancel", "seen"):
                        return self._send(200, getattr(app.updates, data["action"][7:])() or {})
                    if data["action"] == "agent_log":
                        return self._send(200, {"log": app.auto.log(int(data["id"]))})
                    if data["action"] == "try_again":
                        return self._send(200, app.auto.again(int(data["id"])) or {})
                    if data["action"] == "restart_agent":
                        return self._send(200, app.auto.restart(int(data["id"])) or {})
                    if data["action"] == "close_watcher":
                        app.auto.shut(int(data["id"]))
                        return self._send(200, {})
                    if data["action"] == "show_windows":
                        app.auto.show([int(x) for x in data["ids"]], bool(data["on"]))
                        return self._send(200, {})
                    if data["action"] == "open_watcher":
                        return self._send(200, app.watch(data) or {})
                    if data["action"] in ("get_window", "open_window", "use_browser", "quit"):
                        {"get_window": app.desktop.get, "open_window": lambda: app.desktop.switch("own"),
                         "use_browser": lambda: app.desktop.switch("browser"), "quit": app.desktop.on_quit}[data["action"]]()
                        return self._send(200, {})
                    if data["action"] == "points":
                        return self._send(200, hub.point_list(data["project"]))
                    if data["action"] == "point_changes":
                        return self._send(200, hub.point_changes(data["project"], data["id"]))
                    if data["action"] == "about_project":
                        return self._send(200, hub.about_project(data["project"], app.ours))
                    if data["action"] in ("delete_project", "recycle_project"):
                        return self._send(200, app.delete_project(data["project"], data["action"] == "recycle_project", data.get("folder")))
                    if data["action"] == "open_url":
                        url = str(data.get("url") or "").strip()
                        parsed = urllib.parse.urlparse(url)
                        if parsed.scheme not in ("http", "https") or not parsed.netloc:
                            raise Oops("That link can't be opened.")
                        import webbrowser
                        webbrowser.open(url)
                        return self._send(200, {})
                    if data["action"] == "watch_out":
                        return self._send(200, app.ratings.watch_out(str(data.get("slug") or "")))
                    if data["action"] == "custom_save":
                        return self._send(200, app.custom.save(data.get("name"), data.get("base_url"), data.get("key") or "", data.get("slug") or "", data.get("fl_slug") or ""))
                    if data["action"] == "custom_remove":
                        return self._send(200, app.custom.remove(data.get("slug")))
                    if data["action"] == "custom_add":
                        return self._send(200, app.custom.add_agent(int(data.get("project") or 0), data.get("slug"), data.get("model"), data.get("context") or 0, data.get("strength") or 3, data.get("cost") or "free"))
                    if data["action"] == "opencode_models":
                        return self._send(200, app.local.opencode_models(str(data.get("prefix") or "")))
                    if data["action"] == "app_models":
                        return self._send(200, appmodels.claude() if data["app"] == "claude" else appmodels.codex() if data["app"] == "codex" else appmodels.antigravity(hub))
                    if data["action"] == "model_ratings":
                        aa_key = unlock(app.settings.get("aa_api_key") or "")
                        return self._send(200, dict(app.ratings.get(bool(data.get("refresh")), aa_key=aa_key), aa_on=bool(aa_key), app_strengths=[x[:2] for x in appmodels.SUGGEST]))
                    if data["action"] == "aa_key":
                        key = str(data.get("key") or "").strip()
                        if not key:
                            app.save(aa_api_key="")
                            return self._send(200, dict(app.ratings.clear_aa(), aa_on=False))
                        if not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
                            raise Oops("That doesn't look like an Artificial Analysis API key.")
                        aa_models, aa_ver = fetch_aa_free(key, app.ratings.aa_free_url)
                        app.save(aa_api_key=lock(key))
                        with app.ratings.lock:
                            new = dict(app.ratings.data, aa_models=aa_models, aa_version=aa_ver)
                            new["sources"] = dict(new.get("sources") or {}, aa_api=True)
                            try:
                                app.ratings._save(new)
                            except OSError:
                                pass
                            app.ratings.data = new
                        return self._send(200, dict(app.ratings.data, aa_on=True))
                    if data["action"].startswith("local_"):
                        m = app.local
                        return self._send(200, {"local_models": m.look, "local_add": lambda: m.add(data), "local_preset": lambda: m.preset(data), "local_server": lambda: m.add_server(data["address"]),
                                                "local_forget": lambda: m.forget_server(data["address"])}[data["action"]]())
                    if data["action"].startswith("openrouter_"):
                        o = app.openrouter
                        return self._send(200, {"openrouter_key": lambda: o.save_key(data["key"]), "openrouter_daily": lambda: o.save_daily(data["daily"]),
                                                "openrouter_models": o.choices, "openrouter_add": lambda: o.add(data["project"], data["model"], data.get("effort"), data.get("strength")),
                                                }[data["action"]]() or {})
                    if data["action"] == "remote_choices":
                        return self._send(200, {"addresses": remote.addresses()})
                    if data["action"] == "set_remote":
                        return self._send(200, app.set_remote(data))
                    if data["action"] == "pick_folder":
                        return self._send(200, {"folder": pick_folder()})
                    if data["action"] == "create_project":
                        return self._send(200, app.create_project(data, door))
                    return self._send(200, hub.human_call(data["action"], data))
                self._send(404, {"error": "Not found."})
            except Oops as e:
                self._send(400, {"error": str(e)})
            except (KeyError, TypeError, ValueError) as e:
                self._send(400, {"error": str(e) or "Something in that request was missing."})

    return Handler


def pick_folder():
    """The system folder picker, run apart because tkinter needs a main thread."""
    code = ("import sys, tkinter as t\nfrom tkinter import filedialog as f\nr=t.Tk();r.withdraw();r.attributes('-topmost',1)\n"
            "sys.stdout.buffer.write(f.askdirectory(title='Choose the project folder').encode('utf-8'))")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        out = None
    if not out or out.returncode:
        raise Oops("The folder picker did not open. Paste the folder's path instead.")
    return out.stdout.decode("utf-8")


def already_running(port):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/ping", timeout=2) as r:
            return json.load(r).get("app") == "swampnet"
    except (OSError, ValueError):
        return False


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"      # on Windows this would let two copies share a port

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):       # a page or watcher that was closed is no error
            super().handle_error(request, client_address)

    def server_bind(self):
        """Skip the standard lookup of this computer's name, which can take many seconds."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


# Choices of the owner that count in every project. All are off until the owner turns them on.
# any_command: Claude Code and Antigravity may run any command where their auto mode isn't available
# antigravity_usage: read Antigravity's usage before and after each task
# look_for_updates: ask GitHub once a day whether there is a newer version
OPTIONS = ("any_command", "antigravity_usage", "look_for_updates")


class App:
    """Settings, and the optional second listener for other devices."""

    def __init__(self, port):
        self.port, self.hub, self.key = port, None, secrets.token_urlsafe(24)
        self.desktop = Desktop(HOME, f"http://localhost:{port}/", choice=lambda: self.settings.get("window"),
                               choose=lambda kind: self.save(window=kind))
        self.path = os.path.join(HOME, "settings.json")
        self.settings, self.listener, self.problem = {}, None, ""
        self.lock = threading.Lock()
        self.commands = data_folder.command_folder(HOME)
        self.ours = (HOME, self.commands, data_folder.OLD, data_folder.ROOT)       # never thrown away with a project
        self.client = [sys.executable, os.path.join(self.commands, "swamp.py")]
        self.launchpad, self.openrouter, self.custom = Launchpad(self), OpenRouter(self), CustomAPIs(self)
        self.local, self.auto = LocalModels(self), AutoStart(self, self.commands)
        self.ratings, self.updates = ModelRatings(HOME), Updates(self)
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.settings = json.load(f)
            kept = (self.settings.get("openrouter") or {}).get("key")
            if kept and lock(kept) != kept:   # from a version that kept it as plain text
                self.openrouter.keep()

    def save(self, **changes):
        self.settings.update(changes)
        with open(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=1)
        if os.name != "nt":
            os.chmod(self.path, 0o600)       # it can hold a key; older versions made it readable to others

    def options(self):
        return {name: bool(self.settings.get(name)) for name in OPTIONS}

    def model(self, action, d):
        """The dialog that starts a local model. Pressing Start is the owner's go-ahead to use the graphics card."""
        if action == "model_choices":
            return self.launchpad.choices(self.hub.agent_row(d["agent"]))
        if action == "model_stop":
            return self.launchpad.stop()
        self.launchpad.save(d)
        if action == "model_start":
            self.launchpad.start(self.hub.agent_row(d["agent"]))

    def create_project(self, d, door):
        """With `home`, it gets a new folder of its own in there, and that place is remembered for the next one."""
        home, d["made"] = str(d.pop("home", None) or "").strip(), False
        if not home:
            return self.hub.human_call("create_project", d)
        if door and home != self.settings.get("projects_home"):
            raise Oops("Choose the main folder on the computer that runs Swampnet.")
        if not str(d.get("name") or "").strip():
            raise Oops("Give the project a name.")
        d.update(folder=places.make(home, d["name"]), made=True)
        try:
            r = self.hub.human_call("create_project", d)
        except Exception:
            os.rmdir(d["folder"])            # still empty
            raise
        self.save(projects_home=home)
        return dict(r, folder=d["folder"])

    def delete_project(self, pid, files, folder=None):
        """Stops its agents first. With `files`, its folder goes to the Recycle Bin, and if that fails nothing is deleted."""
        p = self.hub.project_row(pid)
        self.hub.human_call("archive_project", dict(project=pid, on=True))
        self.auto.let_go([a["id"] for a in self.hub.agents_of(pid)])
        try:
            if files:
                about = self.hub.about_project(pid, self.ours)
                if about["refuse"]:
                    raise Oops(about["refuse"])
                if folder != about["folder"]:
                    raise Oops("The project's folder has changed. Look at it again first.")
                busy = self.hub.still_working(pid)
                if busy:
                    raise Oops(f"{' and '.join(busy)} may still be working there and has been told to stop. Try again in a few minutes, or close it first.")
                if about["there"]:
                    projects.recycle(about["folder"])
        except Oops:
            if not p["archived"]:
                self.hub.human_call("archive_project", dict(project=pid, on=False))
            raise
        self.hub.forget_project(pid)
        return {}

    def open_watcher(self, agent, app):
        """Open a window that starts the agent's app when there is work.
        Returns a message only when there is something the owner has to do."""
        if self.hub.project_row(agent["project_id"])["auto"]:
            return ""                        # it is started out of sight
        if self.watcher_there(agent):
            return ""
        self.auto.open(agent["id"])
        return self.auto.status()["problems"].get(agent["id"], "")

    def watcher_there(self, agent):
        """Where its watcher is running now, or ""."""
        if agent["id"] in self.auto.status()["running"]:
            return "out of sight"
        return "in a terminal or an earlier window" if self.hub.waiting.get(agent["id"]) else ""

    def watch(self, d):
        """The Start watcher button."""
        agent = self.hub.agent_row(d["id"])
        if not agent or agent["wake"] != "watcher" or agent["machine"]:
            raise Oops("This agent isn't set to be started by a watcher on this computer.")
        if self.hub.project_row(agent["project_id"])["auto"]:
            raise Oops(f"Swampnet starts {agent['name']} itself in this project, so there is nothing to start.")
        there = self.watcher_there(agent)
        app = (is_local(agent) and self.launchpad.settings["watch"]) or watcher_app(agent)
        message = self.open_watcher(agent, app)
        if message:
            raise Oops(message)
        wait = "" if self.hub.model_ready(agent) else f" It waits until you press Start on {agent['name']}'s card to load the model."
        if there:
            return {"said": f"Its watcher is running already, {there}.{wait}"}
        if self.hub.project_row(agent["project_id"])["paused"]:
            return {"said": f"The project is stopped. {agent['name']}'s watcher starts when you press Resume."}
        return {"said": f"{agent['name']}'s watcher is running out of sight. It starts {agent['name']} when there's work.{wait}"}

    def remote_status(self):
        r = self.settings.get("remote") or {}
        return {"on": bool(r.get("on")), "address": r.get("address", ""), "has_password": bool(r.get("digest")), "agents": bool(r.get("agents")),
                "agent_key": r.get("agent_key", "") if r.get("agents") else "",
                "url": f"http://{r['address']}:{self.port}/" if self.listener else "", "problem": self.problem}

    def set_remote(self, d):
        r = dict(self.settings.get("remote") or {}, on=bool(d.get("on")))
        if "agents" in d:
            if d["agents"] and not r.get("agents"):
                r["agent_key"] = secrets.token_urlsafe(24)       # a new key each time, so turning it off cuts everyone off
            r["agents"] = bool(d["agents"])
        if r["on"]:
            if d.get("address") not in [a for a, _ in remote.addresses()]:
                raise Oops("Pick one of this computer's addresses.")
            r["address"] = d["address"]
            if d.get("password"):
                if len(d["password"]) < remote.MIN_PASSWORD:
                    raise Oops(f"Use a password of at least {remote.MIN_PASSWORD} characters. Anyone who gets in can run code on this computer.")
                r["salt"], r["digest"] = remote.hash_password(d["password"])
            if not r.get("digest"):
                raise Oops("Choose a password first.")
        self.save(remote=r)
        self.start_remote()
        self.hub.touch()
        return self.remote_status()

    def agent_key_ok(self, given):
        r = self.settings.get("remote") or {}
        return bool(r.get("agents") and r.get("agent_key") and given) and secrets.compare_digest(given.encode(), r["agent_key"].encode())

    def start_remote(self):
        with self.lock:
            if self.listener:
                self.listener.shutdown()
                self.listener.server_close()
                self.listener = None
            self.problem = ""
            r = self.settings.get("remote") or {}
            if not r.get("on"):
                return
            handler = make_handler(self.hub, self.port, self.key, self, r["address"], remote.Door(r["salt"], r["digest"]))
            try:
                self.listener = Server((r["address"], self.port), handler)
            except OSError:
                self.problem = f"{r['address']} is not available right now. Is ZeroTier connected?"
                return
            threading.Thread(target=self.listener.serve_forever, daemon=True).start()

    def keep_remote(self):
        """ZeroTier often connects after Swampnet starts, so keep trying."""
        while True:
            time.sleep(30)
            if self.problem:
                self.start_remote()


def keep_preferences(beside):
    """Versions before 0.23 also read a preferences.md beside the app. It moves to the data folder, so that nothing personal
    is kept with the code."""
    path = os.path.join(HOME, "preferences.md")
    if os.path.exists(beside) and not os.path.exists(path):
        try:
            shutil.move(beside, path)
        except OSError:
            pass                             # it stays where it is, and can be pasted into Settings
    return path


def main():
    global HOME
    ap = argparse.ArgumentParser(prog="swampnet")
    ap.add_argument("--port", type=int, default=4747)
    ap.add_argument("--name", help="what the agents should call you")
    ap.add_argument("--no-window", action="store_true", help="only the server: no window and no tray icon")
    ap.add_argument("--add-to-menu", action="store_true", help="Linux: put Swampnet in the app menu")
    opts = ap.parse_args()
    if opts.add_to_menu:
        return print(f"Swampnet is in your app menu ({add_to_menu()}).")
    url = f"http://localhost:{opts.port}/"
    running = already_running(opts.port)
    if HOME == data_folder.DEFAULT and not data_folder.in_use(HOME) and data_folder.in_use(data_folder.OLD):
        if running:
            HOME = data_folder.OLD           # an older version still has it open, so it is copied at the next start
        else:
            data_folder.bring(data_folder.OLD, HOME)
            print(f"Your settings and projects are in {HOME} now. The old folder stays as a backup: {data_folder.OLD}")
    data_folder.make(HOME)
    app = App(opts.port)
    if running:
        print("Swampnet is already running.")
        if not opts.no_window:
            app.desktop.open()
            app.desktop.window.stay()
        return
    human = opts.name or app.settings.get("name") or "User"
    # versions before 0.23 used the name of the computer's account
    before = app.settings.get("called") or app.settings.get("name") or getpass.getuser().split(".")[0].split(" ")[0].title()
    if opts.name:
        app.save(name=opts.name)
    files.OURS[:] = {os.path.realpath(x) for x in (HOME, app.commands, data_folder.OLD, data_folder.DEFAULT)}
    os.makedirs(app.commands, exist_ok=True)
    client = app.client[1]
    shutil.copyfile(os.path.join(HERE, "swamp.py"), client)
    command = f"{plain_path(sys.executable)} {plain_path(client)}"
    hub = Hub(os.path.join(HOME, "swampnet.db"), command, human,
              preferences_path=keep_preferences(os.path.join(os.path.dirname(HERE), "preferences.md")))
    app.hub = hub
    if before != human:
        hub.rename_human(before)
    if app.settings.get("called") != human:
        app.save(called=human)
    hub.openrouter_key = lambda: app.openrouter.settings["key"]
    hub.custom_apis = lambda slug: next((x for x in app.custom.list() if x["slug"] == slug), None)
    hub.ratings, hub.options = app.ratings, app.options
    hub.launchpad_models = lambda: app.launchpad.settings.get("models") or []
    hub.start_model, hub.agents_may_start = app.launchpad.start, app.launchpad.settings["agents"]
    try:
        server = Server(("127.0.0.1", opts.port), make_handler(hub, opts.port, app.key, app))
    except OSError:
        sys.exit(f"Port {opts.port} is in use by another program. Start Swampnet with --port 4748.")
    with open(os.path.join(app.commands, "server.json"), "w", encoding="utf-8") as f:
        json.dump({"port": opts.port, "command": command}, f)
    app.start_remote()
    threading.Thread(target=app.keep_remote, daemon=True).start()
    threading.Thread(target=app.auto.keep_going, daemon=True).start()
    threading.Thread(target=app.openrouter.follow, daemon=True).start()
    threading.Thread(target=app.launchpad.keep_looking, daemon=True).start()
    afterwards = []
    def request_restart(how=lambda: swap.start_server(os.path.dirname(HERE), sys.argv[1:])):
        afterwards[:] = [how]
        quit_later(server)
    app.desktop.hub, app.desktop.on_quit, app.desktop.on_restart = hub, lambda: quit_later(server), request_restart
    app.desktop.windows = not opts.no_window
    app.updates.restart = lambda: app.desktop.restart(how=app.updates.hand_over)
    threading.Thread(target=app.updates.keep_looking, daemon=True).start()
    threading.Thread(target=app.updates.after_start, daemon=True).start()
    print(f"Swampnet is running at {url}\nKeep it running while your agents work. Press Ctrl+C to stop.", flush=True)
    if not opts.no_window:
        threading.Thread(target=app.desktop.open, daemon=True).start()
        app.desktop.start_tray()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        app.auto.close()
        app.desktop.close()
        server.server_close()
        for how in afterwards:
            how()


if __name__ == "__main__":
    main()
