"""Linked folders: a suite's `linked` paths become symlinks in the copy to the working tree."""
import re
import unittest
from affected_support import SnapshotTestCase, setUpModule, write  # noqa: F401


class Linked(SnapshotTestCase):
    def suite(self, *linked):
        return {"cmd": ["test", "-f", "deps/marker"], "linked": list(linked)}

    def repo_with(self, suite, extra=None):
        return self.committed_repo(self.config({"a": suite}), files={".gitignore": "deps/\nmore/\n", **(extra or {})})

    def line(self, out):
        for line in out.splitlines():
            if re.match(r"^(?:OK|FAIL)\s+a\b", line):
                return line
        self.fail(f"no line of suite a: {out!r}")

    def test_linked_directory_is_seen_by_the_suite(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        write(repo, "deps/marker", "x")
        result = self.invoke(repo, "--all")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.line(result.stdout).startswith("OK"), result.stdout)

    def test_linked_from_the_main_worktree_when_the_run_tree_has_none(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        write(repo, "deps/marker", "x")
        linked = self.add_worktree(repo, head)
        self.assertFalse((linked / "deps").exists())
        result = self.invoke(linked, "--all")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.line(result.stdout).startswith("OK"), result.stdout)

    def test_missing_linked_path_fails_the_suite_unrecorded(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        one = self.invoke(repo, "--all")
        self.assertEqual(one.returncode, 1, one.stdout)
        self.assertIn("no deps outside git", self.line(one.stdout))
        two = self.invoke(repo, "--all")
        self.assertNotIn("taken from run", self.line(two.stdout))

    def test_linked_path_outside_the_tree_is_refused(self):
        for entry in ("../x", "/x"):
            with self.subTest(entry=entry):
                repo, base, head = self.repo_with(self.suite(entry))
                result = self.invoke(repo, "--all")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_removing_the_copy_keeps_the_linked_directory(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        write(repo, "deps/marker", "x")
        self.assertEqual(self.invoke(repo, "--all").returncode, 0)
        self.assertEqual((repo / "deps/marker").read_text(), "x")
        self.assertEqual(self.copies_left(repo), [])

    def test_linked_content_is_not_in_the_fingerprint(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        write(repo, "deps/marker", "x")
        self.assertEqual(self.invoke(repo, "--all").returncode, 0)
        write(repo, "deps/marker", "changed")
        two = self.invoke(repo, "--all")
        self.assertIn("taken from run", self.line(two.stdout))

    def test_changing_the_linked_list_reruns(self):
        repo, base, head = self.repo_with(self.suite("deps"))
        write(repo, "deps/marker", "x")
        write(repo, "more/file", "y")
        self.assertEqual(self.invoke(repo, "--all").returncode, 0)
        two = self.invoke(repo, "--all", config=self.external(repo, self.suite("deps", "more")))
        self.assertEqual(two.returncode, 0, two.stdout)
        self.assertNotIn("taken from run", self.line(two.stdout))

    def external(self, repo, suite):
        import json
        path = self.tmp / "other.json"
        path.write_text(json.dumps(self.config({"a": suite})))
        return path


if __name__ == "__main__":
    unittest.main()
