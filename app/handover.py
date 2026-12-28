"""HANDOVER.md: what another agent, or a fresh conversation, needs to carry on."""
import json
import os
import time

MARK = "<!-- Written by Swampnet. It is replaced each time, so keep your own notes elsewhere. -->"
NAMES = ("HANDOVER.md", "HANDOVER-swampnet.md")      # the second when the first is somebody else's


def ours(folder, name):
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            return f.readline().strip() == MARK
    except (OSError, UnicodeDecodeError):
        return False


def write(folder, text):
    """Returns the file's name. Never replaces a file that something else wrote."""
    name = next((n for n in NAMES if ours(folder, n) or not os.path.lexists(os.path.join(folder, n))), None)
    if not name:
        raise OSError(f"{' and '.join(NAMES)} both belong to someone else")
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(text)
    return name


def _short(text, limit=600):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def build(p, why, tasks, names, questions, team):
    """tasks, questions: rows. names: {agent id: name}. team: lines about each agent."""
    who = lambda t: names.get(t["owner_id"], "nobody")  # noqa: E731
    done = [t for t in tasks if t["status"] == "done"]
    going = [t for t in tasks if t["status"] in ("doing", "testing", "changes", "review", "refused")]
    left = [t for t in tasks if t["status"] in ("todo", "planned")]
    out = [MARK, f"# Handover: {p['name']}", f"{why} Written {time.strftime('%Y-%m-%d %H:%M')}.", "## Goal", p["brief"] or "Not written yet.",
           *(["## Rules", p["rules"]] if p.get("rules") else []), "## Where it stands",
           f"Stage: {p['phase']}. {len(done)} finished, {len(going)} in progress, {len(left)} not started."
           + (f"\n\nTests: run `{p['test_cmd']}` in the project folder." if p["test_cmd"] else "\n\nThere is no test command.")]

    problems = [f"- Task {t['num']} ({t['title']}) needs a decision: {_short(t['note'])}" for t in tasks if t["status"] == "stuck"]
    problems += [f"- Question {q['num']} is open: {_short(q['body'])}" for q in questions if q["status"] != "settled"]
    problems += [f"- Task {t['num']} ({t['title']}) was undone, so its work is not in the files." for t in tasks if t["status"] == "undone"]
    problems += [f"- Tests failed when task {t['num']} ({t['title']}) was handed in." for t in done + going if t["tests"] and not t["tests_ok"]]
    unchecked = [str(t["num"]) for t in done if not t["checked"]]
    if unchecked:
        problems.append(f"- Finished but not reviewed yet: task {', '.join(unchecked)}.")
    out += ["## Open problems", "\n".join(problems) or "None."]

    if going:
        out += ["## In progress", "\n".join(
            f"- **{t['num']}. {t['title']}** ({who(t)}, {t['status']})\n  - Asked: {_short(t['details'])}\n  - Files: {', '.join(json.loads(t['files']))}"
            + (f"\n  - Last note: {_short(t['progress'])}" if t["progress"] else "")
            + (f"\n  - To fix: {_short(t['note'])}" if t["status"] == "changes" and t["note"] else "") for t in going)]
    if left:
        out += ["## Not started", "\n".join(f"- **{t['num']}. {t['title']}** ({who(t)}): {_short(t['details'])}\n  - Files: {', '.join(json.loads(t['files']))}" for t in left)]
    settled = [q for q in questions if q["status"] == "settled"]
    if settled:
        out += ["## Decisions", "\n".join(f"- {_short(q['body'])}\n  - {_short(q['decision'])}" for q in settled)]
    if done:
        out += ["## Finished", "\n".join(f"- **{t['num']}. {t['title']}** ({who(t)}): {_short(t['summary'])}" for t in done)]
    out += ["## Team", "\n".join(team) or "Nobody has joined."]
    return "\n\n".join(out) + "\n"
