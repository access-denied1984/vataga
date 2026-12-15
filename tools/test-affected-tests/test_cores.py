"""Cores of a suite's seats (`cores` field) and the queue reserve from the machine (`TEST_AFFECTED_RESERVE_MIB`)."""
import hashlib
import json
import re
import time
import unittest
from pathlib import Path
from affected_support import ToolTestCase, git, setUpModule, write

RECORD = ["sh", "-c", "echo \"$N\" >> \"$OUT\""]


class CoresCase(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.out = self.tmp / "seen"

    def repo_with(self, suites, queue=None):
        repo = self.make_repo()
        config = {"suites": suites, "order": list(suites), "ignore": [],
                  "rules": [{"glob": "src/**", "suites": list(suites)}]}
        if queue is not None:
            config["queue"] = queue
        write(repo, "affected.json", json.dumps(config))
        write(repo, "src/f", "base")
        self.commit_all(repo, "base")
        return repo, repo / "affected.json"

    def machine(self, capacity, cores, **extra):
        return dict({"TEST_AFFECTED_CAPACITY": str(capacity), "TEST_AFFECTED_CORES": str(cores),
                     "OUT": str(self.out)}, **extra)

    def seed_cores(self, repo, name, cores):
        common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
        digest = hashlib.sha1(f"cores {name} {cores}".encode()).hexdigest()
        folder = Path(common) / "test-affected-results" / f"{digest}-{digest[:16]}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "all.json").write_text(json.dumps({
            "suite": name, "ok": True, "modules": None, "at": time.time() + 86400,
            "line": f"OK   {name}, cores {cores}"}), encoding="utf-8")

    def suite(self, share=0.25, **extra):
        return dict({"cmd": RECORD, "cores": {"env": "N", "share": share}}, **extra)

    def seen(self):
        return self.out.read_text().split()


class CoresOfSeats(CoresCase):
    def test_cores_field_is_validated(self):
        for value in ({"env": "N"}, {"share": 0.5}, {"env": "N", "share": 0}, {"env": "N", "share": 1.5},
                      {"env": "1N", "share": 0.5}, {"env": "TEST_AFFECTED_X", "share": 0.5}):
            with self.subTest(cores=value):
                repo, cfg = self.repo_with({"s": {"cmd": RECORD, "cores": value}})
                result = self.run_tool(repo, cfg, "--all", env=self.machine(8, 16))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("suite s: cores is", result.stderr)

    def test_share_sets_the_cpu_seats_whatever_the_measurement(self):
        repo, cfg = self.repo_with({"s": self.suite(0.5)})
        self.seed_cores(repo, "s", 1.0)
        result = self.run_tool(repo, cfg, "--all", "--dry-run", env=self.machine(8, 16))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("s 4 (", result.stdout)
        self.assertIn("cores 8 via N", result.stdout)

    def run_and_see(self, share, capacity, cores, peak=None, env=None, suite=None):
        repo, cfg = self.repo_with({"s": suite or self.suite(share)}, queue={"margin": 0})
        if peak:
            self.seed_peaks(repo, {"s": peak})
        result = self.run_tool(repo, cfg, "--all", env=dict(self.machine(capacity, cores), **(env or {})))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return self.seen()

    def test_suite_gets_cores_of_its_seats_in_its_variable(self):
        self.assertEqual(self.run_and_see(0.25, 8, 16), ["4"])

    def test_memory_seats_above_the_share_give_more_cores(self):
        self.assertEqual(self.run_and_see(0.25, 8, 16, peak=6000), ["12"])

    def test_cores_never_below_one(self):
        self.assertEqual(self.run_and_see(0.01, 64, 2), ["1"])

    def test_a_suite_above_the_capacity_gets_every_core(self):
        self.assertEqual(self.run_and_see(0.25, 4, 16, peak=9000), ["16"])

    def test_inherited_value_is_replaced(self):
        self.assertEqual(self.run_and_see(0.25, 8, 16, env={"N": "99"}), ["4"])

    def test_placeholder_in_the_command_is_filled(self):
        suite = {"cmd": ["sh", "-c", "echo {N} >> \"$OUT\""], "cores": {"env": "N", "share": 0.25}}
        self.assertEqual(self.run_and_see(0.25, 8, 16, suite=suite), ["4"])

    def test_changing_the_share_reuses_the_result(self):
        repo, cfg = self.repo_with({"s": self.suite(0.25)})
        env = self.machine(8, 16)
        self.assertEqual(self.run_tool(repo, cfg, "--all", env=env).returncode, 0)
        write(repo, "affected.json", json.dumps({"suites": {"s": self.suite(0.5)}, "order": ["s"], "ignore": [],
                                                 "rules": [{"glob": "src/**", "suites": ["s"]}]}))
        self.commit_all(repo, "share")
        result = self.run_tool(repo, cfg, "--all", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"(?m)^.*\bs\b.*taken from run")

    def test_each_part_of_a_split_suite_gets_its_cores(self):
        suite = self.suite(0.25, partial={"files": ["src/t/*.spec"]}, split={"part_seconds": 0.001})
        repo, cfg = self.repo_with({"s": suite})
        for name in ("a", "b"):
            write(repo, f"src/t/{name}.spec", name)
        self.commit_all(repo, "files")
        result = self.run_tool(repo, cfg, "--all", env=self.machine(8, 16, TEST_AFFECTED_PARALLEL="8"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.seen(), ["4", "4"])


class ReserveFromMachine(CoresCase):
    def capacity_of(self, reserve):
        repo, cfg = self.repo_with({"s": {"cmd": ["true"]}}, queue={"reserve_mib": reserve})
        env = {"TEST_AFFECTED_CAPACITY": "", "TEST_AFFECTED_RESERVE_MIB": "2048", "TEST_AFFECTED_QUEUE": str(self.tmp / "q")}
        result = self.run_tool(repo, cfg, "--all", "--dry-run", env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return re.search(r"queue: (\d+) seats", result.stdout).group(1)

    def test_two_configs_under_one_queue_share_the_capacity(self):
        first = self.capacity_of(0)
        second = self.capacity_of(4096)
        self.assertEqual(first, second)

    def test_bad_reserve_variable_is_refused(self):
        repo, cfg = self.repo_with({"s": {"cmd": ["true"]}})
        for value in ("-1", "x"):
            with self.subTest(value=value):
                result = self.run_tool(repo, cfg, "--all", env={"TEST_AFFECTED_RESERVE_MIB": value})
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("TEST_AFFECTED_RESERVE_MIB", result.stderr)


if __name__ == "__main__":
    unittest.main()
