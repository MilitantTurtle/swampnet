"""Public model ratings and provider pricing cache.

Fetches keyless public metadata from OpenRouter (Artificial Analysis benchmark
indices) and models.dev (per-provider pricing, context limits, and capabilities)
and caches it in Swampnet's data folder. Nothing here sends or needs a key.
"""
import gzip
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

from .core import Oops

OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
MODELS_DEV = "https://models.dev/api.json"
FREE_LLM_CATALOG = "https://free-llm.com/catalog.json"
FREE_LLM_STATUS = "https://free-llm.com/status.json"
FREE_LLM_PROVIDER = "https://free-llm.com/provider/"
KEEP_WATCH_OUT = 7 * 86400                          # refresh per-provider watch-out note once a week
SWE_BENCH_URL = "https://raw.githubusercontent.com/SWE-bench/swe-bench.github.io/master/data/leaderboards.json"
AA_FREE_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
EFFORT_RE = re.compile(r"\s*\((extra[\s-]?high|xhigh|max|high|medium|low|minimal|non[\s-]?reasoning)(?:\s+effort)?(?:\s*,[^)]*)?\)\s*$", re.I)
AA_MODE_RE = re.compile(r"\s*\((?:persistent|default fallback)\)\s*$", re.I)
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
# Explicitly flagged self-reported coding/agent benchmarks from official model cards and technical reports
# (never mixed into Artificial Analysis v5 intelligence/coding scores)
# Boards: "verified" (SWE-bench Verified), "lite" (SWE-bench Lite), "pro" (SWE-bench Pro),
#         "tb21" (Terminal-Bench 2.1), "lcb6" (LiveCodeBench v6), "deepswe" (DeepSWE v1.1)
SWE_SELF_REPORTED = {
    "intellect4": {"resolved": 81.0, "board": "tb21", "self_reported": True, "label": "INTELLECT-4"},
    "particle1": {"resolved": 79.9, "board": "tb21", "self_reported": True, "label": "Particle-1"},
    "flintv11": {"resolved": 76.6, "board": "verified", "self_reported": True, "label": "Flint v1.1"},
    "gemma431bit": {"resolved": 80.0, "board": "lcb6", "self_reported": True, "label": "Gemma 4 31B IT"},
    "gemma426ba4bit": {"resolved": 77.1, "board": "lcb6", "self_reported": True, "label": "Gemma 4 26B A4B IT"},
    "nemotron3ultra550ba55b": {"resolved": 70.7, "board": "verified", "self_reported": True, "label": "Nemotron 3 Ultra"},
    "nemotron35lightning": {"resolved": 51.6, "board": "verified", "self_reported": True, "label": "Nemotron 3.5 Lightning"},
    "lfm317b": {"resolved": 43.4, "board": "verified", "self_reported": True, "label": "LFM3-1.7B"},
    "minimaxm31flash": {"resolved": 73.7, "board": "deepswe", "self_reported": True, "label": "MiniMax-M3.1-Flash"},
    "glm47flash": {"resolved": 59.2, "board": "verified", "self_reported": True, "label": "glm-4.7-flash"},
    "glm47": {"resolved": 73.8, "board": "verified", "self_reported": True, "label": "glm-4.7"},
    "glm51": {"resolved": 58.4, "board": "pro", "self_reported": True, "label": "glm-5.1"},
    "glm52": {"resolved": 62.1, "board": "pro", "self_reported": True, "label": "glm-5.2"},
    "gptoss120b": {"resolved": 62.4, "board": "verified", "self_reported": True, "label": "gpt-oss-120b"},
    "minimaxm3": {"resolved": 80.5, "board": "verified", "self_reported": True, "label": "minimax-m3"},
    "qwen3827b": {"resolved": 61.7, "board": "pro", "self_reported": True, "label": "qwen3.8-27b"},
    # read on 1 January 2027 on the makers' own pages
    "gemini4argon": {"resolved": 77.9, "board": "deepswe", "self_reported": True, "label": "Gemini 4 Argon",
        "source": "https://deepmind.google/models/model-cards/gemini-4-argon/"},
    "gemini38flash": {"resolved": 73.7, "board": "deepswe", "self_reported": True, "label": "Gemini 3.8 Flash",
        "source": "https://deepmind.google/models/model-cards/gemini-3-8-flash/"},
    "gemini37flash": {"resolved": 65.3, "board": "deepswe", "self_reported": True, "label": "Gemini 3.7 Flash",
        "source": "https://deepmind.google/models/model-cards/gemini-3-7-flash/"},
    "glm53": {"resolved": 66.9, "board": "deepswe", "self_reported": True, "label": "GLM-5.3",
        "source": "https://huggingface.co/zai-org/GLM-5.3"},
    "deepseekv41flash": {"resolved": 74.2, "board": "deepswe", "self_reported": True, "label": "DeepSeek V4.1 Flash",
        "source": "https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash"},
    "deepseekv41flash1017": {"resolved": 77.0, "board": "deepswe", "self_reported": True, "label": "DeepSeek V4.1 Flash 1017",
        "source": "https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017"},
    "deepseekv4pro0813": {"resolved": 62.7, "board": "deepswe", "self_reported": True, "label": "DeepSeek V4 Pro 0813",
        "source": "https://huggingface.co/deepseek-ai/DeepSeek-V4-Pro-0813"},
    "deepseekv4flash0731": {"resolved": 54.4, "board": "deepswe", "self_reported": True, "label": "DeepSeek V4 Flash 0731",
        "source": "https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash-0731"},
    "mimov26pro": {"resolved": 71.9, "board": "deepswe", "self_reported": True, "label": "MiMo V2.6 Pro",
        "source": "https://huggingface.co/XiaomiMiMo/MiMo-V2.6-Pro-RL"},
    "mimov26flash": {"resolved": 67.9, "board": "deepswe", "self_reported": True, "label": "MiMo V2.6 Flash",
        "source": "https://huggingface.co/XiaomiMiMo/MiMo-V2.6-Flash-RL"},
    "deepseekv4pro": {"resolved": 80.6, "board": "verified", "self_reported": True, "label": "DeepSeek V4 Pro",
        "source": "https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash"},
    "qwen35397ba17b": {"resolved": 76.4, "board": "verified", "self_reported": True, "label": "Qwen3.5 397B A17B",
        "source": "https://huggingface.co/Qwen/Qwen3.5-397B-A17B"},
    "qwen3627b": {"resolved": 77.2, "board": "verified", "self_reported": True, "label": "Qwen3.6 27B",
        "source": "https://huggingface.co/Qwen/Qwen3.6-27B"},
    "qwen3635ba3b": {"resolved": 73.4, "board": "verified", "self_reported": True, "label": "Qwen3.6 35B A3B",
        "source": "https://huggingface.co/Qwen/Qwen3.6-35B-A3B"},
    "minimaxm27": {"resolved": 56.2, "board": "pro", "self_reported": True, "label": "MiniMax-M2.7",
        "source": "https://huggingface.co/MiniMaxAI/MiniMax-M2.7"},
}


