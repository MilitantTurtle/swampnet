"""Models from OpenRouter as agents: free ones, and paid ones from its credit.

OpenCode runs them, started by a watcher. This module keeps the key, lists
the models, and reads how much is left. It only asks OpenRouter for its model
list and for the key's own figures, which costs nothing.
"""
import base64
import datetime
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .core import OPENROUTER, Oops, guess_family
from .ratings import SMALL, base_slug, combined_ratio, strength_from

BASE = "https://openrouter.ai/api/v1"
FREE, PAID = "OpenRouter free", "OpenRouter"       # the names of its two accounts on the Usage page
DAILY = 1.0                 # dollars a day for paid models, until the owner changes it
KEEP_LIST = 3600
CHECK_EVERY, CHECK_IDLE = 60, 600


def midnight(now=None):
    """When the day's counts start again: midnight UTC."""
    now = time.time() if now is None else now
    return (int(now) // 86400 + 1) * 86400


def when(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def cost_of(price_in, price_out):
    """Dollars per million tokens as one of Swampnet's cost levels. Agents read far more than they write."""
    price = (3 * price_in + price_out) / 4
    return "free" if not price else "low" if price < 1 else "medium" if price < 4 else "high" if price < 10 else "very_high"


def tidy(m):
    """One entry of OpenRouter's list, or None for one that can't work as an agent."""
    try:
        price_in, price_out = (float(m["pricing"][k]) * 1e6 for k in ("prompt", "completion"))
        if min(price_in, price_out) < 0 or "tools" not in m["supported_parameters"] or m["id"].endswith(":batch"):
            return None                      # no fixed price, can't run commands, or only for bulk jobs
        ends = when(m.get("expiration_date"))
        if ends and ends < time.time():
            return None
        free, thinks = not (price_in or price_out), m.get("reasoning") or {}
        return dict(id=m["id"], name=m.get("name") or m["id"], context=int(m.get("context_length") or 0), created=m.get("created") or 0,
                    price_in=round(price_in, 3), price_out=round(price_out, 3), free=free, family=guess_family(m["id"]),
                    cost=cost_of(price_in, price_out), account=FREE if free else PAID,
                    efforts=[str(e) for e in thinks.get("supported_efforts") or []], effort=str(thinks.get("default_effort") or ""))
    except (KeyError, TypeError, ValueError):
        return None


def rated(models, raw):
    """Fill in how hard a task each model can do, 1 to 6. OpenRouter passes on Artificial Analysis's intelligence
    and coding agent scores for some of them. Each is compared with the best one's on the same scale. The rest get a guess."""
    scores, coding, eng = {}, {}, {}
    for m in raw:                            # a free or private version of a model is the same model
        slug = base_slug(m.get("id"))
        aa = (m.get("benchmarks") or {}).get("artificial_analysis") or {}
        for field, target in (("intelligence_index", scores), ("coding_agent_index", coding), ("engineering_index", eng)):
            try:
                val = aa.get(field)
                if val is not None:
                    target.setdefault(slug, float(val))
            except (KeyError, TypeError, ValueError):
                pass
    best, best_code = max(scores.values(), default=0), max(coding.values(), default=0)
    for m in models:
        slug = base_slug(m["id"])
        m["score"] = scores.get(slug)
        m["coding_score"] = coding.get(slug)
        m["engineering_score"] = eng.get(slug)
        ratio = combined_ratio(m["score"], m["coding_score"], best, best_code)
        if ratio is not None:
            m["strength"] = strength_from(ratio, 1.0)
            m["both_score"] = round(ratio * 100)
        else:
            m["strength"] = 2 if SMALL.search(m["id"].lower()) else 3
    return models


LOCKED = "windows:"


def _windows_lock(data, lock):
    """Windows' own protection for secrets: only this Windows account can turn it back."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]
    given, got = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), Blob()
    crypt = ctypes.windll.crypt32
    ok = (crypt.CryptProtectData if lock else crypt.CryptUnprotectData)(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(got))
    if not ok:
        raise OSError("Windows refused")
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(got.data, ctypes.c_void_p))


def lock(secret):
    """How a key is kept on disk, so an agent that looks at the file doesn't see it. One that means to can still get it:
    agents run as the same user. Other systems have nothing built in, so there it stays as it is."""
    if os.name == "nt" and secret and not secret.startswith(LOCKED):
        try:
            kept = LOCKED + base64.b64encode(_windows_lock(secret.encode(), True)).decode()
            if unlock(kept) == secret:
                return kept
        except (OSError, ValueError, AttributeError):
            pass
    return secret


def unlock(kept):
    if not (kept or "").startswith(LOCKED):
        return kept
    try:
        return _windows_lock(base64.b64decode(kept[len(LOCKED):]), False).decode()
    except (OSError, ValueError, AttributeError):
        return ""


class OpenRouter:
    def __init__(self, app, base=BASE):
        self.app, self.base = app, base
        self.lock = threading.Lock()
        self.models, self.listed_at = [], 0
        self.left = None                     # what the key's own page last said
        self.problem = ""

    @property
    def settings(self):
        kept = dict({"key": "", "daily": DAILY}, **(self.app.settings.get("openrouter") or {}))
        return dict(kept, key=unlock(kept["key"]))

    def keep(self, **changes):
        new = dict(self.settings, **changes)
        self.app.save(openrouter=dict(new, key=lock(new["key"])))

    def _get(self, path, key):
        req = urllib.request.Request(self.base + path, headers={"Authorization": f"Bearer {key}", "User-Agent": "Swampnet"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)["data"]
        except urllib.error.HTTPError as e:
            raise Oops("OpenRouter didn't accept the key." if e.code in (401, 403) else f"OpenRouter answered with error {e.code}.")
        except (OSError, ValueError, KeyError, TypeError):
            raise Oops("OpenRouter can't be reached right now.")

    # ---- what the GUI does

    def save_key(self, key):
        key = str(key or "").strip()
        if not key:
            self.left, self.problem = None, ""
            self.keep(key="")
        else:
            if not re.fullmatch(r"[\x21-\x7e]{8,300}", key):
                raise Oops("That doesn't look like an OpenRouter key.")
            left = self._get("/key", key)
            self.keep(key=key)
            self._note(left)
        self.app.hub.touch()

    def save_daily(self, value):
        try:
            daily = None if value in (None, "") else round(float(value), 2)
        except (TypeError, ValueError):
            raise Oops("Type an amount in dollars, like 1.50.")
        if daily is not None and not 0 <= daily < 1e6:
            raise Oops("Type an amount in dollars, like 1.50.")
        self.keep(daily=daily)
        if self.left:
            self._note(self.left)
        self.app.hub.touch()

    def choices(self):
        """Models that can work as agents: free first, then the newest."""
        key = self.settings["key"]
        if not key:
            return {"models": []}
        with self.lock:
            if time.time() - self.listed_at > KEEP_LIST:
                raw = self._get("/models?supported_parameters=tools", key)
                self.models = rated([m for m in map(tidy, raw) if m], raw)
                self.models.sort(key=lambda m: (not m["free"], -m["created"]))
                self.listed_at = time.time()
            return {"models": self.models}

    def add(self, project, model, effort="", strength=0):
        """Put a model on the project's team, with sensible starting points. `strength`: what the page suggests for that thinking level."""
        m = next((x for x in self.choices()["models"] if x["id"] == model), None)
        if not m:
            raise Oops("That model isn't on OpenRouter's list any more.")
        name = re.sub(r"[^a-z0-9]+", "-", m["id"].split("/")[-1].split(":")[0].lower()).strip("-")
        taken = self.app.hub.names(project)
        name = next(n for n in [name] + [f"{name}-{i}" for i in range(2, 100)] if n not in taken)
        self.app.hub.human_call("add_agent", dict(
            {k: m[k] for k in ("family", "context", "strength", "cost", "account")}, **({"strength": int(strength)} if strength else {}), effort=effort if effort in m["efforts"] else "", project=project, name=name, model=OPENROUTER + m["id"], wake="watcher"))
        self.refresh()
        return {"name": name}

    def status(self):
        s, d = self.settings, self.left or {}
        free = d.get("free_model_daily_requests") or {}
        return {"on": bool(s["key"]), "daily": s["daily"], "problem": self.problem, "today": d.get("usage_daily"), "cap": d.get("limit"),
                "cap_left": d.get("limit_remaining"), "new": bool(d.get("is_free_tier")), "free_left": free.get("remaining"), "free_limit": free.get("limit")}

    # ---- passing on what an agent's app asks a model

    def forward(self, badge, body):
        """Send an agent's request on with the key. Returns what OpenRouter answers, to be read bit by bit.
        An agent can only use its own model, and only while there is money for it."""
        a = self.app.hub.openrouter_agent(badge)
        if not a:
            raise Oops("Swampnet didn't recognize this agent's token.")
        asked = str(json.loads(body).get("model"))
        if OPENROUTER + asked != a["model"]:
            want = a["model"].removeprefix(OPENROUTER)
            raise Oops(f"This agent may only use {want}, not {asked}.")
        key = self.settings["key"]
        if not key:
            raise Oops("There is no OpenRouter key in Swampnet.")
        if a["left"] is not None and a["left"] <= 0:
            used_up = Oops("Today's amount for OpenRouter is used up.")
            used_up.code = 429               # it works again by itself
            raise used_up
        req = urllib.request.Request(self.base + "/chat/completions", data=body, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "Swampnet"})
        try:
            return urllib.request.urlopen(req, timeout=900)
        except urllib.error.HTTPError as e:
            return e                         # its own explanation is worth passing on

    # ---- how much is left

    def _note(self, d):
        """Fill in both accounts on the Usage page."""
        self.left, self.problem = d, ""
        free = d.get("free_model_daily_requests") or {}
        if free.get("limit"):
            left = max(0, free.get("remaining") or 0)
            self.app.hub.set_usage(FREE, 100 * left / free["limit"], midnight())
        parts = []                           # (share left, when it starts again): the smallest counts
        daily = self.settings["daily"]
        if daily is not None:
            parts.append((1 - (d.get("usage_daily") or 0) / daily if daily else 0, midnight()))
        budget = d.get("effective_budget") or {}
        if budget.get("limit_usd"):
            parts.append(((budget.get("remaining_usd") or 0) / budget["limit_usd"], when(budget.get("resets_at"))))
        elif d.get("limit"):
            parts.append(((d.get("limit_remaining") or 0) / d["limit"], None))
        if parts:
            share, resets = min(parts, key=lambda x: x[0])
            self.app.hub.set_usage(PAID, 100 * min(1, max(0, share)), resets)
        else:
            self.app.hub.set_usage(PAID, None, None)

    def refresh(self):
        key = self.settings["key"]
        if not key:
            return
        try:
            self._note(self._get("/key", key))
        except Oops as e:
            if self.problem != str(e):
                self.problem = str(e)
                self.app.hub.touch()

    def follow(self):
        """Keep the figures fresh while one of its agents is at work."""
        last = 0
        while True:
            time.sleep(5)
            if time.time() - last >= (CHECK_EVERY if self.app.hub.uses(OPENROUTER) else CHECK_IDLE):
                last = time.time()
                self.refresh()
