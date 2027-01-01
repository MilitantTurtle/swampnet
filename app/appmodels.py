"""The models of Claude Code, Antigravity and Codex that can be ticked when adding agents, each with a suggested strength, cost and thinking level.

Claude Code can't list its models, so its own short names are used: `opus` is always its newest Opus. Antigravity's come from
`agy models`, which names what the account that is signed in can use. Swampnet remembers them for each account; see signin.py.
Codex names its own, and its list can change with the account that is signed in.
The suggestions are only starting points, for when there is no score for a thinking level; the page uses that first
(`suggestedStrength` in app.js). Their order follows the public scores and prices at the start of 2027.
"""
import re

from .signin import OTHER_MODELS
from .swamp import LEVELS, ask_codex, codex_models, find, has_commands, listed_models, quick, who_is_signed_in

# (words in the name, strength when it thinks little, medium, or high and more, cost), the first that fits
SUGGEST = [(r"fable", (5, 5, 6), "very_high"), (r"opus", (6, 6, 6), "high"), (r"sonnet", (5, 5, 5), "medium"), (r"haiku", (2, 2, 3), "low"),
           (r"astra", (5, 6, 6), "very_high"), (r"\bsol\b", (4, 5, 5), "medium"), (r"terra", (3, 4, 4), "low"), (r"luna", (2, 2, 3), "low"), (r"\bmini\b", (2, 3, 3), "low"),
           (r"carbon", (5, 5, 6), "very_high"), (r"neon", (4, 5, 6), "high"), (r"argon", (4, 5, 5), "high"), (r"helium|hydrogen", (3, 4, 5), "medium"),
           (r"gpt-oss|lite", (2, 2, 2), "low"), (r"flash", (2, 3, 3), "low"), (r"\bpro\b", (3, 4, 4), "medium")]
OTHERS = ((3, 4, 4), "medium")
CLAUDE = [("Opus", "The one to start with for most work"), ("Sonnet", "Lighter tasks that are clearly described"), ("Haiku", "Small, simple jobs"),
          ("Fable", "The hardest and longest tasks. On some plans it is billed to usage credits, and Claude Code doesn't ask first when Swampnet starts it")]


def suggest(name, levels):
    strengths, cost = next(((s, c) for words, s, c in SUGGEST if re.search(words, name, re.I)), OTHERS)
    want = "high" if strengths[2] >= 5 else "medium"      # thinking more pays off for the strong ones
    return dict(strength=strengths[1 if want == "medium" else 2], cost=cost, levels=levels, effort=want if want in levels else "")


def agent_name(model, app):
    """What an agent with this model is called: neon, opus, or google-opus for a Claude model in Antigravity."""
    words = [w for w in re.split(r"[^a-z0-9]+", re.sub(r"\(.*", "", model.lower())) if w and not re.fullmatch(r"gemini|claude|\d+[a-z]?" + ("|gpt" if app == "gpt" else ""), w)]
    return "-".join((["google"] if app == "antigravity" and OTHER_MODELS.search(model) else []) + (words or ["gemini" if app == "antigravity" else app]))


def claude():
    return {"models": [dict(suggest(name, list(LEVELS[1:])), model=name, name=agent_name(name, "claude"), about=about) for name, about in CLAUDE]}


def codex():
    """The newest model of each kind that Codex names. An older one can be typed in."""
    exe = find("codex")
    answer = ask_codex(exe, "model/list").get("model/list") if exe else None
    rows, kinds = [], set()
    for _, model, levels, about, old in codex_models(answer or {}):
        kind = agent_name(model, "gpt")      # one without a kind is called gpt
        if old or kind in kinds:
            continue
        kinds.add(kind)
        rows.append(dict(suggest(model, [x for x in LEVELS if x in levels]), model=model, name=kind, about=about))
    return {"models": rows, "problem": "" if rows else "Codex couldn't say which models it has. Update it, or type a name under More options." if exe
            else "The codex command isn't installed on this computer yet, so it can't say which models it has."}


def antigravity(hub, look=True):
    """Its models on every account that Swampnet knows. With `look`, the account that is signed in is asked now."""
    now, problem = "", ""
    if look:
        exe = find("agy")
        known = quick(exe, "--help", wait=20)[1] if exe else ""
        if not exe:
            problem = "The agy command isn't installed on this computer yet, so it can't say which models your account has."
        elif not has_commands(known, "models", "login"):
            problem = "This version of agy can't say which models your account has. Update it to see them here."
        else:
            who = who_is_signed_in(exe)
            listed = listed_models(exe, who, again=True) if who else ""
            if listed:
                now = hub.saw_models(who, listed)
            else:
                problem = "agy couldn't say which models it has." if who else "Nobody is signed in to the agy command on this computer, so it can't say which models your account has."
    rows = {}
    for account, models in hub.google_models():
        for model, levels in models:
            if "orchestrator" in model.lower():      # a pair that hands work to each other, which Swampnet does itself
                continue
            row = rows.setdefault(model, dict(levels=[], accounts=[]))
            row["accounts"].append(account)
            row["levels"] = [x for x in LEVELS if x in levels or x in row["levels"]]
    out = [dict(suggest(model, r["levels"]), model=model, name=agent_name(model, "antigravity"), about="", accounts=r["accounts"],
                small=bool(OTHER_MODELS.search(model))) for model, r in rows.items()]
    return {"models": sorted(out, key=lambda r: (r["small"], -r["strength"])), "signed_in": now, "problem": problem,
            "accounts": [name for name, _ in hub.google_models()]}
