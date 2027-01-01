"""Starting a local model through Local Model Launchpad.

Launchpad is a separate app on this computer that loads models onto the graphics
card. Nothing here runs until someone presses Start, or an agent asks and the
owner has switched that on.
"""
import json
import threading
import time
import urllib.error
import urllib.request

from .core import Oops

PORT = 8766
WATCH_APPS = ("opencode", "goose")
LOAD_LIMIT = 15 * 60
ROOMY = 65536              # agents need a long memory: OpenCode's own instructions fill about 16K tokens


def _open(url, body=None, headers=None, timeout=10):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None if body is None else json.dumps(body).encode()
    with opener.open(urllib.request.Request(url, data, headers or {}), timeout=timeout) as r:
        return json.load(r)


class Launchpad:
    def __init__(self, app, port=PORT):
        self.app, self.base = app, f"http://127.0.0.1:{port}"
        self.lock = threading.Lock()
        self.run = None                      # {id, started_at, name, state, agent, message}
        self.warm = None                     # the (id, start) of the model that has answered once
        self.cards = {}                      # profile id: the model it belongs to

    # ---- talking to Launchpad

    def _get(self, path):
        try:
            return _open(self.base + path)
        except (OSError, ValueError):
            raise Oops("Local Model Launchpad is not answering. Open it, then try again.")

    def _post(self, path, body):
        token = self._get("/api/session")["token"]      # new at each Launchpad start, so never kept
        try:
            return _open(self.base + path, body, {"Content-Type": "application/json", "X-Launcher-Token": token}, 60)
        except urllib.error.HTTPError as e:
            try:
                message = json.load(e)["error"]
            except (ValueError, KeyError, TypeError):
                message = f"error {e.code}"
            raise Oops(f"Launchpad said: {message}")
        except (OSError, ValueError):
            raise Oops("Local Model Launchpad stopped answering.")

    # ---- settings

    @property
    def settings(self):
        return dict({"profile": "", "watch": "opencode", "agents": False, "models": []}, **(self.app.settings.get("launchpad") or {}))

    def save(self, d):
        new = self.settings
        if "profile" in d:
            new["profile"] = str(d["profile"])
            if d.get("agent"):
                self.app.hub.set_local(d["agent"], new["profile"], self.card(new["profile"]))
        if d.get("watch") in WATCH_APPS + ("",):
            new["watch"] = d["watch"]
        if "agents" in d:
            new["agents"] = bool(d["agents"])
        self.app.save(launchpad=new)
        self.app.hub.agents_may_start = new["agents"]

    # ---- what the GUI shows

    def summary(self):
        run = self.run
        return {"state": run["state"], "name": run["name"], "message": run["message"], "agent": run["agent"]["id"]} if run else None

    def catalog(self):
        items = self._get("/api/catalog")
        self.cards = {p["id"]: p.get("model_id") or p["id"] for p in items}
        return items

    def card(self, profile):
        if profile not in self.cards:
            self.catalog()
        return self.cards.get(profile, profile)

    def look(self):
        """Tell Swampnet which model is loaded, and whether it answers yet."""
        try:
            status = self._get("/api/status")
        except Oops:
            return                           # Launchpad is closed; a model it started may still be running
        now = None
        if status.get("status") == "running":
            port, began = status.get("port") or 8000, (status["id"], status.get("started_at"))
            if self.warm != began and self._ready(port):
                self.warm = began            # asked once only: a busy model can be slow to say it is well
            name = status.get("name") or status["id"]
            card = status.get("model_id") or status["id"]
            now = dict(card=card, name=name, about=f"{name} {status['id']} {card}".lower(),
                       context=int((status.get("resolved_options") or {}).get("context") or 0), port=port, ready=self.warm == began)
        self.app.hub.model_changed(now)

    def keep_looking(self):
        while True:
            if self.app.hub.has_local():
                self.look()
            time.sleep(4)

    def models(self):
        """Its models, one for each however many profiles they have. Remembered for when Launchpad is closed."""
        try:
            items, on = self.catalog(), True
        except Oops:
            return dict(on=False, models=self.settings["models"])
        cards = {}
        for p in items:
            cards.setdefault(self.cards[p["id"]], []).append(self._profile(p))
        out = []
        for card, profiles in cards.items():
            p = next(p for p in items if self.cards[p["id"]] == card)
            name = p.get("group") or p.get("name") or card
            best = self._best(profiles)
            profiles.sort(key=lambda x: x["id"] != best)
            out.append(dict(card=card, name=name, family=p.get("family") or name, profile=best, context=max(x["context"] for x in profiles),
                            why=self._why(profiles[0], len(profiles) > 1), tight=0 < profiles[0]["context"] < ROOMY,
                            presets=[{k: x[k] for k in ("id", "short", "about", "vision")} for x in profiles]))
        if out != self.settings["models"]:
            self.app.save(launchpad=dict(self.settings, models=out))
        return dict(on=on, models=out)

    @staticmethod
    def _profile(p):
        """One of a model's presets, with what matters for an agent. Launchpad doesn't say how much graphics memory it takes."""
        full, group = p.get("name") or p["id"], p.get("group") or ""
        context, thinks = int((p.get("recommended") or {}).get("context") or 0), (p.get("generation") or {}).get("reasoning")
        about = [f"remembers {context // 1024}K" if context else "", {"on": "thinks first", "off": "answers straight away"}.get(thinks, ""),
                 "reads pictures" if p.get("vision") else ""]
        return {"id": p["id"], "name": full, "short": full[len(group):].lstrip(" —-") if group and full.startswith(group) else full, "context": context,
                "agent": "agent" in f"{full} {p.get('mode')}".lower(), "vision": bool(p.get("vision")), "thinks": thinks == "on",
                "engine": p.get("engine") == p.get("model_engine"), "about": ", ".join(x for x in about if x)}

    @staticmethod
    def _best(profiles):
        """The preset to recommend. More than 128K isn't worth its graphics memory, and reading pictures takes some too."""
        return max(profiles, key=lambda p: (p["context"] >= ROOMY, not p["vision"], p["engine"], p["agent"], min(p["context"], 2 * ROOMY)))["id"]

    @staticmethod
    def _why(p, several):
        """Why a preset is the recommended one, or what to look out for."""
        k = p["context"] // 1024
        if 0 < p["context"] < ROOMY:
            return (f"Tight fit: it remembers only {k}K, and OpenCode's own instructions take about 16K of that. Give it small tasks, "
                    "or make a preset with 64K or more in Launchpad.")
        why = [f"Remembers {k}K, and OpenCode's own instructions take about 16K of that." if k else "Launchpad doesn't say how much it remembers.",
               "Made for agents." if p["agent"] else "", "Thinks first, which helps with code but is slower." if p["thinks"] else ""]
        if several and k > ROOMY // 1024:
            why.append("If your graphics card runs out of memory, pick one that remembers less.")
        return " ".join(x for x in why if x)

    def choices(self, agent):
        """Profiles for the Start dialog, with the agent's own model first."""
        fits = lambda p: (self.cards[p["id"]] == agent["card"] if agent.get("card") else  # noqa: E731
                          agent["family"] in f"{p.get('name')} {p['id']} {p.get('family')}".lower())
        profiles = [dict(self._profile(p), fits=fits(p)) for p in self.catalog()]
        profiles.sort(key=lambda p: not p["fits"])
        mine = [p for p in profiles if p["fits"]]
        settings = self.settings
        picked = agent.get("profile") or (settings["profile"] if settings["profile"] in {p["id"] for p in mine} else "") or (self._best(mine) if mine else "")
        status = self._get("/api/status")
        busy = status.get("status") == "running"
        return dict(settings, profile=picked, best=self._best(mine) if mine else "", profiles=profiles, running=(status.get("name") or "A model") if busy else "",
                    ours=busy and self._is_ours(status))

    def _is_ours(self, status):
        return bool(self.run) and bool(status.get("id")) and (status["id"], status.get("started_at")) == (self.run["id"], self.run["started_at"])

    # ---- starting and stopping

    def start(self, agent, profile=None):
        """Load the model, then open the agent's watcher once the model is ready."""
        with self.lock:
            profile = profile or agent.get("profile") or self.choices(agent)["profile"]
            if not profile:
                raise Oops(f"Nobody has picked a model for {agent['name']} yet. Press Start on its card in Swampnet once to choose it.")
            card = self.card(profile)
            self.app.hub.set_local(agent["id"], profile, card)
            status = self._get("/api/status")
            if status.get("status") == "running":
                if self.card(status.get("id")) != card:
                    raise Oops(f"{status.get('name') or 'Another model'} is already running. Stop it in Launchpad first.")
                ours = self._is_ours(status)
            else:
                status, ours = self._post("/api/launch", {"id": profile}), True
            self.run = {"id": status.get("id") or profile, "started_at": status.get("started_at") if ours else None, "name": status.get("name") or profile,
                        "port": status.get("port") or 8000, "state": "loading", "agent": agent, "message": ""}
            threading.Thread(target=self._follow, args=(self.run,), daemon=True).start()
        self.app.hub.touch()

    def stop(self):
        """Only ever stops the model that was started from here."""
        with self.lock:
            if not self._is_ours(self._get("/api/status")):
                raise Oops("The model that is running wasn't started from Swampnet. Stop it in Launchpad.")
            self._post("/api/stop", {})
            self.run = None
        self.app.hub.touch()

    def _ready(self, port):
        try:
            health = _open(f"http://127.0.0.1:{port}/health", timeout=5)
            return health.get("status") == "ok" and health.get("loaded", True) is not False
        except (OSError, ValueError):
            return False

    def _follow(self, run, pause=2):
        began = time.time()
        while self.run is run:
            try:
                status = self._get("/api/status")
            except Oops:
                status = {}
            if status.get("status") == "idle":
                failed = (status.get("last") or {}).get("status") == "exited"
                return self._mark(run, "failed" if failed or run["state"] == "loading" else "stopped",
                                  "It stopped while loading. Launchpad's log says why." if run["state"] == "loading" else "")
            if run["state"] == "loading":
                if self._ready(run["port"]):
                    self.look()
                    self._mark(run, "ready", self._open_watcher(run["agent"]))
                    pause = 15
                elif time.time() - began > LOAD_LIMIT:
                    return self._mark(run, "failed", "It is taking very long to load. Check Launchpad.")
            time.sleep(pause)

    def _mark(self, run, state, message):
        if self.run is run:
            run.update(state=state, message=message)
            self.app.hub.touch()

    def _open_watcher(self, agent):
        """Returns a message only when there is something the owner has to do."""
        app = self.settings["watch"]
        return self.app.open_watcher(agent, app) if app else ""
