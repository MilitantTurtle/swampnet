"""Where Swampnet keeps what is yours: the settings, the agents, the projects and how they went.

That is the Data folder inside Swampnet's own, which git ignores. Versions before 0.24 used `.swampnet` in the user folder.
What was there is copied over once, and stays there as a backup.

Agents never get to see that folder. The command they run, and what their apps print, are in one of their own. It is in the
user folder because their command has to work without quotes, so its path can't have a space in it.
"""
import os
import shutil
import sqlite3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = os.path.join(os.path.expanduser("~"), ".swampnet")
DEFAULT = os.path.join(ROOT, "Data")
COMMAND = os.path.join(os.path.expanduser("~"), ".swampnet-command")
DATABASE = "swampnet.db"
LEFT_BEHIND = {"swamp.py", "server.json", "logs", "__pycache__"}       # made again at each start, in COMMAND


def command_folder(home):
    """A data folder that was chosen with SWAMPNET_HOME holds everything."""
    return COMMAND if home == DEFAULT else home


def in_use(home):
    return os.path.exists(os.path.join(home, DATABASE))


def bring(old, new):
    """Copy what an older version kept. The database goes last: once it is there, the copy is complete."""
    if in_use(new) or not in_use(old):
        return False
    make(new)
    for name in os.listdir(old):
        if name in LEFT_BEHIND or name.startswith(DATABASE):
            continue
        source, to = os.path.join(old, name), os.path.join(new, name)
        if os.path.isdir(source):
            shutil.copytree(source, to, dirs_exist_ok=True)
        else:
            shutil.copy2(source, to)
    part = os.path.join(new, "copying.db")
    if os.path.exists(part):
        os.remove(part)
    source, to = sqlite3.connect(os.path.join(old, DATABASE)), sqlite3.connect(part)
    try:
        source.backup(to)
    finally:
        source.close()
        to.close()
    os.replace(part, os.path.join(new, DATABASE))
    return True


def make(home):
    os.makedirs(home, exist_ok=True)
    if os.name != "nt":
        os.chmod(home, 0o700)                # it can hold a key
