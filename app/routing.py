"""Choosing which agent should do or review a piece of work.

Every choice is a plain points total, and each adjustment carries a reason so
the GUI can show why an agent was picked.
"""
import math
import time

STRENGTH_FOR = {"basic": 1, "easy": 2, "medium": 3, "hard": 4, "very_hard": 5, "extreme": 6}
REVIEW_STRENGTH_FOR = {"basic": 1, "easy": 2, "medium": 3, "hard": 4, "very_hard": 5, "extreme": 5}
COST = {"free": 0, "low": 1, "medium": 2, "high": 3, "very_high": 4}
OUT_OF_USAGE = 5          # percent left at which an account gets no new work, unless its owner set another limit
SAVE_BELOW = 20           # percent left below which it is saved for work that others can't do, unless its week ends soon
SPEND_WITHIN = 24 * 3600  # that soon, in seconds
PAUSE_AT = 10             # percent left of a 5-hour limit at which it gets no new work until that starts again
ROOM = {1: 10, 2: 15, 3: 25, 4: 40, 5: 45, 6: 50}      # percent of a 5-hour limit that work of each strength may take; a guess
TAKES = {1: 0.5, 2: 1, 3: 2.5, 4: 5, 5: 6.5, 6: 8}      # units of work of each strength, for a rate that was learned; see estimate.py
FRESH, OLD = 86400, 5 * 86400        # a typed number counts in full for a day, and says nothing after five
SOON = 1800               # seconds: a 5-hour limit that starts again before that leaves room enough
FAMILY_BONUS = 40
FAST, SLOW = 0.7, 1.5     # an agent's time for the same amount of work, against the typical one
# What each project choice makes of (speed, cost, how well earlier tasks went, tasks already waiting)
PREFER = {"balanced": (5, 1, 1, 1), "fast": (15, 0.5, 1, 1.5), "value": (0, 2, 1.5, 0.5)}
SPEED_FOR = {1: 0.3, 2: 0.5, 3: 1, 4: 1.5, 5: 1.75, 6: 2}     # speed matters more the bigger the task
PLAN_FOR = {
    "balanced": "",
    "fast": "- {human} wants this finished soon. Make tasks that can run at the same time, and give slow agents only small ones that nothing waits for.\n",
    "value": "- {human} has time, and prefers low cost and good work over speed. Leave owner on \"auto\" unless only one agent can do it.\n",
}


def limited(account, now=None):
    """Why an account gets nothing new until a reset: "week" at the weekly limit, "short" close to the 5-hour one, or "".
    A free model can have a limit too: OpenRouter allows so many requests a day."""
    now = now or time.time()

    def at(left, resets, stop, default):
        return left is not None and not (resets and resets <= now) and left <= (default if stop is None else stop)

    if not account:
        return ""
    if at(account["left_pct"], account["resets_at"], account.get("stop_at"), OUT_OF_USAGE):
        return "week"
    return "short" if at(account.get("short_left"), account.get("short_resets"), account.get("short_stop"), PAUSE_AT) else ""


def trust(account, now):
    """How much a number still says, from 1 down to 0. Its owner also uses the app for other things, which nobody counts."""
    at = account.get("updated_at")
    if not at or account.get("source") in ("app", "plan"):
        return 1
    return min(1, max(0, (OLD - (now - at)) / (OLD - FRESH)))


def is_out(agent, account, now=None):
    return bool(limited(account, now))


def wary(account, need, now=None):
    """Why this work had better go to someone else who can do it, or ''. If nobody else can, it still goes here."""
    if not account:
        return ""
    now = now or time.time()
    left, resets, soft = account["left_pct"], account["resets_at"], account.get("soft_at")
    if (left is not None and left < (SAVE_BELOW if soft is None else soft) and account["policy"] != "spend"
            and not (resets and resets - now <= SPEND_WITHIN)):      # what is about to start again may as well be used
        return f"has {left:.0f}% usage left, so it is saved for work that others can't do"
    short, back = account.get("short_left"), account.get("short_resets")
    rate, short_rate, units = account.get("rate"), account.get("short_rate"), TAKES.get(need, 0)
    if left is not None and rate and left - rate * units < 0 and not (resets and resets - now < SOON):
        return f"has {left:.0f}% usage left, and this may take about {rate * units:.0f}%"
    stop = account.get("short_stop")
    room = min(90, (PAUSE_AT if stop is None else stop) + short_rate * units) if short_rate else ROOM.get(need, 0)
    if short is not None and short < room and not (back and back - now < SOON):
        return f"has {short:.0f}% of its 5-hour limit left, which may be too little for this"
    return ""


