"""Finding models that run on the owner's own computers, and putting them on a team.

They come from Local Model Launchpad, when that is in use, or from any server that speaks
OpenAI's protocol, such as Ollama and LM Studio. OpenCode runs the agent either way.
"""
import re
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .core import LAUNCHPAD_RUN, LOCAL, Oops
from .launchpad import _open
from .swamp import find

SERVERS = (("Ollama", 11434), ("LM Studio", 1234), ("llama.cpp", 8080))
SMALL = re.compile(r"(?<![\d.a-z])(\d+(?:\.\d+)?)b(?![a-z])", re.I)       # how many billion parameters, as in "4B"
CONTEXTS = (32768, 65536, 131072, 262144)
ROOMY = 65536             # OpenCode's own instructions already take about 16K tokens


def family_of(text):
    """The first word of a model's name, without its version: "Qwen 4" is qwen."""
    word = re.match(r"[a-z]*", text.rsplit("/", 1)[-1].strip().lower())[0]
    return word if 1 < len(word) <= 20 else "other"


def strength_of(name):
    size = SMALL.search(name)
    return 1 if size and float(size[1]) < 8 else 2


def short_name(name):
    """A name to call the agent: what comes before the model's size."""
    name = name.rsplit("/", 1)[-1].replace(".0 ", " ")
    size = SMALL.search(name)
    words = re.findall(r"[a-z0-9]+", (name[:size.start()] if size and size.start() else name).lower())
    out = ""
    for w in words[:4]:
        if len(out) + len(w) > 22:
            break
        out += ("-" if out else "") + w
    return out or "local"


def clean_address(text):
    """An address as typed, as far as /v1."""
    text = str(text or "").strip().rstrip("/")
    if "://" not in text:
        text = "http://" + text
    try:
        u = urllib.parse.urlsplit(text)
        ok = u.scheme in ("http", "https") and u.hostname and not (u.username or u.password or u.query or u.fragment) and (u.port or True)
    except ValueError:
        ok = False
    if not ok:
        raise Oops("Type the server's address, like http://127.0.0.1:11434")
    return text if text.endswith("/v1") else text + "/v1"


class LocalModels:
    def __init__(self, app, servers=SERVERS):
        self.app, self.servers = app, servers

    @property
    def addresses(self):
        """Servers the owner typed in."""
        return [a for a in self.app.settings.get("model_servers") or [] if isinstance(a, str)]

    def _ask(self, name, url):
        try:
            ids = [m["id"] for m in _open(url + "/models", timeout=2)["data"]]
            return dict(name=name, url=url, models=[i for i in ids if isinstance(i, str) and "embed" not in i.lower()][:200])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def preset(self, d):
        """Another preset for an agent that is on the team."""
        card = self.app.launchpad.card(str(d["profile"]))
        if card != self.app.hub.agent_row(int(d["id"]))["card"]:
            raise Oops("That preset belongs to another model.")
        self.app.hub.set_local(int(d["id"]), str(d["profile"]), card)
        return {}

    def look(self):
        """Everything that answers now, plus Launchpad's models as last seen when it is closed."""
        places = [(n, f"http://127.0.0.1:{port}/v1") for n, port in self.servers]
        places += [(urllib.parse.urlsplit(a).netloc, a) for a in self.addresses if a not in {u for _, u in places}]
        with ThreadPoolExecutor(len(places) + 1) as pool:
            pad = pool.submit(self.app.launchpad.models)
            found = [s for s in pool.map(lambda p: self._ask(*p), places) if s]
        pads = pad.result()
        for m in pads["models"]:
            m["strength"] = 1 if m.get("tight") else strength_of(m["name"])
        return dict(launchpad=pads, servers=found, typed=self.addresses,
                    apps={app: find(app) for app in ("claude", "agy", "codex", "opencode")})

    def add_server(self, address):
        url = clean_address(address)
        if not self._ask("", url):
            raise Oops("Nothing there answers with a list of models. Check that the server is running, and the address.")
        if url not in self.addresses:
            self.app.save(model_servers=self.addresses + [url])
        return self.look()

    def opencode_models(self, prefix=""):
        """Ask OpenCode which models it can use, optionally filtered by provider prefix (e.g. 'zai/')."""
        exe = find("opencode")
        if not exe:
            return {"found": False, "models": [], "providers": {}, "error": "OpenCode wasn't found on this computer. Install it first to connect API providers."}
        try:
            r = subprocess.run([exe, "models"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                               encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return {"found": True, "models": [], "providers": {}, "error": "OpenCode didn't answer when asked for its models."}
        if r.returncode != 0:
            return {"found": True, "models": [], "providers": {}, "error": (r.stderr or r.stdout or "OpenCode couldn't list its models.").strip()[:200]}
        all_lines = [line.strip() for line in r.stdout.splitlines() if "/" in line]
        providers = {}
        for line in all_lines:
            p = line.split("/", 1)[0]
            providers[p] = providers.get(p, 0) + 1
        models = [line for line in all_lines if not prefix or line.startswith(prefix)]
        return {"found": True, "models": models, "providers": providers, "error": ""}

    def forget_server(self, address):
        self.app.save(model_servers=[a for a in self.addresses if a != address])
        return self.look()

    def add(self, d):
        """Put a local model on a project's team."""
        if d.get("card"):
            m = next((m for m in self.app.launchpad.models()["models"] if m["card"] == d["card"]), None)
            if not m:
                raise Oops("Launchpad doesn't have that model any more.")
            profile, strength = str(d.get("profile") or ""), int(d.get("strength") or 0)
            if profile and profile not in {x["id"] for x in m.get("presets") or []}:
                raise Oops("Launchpad doesn't have that preset any more. Press Look again.")
            text = f"{m['name']} {m['card']} {m['family']}".lower()
            return self.app.hub.add_local(d["project"], short_name(m["name"]), text, dict(
                family=family_of(m["family"]), model=m["name"], strength=1 if m.get("tight") else strength_of(m["name"]), runs_on=LAUNCHPAD_RUN,
                card=m["card"], profile=m["profile"]), **dict({"profile": profile} if profile else {}, **({"strength": min(5, strength)} if strength > 0 else {})))
        url, model = clean_address(d.get("server")), str(d.get("model") or "").strip()
        if url not in self.addresses and url not in [f"http://127.0.0.1:{port}/v1" for _, port in self.servers]:
            raise Oops("Add that server first.")
        if not model or len(model) > 200:
            raise Oops("Pick a model.")
        return self.app.hub.add_local(d["project"], short_name(model), "", dict(
            family=family_of(model), model=LOCAL + model, strength=strength_of(model), runs_on=url,
            context=int(d["context"]) if int(d.get("context") or 0) in CONTEXTS else ROOMY))


