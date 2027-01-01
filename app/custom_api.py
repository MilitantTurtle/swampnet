"""Custom OpenAI-compatible API providers with DPAPI-locked keys.

Works like OpenRouter's local proxy: keys stay locked in Swampnet's settings.json,
OpenCode only sees the agent's badge and a localhost proxy URL, and each agent can
only send requests to its own provider and model.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from .core import Oops, guess_family
from .openrouter import lock, unlock

CUSTOM_RUN = "custom:"
RESERVED = {"openrouter", "launchpad", "local", "custom"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MODEL_RE = re.compile(r"^[\w.:/@+-]{1,120}$")
KEY_RE = re.compile(r"^[\x21-\x7e]{4,300}$")
COSTS = {"free", "low", "medium", "high", "very_high"}


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")[:32].rstrip("-")
    if not slug or slug in RESERVED or not SLUG_RE.match(slug):
        raise Oops("Use a short provider name with letters, numbers, or dashes.")
    return slug


def validate_base_url(url):
    raw = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.hostname or "").lower()
    if not host or parsed.scheme not in ("https", "http"):
        raise Oops("Enter a full https:// base URL, like https://example.com/v1.")
    if parsed.scheme == "http" and host not in ("127.0.0.1", "localhost"):
        raise Oops("Custom API URLs must use https:// (except localhost).")
    if parsed.query or parsed.fragment:
        raise Oops("Leave query strings off the base URL.")
    return raw


class CustomAPIs:
    def __init__(self, app):
        self.app = app

    @property
    def _raw(self):
        return dict(self.app.settings.get("custom_apis") or {})

    def list(self):
        """Public metadata only — never exposes saved API keys."""
        out = []
        for slug, info in sorted(self._raw.items()):
            if not isinstance(info, dict):
                continue
            out.append({
                "slug": slug,
                "name": str(info.get("name") or slug),
                "base_url": str(info.get("base_url") or ""),
                "fl_slug": str(info.get("fl_slug") or ""),
                "has_key": bool(unlock(info.get("key") or "")),
            })
        return out

    def get(self, slug):
        info = self._raw.get(slug)
        if not isinstance(info, dict):
            return None
        return dict(info, slug=slug, key=unlock(info.get("key") or ""))

    def save(self, name, base_url, key="", slug="", fl_slug=""):
        name = " ".join(str(name or "").split())[:60]
        if not name:
            raise Oops("Give this provider a name.")
        slug = slugify(slug or name)
        base_url = validate_base_url(base_url)
        key = str(key or "").strip()
        stored = self._raw
        prev = stored.get(slug) if isinstance(stored.get(slug), dict) else {}
        if key:
            if not KEY_RE.match(key):
                raise Oops("That doesn't look like an API key.")
            locked = lock(key)
        else:
            locked = prev.get("key") or ""
            if not locked:
                raise Oops("Paste an API key for this provider.")
        stored[slug] = {
            "name": name,
            "base_url": base_url,
            "fl_slug": re.sub(r"[^a-z0-9-]", "", str(fl_slug or prev.get("fl_slug") or "").lower())[:64],
            "key": locked,
        }
        self.app.save(custom_apis=stored)
        self.app.hub.touch()
        return {"slug": slug, "providers": self.list()}

    def remove(self, slug):
        slug = str(slug or "").strip().lower()
        stored = self._raw
        if slug in stored:
            del stored[slug]
            self.app.save(custom_apis=stored)
            self.app.hub.touch()
        return {"providers": self.list()}

    def add_agent(self, project, slug, model_id, context=0, strength=3, cost="free"):
        slug = str(slug or "").strip().lower()
        info = self.get(slug)
        if not info:
            raise Oops("Save this provider and API key first.")
        model_id = str(model_id or "").strip()
        if not MODEL_RE.match(model_id):
            raise Oops("Enter a valid model ID.")
        tail = re.sub(r"[^a-z0-9]+", "-", model_id.split("/")[-1].split(":")[0].lower()).strip("-")[:32].rstrip("-") or slug
        taken = self.app.hub.names(project)
        name = next(n for n in [tail] + [f"{tail}-{i}" for i in range(2, 100)] if n not in taken)
        strength = min(6, max(1, int(strength or 3)))
        cost = cost if cost in COSTS else "free"
        context = max(0, int(context or 0))
        family = guess_family(model_id)
        r = self.app.hub.human_call("add_agent", dict(
            project=project, name=name, family=family, strength=strength, cost=cost,
            model=f"{slug}/{model_id}", account=info["name"], context=context, wake="watcher",
        ))
        self.app.hub.set_runs_on(r["id"], CUSTOM_RUN + slug)
        return {"name": name}

    def forward(self, slug, badge, body):
        """Stream POST /chat/completions to the saved provider with its DPAPI-locked key."""
        info = self.get(slug)
        if not info or not info["key"]:
            raise Oops("This provider's API key is not set in Swampnet.")
        a = self.app.hub.custom_api_agent(badge, slug)
        if not a:
            raise Oops("Swampnet didn't recognize this agent's token for that provider.")
        want = a["model"].split("/", 1)[1] if "/" in (a["model"] or "") else a["model"]
        asked = str(json.loads(body).get("model") or "")
        if asked != want:
            raise Oops(f"This agent may only use {want}, not {asked}.")
        req = urllib.request.Request(info["base_url"] + "/chat/completions", data=body, headers={
            "Authorization": f"Bearer {info['key']}", "Content-Type": "application/json", "User-Agent": "Swampnet"})
        try:
            return urllib.request.urlopen(req, timeout=900)
        except urllib.error.HTTPError as e:
            return e