def swe_norm(text):
    """Canonical alphanumeric key for matching model names across SWE-bench and API slugs."""
    s = str(text or "").strip().split("/")[-1].split(":")[0].lower().replace("+", "plus")
    s = re.sub(r"(\d)p(\d)", r"\1\2", s)       # Fireworks style: glm-5p3 -> glm-53, v4p1 -> v41
    return re.sub(r"[^a-z0-9]+", "", s)


def _aa_name_key(name):
    """Return (normalized_base_key, normalized_effort) from an Artificial Analysis display name."""
    raw = str(name or "").strip()
    m = EFFORT_RE.search(raw)
    if m:
        effort = re.sub(r"[\s-]+", "", m.group(1).lower()).replace("extrahigh", "xhigh").replace("nonreasoning", "none")
        base_name = raw[:m.start()].strip()
    else:
        effort = ""
        base_name = raw
    base_name = AA_MODE_RE.sub("", base_name).strip()
    return swe_norm(base_name), effort


def base_slug(model_id):
    """Strip variant suffixes (:free, :tee, :batch) and leading routing tildes."""
    return str(model_id or "").split(":")[0].lstrip("~").lower()


def strength_from(value, best):
    if value is None or not best or best <= 0:
        return None
    return 1 + sum(value >= best * step for step in LEVELS)


