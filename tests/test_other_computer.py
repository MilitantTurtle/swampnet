import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stand_ins  # noqa: E402
from app import core, remote, server  # noqa: E402


# Stands in for `agy`: notes the folder it was started in.
STAND_IN = """import os, sys, time
if sys.argv[1:] == ["--help"]:
    sys.exit()
with open({ran!r} + ".part", "w") as f:
    f.write(os.getcwd())
os.replace(f.name, {ran!r})
time.sleep({seconds})
"""


class OtherComputer(unittest.TestCase):
    """The real client, connecting to the remote listener from its own folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.there = os.path.join(self.tmp.name, "proj"), os.path.join(self.tmp.name, "laptop")
        os.makedirs(self.there)
        for path, text in {"src/a.py": "x = 1\n", "src/b.py": "y = 1\n", ".env": "PASSWORD=1", "node_modules/m.js": "m"}.items():
            self.write(self.dir, path, text)
        for patch in (mock.patch.object(server, "HOME", self.tmp.name), mock.patch.object(remote, "ROUNDS", 1000),
                      mock.patch.object(remote, "addresses", lambda: [("127.0.0.2", "ZeroTier")])):
            patch.start()
            self.addCleanup(patch.stop)
        probe = server.Server(("127.0.0.2", 0), None)
        self.app = server.App(probe.server_address[1])
        probe.server_close()
        self.hub = self.app.hub = core.Hub(os.path.join(self.tmp.name, "db"), "local-swamp", "Sam", wait_seconds=0)
        self.url = f"http://127.0.0.2:{self.app.port}"
        self.allow(True)
        self.pid = self.hub.human_call("create_project", dict(name="My app", folder=self.dir, brief="Go", agents=[
            dict(name="claude"), dict(name="gem-1", family="gemini", account="Google"),
            dict(name="gem-2", family="gemini", account="Google 2")]))["id"]
        self.badges = {a["name"]: a["badge"] for a in self.hub.state(self.pid)["agents"]}
        shutil.copy(os.path.join(ROOT, "app", "swamp.py"), self.there)

    def tearDown(self):
        self.app.set_remote({"on": False})
        with self.hub.lock:                  # a watcher's held call may still be reading
            self.hub.db.close()
        self.tmp.cleanup()

    def allow(self, agents):
        self.app.set_remote({"on": True, "address": "127.0.0.2", "password": "a long password", "agents": agents})
        self.key = self.app.settings["remote"].get("agent_key", "")

    def write(self, base, path, text):
        full = os.path.join(base, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def read(self, base, path):
        with open(os.path.join(base, *path.split("/"))) as f:
            return f.read()

    def env(self):
        return dict(os.environ, **stand_ins.only(self.there, self.there))

    def still_running(self):
        """What was started from the other computer's folder and hasn't ended."""
        if os.name != "nt":
            return subprocess.run(["pgrep", "-f", self.there], capture_output=True).stdout
        look = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($env:THERE) } | ForEach-Object ProcessId"
        return subprocess.run(["powershell", "-NoProfile", "-Command", look], env=dict(os.environ, THERE=self.there), capture_output=True, check=True).stdout.strip()

    def client(self, *args, ok=True):
        r = subprocess.run([sys.executable, os.path.join(self.there, "swamp.py"), *args], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r.stdout

    def connect(self, ok=True):
        self.copy = os.path.join(self.there, "work")
        return self.client("connect", self.url, self.key, self.badges["gem-2"], self.copy, ok=ok)

    def test_setup_command_also_starts_the_watcher(self):
        r = self.hub.human_call("add_agent", dict(project=self.pid, name="gem-3", family="gemini", wake="watcher", account="google  2", elsewhere="1"))
        agent = lambda: next(a for a in self.hub.state(self.pid)["agents"] if a["id"] == r["id"])  # noqa: E731
        self.assertEqual((agent()["machine"], agent()["folder"]), (core.ELSEWHERE, None))
        self.assertEqual(len(self.hub.state(self.pid)["accounts"]), 2)      # "Google 2" however it is typed
        ran = os.path.join(self.there, "ran")
        stand_ins.stand_in(self.there, "agy", STAND_IN.format(ran=ran, seconds=0))
        w = subprocess.Popen([sys.executable, os.path.join(self.there, "swamp.py"), "connect", self.url, self.key, agent()["badge"], "--watch", "antigravity"],
                             env=self.env(), stdout=subprocess.DEVNULL, start_new_session=True)
        try:
            end = time.time() + 15
            while time.time() < end and not agent()["joined_at"]:
                time.sleep(0.05)
            self.hub.human_call("say", dict(project=self.pid, to="gem-3", body="hello"))
            while time.time() < end and not os.path.exists(ran):
                time.sleep(0.05)
            with open(ran) as f:
                self.assertEqual(os.path.realpath(f.readline().strip()), os.path.realpath(agent()["folder"]))
            self.assertNotEqual(agent()["machine"], core.ELSEWHERE)
        finally:
            w.kill()
            w.wait()

    def test_one_setup_command_does_for_every_project(self):
        """A member of the team on another computer: its projects come and go there by themselves."""
        m = self.hub.human_call("add_agent", dict(project=0, name="gem-far", family="gemini", wake="watcher", elsewhere="1"))["id"]
        ran = os.path.join(self.there, "ran")
        stand_ins.stand_in(self.there, "agy", STAND_IN.format(ran=ran, seconds=60))
        member = lambda: self.hub.team()[0]  # noqa: E731
        with open(os.path.join(self.there, "swamp.py")) as f:
            code = f.read()
        with open(os.path.join(self.there, "swamp.py"), "w") as f:              # look more often than in real use
            f.write(code.replace("time.sleep(10)", "time.sleep(0.2)"))
        w = subprocess.Popen([sys.executable, os.path.join(self.there, "swamp.py"), "connect", self.url, self.key, member()["badge"], "--watch", "antigravity"],
                             env=self.env(), stdout=subprocess.DEVNULL)
        end = time.time() + 25
        def until(true):
            while time.time() < end and not true():
                time.sleep(0.05)
            self.assertTrue(true())
        try:
            until(lambda: member()["connected"])
            pids = [self.hub.human_call("create_project", dict(name=n, folder=self.dir, auto=True, members=[m]))["id"] for n in ("One", "Two")]
            agent = lambda pid: self.hub.state(pid)["agents"][0]  # noqa: E731
            until(lambda: all(agent(pid)["joined_at"] for pid in pids))
            self.assertEqual([agent(pid)["setup"] for pid in pids], [member()["badge"]] * 2)
            self.hub.human_call("say", dict(project=pids[1], to="gem-far", body="hello"))
            until(lambda: os.path.exists(ran))
            with open(ran) as f:
                self.assertIn("Two", f.read())
            self.hub.human_call("remove_agent", dict(id=agent(pids[0])["id"]))
        finally:
            w.kill()                                                           # however it ends, nothing stays behind
            w.wait()
        until(lambda: not self.still_running())

    def build(self, files):
        for name in ("claude", "gem-2"):
            self.hub.agent_call(self.badges[name], "status", [])
        with self.hub.lock:
            self.hub.db.execute("UPDATE projects SET phase='building'")
        gem = next(a["id"] for a in self.hub.state(self.pid)["agents"] if a["name"] == "gem-2")
        self.hub.human_call("add_task", dict(project=self.pid, title="T", details="D", files=files, owner_id=gem))

    def test_whole_job(self):
        out = self.connect()
        self.assertIn('You are "gem-2"', out)
        self.assertIn(self.there.replace(os.sep, "/"), out)              # its own command, not this computer's
        self.assertEqual(self.read(self.copy, "src/a.py"), "x = 1\n")
        for hidden in (".env", "node_modules"):
            self.assertFalse(os.path.exists(os.path.join(self.copy, hidden)))
        self.build(["src/a.py", "src/new/**"])
        self.write(self.dir, "src/b.py", "y = 2\n")                      # someone else's change arrives with the task
        out = self.client(self.badges["gem-2"], "next")
        self.assertIn(self.copy, out)
        self.assertNotIn(self.dir, out)
        self.assertEqual(self.read(self.copy, "src/b.py"), "y = 2\n")
        self.write(self.copy, "src/a.py", "x = 2\n")
        self.write(self.copy, "src/new/c.py", "z = 1\n")
        self.write(self.copy, "src/b.py", "y = 99\n")                    # not in the task
        self.client(self.badges["gem-2"], "next")                        # looking again keeps unfinished work
        self.assertEqual(self.read(self.copy, "src/a.py"), "x = 2\n")
        out = self.client(self.badges["gem-2"], "done", "1", "did it")
        self.assertIn("NOT SENT", out)
        self.assertEqual([self.read(self.dir, f) for f in ("src/a.py", "src/new/c.py", "src/b.py")], ["x = 2\n", "z = 1\n", "y = 2\n"])
        t = self.hub.state(self.pid)["tasks"][0]
        self.assertIn("+x = 2", t["diff"])
        self.assertEqual(self.hub._agent(t["reviewer_id"])["name"], "claude")
        self.client(self.badges["gem-2"], "next")                        # between tasks the copy is made clean again
        self.assertEqual(self.read(self.copy, "src/b.py"), "y = 2\n")

    def test_off_means_off(self):
        self.connect()
        old = self.key
        self.allow(False)
        self.assertIn("refused", self.client(self.badges["gem-2"], "next", ok=False))
        self.allow(True)
        self.assertNotEqual(self.key, old)
        self.assertIn("refused", self.client(self.badges["gem-2"], "next", ok=False))

    def test_folder_with_files_is_left_alone(self):
        self.write(os.path.join(self.there, "work"), "mine.txt", "keep")
        self.assertIn("left alone", self.connect(ok=False))
        self.assertEqual(os.listdir(self.copy), ["mine.txt"])

    def test_big_files_go_and_come_back_and_only_changes_are_sent(self):
        big = os.urandom(7_000_001)
        with open(os.path.join(self.dir, "src", "big.bin"), "wb") as f:
            f.write(big)
        sent = []
        real = self.hub._sync_getfile
        self.hub._sync_getfile = lambda a, p, args: sent.append(args) or real(a, p, args)
        self.connect()
        self.assertEqual([x for x in sent if x[0] == "src/big.bin"], [["src/big.bin", 0], ["src/big.bin", 3_000_000], ["src/big.bin", 6_000_000]])
        there = os.path.join(self.copy, "src", "big.bin")
        with open(there, "rb") as f:
            self.assertEqual(f.read(), big)
        sent.clear()
        self.hub.human_call("update_project", dict(project=self.pid, points="off"))      # else the task waits until this big file is saved
        self.build(["src/**"])
        self.write(self.dir, "src/b.py", "y = 2\n")
        self.client(self.badges["gem-2"], "next")
        self.assertEqual([x[0] for x in sent], ["src/b.py"])
        new = big[:5_000_000] + b"changed" + big[5_000_000:]
        with open(there, "wb") as f:
            f.write(new)
        self.client(self.badges["gem-2"], "done", "1", "did it")
        here = os.path.join(self.dir, "src", "big.bin")
        with open(here, "rb") as f:
            self.assertEqual(f.read(), new)
        self.assertEqual([n for n in os.listdir(os.path.dirname(here)) + os.listdir(os.path.dirname(there)) if n.endswith(".part")], [])
        t = self.hub.state(self.pid)["tasks"][0]
        self.hub.human_call("undo", dict(id=t["id"]))
        with open(here, "rb") as f:
            self.assertEqual(f.read(), big)
        self.assertEqual(self.hub.state(self.pid)["project"]["left_out"], {"files": [".env"], "more": 0, "folders": ["node_modules"]})

    def test_a_copy_that_is_there_already_is_used(self):
        work = os.path.join(self.there, "work")
        self.write(work, "src/a.py", "x = 1\n")
        self.write(work, "src/b.py", "older\n")
        self.write(work, "notes.txt", "mine")
        gem = next(a["id"] for a in self.hub.state(self.pid)["agents"] if a["name"] == "gem-2")
        with self.hub.lock:
            self.hub.db.execute("UPDATE agents SET machine=? WHERE id=?", (core.ELSEWHERE, gem))
        self.hub.human_call("there", dict(id=gem, folder=work))
        got, real, broken = [], self.hub._sync_getfile, [True]

        def getfile(a, p, args):
            got.append(args[0])
            if broken:
                raise core.Oops("The network went away")
            return real(a, p, args)
        self.hub._sync_getfile = getfile
        connect = lambda ok=True: self.client("connect", self.url, self.key, self.badges["gem-2"], ok=ok)  # noqa: E731
        connect(ok=False)
        broken.clear()
        connect()
        self.assertEqual(got, ["src/b.py", "src/b.py"])                   # a.py was the same
        self.assertEqual((self.read(work, "src/b.py"), self.read(work, "notes.txt")), ("y = 1\n", "mine"))
        kept = [os.path.join(r, n) for r, _, ns in os.walk(os.path.join(work, ".swampnet")) for n in ns]
        self.assertEqual([self.read(os.path.dirname(k), os.path.basename(k)) for k in kept], ["older\n"])
        self.build(["**"])
        self.client(self.badges["gem-2"], "next")
        self.write(work, "src/a.py", "x = 2\n")
        self.client(self.badges["gem-2"], "done", "1", "did it")
        self.assertEqual(self.read(self.dir, "src/a.py"), "x = 2\n")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "notes.txt")))      # it isn't part of the project
        self.write(self.dir, "notes.txt", "theirs")                       # now it is, but ours isn't lost
        self.client(self.badges["gem-2"], "next")
        self.assertEqual(self.read(work, "notes.txt"), "theirs")
        kept = [n for _, _, ns in os.walk(os.path.join(work, ".swampnet")) for n in ns]
        self.assertEqual(sorted(kept), ["b.py", "notes.txt"])

    def test_what_is_left_out_can_be_shared(self):
        self.write(self.dir, ".git/HEAD", "main")
        self.write(self.dir, "build/out.txt", "built")
        outside = os.path.join(self.tmp.name, "outside")
        self.write(outside, "note.txt", "from outside")
        self.write(outside, "server.pem", "KEY")
        try:
            os.symlink(outside, os.path.join(self.dir, "link"))
            os.symlink(self.dir, os.path.join(self.dir, "loop"))
            os.symlink(os.path.join(self.dir, ".git"), os.path.join(self.dir, "sneaky"))
            os.symlink(os.path.join(self.dir, ".env"), os.path.join(self.dir, "plain.txt"))
        except OSError:                          # Windows needs extra rights for links
            self.skipTest("cannot make links here")
        share = lambda *x: self.hub.human_call("update_project", dict(project=self.pid, share=list(x)))  # noqa: E731
        listed = lambda: set(self.hub.sync_call(self.badges["gem-2"], "files", ["3"])["files"])  # noqa: E731
        usual = {"src/a.py", "src/b.py"}
        self.assertEqual(listed(), usual)
        share("links")
        self.assertEqual(listed(), usual | {"link/note.txt"})              # links don't open what else is closed
        for path in ("link/server.pem", "sneaky/HEAD", "plain.txt", ".env", ".git/HEAD", "build/out.txt"):
            with self.assertRaises(core.Oops, msg=path):
                self.hub.sync_call(self.badges["gem-2"], "getfile", [path, 0])
        share("private")
        self.assertEqual(listed(), usual | {".env"})
        share("private", "folders", "git")
        self.assertEqual(listed(), usual | {".env", ".git/HEAD", "build/out.txt", "node_modules/m.js"})
        with self.assertRaises(core.Oops):
            self.hub.sync_call(self.badges["gem-2"], "files", ["2"])       # an older client would send them back

        self.connect()
        there = os.path.join(self.copy, ".env")
        if os.name != "nt":
            self.assertEqual(os.stat(there).st_mode & 0o777, 0o600)
        self.build(["**"])
        self.client(self.badges["gem-2"], "next")
        self.write(self.copy, ".env", "PASSWORD=2")
        self.write(self.copy, ".git/HEAD", "theirs")
        self.write(self.copy, "node_modules/m.js", "for linux")
        out = self.client(self.badges["gem-2"], "done", "1", "did it")
        self.assertNotIn("NOT SENT", out)
        self.assertEqual([self.read(self.dir, f) for f in (".env", ".git/HEAD", "node_modules/m.js")], ["PASSWORD=2", "main", "m"])
        self.write(self.dir, "node_modules/m.js", "newer")
        self.client(self.badges["gem-2"], "next")
        self.assertEqual([self.read(self.copy, f) for f in (".git/HEAD", "node_modules/m.js")], ["theirs", "for linux"])
        for path in (".git/hooks/pre-commit", "node_modules/m.js", "link/note.txt", "plain.txt"):
            with self.assertRaises(core.Oops, msg=path):
                self.hub.sync_call(self.badges["gem-2"], "putfile", [path, ""])
        share()
        self.client(self.badges["gem-2"], "next")
        self.assertFalse(os.path.exists(there) or os.path.exists(os.path.join(self.copy, "build", "out.txt")))
        self.assertEqual(self.read(self.dir, ".env"), "PASSWORD=2")

    def test_its_own_packages_are_left_alone(self):
        self.write(os.path.join(self.there, "work"), "node_modules/m.js", "for linux")
        self.write(self.dir, "node_modules/other.js", "o")
        gem = next(a["id"] for a in self.hub.state(self.pid)["agents"] if a["name"] == "gem-2")
        with self.hub.lock:
            self.hub.db.execute("UPDATE agents SET machine='there', want_folder=? WHERE id=?", (os.path.join(self.there, "work"), gem))
        self.hub.human_call("update_project", dict(project=self.pid, share=["folders"]))
        self.client("connect", self.url, self.key, self.badges["gem-2"])
        self.assertEqual(os.listdir(os.path.join(self.there, "work", "node_modules")), ["m.js"])
        self.assertEqual(self.read(self.there, "work/node_modules/m.js"), "for linux")

    def test_server_refuses_everything_outside_the_task(self):
        self.build(["src/**", "**"])
        badge = self.badges["gem-2"]
        with self.assertRaises(core.Oops):                                # no task started yet
            self.hub.sync_call(badge, "putfile", ["src/a.py", ""])
        self.hub.agent_call(badge, "next", [])
        outside = os.path.join(self.tmp.name, "outside")
        os.makedirs(outside)
        try:
            os.symlink(outside, os.path.join(self.dir, "link"))
        except OSError:                          # Windows needs extra rights for links
            self.skipTest("cannot make links here")
        for path in ("../evil", "/etc/evil", "C:/evil", ".git/hooks/pre-commit", ".env", "link/evil"):
            with self.assertRaises((core.Oops, ValueError), msg=path):
                self.hub.sync_call(badge, "putfile", [path, ""])
        for path in (".env", "../db", "link"):
            with self.assertRaises((core.Oops, ValueError), msg=path):
                self.hub.sync_call(badge, "getfile", [path])
        self.assertEqual(os.listdir(outside), [])


if __name__ == "__main__":
    unittest.main()
