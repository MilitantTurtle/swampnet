"""Public model ratings and provider pricing cache.

Fetches keyless public metadata from OpenRouter (Artificial Analysis benchmark
indices) and models.dev (per-provider pricing, context limits, and capabilities)
and caches it in Swampnet's data folder. Nothing here sends or needs a key.
"""
import gzip
import json
import os
import re
import threading
import time
import urllib.request

OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
MODELS_DEV = "https://models.dev/api.json"
FREE_LLM_CATALOG = "https://free-llm.com/catalog.json"
FREE_LLM_STATUS = "https://free-llm.com/status.json"
KEEP_RATINGS = 86400                                # refresh once a day
LEVELS = (.20, .35, .55, .72, .88)                  # share of the best score where strengths 2 to 6 start
SMALL = re.compile(r"nano|tiny|\bmini\b|\b[1-9](\.\d+)?b\b")
KEEP_PROVIDERS = (
    "zai", "zai-coding-plan", "google", "groq", "nvidia", "cohere",
    "cloudflare-workers-ai", "openrouter", "opencode", "mistral", "deepseek",
    "cerebras", "fireworks-ai", "togetherai", "moonshotai", "minimax", "xai",
    "huggingface", "siliconflow", "github-copilot", "anthropic", "openai", "alibaba",
)
SUBSCRIPTION_PROVIDERS = {"zai-coding-plan", "github-copilot"}   # models.dev marks subscriptions as $0, not free tier
ZAI_FREE_FALLBACK = {"glm-4.5-flash", "glm-4.6v-flash", "glm-4.7-flash"}


def base_slug(model_id):
    """Strip variant suffixes (:free, :tee, :batch) and leading routing tildes."""
    return str(model_id or "").split(":")[0].lstrip("~").lower()


def strength_from(value, best):
    if value is None or not best or best <= 0:
        return None
    return 1 + sum(value >= best * step for step in LEVELS)


def _num(val):
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Swampnet", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def parse_openrouter(raw_list):
    """Extract comparable Artificial Analysis v5 scores and context/price info per base model."""
    models = {}
    for m in raw_list:
        mid = m.get("id")
        if not mid:
            continue
        slug = base_slug(mid)
        entry = models.setdefault(slug, {})
        aa = (m.get("benchmarks") or {}).get("artificial_analysis") or {}
        for src, dst in (("intelligence_index", "score"), ("coding_agent_index", "coding_score"), ("engineering_index", "engineering_score")):
            val = _num(aa.get(src))
            if val is not None and dst not in entry:
                entry[dst] = round(val, 1) if val != int(val) else int(val)
        ctx = m.get("context_length")
        if ctx and (not entry.get("context") or int(ctx) > entry["context"]):
            entry["context"] = int(ctx)
        if ":free" not in mid and ":batch" not in mid and ":tee" not in mid and "price_in" not in entry:
            pricing = m.get("pricing") or {}
            pin, pout = _num(pricing.get("prompt")), _num(pricing.get("completion"))
            if pin is not None and pout is not None and min(pin, pout) >= 0:
                entry["price_in"] = round(pin * 1e6, 3)
                entry["price_out"] = round(pout * 1e6, 3)
    best_score = max((v["score"] for v in models.values() if "score" in v), default=0)
    best_coding = max((v["coding_score"] for v in models.values() if "coding_score" in v), default=0)
    out = {}
    for slug, v in models.items():
        s, c, e = v.get("score"), v.get("coding_score"), v.get("engineering_score")
        if s is not None or c is not None or e is not None:
            st = strength_from(s, best_score) if s is not None else strength_from(c, best_coding)
            if st is not None:
                v["strength"] = st
            out[slug] = v
    return out, best_score, best_coding


def parse_models_dev(data, providers=KEEP_PROVIDERS):
    """Extract per-provider pricing, free-tier status, context limits, and capabilities."""
    out = {}
    for prov in providers:
        raw_models = (data.get(prov) or {}).get("models") or {}
        if not raw_models:
            continue
        is_sub = prov in SUBSCRIPTION_PROVIDERS
        parsed = {}
        for mid, info in raw_models.items():
            cost = info.get("cost") or {}
            lim = info.get("limit") or {}
            pin, pout = _num(cost.get("input")), _num(cost.get("output"))
            free = (not is_sub) and pin == 0 and pout == 0
            modal_in = (info.get("modalities") or {}).get("input") or []
            parsed[mid.lower()] = {
                "price_in": None if is_sub or pin is None else round(pin, 3),
                "price_out": None if is_sub or pout is None else round(pout, 3),
                "free": free,
                "subscription": is_sub,
                "context": int(lim.get("context") or 0),
                "vision": "image" in modal_in,
                "reasoning": bool(info.get("reasoning")),
                "tool_call": info.get("tool_call"),
            }
        out[prov] = parsed
    return out