def combined_ratio(score, coding, best_score, best_coding):
    """Normalized 0..1 average of Artificial Analysis v5 intel and coding scores (uses whichever exist)."""
    parts = []
    if score is not None and best_score and best_score > 0:
        parts.append(score / best_score)
    if coding is not None and best_coding and best_coding > 0:
        parts.append(coding / best_coding)
    return sum(parts) / len(parts) if parts else None


def eng_offsets(entries, min_pairs=3):
    """Mean (intel - eng) and (coding - eng) offsets from models that have both real scores."""
    intel_d, code_d = [], []
    for v in entries:
        e = _num(v.get("engineering_score"))
        if e is None:
            continue
        s, c = _num(v.get("score")), _num(v.get("coding_score"))
        if s is not None:
            intel_d.append(s - e)
        if c is not None:
            code_d.append(c - e)
    return {
        "intel": round(sum(intel_d) / len(intel_d), 2) if len(intel_d) >= min_pairs else None,
        "coding": round(sum(code_d) / len(code_d), 2) if len(code_d) >= min_pairs else None,
        "intel_n": len(intel_d),
        "coding_n": len(code_d),
    }


def swampnet_avg(score, coding, eng, best_score, best_coding, offsets=None):
    """(avg_0_100, estimated, est_score, est_coding) using real scores first and engineering_index only to fill a gap."""
    s, c, e = _num(score), _num(coding), _num(eng)
    if s is not None and c is not None:
        r = combined_ratio(s, c, best_score, best_coding)
        return (round(r * 100), False, None, None) if r is not None else (None, False, None, None)
    offsets = offsets or {}
    est_s = est_c = None
    if s is None and e is not None and offsets.get("intel") is not None and best_score:
        est_s = round(max(0.0, min(float(best_score), e + offsets["intel"])), 1)
    if c is None and e is not None and offsets.get("coding") is not None and best_coding:
        est_c = round(max(0.0, min(float(best_coding), e + offsets["coding"])), 1)
    r = combined_ratio(s if s is not None else est_s, c if c is not None else est_c, best_score, best_coding)
    if r is None:
        return (None, False, None, None)
    return (round(r * 100), True, est_s, est_c)


def _apply_swampnet_avg(scores, best_score, best_coding):
    offsets = eng_offsets(scores.values())
    for v in scores.values():
        avg, est, est_s, est_c = swampnet_avg(v.get("score"), v.get("coding_score"), v.get("engineering_score"), best_score, best_coding, offsets)
        if avg is not None:
            v["swamp_avg"] = avg
            v["swamp_est"] = est
        if est_s is not None:
            v["est_score"] = est_s
        else:
            v.pop("est_score", None)
        if est_c is not None:
            v["est_coding"] = est_c
        else:
            v.pop("est_coding", None)
    return offsets


def _num(val):
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def parse_watch_out(page_html):
    """Extract the plain-text 'Watch out' caveat paragraph from a free-llm.com provider page."""
    m = re.search(r"Watch out\s*</h3>\s*<p[^>]*>([\s\S]*?)</p>", str(page_html or ""), re.I)
    if not m:
        return ""
    text = re.sub(r"<[^>]+>", " ", m.group(1))
    text = " ".join(html.unescape(text).split())
    return text[:500]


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
            ratio = combined_ratio(s, c, best_score, best_coding)
            if ratio is not None:
                v["strength"] = strength_from(ratio, 1.0)
                v["both_score"] = round(ratio * 100)
            out[slug] = v
    _apply_swampnet_avg(out, best_score, best_coding)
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
            "openai_compatible": bool(p.get("openai_compatible")),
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


