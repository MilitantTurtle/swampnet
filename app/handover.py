"""HANDOVER.md: what another agent, or a fresh conversation, needs to carry on.

Swampnet writes only what is between START and END. The rest of the file is its owner's. Before Swampnet changes a file that
holds words of theirs, it keeps a copy, and another one each time they have changed those words.
"""
import glob
import json
import os
import shutil
import time

OLD_MARK = "<!-- Written by Swampnet. It is replaced each time, so keep your own notes elsewhere. -->"      # before 0.34 the whole file was Swampnet's
START = "<!-- swampnet:start. Swampnet rewrites everything up to swampnet:end. Your own notes are safe above or below it. -->"
END = "<!-- swampnet:end -->"
NAMES = ("HANDOVER.md", "HANDOVER-swampnet.md")      # the second when the owner wants the first left alone
NOTES = 40                # the newest notes that fit in


def _read(path):
    """The file's text, or None if there is none. ValueError if it isn't UTF-8."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise ValueError(f"{os.path.basename(path)} isn't UTF-8 text, so it was left alone. Save it as UTF-8, or choose to keep your own file as it is in the project's settings.")


def split(text):
    """(what is above Swampnet's section, what is below it), or None without one. ValueError if the two marks don't fit together."""
    starts, ends = text.count(START), text.count(END)
    if not starts and not ends:
        return None
    a, b = text.find(START), text.find(END)
    if starts != 1 or ends != 1 or b < a:
        raise ValueError("the two lines that mark Swampnet's section are damaged, so the file was left alone. Remove what is left of them, with the section, and it's added again.")
    return text[:a], text[b + len(END):]


def _title(name):
    return f"# Handover: {name}"


def theirs(text):
    """What in this file isn't Swampnet's. The title doesn't count."""
    if text.lstrip("\ufeff").startswith(OLD_MARK):
        return ""
    try:
        parts = split(text)
    except ValueError:
        return text
    if not parts:
        return text
    before, after = parts
    first, _, rest = before.lstrip("\ufeff").partition("\n")
    return (rest if first.startswith(_title("")) else before) + after


def _peek(folder, name):
    try:
        return _read(os.path.join(folder, name)) or ""
    except (OSError, ValueError):
        return ""


def ours(folder, name):
    """Does Swampnet write in this file?"""
    text = _peek(folder, name)
    return text.lstrip("\ufeff").startswith(OLD_MARK) or START in text


def _put(path, text, before):
    """Replace the file in one step, unless somebody changed it since it was read."""
    part = path + ".swampnet-new"
    try:
        with open(part, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if before is not None:
            shutil.copymode(path, part)
        if _read(path) != before:
            raise OSError(f"{os.path.basename(path)} was being changed just now. It's tried again at the next update.")
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _keep(path, text, copies):
    """Copy the file if its owner's words differ from those in the newest copy. Returns the path of the first copy when this is it."""
    had = sorted(glob.glob(os.path.join(glob.escape(copies), "HANDOVER-2*.md")))
    first = os.path.join(copies, "HANDOVER-original.md")
    newest = had[-1] if had else first
    if os.path.exists(newest) and theirs(_read(newest) or "").split() == theirs(text).split():
        return ""
    os.makedirs(copies, exist_ok=True)
    to = os.path.join(copies, time.strftime("HANDOVER-%Y-%m-%d-%H%M%S.md")) if os.path.exists(first) else first
    shutil.copyfile(path, to)
    return to if to == first else ""


def write(folder, title, section, copies, mine=False):
    """Bring the project's handover up to date. Returns (the file's name, where the untouched copy is if this was the first change
    to a file that its owner wrote). `mine`: leave their HANDOVER.md as it is and use the second name."""
    path = os.path.join(folder, NAMES[0])
    if os.path.islink(path):
        raise OSError(f"{NAMES[0]} is a link to another place, so it was left alone.")
    text, name = _read(path), NAMES[0]
    if mine and text is not None and theirs(text).strip():
        parts = split(text)
        if parts:                            # from before they chose this
            _keep(path, text, copies)
            _put(path, parts[0].rstrip() + "\n" + parts[1].lstrip("\r\n"), text)
        name, path = NAMES[1], os.path.join(folder, NAMES[1])
        if os.path.islink(path):
            raise OSError(f"{name} is a link to another place, so it was left alone.")
        text = _read(path)
        if text is not None and not ours(folder, name):
            raise OSError(f"{' and '.join(NAMES)} both belong to someone else.")
        section = f"The owner's own handover is {NAMES[0]}. Read that too.\n\n{section}"
    block = f"{START}\n{section.strip()}\n{END}"
    told = ""
    if text is None or text.lstrip("\ufeff").startswith(OLD_MARK):
        new = f"{_title(title)}\n\n{block}\n"
    else:
        parts = split(text)
        if theirs(text).strip():
            told = _keep(path, text, copies)
        if "\r\n" in text:
            block = block.replace("\n", "\r\n")
        end = "\r\n" if "\r\n" in text else "\n"
        new = parts[0] + block + parts[1] if parts else text + ("" if text.endswith("\n") else end) + end + block + end
    if new != text:
        _put(path, new, text)
    other = os.path.join(folder, NAMES[1])
    if name == NAMES[0] and ours(folder, NAMES[1]) and not os.path.islink(other) and not theirs(_read(other)).strip():      # what it said is in this one now
        os.makedirs(copies, exist_ok=True)
        shutil.move(other, os.path.join(copies, NAMES[1]))
    return name, told


def short(text, limit=600):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def build(p, why, tasks, names, questions, team, notes=()):
    """The section of Swampnet. tasks, questions, notes: rows. names: {agent id: name}. team: lines about each agent."""
    who = lambda t: names.get(t["owner_id"], "nobody")  # noqa: E731
    done = [t for t in tasks if t["status"] == "done"]
    going = [t for t in tasks if t["status"] in ("doing", "testing", "changes", "review", "refused")]
    left = [t for t in tasks if t["status"] in ("todo", "planned")]
    out = ["## Kept by Swampnet", f"{why} Updated {time.strftime('%Y-%m-%d %H:%M')}.".strip(), "## Goal", p["brief"] or "Not written yet.",
           *(["## Rules", p["rules"]] if p.get("rules") else []), "## Where it stands",
           f"Stage: {p['phase']}. {len(done)} finished, {len(going)} in progress, {len(left)} not started."
           + (f"\n\nTests: run `{p['test_cmd']}` in the project folder." if p["test_cmd"] else "\n\nThere is no test command.")]

    problems = [f"- Task {t['num']} ({t['title']}) needs a decision: {short(t['note'])}" for t in tasks if t["status"] == "stuck"]
    problems += [f"- Question {q['num']} is open: {short(q['body'])}" for q in questions if q["status"] != "settled"]
    problems += [f"- Task {t['num']} ({t['title']}) was undone, so its work is not in the files." for t in tasks if t["status"] == "undone"]
    problems += [f"- Tests failed when task {t['num']} ({t['title']}) was handed in." for t in done + going if t["tests"] and not t["tests_ok"]]
    unchecked = [str(t["num"]) for t in done if not t["checked"]]
    if unchecked:
        problems.append(f"- Finished but not reviewed yet: task {', '.join(unchecked)}.")
    out += ["## Open problems", "\n".join(problems) or "None."]

    if going:
        out += ["## In progress", "\n".join(
            f"- **{t['num']}. {t['title']}** ({who(t)}, {t['status']})\n  - Asked: {short(t['details'])}\n  - Files: {', '.join(json.loads(t['files']))}"
            + (f"\n  - Last note: {short(t['progress'])}" if t["progress"] else "")
            + (f"\n  - To fix: {short(t['note'])}" if t["status"] == "changes" and t["note"] else "") for t in going)]
    if left:
        out += ["## Not started", "\n".join(f"- **{t['num']}. {t['title']}** ({who(t)}): {short(t['details'])}\n  - Files: {', '.join(json.loads(t['files']))}" for t in left)]
    if notes:
        older = len(notes) - NOTES
        out += ["## Notes from the agents", "\n".join(f"- **{n['agent']}**{', task ' + str(n['task_num']) if n['task_num'] else ''} ({time.strftime('%Y-%m-%d %H:%M', time.localtime(n['at']))}): {short(n['body'], 1500)}" for n in notes[-NOTES:])
                + (f"\n- {older} older notes aren't shown here." if older > 0 else "")]
    settled = [q for q in questions if q["status"] == "settled"]
    if settled:
        out += ["## Decisions", "\n".join(f"- {short(q['body'])}\n  - {short(q['decision'])}" for q in settled)]
    if done:
        out += ["## Finished", "\n".join(f"- **{t['num']}. {t['title']}** ({who(t)}): {short(t['summary'])}" for t in done)]
    out += ["## Team", "\n".join(team) or "Nobody has joined."]
    text = "\n\n".join(["## Kept by Swampnet", *(x.replace("## ", "### ", 1) if x.startswith("## ") else x for x in out[1:])])
    return text.replace("<!--", "&lt;!--")            # words of an agent must not look like the marks
