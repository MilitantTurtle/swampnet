"""The rules that a project's own documents set, such as a handover's. Every agent gets them word for word with each job,
so nothing depends on somebody remembering them or passing them on.

They come from the rules section of the documents, read again each time, and from `projects.rules`: what the lead picked out
of a document without such a section, or what the owner typed.
"""
import os
import re

from . import handover

GUIDES = (*handover.NAMES, "AGENTS.md", "CLAUDE.md", "GEMINI.md")
HEADING = re.compile(r"(#{1,6})\s+(.*)")
ABOUT_RULES = re.compile(r"\b(rules?|constraints?|conventions?|requirements?|guidelines?|must(?:n't| not)?|never|always|don'?ts?|do not|not allowed|off.limits)\b", re.I)
MOST = 4000               # characters from one source; small models remember little


def sections(text):
    """The sections about rules, word for word, each with what is under it."""
    out, level, fence = [], 0, False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else HEADING.match(line)
        if m and level and len(m[1]) <= level:
            level = 0
        if m and not level and ABOUT_RULES.search(m[2]):
            level = len(m[1])
        if level:
            out.append(line)
    return "\n".join(out).strip()


def _cut(text, name):
    return text if len(text) <= MOST else text[:MOST].rsplit("\n", 1)[0] + f"\n(There is more. Read the rest of the rules in {name}.)"


class Rules:
    """Part of the Hub."""

    def _guides(self, p):
        """[(file, its rules, whether Swampnet wrote it)] for the documents that a project has."""
        out = []
        for name in GUIDES:
            try:
                with open(os.path.join(p["folder"], name), encoding="utf-8-sig", errors="replace") as f:
                    text = f.read(400_000)
            except OSError:
                continue
            own = handover.theirs(text) if name in handover.NAMES else text       # the rest is Swampnet's, which has the rules already
            out.append((name, sections(own), not own.strip()))
        return out

    def _with_rules(self, p, text):
        """A job for an agent, with the rules in front of it."""
        parts = [f"From {name}:\n{_cut(found, name)}" for name, found, own in self._guides(p) if found and not (own and p["rules"])]
        if p["rules"]:
            parts.append(p["rules"])
        if not parts:
            return text
        return "RULES OF THIS PROJECT. Follow them in everything you do here.\n" + "\n\n".join(parts) + f"\n\n----\n\n{text}"

    def _read_first(self, p):
        """For those who plan: they read the documents themselves."""
        names = [n for n, _, _ in self._guides(p)]
        return f"READ FIRST: {', '.join(names)} in the project folder. Read all of {'it' if len(names) == 1 else 'them'} before you go on.\n\n" if names else ""

    def _read_if_needed(self, p):
        names = [n for n, _, _ in self._guides(p) if n in handover.NAMES]
        return f"\n\nMore about this project is in {' and '.join(names)}. Read that only if you need it for this task." if names else ""

    def _rules_to_pick(self, p):
        """Documents from somebody else that have no section of rules, so the lead has to find the rules in them."""
        return [] if p["rules_by_you"] else [n for n, found, own in self._guides(p) if not found and not own]

    def _pick_rules_text(self, p):
        names = self._rules_to_pick(p)
        return (f"- rules: {' and '.join(names)} may hold rules that everybody has to follow. Copy each one word for word, and send the plan as "
                '{"rules": ["...", "..."], "tasks": [the list above]}. Every agent gets them with each task. Without any, send "rules": [].\n') if names else ""
