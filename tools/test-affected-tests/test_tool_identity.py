"""The identity of the tool in a result is the git blob of the running file, not a file of the checked repository."""
import json
import subprocess
import shutil
import unittest
from affected_support import AncestorVerdictCase, TOOL, git, setUpModule, write  # noqa: F401


class ToolIdentity(AncestorVerdictCase):
    def copy_of_tool(self, label, extra=""):
        folder = self.tmp / f"tool-{label}"
        folder.mkdir()
        path = folder / "test-affected"
        shutil.copy(TOOL, path)
        if extra:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(extra)
        return path

    def test_tool_identity_is_the_blob_of_the_running_file(self):
        name = self.fresh_name()
        repo, _ = self.lineage(name)
        copy = self.copy_of_tool("one")
        self.assertEqual(self.invoke(repo, "--all", tool=copy).returncode, 0)
        records = list((self.common_dir(repo) / "test-affected-results").rglob("*.json"))
        self.assertTrue(records)
        expected = subprocess.run(["git", "hash-object", str(copy)], capture_output=True, text=True).stdout.strip()
        self.assertEqual({json.loads(path.read_text(encoding="utf-8")).get("tool") for path in records}, {expected})

    def test_a_result_of_another_tool_version_is_not_taken(self):
        name = self.fresh_name()
        repo, _ = self.lineage(name)
        v1, v2 = self.copy_of_tool("v1"), self.copy_of_tool("v2", "\n# x\n")
        self.assertEqual(self.invoke(repo, "--all", tool=v1).returncode, 0)
        two = self.invoke(repo, "--all", tool=v2)
        self.assertEqual(two.returncode, 0, two.stdout)
        self.assertNotIn("taken from run", self.row(two.stdout, name))
        three = self.invoke(repo, "--all", tool=v2)
        self.assertIn("taken from run", self.row(three.stdout, name))

    def test_a_file_named_like_the_tool_in_the_repo_changes_nothing(self):
        name = self.fresh_name()
        repo, _ = self.lineage(name)
        self.assertEqual(self.invoke(repo, "--all").returncode, 0)
        self.commit_change(repo, "tools/test-affected", "other text")
        two = self.invoke(repo, "--all")
        self.assertIn("taken from run", self.row(two.stdout, name))


if __name__ == "__main__":
    unittest.main()
