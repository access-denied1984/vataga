"""The `test-run` rule of the command gate: an agent runs the tests of a range, never the whole suite."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from vataga.client import command_gate, hooks

ROOT = Path(__file__).resolve().parent.parent.parent
HOOK = [sys.executable, "-m", "vataga", "hook", "command-gate", "test-run"]
ENTRIES = {
    "tool": {"program": "test-affected", "value_options": ["--range", "--config"],
             "pass_options": ["--dry-run", "--status", "--help", "-h"],
             "refuse_options": ["--all", "--rerun", "--merge"], "need_options": ["--range"], "instead": "TOOL"},
    "pytest": {"program": "pytest", "paths": [".", "tests"],
               "value_options": ["-k", "-n", "-p", "--maxfail", "--ignore"],
               "pass_options": ["--collect-only", "--help", "--version"], "instead": "PYTEST"},
    "npm": {"program": "npm", "forms": ["test", "run test"], "value_options": ["--prefix", "--exclude"],
            "instead": "NPM"},
    "npx": {"program": "npx", "forms": ["vitest", "vitest run"], "instead": "NPX"},
    "vitest": {"program": "vitest", "bare": True, "forms": ["run"], "instead": "VITEST"},
}


class TestRunGate(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        self.repo = self.temp / "repo"
        for folder in (".git", "tests/client", "src"):
            (self.repo / folder).mkdir(parents=True)
        (self.repo / "tests/client/test_x.py").touch()
        (self.repo / "src/a.test.ts").touch()
        self.data = self.write_data(ENTRIES)

    def write_data(self, entries, name="data"):
        """A run's folder whose `run.json` carries `entries` as the gate's data."""
        home = self.temp / name
        home.mkdir()
        (home / "run.json").write_text(json.dumps({"protocol": 1, "gate_data": {"test_runs": entries}}))
        return home

    def gate(self, command, cwd=None, workdir=None, data="default", env=None, hook=HOOK):
        tool_input = {"command": command}
        if workdir is not None:
            tool_input["workdir"] = str(workdir)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd or self.repo),
                   "tool_input": tool_input}
        environ = {"PATH": os.environ["PATH"], **(env or {})}
        data = self.data if data == "default" else data
        if data is not None:
            environ["VATAGA_RUN_HOME"] = str(data)
        return subprocess.run(hook, input=json.dumps(payload), capture_output=True, text=True, timeout=20,
                              cwd=ROOT, env={**environ, "PYTHONPATH": str(ROOT)})

    def allowed(self, *commands, **kw):
        for command in commands:
            with self.subTest(command=command):
                done = self.gate(command, **kw)
                self.assertEqual(done.returncode, 0, done.stderr)

    def refused(self, instead, *commands, **kw):
        for command in commands:
            with self.subTest(command=command):
                done = self.gate(command, **kw)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn(instead, done.stderr)

    def test_range_allowed(self):
        self.allowed("tools/test-affected --range master...HEAD",
                     "tools/test-affected --range=origin/master...HEAD 2>&1 | tail -20",
                     "python3 tools/test-affected --range A..B --retry-red",
                     "tools/run-until --ok done -- tools/test-affected --range master...HEAD",
                     "tools/test-affected --help",
                     "cat tools/test-affected", "echo 'tools/test-affected --all'", "git commit -m 'pytest tests'")

    def test_without_range_refused(self):
        self.refused("TOOL", "tools/test-affected", "./tools/test-affected --retry-red",
                     "python3 tools/test-affected", "cd /tmp && timeout 60 /x/tools/test-affected",
                     "bash -c 'tools/test-affected'")

    def test_all_refused(self):
        self.refused("TOOL", "tools/test-affected --all", "tools/test-affected --range master...HEAD --all",
                     "tools/test-affected --range master...HEAD --rerun", "tools/test-affected --merge",
                     "tools/test-affected --range master...HEAD --al", "python3 -I tools/test-affected --all")

    def test_dry_run_and_status_allowed(self):
        self.allowed("tools/test-affected --dry-run", "tools/test-affected --dry-run --all",
                     "tools/test-affected --status", "python3 tools/test-affected --dry-run --merge")

    def test_program_from_a_variable_is_judged(self):
        self.refused("TOOL", '"$VATAGA_TEST_AFFECTED" --all',
                     env={"VATAGA_TEST_AFFECTED": "/opt/x/tools/test-affected"})

    def test_option_rules_refuse_whatever_the_folder(self):
        self.refused("TOOL", "tools/test-affected --range a...b --all", cwd=self.temp)

    def test_bare_pytest_tests_refused(self):
        self.refused("PYTEST", "pytest", "pytest tests", "pytest tests/", "pytest .", "pytest -q ./tests",
                     f"pytest {self.repo}", f"pytest {self.repo}/tests", "python3 -m pytest -q -n 6 tests",
                     "python -I -m pytest", "pytest -k name", "pytest -p no:cacheprovider --maxfail 1",
                     "pytest 2>&1 | tail -5", "timeout 600 pytest tests -x", "pytest tests/client/test_a.py tests",
                     "cd tests && pytest", "pytest --ignore tests/engine tests")
        self.refused("PYTEST", "pytest", "pytest ..", cwd=self.repo / "tests")
        self.refused("PYTEST", "pytest ../..", cwd=self.repo / "tests" / "client")

    def test_pytest_single_file_allowed(self):
        self.allowed("pytest tests/client/test_command_gate.py", "python3 -m pytest -q tests/test_a.py::T::test_x",
                     "pytest tests/client", "cd tests/client && pytest", "pytest --version", "pytest --help",
                     "git ls-files 'tests/test_a*' | xargs pytest", "pip install pytest")
        self.allowed("pytest", "pytest .", cwd=self.repo / "tests" / "client")

    def test_without_the_entry_pytest_passes(self):
        data = self.write_data({"tool": ENTRIES["tool"]}, "other")
        self.allowed("pytest tests", data=data)

    def test_npm_test_refused_and_files_allowed(self):
        self.refused("NPM", "npm --prefix web/app test", "npm run test",
                     "npm --prefix web/app test -- --passWithNoTests --exclude x")
        self.allowed("npm --prefix web/app test -- src/a.test.ts")

    def test_npx_and_vitest_whole_refused_and_files_allowed(self):
        self.refused("NPX", "npx vitest run", "npx vitest run 2>&1")
        self.refused("VITEST", "vitest", "vitest run")
        self.allowed("npx vitest run src/a.test.ts", "npx vitest related src/a.ts --run",
                     "vitest run src/a.test.ts")

    def test_workdir_of_the_payload_is_the_command_folder(self):
        self.refused("PYTEST", "pytest", cwd=self.temp, workdir=self.repo / "tests")
        self.allowed("pytest", cwd=self.temp, workdir=self.repo / "tests" / "client")
        self.refused("PYTEST", "pytest", cwd=self.repo, workdir="tests")
        self.allowed("pytest", cwd=self.repo / "tests" / "client")

    def test_without_data_nothing_is_refused(self):
        self.allowed("pytest", data=None)

    def test_test_run_data_from_run_json(self):
        done = self.gate("tools/test-affected --all")
        self.assertEqual(done.returncode, 2)
        self.assertIn("TOOL", done.stderr)
        home = self.temp / "nogate"
        home.mkdir()
        (home / "run.json").write_text(json.dumps({"protocol": 1, "gate_data": {}}))
        self.assertEqual(self.gate("ls", data=home).returncode, 2)       # a run.json without the table is unusable, not empty

    def test_unreadable_data_refuses_every_command(self):
        done = self.gate("ls", data=self.temp / "missing")
        self.assertEqual(done.returncode, 2)
        self.assertIn("cannot be used", done.stderr)

    def test_bad_entry_refuses_with_its_name(self):
        data = self.write_data({"broken": {"forms": "x"}}, "bad")
        done = self.gate("ls", data=data)
        self.assertEqual(done.returncode, 2)
        self.assertIn("broken", done.stderr)

    def test_crash_exits_2(self):
        data = self.temp / "list"
        data.mkdir()
        (data / "run.json").write_text("[]")
        self.assertEqual(self.gate("ls", data=data).returncode, 2)

    def test_unknown_rule_exits_2(self):
        base = HOOK[:-1]
        self.assertEqual(self.gate("ls", hook=[*base, "test-runs"]).returncode, 2)
        self.assertEqual(self.gate("ls", hook=base).returncode, 2)

    def test_entry_problems(self):
        self.assertEqual(command_gate.entry_problems("e", {"program": "p"}), [])
        for entry in ({"program": ""}, {"program": "p", "x": 1}, {"program": "p", "forms": [""]},
                      {"program": "p", "bare": "yes"}):
            with self.subTest(entry=entry):
                self.assertTrue(command_gate.entry_problems("e", entry))

    def test_rule_problems(self):
        self.assertEqual(command_gate.rule_problems(["git-add", "test-run"]), [])
        self.assertTrue(command_gate.rule_problems([]))
        self.assertTrue(command_gate.rule_problems(["test-runs"]))
        self.assertIs(hooks.ARGUMENTS["command-gate"], command_gate.rule_problems)


if __name__ == "__main__":
    unittest.main()
