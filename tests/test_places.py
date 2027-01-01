"""Folders for projects, projects inside each other, and the rules in a project's documents."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_swampnet as base  # noqa: E402
from app import handover, places, projects, rules  # noqa: E402
from app.files import Oops  # noqa: E402

HANDOVER = "# Handover\n\nSome story.\n\n## Rules\n\n- Never touch `legacy/`.\n```\n# not a heading\n```\n### More\n- Use tabs.\n\n## State\n\nHalf done.\n"


class NewFolders(unittest.TestCase):
    def test_names(self):
        for name, want in (("Swamp: Pond?", "Swamp Pond"), ("../..", "project"), ("con", "con project"), ("a/b\\c", "a b c"), ("End. ", "End")):
            self.assertEqual(places.folder_name(name), want)

    def test_never_one_that_exists(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual([os.path.basename(places.make(d, "Pond")) for _ in range(2)], ["Pond", "Pond 2"])
            with self.assertRaises(Oops):
                places.make(os.path.join(d, "missing"), "x")


class Inside(base.Project):
    T = dict(title="T", details="x", files=["**"], difficulty="easy", owner="claude")

    def write(self, path, text):
        full = os.path.join(self.dir, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def inner(self):
        self.write("Pond/a.txt", "theirs\n")
        return self.hub.human_call("create_project", dict(name="Pond", folder=os.path.join(self.dir, "Pond"), made=True))["id"]

    def test_a_project_leaves_the_projects_in_its_folder_alone(self):
        pid = self.inner()
        self.write("mine.txt", "1\n")
        self.build(self.T)
        text = self.run_as("claude", "next")
        self.assertIn("they are not part of this project: Pond", text)
        self.write("mine.txt", "2\n")
        self.write("Pond/a.txt", "changed by its own agents\n")
        self.run_as("claude", "done", "1", "x")
        t = self.state()["tasks"][0]
        self.assertIn("mine.txt", t["diff"])
        self.assertNotIn("Pond", t["diff"] + json.dumps(t["strays"]))
        self.hub.human_call("undo", dict(id=t["id"]))
        with open(os.path.join(self.dir, "Pond", "a.txt")) as f:
            self.assertIn("changed by its own", f.read())
        p = self.hub._project(self.pid)
        self.assertTrue(self.hub._of_another(p, "Pond/a.txt") and self.hub._of_another(p, "Pond"))
        self.assertFalse(self.hub._of_another(p, "Pondering.txt") or self.hub._of_another(self.hub._project(pid), "a.txt"))
        self.assertIn("uses it too", self.hub.about_project(self.pid, ())["refuse"])
        self.assertEqual(self.hub.about_project(pid, ())["refuse"], "")
        self.assertIn("uses it too", projects.why_not(os.path.join(self.dir, "Pond"), [("Main", self.dir)], ()))

    def test_sections_about_rules(self):
        got = rules.sections(HANDOVER)
        self.assertTrue(got.startswith("## Rules") and got.endswith("- Use tabs.") and "# not a heading" in got)
        self.assertEqual(rules.sections("# Notes\nNothing here."), "")

    def test_rules_reach_everyone_and_follow_the_file(self):
        self.write("HANDOVER.md", HANDOVER)
        self.build(dict(self.T, files=["mine.txt"]))
        text = self.run_as("claude", "next")
        self.assertIn("- Never touch `legacy/`.", text)
        self.assertNotIn("Half done", text)
        self.assertIn("READ FIRST: HANDOVER.md", text)
        self.write("HANDOVER.md", HANDOVER.replace("Use tabs", "Use spaces"))
        self.assertIn("Use spaces", self.run_as("claude", "next"))
        self.hub.human_call("update_project", dict(project=self.pid, rules="- Be kind."))
        self.assertIn("- Be kind.", self.run_as("claude", "next"))
        self.hub.human_call("update_project", dict(project=self.pid, handover_mine=True))
        self.assertIn(handover.NAMES[1], self.hub._write_handover(self.hub._project(self.pid), "Test.", asked=True))
        with open(os.path.join(self.dir, "HANDOVER.md")) as f:
            self.assertIn("Use spaces", f.read())
        with open(os.path.join(self.dir, handover.NAMES[1])) as f:
            self.assertIn("- Be kind.", f.read())

    def test_the_lead_picks_rules_from_a_document_without_a_section(self):
        self.write("HANDOVER.md", "# Story\nKeep the old API working.\n")
        for who in self.badges:
            self.run_as(who, "next")
        self.hub.human_call("start_planning", dict(project=self.pid))
        planners = self.names(self.state()["planning"])
        for who in planners:
            self.assertIn("READ FIRST: HANDOVER.md", self.run_as(who, "next"))
            self.run_as(who, "propose", "x")
        lead = next(a["name"] for a in self.state()["agents"] if a["id"] == self.state()["project"]["lead_id"])
        self.assertIn('{"rules":', self.run_as(lead, "next"))
        self.run_as(lead, "plan", json.dumps({"rules": ["Keep the old API working."], "tasks": [self.T]}))
        self.assertEqual(self.state()["project"]["rules"], "- Keep the old API working.")
        other = next(w for w in planners if w != lead)
        self.assertIn("RULES OF THIS PROJECT. Follow them in everything you do here.\n- Keep the old API", self.run_as(other, "next"))


if __name__ == "__main__":
    unittest.main()
