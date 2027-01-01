"""Special things that only some agents can do, such as making images.

What an agent can do is in `agents.skills`: words separated by commas, "" for what its app can usually do (abilities.py), or "none".
What a task needs is in `tasks.needs`. It goes to an agent that can do it. These things don't always work (Antigravity's
image maker has limits of its own, for example), so there is always a way out: a simple version that says it is one.
"""
import json
import struct

from .abilities import ABILITIES, entry
from .files import Oops, matches
from .signin import OTHER_MODELS

PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _split(text):
    out = []
    for x in str(text or "").replace("\n", ",").split(","):
        x = " ".join(x.split())[:60]
        if x and x.lower() not in (y.lower() for y in out):
            out.append(x)
    return out[:10]


def own_app(agent):
    """Does it run in its maker's app? The usual things belong to an app, so a model that runs in OpenCode doesn't get them."""
    return not agent["runs_on"] and "/" not in (agent["model"] or "")


def usual(agent, extra_vision=None, missing=("no paid plan",)):
    """What it can do as far as Swampnet knows. `missing`: which of the "unless" in abilities.py hold for it.
    `extra_vision`: optional bool from ratings DB or Launchpad profile `mmproj`/vision flag."""
    missing = set(missing) | ({"other model"} if OTHER_MODELS.search(agent["model"] or "") else set())
    out = [x["what"] for x in ABILITIES.get(agent["family"], ()) if x.get("unless") not in missing] if own_app(agent) else []
    if extra_vision is True and "read images" not in out:
        out.append("read images")
    return out


def can_do(agent, extra_vision=None, missing=("no paid plan",)):
    """What an agent can do: what its owner says, or else the usual things."""
    said = _split(agent["skills"])
    if [x.lower() for x in said] == ["none"]:
        return []
    return said or usual(agent, extra_vision, missing)


def tool(agent, what, part="tool"):
    """What its app calls the tool for this, or (`part` "how") how to use it. "" when that isn't known."""
    return entry(agent["family"], what).get(part, "") if own_app(agent) else ""


def _picture_size(b):
    """(kind, width, height) from the first bytes of a picture, or None when it isn't one."""
    try:
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return ("PNG", *struct.unpack(">II", b[16:24]))
        if b[:6] in (b"GIF87a", b"GIF89a"):
            return ("GIF", *struct.unpack("<HH", b[6:10]))
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            if b[12:16] == b"VP8X":
                return "WebP", 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
            if b[12:16] == b"VP8L":
                n = int.from_bytes(b[21:25], "little")
                return "WebP", 1 + (n & 0x3FFF), 1 + (n >> 14 & 0x3FFF)
            w, h = struct.unpack("<HH", b[26:30])
            return "WebP", w & 0x3FFF, h & 0x3FFF
        if b[:2] == b"\xff\xd8":
            i = 2
            while b[i] == 0xFF:
                if b[i + 1] in range(0xC0, 0xD0) and b[i + 1] not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", b[i + 5:i + 9])
                    return "JPEG", w, h
                i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0] if b[i + 1] != 0xFF else 1
    except (struct.error, IndexError):
        pass
    return None


def about(path, data):
    """One line for a reviewer about a picture, or "" for any other file."""
    if not path.lower().endswith(PICTURES):
        return ""
    found = _picture_size(data)
    if not found:
        return "NOT A PICTURE, whatever its name says"
    size = f"{len(data) / 1e6:.1f} MB" if len(data) >= 1e6 else f"{max(1, round(len(data) / 1000))} KB"
    return f"{found[0]} picture, {found[1]} x {found[2]}, {size}"


