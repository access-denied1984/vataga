"""The GitHub workflows under `.github/workflows` that test pull requests and publish the pages."""
import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from fnmatch import fnmatch
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def load(name):
    # an environment installed before the `test` extra had pyyaml still imports this module and runs the rest
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load((WORKFLOWS / name).read_text())


class PrWorkflowTest(unittest.TestCase):
    def test_pr_workflow_runs_every_suite_through_test_affected(self):
        flow = load("pr.yml")
        # YAML 1.1 reads the key `on` as True
        trigger = flow.get("on", flow.get(True))
        self.assertIn("pull_request", trigger)
        self.assertFalse(trigger["pull_request"], "no filter of any kind: every PR runs")
        # the engine reads the checks of a task's branch before it opens the pull request; `develop` is what a release is made of
        self.assertEqual({"branches": ["master", "develop", "feat/**"]}, trigger["push"])
        self.assertIn("workflow_dispatch", trigger, "any branch can be checked by hand")
        self.assertEqual({"contents": "read"}, flow["permissions"])
        self.assertEqual({"tests", "lowest-python"}, set(flow["jobs"]), "the stories are the suite `stories` of `tests`")
        job = flow["jobs"]["tests"]
        self.assertNotIn("permissions", job, "a job's own block would replace the read-only one")
        # the Python of each job is pinned by tests/test_ci_python.py
        self.assertEqual(24, step_using(job, "actions/setup-node")["with"]["node-version"])
        # the engine waits for this run, and a red result is kept for the commit: without the one rerun a flaky test would hold a task for good
        self.assertEqual(["pip install -e .[test]", "tools/test-affected --all || tools/test-affected --all --retry-red"], commands(job)[:2])
        # a clean runner has no git identity, and tests that merge in a scratch repository need one
        for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            self.assertTrue(job.get("env", {}).get(key), key)

    def test_a_red_job_names_what_failed(self):
        # the engine tells the worker the annotations of a failed job; without them it knows only that CI is red
        for name, job in load("pr.yml")["jobs"].items():
            last = [s for s in job["steps"] if "annotate-failures.sh" in s.get("run", "")]
            self.assertEqual(["failure()"], [s.get("if") for s in last], name)

    def test_a_run_of_develop_is_not_cut_off_by_the_next_merge(self):
        self.assertEqual("${{ github.ref != 'refs/heads/develop' }}", load("pr.yml")["concurrency"]["cancel-in-progress"])

    def test_the_results_of_test_affected_are_carried_between_runs(self):
        job = load("pr.yml")["jobs"]["tests"]
        develop, restore = steps_using(job, "actions/cache/restore")
        save = step_using(job, "actions/cache/save")
        kept = {".git/test-affected-results", ".git/test-affected-files", ".git/test-affected-maps", ".git/test-affected-inputs",
                ".git/test-affected-units", ".git/test-affected-times"}
        self.assertEqual(kept, set(develop["with"]["path"].split()))
        self.assertEqual(kept, set(restore["with"]["path"].split()))
        self.assertEqual(kept, set(save["with"]["path"].split()))
        # GitHub looks at a branch's own caches before those of the default branch, and one step restores one cache: a name only
        # `develop` writes is what lets a branch that has results of its own read the newest of `develop` too
        own, base = (step["with"]["restore-keys"].strip() for step in (restore, develop))
        self.assertFalse(own.startswith(base) or base.startswith(own))
        self.assertEqual("${{ github.ref == 'refs/heads/develop' && 'test-affected-develop' || 'test-affected' }}-${{ runner.os }}-${{ github.sha }}",
                         save["with"]["key"])
        self.assertEqual("test-affected-develop-${{ runner.os }}-${{ github.sha }}", develop["with"]["key"])
        self.assertEqual("test-affected-${{ runner.os }}-${{ github.sha }}", restore["with"]["key"])
        self.assertTrue(develop["with"]["key"].startswith(base))
        self.assertTrue(restore["with"]["key"].startswith(restore["with"]["restore-keys"].strip()))
        self.assertIn("always()", save["if"], "a red run keeps the results of its green suites")
        names = [s.get("uses", s.get("run")) for s in job["steps"]]
        self.assertLess(job["steps"].index(restore), names.index("tools/test-affected --all || tools/test-affected --all --retry-red"))
        self.assertGreater(names.index(save["uses"]), names.index("tools/test-affected --all || tools/test-affected --all --retry-red"))