def _speed(agent, need, job):
    """(points, reason) for how fast it is."""
    pace, weight = agent.get("pace"), PREFER[job["prefer"]][0]
    if not pace or not weight:
        return 0, ""
    points = -max(-1.5, min(1.5, math.log2(pace))) * weight * SPEED_FOR.get(need, 1) * (1.4 if job["awaited"] else 0.8)
    if pace <= FAST:
        return points, "fast" + (", and other tasks wait for this one" if job["awaited"] else "")
    return points, "slow" + (", and other tasks wait for this one" if job["awaited"] else ", but nothing waits for this one") if pace >= SLOW else ""


def score(agent, account, need, load=0, now=None, job=None):
    """Return (points, [reasons]). points is None when the agent can't take work."""
    now = now or time.time()
    points, why = 0.0, []
    cost = COST[agent["cost"]]
    _, by_cost, by_record, by_load = PREFER[job["prefer"] if job else "balanced"]
    left = account["left_pct"] if account else None
    resets = account["resets_at"] if account else None
    if resets and resets <= now:           # window rolled over since it was typed in
        left, resets = None, None
    if is_out(agent, account, now):
        return None, ["out of usage"]

    gap = need - agent["strength"]
    if gap > 0:
        points -= 45 * gap
        why.append("may be too hard for it")
    elif gap == 0:
        why.append("right level for the work")
    else:
        points -= 3 * cost * -gap * by_cost
        if cost:
            why.append("stronger than needed")

    if cost == 0:
        points += 10
        why.append("free to run")
        if left is not None and left < 15:
            points -= 25
            why.append(f"only {left:.0f}% usage left")
    else:
        points -= 6 * cost * by_cost
        if left is not None:
            sure = trust(account, now)
            points += (left - 50) / 5 * (sure if left > 50 else 1)      # an old number may promise too much
            hours = (resets - now) / 3600 if resets else None
            if hours is not None and hours <= 24 and left >= 20:
                points += left * 0.45 * (1 - hours / 30) * sure
                why.append(f"{left:.0f}% left and it resets in {_hours(hours)}")
        policy = account["policy"] if account else "normal"
        if policy == "spend":
            points += 25
            why.append("you said spend this one first")
        elif policy == "save":
            points -= 25
            why.append("you said save this one")
    good, n = agent.get("record") or (0, 0)
    if n >= 3:                             # a few results say little, so they are pulled towards the middle
        change = ((good + 3) / (n + 4) - 0.75) * 60 * by_record
        points += change
        if abs(change) >= 4:
            why.append(f"{good} of its {n} tasks went well first time" if change > 0 else f"only {good} of its {n} tasks went well first time")
    if load:
        points -= 12 * load * by_load
        why.append(f"already has {load} task{'s' if load > 1 else ''}")
    if job:
        more, said = _speed(agent, need, job)
        points += more
        why += [said] if said else []
    return round(points, 1), why


def _hours(h):
    return f"{max(1, round(h * 60))} min" if h < 1 else f"{round(h)} h"


def rank(candidates, need, avoid_family=None, now=None, job=None):
    """candidates: [(agent, account, load)]. Best first: [(points, agent, reasons)]. What the project prefers and how fast agents
    are (`job`) never put a weaker one before one that fits the work better."""
    out = []
    for agent, account, load in candidates:
        points, why = score(agent, account, need, load, now, job)
        if points is None:
            continue
        if avoid_family and agent["family"] != avoid_family:
            points += FAMILY_BONUS
            why = ["different model family"] + why
        out.append((points, agent, why))
    out.sort(key=lambda x: (-x[0], x[1]["id"]))
    if job:
        plain = {agent["id"]: score(agent, account, need, load, now)[0] for agent, account, load in candidates}
        fit = lambda a: min(a["strength"], need)  # noqa: E731
        first = list(out)
        for i, (points, agent, why) in enumerate(out):
            above = [x[0] for x in first if fit(x[1]) > fit(agent) and plain[x[1]["id"]] >= plain[agent["id"]]]
            if above:
                out[i] = (min(points, min(above) - 0.1), agent, why)
        out.sort(key=lambda x: (-x[0], x[1]["id"]))
    # Those to be careful with come after everyone else who is up to it, and before those who are not
    able = lambda x: x[1]["strength"] >= need  # noqa: E731
    reason = {agent["id"]: wary(account, need, now) for agent, account, _ in candidates}
    last = [(x[0], x[1], [reason[x[1]["id"]]] + x[2]) for x in out if able(x) and reason[x[1]["id"]]]
    out = [x for x in out if not (able(x) and reason[x[1]["id"]])]
    at = max((i + 1 for i, x in enumerate(out) if able(x)), default=0)
    return out[:at] + last + out[at:]
