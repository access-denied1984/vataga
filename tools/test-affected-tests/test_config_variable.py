"""The suites config from the TEST_AFFECTED_CONFIG variable of `tools/test-affected`."""
import json
import sys
import unittest
from affected_support import SnapshotTestCase, setUpModule, write


def suite_config(code):
    return {
        "suites": {"alpha": {"cmd": [sys.executable, "-c", "raise SystemExit(%d)" % code]}},
        "order": ["alpha"],
        "rules": [{"glob": "src/**", "suites": ["alpha"]}],
        "ignore": [],
    }


class ConfigVariable(SnapshotTestCase):

    def changed_repo(self, config=None):
        repo = self.make_repo()
        write(repo, "keep", "1")
        if config is not None:
            write(repo, "tools/test-affected.json", json.dumps(config))
        self.commit_all(repo, "base")
        write(repo, "src/a.ts", "1")
        self.commit_all(repo, "change")
        return repo

    def outside(self, name, code):
        path = self.tmp / name
        path.write_text(json.dumps(suite_config(code)), encoding="utf-8")
        return path

    def run_range(self, repo, value, config=None):
        return self.invoke(repo, "--range", "HEAD~1..HEAD", config=config,
                           env={"TEST_AFFECTED_CONFIG": str(value)})

    def test_config_variable_is_read_without_the_option(self):
        repo = self.changed_repo()
        result = self.run_range(repo, self.outside("ok.json", 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"(?m)^OK\s+alpha")

    def test_config_option_wins_over_the_variable(self):
        repo = self.changed_repo()
        result = self.run_range(repo, self.outside("red.json", 1), config=self.outside("ok.json", 0))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_relative_config_variable_is_refused(self):
        repo = self.changed_repo()
        result = self.run_range(repo, "affected.json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("TEST_AFFECTED_CONFIG: an absolute path is needed, not affected.json", result.stderr)

    def test_missing_config_file_is_refused(self):
        repo = self.changed_repo()
        missing = self.tmp / "nowhere.json"
        result = self.run_range(repo, missing)
        self.assertEqual(result.returncode, 2)
        self.assertIn(str(missing), result.stderr)

    def test_empty_variable_reads_the_commit_config(self):
        repo = self.changed_repo(suite_config(0))
        result = self.run_range(repo, "")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"(?m)^OK\s+alpha")


if __name__ == "__main__":
    unittest.main()