def steps_using(job, action):
    return [s for s in job["steps"] if s.get("uses", "").startswith(action + "@")]


def step_using(job, action):
    found = steps_using(job, action)
    assert len(found) == 1, f"one step of {action}, found {len(found)}"
    return found[0]


def commands(job):
    return [s["run"] for s in job["steps"] if "run" in s]


class PreviewWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.flow = load("preview.yml")
        self.trigger = self.flow.get("on", self.flow.get(True))

    def test_preview_job_condition(self):
        # a fork's code must not reach the site: every job that can write is limited to the repository's own branches
        self.assertEqual(["pull_request"], list(self.trigger), "pull_request_target would give a fork a write token")
        for name, job in self.flow["jobs"].items():
            self.assertEqual("github.event.pull_request.head.repo.full_name == github.repository", job.get("if"), name)

    def test_a_preview_follows_its_pull_request(self):
        pull = self.trigger["pull_request"]
        # `closed` removes the preview
        self.assertEqual({"opened", "reopened", "synchronize", "closed"}, set(pull["types"]))
        self.assertEqual({"vataga/web/**", "stories/**", "app/**"}, set(pull["paths"]))
        self.assertEqual({"contents": "write", "pull-requests": "write"}, self.flow["permissions"])
        self.assertIn("github.event.pull_request.number", self.flow["concurrency"]["group"])
        job = self.flow["jobs"]["preview"]
        publish = step_using(job, "rossjrw/pr-preview-action")
        self.assertEqual("stories/storybook-static", publish["with"]["source-dir"])
        self.assertEqual("gh-pages", publish["with"]["preview-branch"])
        self.assertEqual("pr-preview", publish["with"]["umbrella-dir"])
        self.assertNotIn("if", publish, "it runs on `closed` too")
        build = [s for s in job["steps"] if "build-storybook" in s.get("run", "")]
        self.assertEqual(["github.event.action != 'closed'"] * 2, [s.get("if") for s in build], "the current page and the app")

    def test_the_build_cannot_read_the_write_token(self):
        checkout = step_using(self.flow["jobs"]["preview"], "actions/checkout")
        self.assertIs(False, checkout["with"]["persist-credentials"])


class PagesWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.flow = load("pages.yml")
        self.job = self.flow["jobs"]["deploy"]
        self.publish = lambda: step_using(self.job, "JamesIves/github-pages-deploy-action")["with"]

    def test_pages_keeps_pr_preview(self):
        self.assertEqual("pr-preview/", self.publish()["clean-exclude"])
        self.assertEqual("gh-pages", self.publish()["branch"])
        self.assertEqual("_site", self.publish()["folder"])
        # the action force-pushes by default, which would drop a preview published at the same time
        self.assertIs(False, self.publish()["force"])

    def test_root_build_unchanged(self):
        self.assertIn("python scripts/build_pages.py vataga/web _site", commands(self.job))

    def test_the_stories_of_master_are_served_beside_the_page(self):
        run = "\n".join(commands(self.job))
        self.assertIn("npm --prefix stories ci", run)
        self.assertIn("npm --prefix stories run build-storybook", run)
        self.assertIn("cp -r stories/storybook-static _site/stories", run)
        # a branch source runs Jekyll, which drops files named `_*`
        self.assertIn("touch _site/.nojekyll", run)

    def test_only_master_is_published(self):
        trigger = self.flow.get("on", self.flow.get(True))
        self.assertEqual(["master"], trigger["push"]["branches"])
        # the workflow itself is listed so that its merge fills the branch
        self.assertEqual({"vataga/web/**", "stories/**", ".github/workflows/pages.yml"},
                         set(trigger["push"]["paths"]))
        # a manual run can pick any branch
        self.assertEqual("github.ref == 'refs/heads/master'", self.job.get("if"))
        self.assertEqual({"contents": "write"}, self.flow["permissions"])


class ReleaseWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.flow = load("release.yml")
        self.job = self.flow["jobs"]["release"]

    def test_release_moves_only_after_a_green_run_of_a_push_to_master(self):
        trigger = self.flow.get("on", self.flow.get(True))
        self.assertEqual({"workflow_run": {"workflows": [load("pr.yml")["name"]], "types": ["completed"], "branches": ["master"]}},
                         trigger)
        # a pull request's run, also one of a fork's branch named master, is not a push
        self.assertEqual("github.event.workflow_run.conclusion == 'success' && github.event.workflow_run.event == 'push'",
                         self.job["if"])

    def test_the_tested_commit_is_merged_into_release(self):
        self.assertEqual({"contents": "write"}, self.flow["permissions"])
        self.assertEqual({"ref": "release", "fetch-depth": 0}, step_using(self.job, "actions/checkout")["with"])
        step, = [s for s in self.job["steps"] if "run" in s]
        # the commit the checks passed, not whatever master holds by now
        self.assertEqual("${{ github.event.workflow_run.head_sha }}", step["env"]["SHA"])
        self.assertIn('git merge --no-ff -m "Move release to master (${SHA:0:8})" "$SHA"', step["run"])
        self.assertIn("git push origin HEAD:release", step["run"])
        self.assertNotIn("--force", step["run"])


class AnnotateFailuresTest(unittest.TestCase):
    def said(self, **logs):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in logs.items():
                (Path(folder) / f"{name}.log").write_text(text)
            return subprocess.run([WORKFLOWS.parent / "annotate-failures.sh", folder], check=True, capture_output=True, text=True).stdout

    def test_the_failed_tests_are_one_annotation(self):
        said = self.said(core="..F\nFAILED tests/a.py::x - assert 50% == 1\n1 failed\n", engine="ERROR tests/b.py\n")
        self.assertEqual("::error title=What failed::ERROR tests/b.py%0AFAILED tests/a.py::x - assert 50%25 == 1\n", said)

    def test_a_suite_that_names_no_test_shows_the_end_of_its_log(self):
        self.assertEqual("::error title=What failed::building%0Anpm ERR! no such file\n", self.said(stories="building\nnpm ERR! no such file\n"))

    def test_no_log_is_no_annotation(self):
        self.assertEqual("", self.said())