def parse_swe_bench(data):
    """Extract best single-model % resolved per model from SWE-bench Verified (preferred) and Lite."""
    out = {}
    for board_name, board_key in (("Verified", "verified"), ("Lite", "lite")):
        lb = next((x for x in (data or {}).get("leaderboards") or [] if x.get("name") == board_name), None)
        if not lb:
            continue
        for entry in lb.get("results") or []:
            mtags = [t[6:].strip() for t in (entry.get("tags") or []) if str(t).startswith("Model:")]
            if len(mtags) != 1:
                continue                        # skip multi-model ensembles so one model isn't credited for another
            val = _num(entry.get("resolved"))
            if val is None:
                continue
            raw_id = mtags[0].split("/")[-1].split(":")[0]
            key = swe_norm(raw_id)
            if not key:
                continue
            prev = out.get(key)
            # Keep Verified over Lite; within the same board keep the highest resolved score.
            if prev and (prev["board"] == "verified" and board_key != "verified"):
                continue
            if prev and prev["board"] == board_key and prev["resolved"] >= round(val, 1):
                continue
            out[key] = {"resolved": round(val, 1), "board": board_key, "self_reported": False, "label": raw_id}
    for key, val in SWE_SELF_REPORTED.items():
        if key not in out:
            out[key] = dict(val)
    return out


def parse_aa_free(pages):
    """Extract per-effort model scores and median tok/s from Artificial Analysis API v2 /free pages."""
    version = ""
    out = []
    for page in pages or []:
        if not version and page.get("intelligence_index_version"):
            version = str(page["intelligence_index_version"])
        for item in page.get("data") or []:
            ev = item.get("evaluations") or {}
            score = _num(ev.get("artificial_analysis_intelligence_index"))
            coding = _num(ev.get("artificial_analysis_coding_index"))
            agentic = _num(ev.get("artificial_analysis_agentic_index"))
            if score is None and coding is None and agentic is None:
                continue
            name = str(item.get("name") or item.get("slug") or "")
            key, effort = _aa_name_key(name)
            pr = item.get("pricing") or {}
            perf = item.get("performance") or {}
            tok_s = _num(perf.get("median_output_tokens_per_second"))
            pin, pout = _num(pr.get("price_1m_input_tokens")), _num(pr.get("price_1m_output_tokens"))
            out.append({
                "slug": str(item.get("slug") or ""),
                "key": key,
                "name": name,
                "effort": effort,
                "score": round(score, 1) if score is not None else None,
                "coding_score": round(coding, 1) if coding is not None else None,
                "agentic_score": round(agentic, 1) if agentic is not None else None,
                "price_in": round(pin, 3) if pin is not None else None,
                "price_out": round(pout, 3) if pout is not None else None,
                "tok_s": round(tok_s) if tok_s is not None else None,
            })
    return out, version


