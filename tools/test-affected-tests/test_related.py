"""A suite narrowed by a related-tests command (`related` field): the command names the test files of a change."""
import json
import re
import time
import unittest
from affected_support import SnapshotTestCase, git, setUpModule, write  # noqa: F401

LIST = "for p; do case $p in src/a.ts) echo src/a.test.ts;; src/b.ts) echo src/b.test.ts;; esac; done"
FILES = ["a", "b", "c"]


class Related(SnapshotTestCase):
    def related(self, script=LIST, output="lines", cmd=None):
        return {"cmd": cmd or ["sh", "-c", script, "sh", "{paths}"], "output": output}

    def repo_with(self, related=None, change=("src/a.ts",), rules=None, suite=None, config=None, ignore=(),
                  extra=None, partial=None, base_branch=False, files=("src/*.test.ts",), ran=None):
        ran = ran or self.tmp / "ran.txt"
        suite_spec = {"cmd": ["sh", "-c", f'echo "$@" >> {ran}', "sh"],
                      "partial": dict({"files": list(files)}, **(partial or {})),
                      "related": related or self.related()}
        suite_spec.update(suite or {})
        cfg = {"suites": {"a": suite_spec}, "order": ["a"], "ignore": list(ignore),
               "rules": rules or [{"glob": "src/*", "suites": ["a"]}]}
        cfg.update(config or {})
        repo = self.make_repo()
        for letter in FILES:
            write(repo, f"src/{letter}.ts", "base")
            write(repo, f"src/{letter}.test.ts", "base")
        write(repo, "docs/x.md", "base")
        write(repo, "src/notes.md", "base")
        write(repo, ".gitignore", "deps/\n")
        for rel, text in (extra or {}).items():
            write(repo, rel, text)
        self.commit_all(repo, "base")
        if base_branch:
            git(repo, "branch", "main")
        for rel in change:
            write(repo, rel, "head")
        self.commit_all(repo, "head")
        path = self.tmp / f"cfg-{len(list(self.tmp.iterdir()))}.json"
        path.write_text(json.dumps(cfg))
        return repo, path, ran

    def run_range(self, repo, cfg, *args, env=None):
        return self.invoke(repo, "--range", "HEAD~1..HEAD", *args, config=cfg, env=env)

    def line(self, out, name="a"):
        for line in out.splitlines():
            if re.match(rf"^(?:OK|FAIL|SKIP)\s+{name}\b", line):
                return line
        self.fail(f"no line of suite {name}: {out!r}")

    def test_related_files_narrow_the_suite(self):
        repo, cfg, ran = self.repo_with()
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_paths_are_relative_to_the_command_directory(self):
        got = self.tmp / "got.txt"
        script = f'echo "$@" > {got}; echo src/a.test.ts'
        repo, cfg, ran = self.repo_with(
            related=self.related(script), change=("web/src/a.ts",), files=("web/src/*.test.ts",),
            partial={"cwd": "web", "relative_to": "web"}, rules=[{"glob": "web/src/*", "suites": ["a"]}],
            extra={"web/src/a.ts": "base", "web/src/a.test.ts": "base"})
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(got.read_text().split(), ["src/a.ts"])
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_base_is_the_merge_base_of_a_three_dot_range(self):
        got = self.tmp / "base.txt"
        script = f'echo "$1" > {got}; echo src/a.test.ts'
        repo, cfg, ran = self.repo_with(related=self.related(cmd=["sh", "-c", script, "sh", "{base}"]),
                                        base_branch=True)
        result = self.invoke(repo, "--range", "main...HEAD", config=cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(got.read_text().strip(), git(repo, "merge-base", "main", "HEAD").stdout.strip())

    def test_base_of_a_two_dot_range_is_its_start(self):
        got = self.tmp / "base.txt"
        script = f'echo "$1" > {got}; echo src/a.test.ts'
        repo, cfg, ran = self.repo_with(related=self.related(cmd=["sh", "-c", script, "sh", "{base}"]))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(got.read_text().strip(), git(repo, "rev-parse", "HEAD~1").stdout.strip())

    def test_no_related_files_runs_nothing_and_records_nothing(self):
        repo, cfg, ran = self.repo_with(change=("src/c.ts",))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no related test files — suite not run", self.line(result.stdout))
        self.assertFalse(ran.exists())

    def test_only_foreign_names_run_nothing(self):
        repo, cfg, ran = self.repo_with(related=self.related("echo README.md; echo src/x.test.ts"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no related test files — suite not run", self.line(result.stdout))
        self.assertFalse(ran.exists())

    def test_a_failed_listing_fails_the_suite_unrecorded(self):
        repo, cfg, ran = self.repo_with(related=self.related("echo src/a.test.ts; exit 3"))
        one = self.run_range(repo, cfg)
        self.assertEqual(one.returncode, 1, one.stdout + one.stderr)
        self.assertIn("related: exit 3", self.line(one.stdout))
        self.assertFalse(ran.exists())
        two = self.run_range(repo, cfg)
        self.assertNotIn("taken from run", two.stdout)

    def test_an_unreadable_listing_fails_the_suite(self):
        repo, cfg, ran = self.repo_with(related=self.related("echo 'not json'", output="json"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("suite not run", self.line(result.stdout))
        self.assertFalse(ran.exists())

    def test_invalid_utf8_listing_fails_without_recording(self):
        repo, cfg, ran = self.repo_with(related=self.related("printf '\\377\\n'"))
        for _ in range(2):
            result = self.run_range(repo, cfg)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("output not readable", self.line(result.stdout))
            self.assertNotIn("taken from run", result.stdout)
        self.assertFalse(ran.exists())

    def test_names_outside_the_test_files_are_dropped(self):
        repo, cfg, ran = self.repo_with(related=self.related("echo src/a.test.ts; echo README.md"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("a: related named 1 files that are not its test files", result.stdout)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_absolute_paths_are_mapped_to_the_root(self):
        repo, cfg, ran = self.repo_with(related=self.related('echo "$PWD/src/a.test.ts"'))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_json_output_reads_strings_and_file_objects(self):
        script = """echo '[{"file": "src/a.test.ts"}, "src/b.test.ts"]'"""
        repo, cfg, ran = self.repo_with(related=self.related(script, output="json"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts", "src/b.test.ts"])

    def test_all_runs_the_whole_suite_without_the_command(self):
        repo, cfg, ran = self.repo_with(related=self.related("exit 3"))
        result = self.invoke(repo, "--all", config=cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.line(result.stdout).startswith("OK"), result.stdout)

    def test_rerun_runs_the_whole_suite_without_the_command(self):
        repo, cfg, ran = self.repo_with(related=self.related("exit 3"))
        result = self.run_range(repo, cfg, "--rerun")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.line(result.stdout).startswith("OK"), result.stdout)

    def test_rerun_ignores_a_rule_file_restriction_for_related_suite(self):
        rules = [{"glob": "docs/*", "suites": ["a"], "files": ["src/a.test.ts"]},
                 {"glob": "src/*", "suites": ["a"]}]
        repo, cfg, ran = self.repo_with(related=self.related("exit 3"), rules=rules, change=("docs/x.md",))
        result = self.run_range(repo, cfg, "--rerun")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().strip(), "")

    def test_green_related_files_are_taken_next_time(self):
        repo, cfg, ran = self.repo_with()
        self.assertEqual(self.run_range(repo, cfg).returncode, 0)
        two = self.run_range(repo, cfg)
        self.assertEqual(two.returncode, 0, two.stdout + two.stderr)
        self.assertIn("all 1 test files taken ready", self.line(two.stdout))
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_a_broad_rule_keeps_the_files_of_a_rule_with_files(self):
        rules = [{"glob": "docs/*", "suites": ["a"], "files": ["src/b.test.ts"]},
                 {"glob": "src/*", "suites": ["a"]}]
        repo, cfg, ran = self.repo_with(rules=rules, change=("docs/x.md", "src/a.ts"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts", "src/b.test.ts"])

    def test_broad_rule_keeps_comment_only_readers(self):
        suite = {"comment_only": {"readers": {"src/b.test.ts": ["src/b.ts"]}}}
        config = {"comment_lines": {"languages": {"typescript": {"globs": ["*.ts"], "marker": "//"}}}}
        repo, cfg, ran = self.repo_with(suite=suite, config=config, change=("src/a.ts", "src/b.ts"),
                                       extra={"src/b.ts": "// old\ncode\n"})
        write(repo, "src/b.ts", "// new\ncode\n")
        git(repo, "add", "src/b.ts")
        git(repo, "commit", "--amend", "--no-edit", "-q")
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts", "src/b.test.ts"])

    def test_named_non_test_file_and_empty_listing_run_nothing(self):
        rules = [{"glob": "docs/*", "suites": ["a"], "files": ["src/notes.md"]},
                 {"glob": "src/*", "suites": ["a"]}]
        repo, cfg, ran = self.repo_with(rules=rules, change=("docs/x.md", "src/c.ts"), ignore=["src/notes.md"],
                                        files=("src/*.test.ts", "src/notes.md"))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no related test files — suite not run", self.line(result.stdout))
        self.assertFalse(ran.exists())

    def red_whole_suite(self, ran):
        script = f'echo "Ran 2 tests in 0.1s"; if [ $# -eq 0 ]; then echo "FAIL: b"; exit 1; fi; echo "$@" >> {ran}'
        return {"cmd": ["sh", "-c", script, "sh"]}

    def test_red_whole_result_does_not_stop_a_narrowed_run(self):
        ran = self.tmp / "ran.txt"
        repo, cfg, _ = self.repo_with(suite=self.red_whole_suite(ran), ran=ran)
        red = self.invoke(repo, "--all", config=cfg)
        self.assertEqual(red.returncode, 1, red.stdout + red.stderr)
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("taken from run", result.stdout)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_red_whole_result_does_not_stop_a_rule_with_files(self):
        ran = self.tmp / "ran.txt"
        rules = [{"glob": "docs/*", "suites": ["a"], "files": ["src/a.test.ts"]},
                 {"glob": "src/*", "suites": ["a"]}]
        repo, cfg, _ = self.repo_with(suite=self.red_whole_suite(ran), ran=ran, rules=rules, change=("docs/x.md",))
        self.assertEqual(self.invoke(repo, "--all", config=cfg).returncode, 1)
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_related_command_sees_linked_and_cores(self):
        seen = self.tmp / "n.txt"
        script = f'test -f deps/marker && echo "$N" > {seen}; echo src/a.test.ts'
        repo, cfg, ran = self.repo_with(related=self.related(script), suite={
            "linked": ["deps"], "cores": {"env": "N", "share": 0.25}})
        write(repo, "deps/marker", "x")
        result = self.run_range(repo, cfg, env={"TEST_AFFECTED_CAPACITY": "8", "TEST_AFFECTED_CORES": "16"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(seen.read_text().strip(), "4")

    def test_related_receives_suite_environment_and_cleans_it_up(self):
        for listing in ('echo src/a.test.ts', ':', 'exit 3'):
            with self.subTest(listing=listing):
                events = self.tmp / ("events-" + str(len(list(self.tmp.iterdir()))))
                seen = self.tmp / ("seen-" + str(len(list(self.tmp.iterdir()))))
                env = {"db": {"var": "TEST_DB", "id": "env-{ulid}", "scope": "suite",
                              "up": ["sh", "-c", f'echo "up $1" >> {events}', "sh", "{TEST_DB}"],
                              "down": ["sh", "-c", f'echo "down $1" >> {events}', "sh", "{TEST_DB}"]}}
                script = f'echo "$TEST_DB" > {seen}; {listing}'
                repo, cfg, ran = self.repo_with(related=self.related(script), suite={"env": "db"},
                                                config={"environments": env})
                result = self.run_range(repo, cfg)
                self.assertEqual(result.returncode, 1 if listing == 'exit 3' else 0, result.stdout + result.stderr)
                self.assertTrue(events.exists(), "environment was not raised")
                lines = events.read_text().splitlines()
                self.assertEqual(len(lines), 2)
                ident = lines[0].split()[1]
                self.assertEqual(seen.read_text().strip(), ident)
                self.assertEqual(lines, ["up " + ident, "down " + ident])

    def test_dry_run_does_not_take_red_whole_result_for_rule_files(self):
        ran = self.tmp / "ran.txt"
        rules = [{"glob": "docs/*", "suites": ["a"], "files": ["src/a.test.ts"]},
                 {"glob": "src/*", "suites": ["a"]}]
        repo, cfg, _ = self.repo_with(suite=self.red_whole_suite(ran), ran=ran, rules=rules, change=("docs/x.md",))
        self.assertEqual(self.invoke(repo, "--all", config=cfg).returncode, 1)
        result = self.run_range(repo, cfg, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("the suite already has a result", result.stdout)
        self.assertIn("files a: run 1 of 1", result.stdout)

    def test_related_waits_for_seats(self):
        started, release, listed = self.tmp / "started", self.tmp / "release", self.tmp / "listed.txt"
        hold = f"echo x > {started}; while [ ! -f {release} ]; do sleep 0.05; done"
        holder, hold_cfg, _ = self.repo_with(suite={"cmd": ["sh", "-c", hold], "partial": None, "related": None},
                                             config={"rules": [{"glob": "src/*", "suites": ["a"]}]})
        data = json.loads(hold_cfg.read_text())
        del data["suites"]["a"]["partial"], data["suites"]["a"]["related"]
        hold_cfg.write_text(json.dumps(data))
        waiter, wait_cfg, ran = self.repo_with(related=self.related(f"echo x > {listed}; echo src/a.test.ts"))
        first = self.launch(holder, "--range", "HEAD~1..HEAD", config=hold_cfg)
        self.wait_for(started)
        second = self.launch(waiter, "--range", "HEAD~1..HEAD", config=wait_cfg)
        time.sleep(1.5)
        self.assertFalse(listed.exists(), "the related command ran without seats")
        release.write_text("x")
        self.finish(first)
        out = self.finish(second)
        self.assertTrue(listed.exists(), out)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts"])

    def test_related_without_partial_is_refused(self):
        repo, cfg, ran = self.repo_with()
        data = json.loads(cfg.read_text())
        del data["suites"]["a"]["partial"]
        cfg.write_text(json.dumps(data))
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("suite a: related needs partial, no split and no container_modules", result.stderr)

    def test_related_with_container_modules_is_refused(self):
        repo, cfg, ran = self.repo_with(suite={"container_modules": True})
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_related_with_split_is_refused(self):
        repo, cfg, ran = self.repo_with(suite={"split": {"part_seconds": 10}})
        result = self.run_range(repo, cfg)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_a_wrong_related_field_is_refused(self):
        for value in ({"cmd": []}, {"cmd": ["x"], "output": "xml"}, {"cmd": "x"}, {"cmd": ["x"], "more": 1}, ["x"]):
            with self.subTest(related=value):
                repo, cfg, ran = self.repo_with(related=value)
                result = self.run_range(repo, cfg)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_dry_run_names_the_related_selection(self):
        repo, cfg, ran = self.repo_with(change=("src/a.ts", "src/c.ts"))
        result = self.run_range(repo, cfg, "--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("files a: by the related command at run time, from 2 changed paths", result.stdout)
        self.assertFalse(ran.exists())

    def test_merge_unites_both_sides(self):
        repo, cfg, ran = self.repo_with()
        base = git(repo, "rev-parse", "HEAD~1").stdout.strip()
        git(repo, "checkout", "-q", "-b", "side", base)
        write(repo, "src/b.ts", "side")
        self.commit_all(repo, "side")
        git(repo, "checkout", "-q", "-")
        git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
        result = self.invoke(repo, "--merge", config=cfg)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(ran.read_text().split(), ["src/a.test.ts", "src/b.test.ts"])


if __name__ == "__main__":
    unittest.main()