class DailyReleaseTest(unittest.TestCase):
    """The script of the job, run on scratch repositories with a `gh` that answers what the test says."""

    def setUp(self):
        self.flow = load("daily-release.yml")
        self.job = self.flow["jobs"]["release"]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.git(self.root, "init", "-q", "--bare", "origin.git")
        self.git(self.root, "clone", "-q", "origin.git", "work")
        self.work = self.root / "work"
        self.commit("first")
        for branch in ("master", "release", "develop"):
            self.git(self.work, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        (self.root / "bin").mkdir()
        gh = self.root / "bin" / "gh"
        gh.write_text('#!/bin/sh\nif [ "$1 $2" = "run list" ]; then cat "$RUNS"; else echo "$@" >> "$CALLS"; fi\n')
        gh.chmod(0o755)

    def git(self, folder, *args):
        who = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in (("NAME", "check"), ("EMAIL", "check@localhost"))}
        return subprocess.run(["git", *args], cwd=folder, env={**os.environ, **who}, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, text):
        self.git(self.work, "commit", "-q", "--allow-empty", "-m", text)
        return self.git(self.work, "rev-parse", "HEAD")

    def head(self, branch):
        return self.git(self.root / "origin.git", "rev-parse", branch)

    def release(self, *runs):
        """Runs the job's script with the finished runs of `develop`, `(conclusion, commit)`, the newest first."""
        self.git(self.work, "push", "-q", "origin", "HEAD:refs/heads/develop")
        (self.root / "runs").write_text("".join(f"{conclusion} {commit}\n" for conclusion, commit in runs))
        self.git(self.work, "fetch", "-q")
        step, = [s for s in self.job["steps"] if "run" in s]
        env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "RUNS": str(self.root / "runs"), "CALLS": str(self.root / "calls")}
        return subprocess.run(["bash", "-e", "-c", step["run"]], cwd=self.work, env=env, capture_output=True, text=True)

    def test_it_runs_once_a_day_and_by_hand(self):
        trigger = self.flow.get("on", self.flow.get(True))
        self.assertEqual({"schedule", "workflow_dispatch"}, set(trigger))
        self.assertRegex(trigger["schedule"][0]["cron"], r"^\d+ \d+ \* \* \*$")
        self.assertEqual({"contents": "write", "actions": "write"}, self.flow["permissions"])
        self.assertEqual({"ref": "develop", "fetch-depth": 0}, step_using(self.job, "actions/checkout")["with"])

    def test_the_checked_commit_of_develop_becomes_master_and_release(self):
        checked = self.commit("checked")
        self.commit("still running")
        done = self.release(("success", checked))
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(checked, self.head("master"))
        self.assertEqual(checked, self.head("release^2"))
        # a push made with the workflow's own token starts no other workflow
        self.assertEqual(["workflow run pages.yml --ref master"], (self.root / "calls").read_text().splitlines())

    def test_a_cancelled_run_says_nothing(self):
        checked = self.commit("checked")
        self.assertEqual(0, self.release(("cancelled", self.commit("next")), ("success", checked)).returncode)
        self.assertEqual(checked, self.head("master"))

    def test_a_red_develop_is_not_released(self):
        before, checked = self.head("master"), self.commit("checked")
        done = self.release(("failure", self.commit("broken")), ("success", checked))
        self.assertNotEqual(0, done.returncode)
        self.assertEqual([before, before], [self.head("master"), self.head("release")])

    def test_nothing_new_is_no_failure(self):
        before = self.head("master")
        self.assertEqual(0, self.release(("success", before)).returncode)
        self.assertEqual([before, before], [self.head("master"), self.head("release")])
        self.assertFalse((self.root / "calls").exists())

    def test_a_master_with_a_commit_develop_lacks_is_not_overwritten(self):
        checked = self.commit("checked")
        self.git(self.work, "push", "-q", "origin", "HEAD:refs/heads/develop")
        self.git(self.work, "checkout", "-q", "--detach", "HEAD^")
        other = self.commit("by hand")
        self.git(self.work, "push", "-q", "origin", "HEAD:refs/heads/master")
        self.git(self.work, "checkout", "-q", "--detach", checked)
        self.assertNotEqual(0, self.release(("success", checked)).returncode)
        self.assertEqual(other, self.head("master"))


class ExtraTest(unittest.TestCase):
    def test_the_test_extra_installs_the_yaml_parser(self):
        # without it the workflow test above would be skipped on a clean runner
        project = tomllib.loads((WORKFLOWS.parents[1] / "pyproject.toml").read_text())["project"]
        self.assertIn("pyyaml", project["optional-dependencies"]["test"])


class SelectionTest(unittest.TestCase):
    def test_a_change_selects_its_test(self):
        config = json.loads((WORKFLOWS.parents[1] / "tools" / "test-affected.json").read_text())
        for changed, test in ((".github/workflows/pr.yml", "tests/test_workflows.py"),
                              ("stories/check.sh", "tests/test_story_check.py"),
                              ("tools/test-affected.json", "tests/test_story_check.py"),
                              ("tools/test-affected.json", "tests/test_workflows.py")):
            with self.subTest(changed=changed):
                selected = [f for rule in config["rules"] if fnmatch(changed, rule["glob"])
                            and (rule.get("despite_ignore") or not any(fnmatch(changed, i) for i in config["ignore"]))
                            for f in rule.get("files", [])]
                self.assertIn(test, selected)