def fetch_aa_free(api_key, base_url=AA_FREE_URL, max_pages=10):
    """Fetch paginated /api/v2/language/models/free with x-api-key. Never logs or stores the key."""
    pages = []
    for page_num in range(1, max_pages + 1):
        req = urllib.request.Request(f"{base_url}?page={page_num}&page_size=200", headers={
            "x-api-key": api_key, "User-Agent": "Swampnet", "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                body = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Oops("Artificial Analysis didn't accept that API key.")
            if e.code == 429:
                raise Oops("Artificial Analysis rate limit reached. Try again later.")
            raise Oops(f"Artificial Analysis answered with error {e.code}.")
        except (OSError, ValueError, TypeError):
            raise Oops("Artificial Analysis can't be reached right now.")
        pages.append(body)
        if not (body.get("pagination") or {}).get("has_more"):
            break
    return parse_aa_free(pages)


class ModelRatings:
    def __init__(self, folder, openrouter_url=OPENROUTER_MODELS, models_dev_url=MODELS_DEV,
                 free_llm_url=FREE_LLM_CATALOG, free_llm_status_url=FREE_LLM_STATUS,
                 swe_bench_url=SWE_BENCH_URL, aa_free_url=AA_FREE_URL):
        self.folder = folder
        self.path = os.path.join(folder, "model_ratings.json")
        self.openrouter_url = openrouter_url
        self.models_dev_url = models_dev_url
        self.free_llm_url = free_llm_url
        self.free_llm_status_url = free_llm_status_url
        self.swe_bench_url = swe_bench_url
        self.aa_free_url = aa_free_url
        self.lock = threading.Lock()
        self.data = self._load()

    def _empty(self):
        return {
            "fetched_at": 0,
            "scale": "artificial_analysis_v5",
            "best_score": 0,
            "best_coding": 0,
            "scores": {},
            "swe_scores": dict(SWE_SELF_REPORTED),
            "aa_models": [],
            "aa_version": "",
            "providers": {
                "zai": {m: {"free": True, "subscription": False, "price_in": 0, "price_out": 0} for m in sorted(ZAI_FREE_FALLBACK)}
            },
            "free_llm": {},
            "free_llm_meta": {"source": "https://free-llm.com"},
            "watch_out": {},
            "sources": {"openrouter": False, "models_dev": False, "free_llm": False, "swe_bench": False, "aa_api": False},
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
                swe = dict(merged.get("swe_scores") or {})
                for key, val in SWE_SELF_REPORTED.items():
                    swe.setdefault(key, dict(val))
                merged["swe_scores"] = swe
                if merged.get("aa_models"):
                    fixed = []
                    for x in merged["aa_models"]:
                        if isinstance(x, dict):
                            k, eff = _aa_name_key(x.get("name") or x.get("slug") or "")
                            fixed.append(dict(x, key=k or x.get("key", ""), effort=eff))
                    merged["aa_models"] = fixed
                merged["eng_offsets"] = _apply_swampnet_avg(merged["scores"], merged.get("best_score") or 0, merged.get("best_coding") or 0)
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

    def clear_aa(self):
        with self.lock:
            new = dict(self.data)
            new["aa_models"] = []
            new["aa_version"] = ""
            sources = dict(new.get("sources") or {})
            sources["aa_api"] = False
            new["sources"] = sources
            try:
                self._save(new)
            except OSError:
                pass
            self.data = new
        return self.data

    def refresh(self, aa_key=""):
        """Fetch latest keyless ratings and pricing (plus optional AA v2 free API); keep prior cached section if one fails."""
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
                new["eng_offsets"] = eng_offsets(scores.values())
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
        try:
            swe = _get_json(self.swe_bench_url, timeout=25)
            parsed_swe = parse_swe_bench(swe)
            if parsed_swe:
                new["swe_scores"] = parsed_swe
                sources["swe_bench"] = True
                changed = True
        except (OSError, ValueError, TypeError):
            pass
        if aa_key:
            try:
                aa_models, aa_ver = fetch_aa_free(aa_key, self.aa_free_url)
                if aa_models:
                    new["aa_models"] = aa_models
                    new["aa_version"] = aa_ver
                    sources["aa_api"] = True
                    changed = True
            except Oops:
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

    def _aa_score_for(self, cleaned, tail):
        """Cache-only max Intelligence Index score from AA API v2 rows for a model."""
        rows = self.data.get("aa_models") or []
        if not rows:
            return None
        vend = cleaned.split("/", 1)[0] if "/" in cleaned else ""
        keys = [swe_norm(tail), swe_norm(re.sub(r"[-.]0$", "", tail))]
        if vend:
            keys += [swe_norm(vend + tail), swe_norm(vend + re.sub(r"[-.]0$", "", tail))]
        for k in keys:
            hits = [r["score"] for r in rows if r.get("key") == k and r.get("score") is not None]
            if hits:
                return max(hits)
        return None

    def _lookup_score(self, model_name):
        raw = str(model_name or "").strip()
        if not raw:
            return None, ""
        cleaned = raw.removeprefix("openrouter/").removeprefix("local/").split(":")[0].lower()
        tail = cleaned.split("/")[-1]
        scores = self.data.get("scores") or {}
        rt = scores.get(cleaned) or next((v for k, v in scores.items() if k.endswith("/" + tail)), None)
        if rt is not None and rt.get("score") is not None:
            return rt, tail
        aa_s = self._aa_score_for(cleaned, tail)
        if aa_s is not None:
            return dict(rt or {}, score=aa_s, aa_fill=True), tail
        return rt, tail

    def rank_score(self, model_name):
        """Cache-only 0..100 score for breaking lead ties (Swampnet avg first, else combined_ratio)."""
        rt, _ = self._lookup_score(model_name)
        if not rt:
            return 0
        if rt.get("swamp_avg") is not None:
            return float(rt["swamp_avg"])
        if rt.get("both_score") is not None:
            return float(rt["both_score"])
        bs, bc = self.data.get("best_score") or 0, self.data.get("best_coding") or 0
        r = combined_ratio(rt.get("score"), rt.get("coding_score"), bs, bc)
        return round(r * 100, 1) if r is not None else 0

    def summary_for(self, model_name):
        """Compact benchmark label for prompts (cache-only, never hits the network)."""
        rt, tail = self._lookup_score(model_name)
        if not tail:
            return ""
        bits = []
        if rt:
            if rt.get("coding_score") is not None:
                bits.append(f"coding {round(rt['coding_score'])}")
            if rt.get("score") is not None:
                bits.append(f"intel {round(rt['score'])}")
            if not bits and rt.get("engineering_score") is not None:
                bits.append(f"eng {round(rt['engineering_score'])}")
        swe = (self.data.get("swe_scores") or {}).get(swe_norm(tail))
        if swe:
            board = {"verified": "SWE", "lite": "SWE Lite", "pro": "SWE Pro", "tb21": "TB 2.1", "lcb6": "LCB v6", "deepswe": "DeepSWE"}.get(swe.get("board"), "SWE")
            note = " self-reported" if swe.get("self_reported") else ""
            bits.append(f"{board} {swe['resolved']}%{note}")
        return ", ".join(bits)

    def has_vision(self, model_name):
        """Cache-only vision capability lookup from models.dev / free-llm.com (True, False, or None if unknown)."""
        raw = str(model_name or "").strip()
        if not raw:
            return None
        cleaned = raw.removeprefix("openrouter/").removeprefix("local/").split(":")[0].lower()
        parts = cleaned.split("/", 1)
        prov, short = (parts[0], parts[1]) if len(parts) == 2 else ("", parts[0])
        tail = short.split("/")[-1]
        provs = self.data.get("providers") or {}
        if prov and prov in provs:
            hit = provs[prov].get(short) or provs[prov].get(tail)
            if hit is not None and "vision" in hit:
                return bool(hit["vision"])
        for models in provs.values():
            hit = models.get(short) or models.get(tail)
            if hit is not None and "vision" in hit:
                return bool(hit["vision"])
        norm = swe_norm(tail)
        for p in (self.data.get("free_llm") or {}).values():
            for m in p.get("models") or []:
                if swe_norm(m.get("key")) == norm or swe_norm(m.get("id")) == norm:
                    return bool(m.get("vision"))
        return None

    def watch_out(self, slug):
        """On-demand, 7-day cached 'Watch out' note from free-llm.com for one provider (never bulk-scrapes)."""
        slug = str(slug or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9-]+", slug):
            return {"slug": slug, "text": ""}
        with self.lock:
            cache = self.data.get("watch_out") or {}
            hit = cache.get(slug)
            if isinstance(hit, dict) and time.time() - (hit.get("at") or 0) < KEEP_WATCH_OUT:
                return {"slug": slug, "text": str(hit.get("text") or "")}
        text = ""
        try:
            req = urllib.request.Request(FREE_LLM_PROVIDER + slug, headers={"User-Agent": "Swampnet", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=12) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                text = parse_watch_out(raw.decode("utf-8", "ignore"))
        except (OSError, ValueError, TypeError):
            if isinstance(hit, dict):
                return {"slug": slug, "text": str(hit.get("text") or "")}
            return {"slug": slug, "text": ""}
        with self.lock:
            cache = dict(self.data.get("watch_out") or {})
            cache[slug] = {"text": text, "at": int(time.time())}
            new = dict(self.data, watch_out=cache)
            try:
                self._save(new)
            except OSError:
                pass
            self.data = new
        return {"slug": slug, "text": text}

    def get(self, refresh=False, aa_key=""):
        with self.lock:
            stale = time.time() - (self.data.get("fetched_at") or 0) > KEEP_RATINGS
            missing = (not (self.data.get("sources") or {}).get("free_llm")
                       or not (self.data.get("sources") or {}).get("swe_bench")
                       or (bool(aa_key) and not (self.data.get("sources") or {}).get("aa_api")))
            if refresh or stale or missing:
                self.refresh(aa_key=aa_key)
            return self.data