def parse_free_llm(catalog, status_data=None):
    """Extract free-tier provider limits, signup rules, key help links, chat models, and latest uptime."""
    latest = {}
    for p in (status_data or {}).get("providers") or []:
        hist = p.get("history") or {}
        if hist:
            day = max(hist)
            latest[p.get("slug")] = str(hist[day])
    provs = {}
    for p in (catalog or {}).get("providers") or []:
        slug = p.get("slug")
        if not slug:
            continue
        models = []
        for m in p.get("models") or []:
            kind = m.get("kind") or "chat"
            if kind != "chat":
                continue
            models.append({
                "id": str(m.get("id") or ""),
                "name": str(m.get("name") or m.get("id") or ""),
                "key": str(m.get("key") or ""),
                "context": int(m.get("context_tokens") or 0),
                "vision": bool(m.get("vision")),
            })
        provs[slug] = {
            "name": str(p.get("name") or slug),
            "category": str(p.get("category") or ""),
            "signup": str(p.get("signup_requirement") or ""),
            "rate_limit": str(p.get("rate_limit") or ""),
            "daily_limit": str(p.get("daily_limit") or ""),
            "credits": p.get("credits") or "",
            "openai_base_url": str(p.get("openai_base_url") or ""),
            "key_help_url": str(p.get("key_help_url") or p.get("url") or ""),
            "website": str(p.get("website") or ""),
            "verified": bool(p.get("verified")),
            "status": latest.get(slug, ""),
            "models": models,
        }
    meta = {
        "updated_at": str((catalog or {}).get("updated_at") or ""),
        "provider_count": int((catalog or {}).get("provider_count") or len(provs)),
        "model_count": int((catalog or {}).get("model_count") or 0),
        "status_checked_at": str((status_data or {}).get("checked_at") or ""),
        "source": "https://free-llm.com",
    }
    return provs, meta


class ModelRatings:
    def __init__(self, folder, openrouter_url=OPENROUTER_MODELS, models_dev_url=MODELS_DEV,
                 free_llm_url=FREE_LLM_CATALOG, free_llm_status_url=FREE_LLM_STATUS):
        self.folder = folder
        self.path = os.path.join(folder, "model_ratings.json")
        self.openrouter_url = openrouter_url
        self.models_dev_url = models_dev_url
        self.free_llm_url = free_llm_url
        self.free_llm_status_url = free_llm_status_url
        self.lock = threading.Lock()
        self.data = self._load()

    def _empty(self):
        return {
            "fetched_at": 0,
            "scale": "artificial_analysis_v5",
            "best_score": 0,
            "best_coding": 0,
            "scores": {},
            "providers": {
                "zai": {m: {"free": True, "subscription": False, "price_in": 0, "price_out": 0} for m in sorted(ZAI_FREE_FALLBACK)}
            },
            "free_llm": {},
            "free_llm_meta": {"source": "https://free-llm.com"},
            "sources": {"openrouter": False, "models_dev": False, "free_llm": False},
        }

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                kept = json.load(f)
            if isinstance(kept, dict) and isinstance(kept.get("scores"), dict) and isinstance(kept.get("providers"), dict):
                base = self._empty()
                sources = dict(base["sources"], **(kept.get("sources") or {}))
                merged = dict(base, **kept)
                merged["sources"] = sources
                return merged
        except (OSError, ValueError, TypeError):
            pass
        return self._empty()

    def _save(self, data):
        os.makedirs(self.folder, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, self.path)

    def refresh(self):
        """Fetch latest keyless ratings and pricing; keep prior cached section if one source fails."""
        new = dict(self.data)
        sources = dict(new.get("sources") or {})
        changed = False
        try:
            raw = _get_json(self.openrouter_url)
            scores, best_s, best_c = parse_openrouter(raw.get("data") or [])
            if scores:
                new["scores"] = scores
                new["best_score"] = best_s
                new["best_coding"] = best_c
                sources["openrouter"] = True
                changed = True
        except (OSError, ValueError, TypeError):
            pass
        try:
            raw = _get_json(self.models_dev_url)
            provs = parse_models_dev(raw)
            if provs:
                merged = dict(new.get("providers") or {})
                merged.update(provs)
                new["providers"] = merged
                sources["models_dev"] = True
                changed = True
        except (OSError, ValueError, TypeError):
            pass
        try:
            cat = _get_json(self.free_llm_url)
            status_data = None
            try:
                status_data = _get_json(self.free_llm_status_url, timeout=10)
            except (OSError, ValueError, TypeError):
                pass
            fl, fl_meta = parse_free_llm(cat, status_data)
            if fl:
                new["free_llm"] = fl
                new["free_llm_meta"] = fl_meta
                sources["free_llm"] = True
                changed = True
        except (OSError, ValueError, TypeError):
            pass
        if changed:
            new["fetched_at"] = int(time.time())
            new["sources"] = sources
            try:
                self._save(new)
            except OSError:
                pass
            self.data = new
        return self.data

    def get(self, refresh=False):
        with self.lock:
            stale = time.time() - (self.data.get("fetched_at") or 0) > KEEP_RATINGS
            missing_fl = not (self.data.get("sources") or {}).get("free_llm")
            if refresh or stale or missing_fl:
                self.refresh()
            return self.data
