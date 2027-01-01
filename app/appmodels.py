"""The models of Claude Code and Antigravity that can be ticked when adding agents, each with a suggested strength, cost and thinking level.

Claude Code can't list its models, so its own short names are used: `opus` is always its newest Opus. Antigravity's come from
`agy models`, which names what the account that is signed in can use. Swampnet remembers them for each account; see signin.py.
The suggestions are only starting points. Their order follows the public scores and prices at the start of 2027.
"""
import re

from .signin import OTHER_MODELS
from .swamp import LEVELS, find, has_commands, listed_models, quick, who_is_signed_in

# (words in the name, strength, cost), the first that fits
SUGGEST = [(r"fable", 6, "very_high"), (r"opus", 6, "high"), (r"sonnet", 4, "medium"), (r"haiku", 2, "low"),
           (r"carbon", 6, "very_high"), (r"neon", 5, "high"), (r"argon", 5, "high"), (r"helium|hydrogen", 4, "medium"), (r"gpt-oss|lite", 2, "low"), (r"flash", 3, "low"),
           (r"\bpro\b", 4, "medium")]
CLAUDE = [("Opus", "The one to start with for most work"), ("Sonnet", "Lighter tasks that are clearly described"), ("Haiku", "Small, simple jobs"),
          ("Fable", "The hardest and longest tasks. On some plans it is billed to usage credits, and Claude Code doesn't ask first when Swampnet starts it")]


def suggest(name, levels):
    strength, cost = next(((s, c) for words, s, c in SUGGEST if re.search(words, name, re.I)), (4, "medium"))
    want = "high" if strength >= 5 else "medium"
    return dict(strength=strength, cost=cost, levels=levels, effort=want if want in levels else "")


def agent_name(model, app):
    """What an agent with this model is called: neon, opus, or google-opus for a Claude model in Antigravity."""
    words = [w for w in re.split(r"[^a-z0-9]+", re.sub(r"\(.*", "", model.lower())) if w and not re.fullmatch(r"gemini|claude|\d+[a-z]?", w)]
    return "-".join((["google"] if app == "antigravity" and OTHER_MODELS.search(model) else []) + (words or ["gemini" if app == "antigravity" else app]))


def claude():
    return {"models": [dict(suggest(name, list(LEVELS[1:])), model=name, name=agent_name(name, "claude"), about=about) for name, about in CLAUDE]}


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
