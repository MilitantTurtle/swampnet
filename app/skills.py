"""Special things that only some agents can do, such as making images.

What an agent can do is in `agents.skills`: words separated by commas, "" for what its app can usually do, or "none".
What a task needs is in `tasks.needs`. It goes to an agent that can do it. These things don't always work (Antigravity's
image maker has limits of its own, for example), so there is always a way out: a simple version that says it is one.
"""
import json
import struct

from .files import Oops

USUAL = {"claude": "search the web, read images", "gemini": "make images, search the web, read images",
         "gpt": "search the web, read images"}      # Claude Code, Antigravity and Codex
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _split(text):
    out = []
    for x in str(text or "").replace("\n", ",").split(","):
        x = " ".join(x.split())[:60]
        if x and x.lower() not in (y.lower() for y in out):
            out.append(x)
    return out[:10]


def can_do(agent, extra_vision=None):
    """What an agent can do. The usual things belong to an app, so a model that runs in OpenCode doesn't get them.
    `extra_vision`: optional bool from ratings DB or Launchpad profile `mmproj`/vision flag."""
    said = _split(agent["skills"])
    if [x.lower() for x in said] == ["none"]:
        return []
    if said:
        return said
    own_app = not agent["runs_on"] and "/" not in (agent["model"] or "")
    out = _split(USUAL.get(agent["family"])) if own_app else []
    if extra_vision is True and "read images" not in (x.lower() for x in out):
        out.append("read images")
    return out


def able(agent, needs, extra_vision=None):
    has = {x.lower() for x in can_do(agent, extra_vision)}
    return all(n.lower() in has for n in needs)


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
    def _can_do(self, a):
        extra = self.vision_for(a) if hasattr(self, "vision_for") else None
        out = can_do(a, extra)
        if a["id"] in getattr(self, "no_vision", ()):        # its model turned a picture down
            out = [x for x in out if x.lower() != "read images"]
        return out

    def _able(self, a, needs):
        has = {x.lower() for x in self._can_do(a)}
        return all(n.lower() in has for n in needs)

    def _known(self, p):
        """{ability: [names]} for everyone in the project who isn't set aside."""
        out = {}
        for a in self._agents(p["id"], joined=True):
            for x in () if a["aside"] else self._can_do(a):
                out.setdefault(x.lower(), []).append(a["name"])
        return out

    def _known_text(self, p):
        known = self._known(p)
        return "WHAT ONLY SOME OF THE TEAM CAN DO\n" + "\n".join(f"- {x}: {', '.join(who)}" for x, who in known.items()) + "\n\n" if known else ""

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
        return (f"\n\nTHIS TASK NEEDS YOU TO: {what}\nUse your app's own tool for it. If that saves files somewhere else, copy them into the "
                "project, to the files listed above. Look at the result before you finish.\nIf the tool is missing or fails twice, don't keep trying. Make a simple "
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