class Skills:
    def _missing(self, a):
        """Which of the "unless" in abilities.py hold for this agent now."""
        out, p = set(), self._one("SELECT commands FROM projects WHERE id=?", a["project_id"])
        if p and not p["commands"] and a["wake"] == "watcher":
            out.add("edits only")
        acc = self._one("SELECT plan FROM accounts WHERE id=?", a["account_id"]) if a["account_id"] else None
        if not acc or acc["plan"] in ("", "free", "unknown", "key"):      # with an API key each image costs extra
            out.add("no paid plan")
        return out

    def _usual(self, a):
        """What is ticked for it when its owner hasn't chosen."""
        return usual(a, self.vision_for(a), self._missing(a))

    def _do_account(self, a, p, args):
        """Its watcher says which plan its app is signed in with, such as "plus"."""
        acc = self._account(a)
        if acc:
            self._set("accounts", acc["id"], plan=args[0].strip().lower()[:40])
        return ""

    def _do_picture(self, a, p, args):
        """May it put a picture here? Its own command then copies it (see `picture` in swamp.py). Answers with the project's folder."""
        t = self._one("SELECT * FROM tasks WHERE owner_id=? AND status IN ('doing','changes')", a["id"])
        if not t:
            raise Oops("You have no task in progress.")
        if not any(matches(args[0], x) for x in json.loads(t["files"])):
            raise Oops(f"{args[0]} isn't one of the files of task {t['num']}. They are: {', '.join(json.loads(t['files']))}")
        return p["folder"]

    def _can_do(self, a):
        out = can_do(a, self.vision_for(a), self._missing(a))
        if a["id"] in getattr(self, "no_vision", ()):        # its model turned a picture down
            out = [x for x in out if x.lower() != "read images"]
        return out

    def _able(self, a, needs):
        has = {x.lower() for x in self._can_do(a)}
        return all(n.lower() in has for n in needs)

    def _known(self, p):
        """{ability: [agents]} for everyone in the project who isn't set aside."""
        out = {}
        for a in self._agents(p["id"], joined=True):
            for x in () if a["aside"] else self._can_do(a):
                out.setdefault(x.lower(), []).append(a)
        return out

    def _known_text(self, p):
        """For the planners, with the name of the tool where there is one: "make images: neon (with Nano Banana)"."""
        known, name = self._known(p), lambda a, x: a["name"] + (f" (with {tool(a, x)})" if tool(a, x) else "")
        return ("WHAT ONLY SOME OF THE TEAM CAN DO\n" + "\n".join(f"- {x}: {', '.join(name(a, x) for a in who)}" for x, who in known.items())
                + "\nUse these where they make the result better. If a task should use such a tool, say so in its details.\n\n" if known else "")

    def _check_needs(self, p, t):
        """A task can only ask for what somebody can do."""
        known = self._known(p)
        for n in t["needs"]:
            if n.lower() not in known:
                raise Oops(f'nobody on the team can "{n}". ' + (f'"needs" can be: {", ".join(known)}.' if known else 'Leave "needs" empty.'))
        owner = self._agent(t["owner_id"]) if t.get("owner_id") else None
        if owner and not self._able(owner, t["needs"]):
            raise Oops(f"{owner['name']} can't {' and '.join(t['needs'])}. Let Swampnet choose, or pick one of: "
                       + ", ".join(a["name"] for a in self._agents(p["id"], joined=True) if self._able(a, t["needs"])))
        return t

    def _needs_text(self, a, t):
        needs = json.loads(t["needs"])
        if not needs:
            return ""
        what, simple = " and ".join(needs), self._cmd(a, f'done {t["num"]} "why, and what you made instead" --simple')
        if not self._able(a, needs):
            return (f"\n\nTHIS TASK NEEDS SOMEONE WHO CAN: {what}\nNobody who can is free, so make a simple version that works in its place, for example "
                    f"a background drawn with code. Don't say that it is more than that. When it is finished, run this in place of the usual done:\n{simple}")
        how = " ".join(filter(None, (tool(a, n, "how") for n in needs))) or "Use your app's own tool for it."
        if "make images" in (n.lower() for n in needs):
            how += (" To bring a saved image into the project, to one of the files listed above, run:\n" + self._cmd(a, 'picture "path/to/the saved image" path/in/project.jpg')
                    + "\nWithout the first path it lists the newest saved images.")
        return (f"\n\nTHIS TASK NEEDS YOU TO: {what}\n{how}\nIf a tool saves other files somewhere else, copy them into the "
                "project too. Look at the result before you finish.\nIf the tool is missing or fails twice, don't keep trying. Make a simple "
                "version that works in its place, for example a background drawn with code. Never say that you used the tool when you didn't. "
                f"Then run this in place of the usual done:\n{simple}")

    def _needs_review(self, t):
        needs, text = json.loads(t["needs"]), ""
        if t["simple"]:
            text += (f"\nA SIMPLE VERSION\nThis task needed someone to {' and '.join(needs)}, and that didn't work. A simple version is allowed, "
                     "so don't reject it for that. Check that it works.\n")
        if any(" picture, " in x or "NOT A PICTURE" in x for x in (t["diff"] or "").splitlines() if x.startswith("(")):
            text += ("\nPICTURES\nOpen each changed picture and look at it. Check that it shows what was asked and fits where it is used. "
                     "If you can't look at pictures, check the rest and say so in your notes.\n")
        return text
