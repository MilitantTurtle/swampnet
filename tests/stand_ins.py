"""Stand-ins for the agents' apps, and an environment in which the real ones can't be found."""
import os
import sys

APPS = ("claude", "agy", "codex", "opencode", "goose")


def only(folder, home, **more):
    """What to change in the environment so that `folder` is the only place with apps, and `home` is the user's folder."""
    ends = [""] + os.environ.get("PATHEXT", "").split(os.pathsep) if os.name == "nt" else [""]
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep)
            if p and not any(os.path.exists(os.path.join(p, app + end)) for app in APPS for end in ends)]
    return dict(more, PATH=os.pathsep.join([folder] + path), HOME=home, USERPROFILE=home, LOCALAPPDATA=home, APPDATA=home, SWAMPNET_PATH_ONLY="1")


def path_of(folder, name):
    return os.path.join(folder, name + (".cmd" if os.name == "nt" else ""))


def stand_in(folder, name, code):
    """A program that runs this Python code, started the way the real one would be."""
    script, path = os.path.join(folder, name + "_stand_in.py"), path_of(folder, name)
    with open(script, "w") as f:
        f.write(code)
    with open(path, "w") as f:
        f.write(f'@"{sys.executable}" "{script}" %*\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    os.chmod(path, 0o755)
