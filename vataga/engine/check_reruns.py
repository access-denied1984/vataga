"""A failed check looked at test by test (docs/adr/0012-a-test-that-fails-on-the-base-is-not-the-tasks.md).

The step `checks` runs the repository's `check` command. When it fails and the repository has a `rerun` command, `begin` reads the ids of the failed
tests from the whole output; the tests are run again on the head (`rerun head`) and, for those that failed there, on the base (`rerun base`): the last
commit of the task's base branch that the head holds, in a worktree of its own (`<task folder>-base`) that is set up with the repository's `setup`
(the same command run, `setup && rerun`). Each rerun is a command run of the step, journalled by a `started` entry with its `purpose`; `recover`
reads the last one, so a restart of the daemon goes on where it was. `checks.classify` tells the tests apart: only the task's go back to the worker;
a flaky test and a base failure are entered as findings, and a stacked task whose blocker's branch fails a test waits (`base moved` ends the wait).
"""
import shlex
import subprocess
import uuid
from pathlib import Path

from ..findings.application import place_of_test
from . import checks, findings, targets
from .run import (Aborted, Done, Pending, boundary_wait, command_check, command_data, isolated, isolation_mark, lost_run, marks_token,
                  repository_value)

HEAD, BASE = "rerun head", "rerun base"
GIT_ERRORS = (subprocess.CalledProcessError, OSError, ValueError)


def setting(ctx, key):
    return repository_value(ctx, f"checks.{key}")


def rerun_command(ctx):
    return ctx.loaded.value(f"repositories.{ctx.engine.repository}.rerun") or ""


def failed_tests(ctx, text):
    """The ids of the failed tests of the whole output `text` of a check, or None when it cannot be looked at test by test: no rerun command,
    `checks.rerun_max` 0, no id found, fewer ids than the count of failed tests, or more ids than `checks.rerun_max`."""
    limit = setting(ctx, "rerun_max")
    if not rerun_command(ctx) or not limit:
        return None
    ids = checks.failed_ids(text, setting(ctx, "failures_from"))
    if not ids or len(ids) > limit or len(ids) < checks.failed_count(text, setting(ctx, "failed_count_from")):
        return None
    return ids


def base_ref(ctx):
    """The ref of the base the task is delivered into now: the branch of its PR, else the one the stacking rule wants (`facts.base`)."""
    return targets.ref_of(repository_value(ctx, "remote"), ctx.facts.base, ctx.source()[0])


def stacked(ctx):
    """The task is delivered into the branch of a blocker: its base is neither the target nor the epic's branch."""
    facts = ctx.facts
    return bool(facts.target) and facts.base != facts.target and not facts.in_epic_branch


def start(ctx, step, purpose, folder, command, tests, info, **more):
    """A rerun of `tests` in `folder`: journalled before the process exists, as the check command is."""
    if stop := boundary_wait(ctx, folder):
        return stop
    handle = uuid.uuid4().hex
    ctx.journal.append({"started": step, "handle": handle, "runs": "command", "purpose": purpose, "tests": tests, "folder": str(folder),
                        "head": info.get("head"), "commit": info.get("commit"), "branch": ctx.branch, "source": "engine",
                        **isolation_mark(ctx), **marks_token(ctx), **more})
    command_check(ctx).start(handle, folder, command, **isolated(ctx))
    return Pending(f"command {handle}", started=True)


def begin(ctx, step, info, runner, cleaned):
    """The head rerun of the failed check that `info` started, or None when the failed check stays `failed` as before."""
    found = runner.result(info["handle"])
    if found["exit"] is None or found.get("timeout"):
        return None
    tests = failed_tests(ctx, runner.output(info["handle"]))
    if tests is None:
        return None
    command = rerun_command(ctx).replace("{tests}", " ".join(shlex.quote(test) for test in tests))
    return start(ctx, step, HEAD, info["folder"], command, tests, info, **({"cleaned": cleaned} if cleaned else {}))


def recover(ctx, step, begun, info, state):
    """A rerun a started entry names: going (killed after `checks.rerun_timeout`), or ended: its tests are told apart. A rerun that was killed,
    lost or reports none of its tests leaves them the task's."""
    runner = command_check(ctx)
    handle = info["handle"]
    if state != "finished":
        if runner.age(handle) > setting(ctx, "rerun_timeout"):
            runner.kill(handle)
        return Pending(f"command {handle} is running")
    found = runner.result(handle)
    if found.get("lost"):
        loss = lost_run(ctx, step, handle, found["lost"], runner.stop)
        if not isinstance(loss, Aborted):
            return loss
        found = {**found, "exit": None}         # lost and gone: it reported nothing
    if found.get("timeout") and runner.stop(handle, force=True) != "gone":
        return Pending(f"command {handle} is being killed")
    reported = {}
    if found.get("exit") is not None and not found.get("timeout"):
        reported = checks.outcomes(runner.output(handle), setting(ctx, "outcome_from"))
    check = next(entry for entry in begun if not entry.get("purpose"))
    first = next(entry for entry in begun if entry.get("purpose") == HEAD)
    ran = found.get("exit") is not None and not found.get("timeout")
    note = "" if ran else f"the {info['purpose']} was killed or did not run"
    if info["purpose"] == HEAD:
        return after_head(ctx, step, check, first, reported, note)
    return after_base(ctx, step, check, first, info, reported, note)


def changed_files(ctx, head, tests):
    """The files the task changed (`git diff --name-only <base>...<head>`); when they cannot be read every test's file counts as changed."""
    try:
        return set(ctx.git.changed_paths(base_ref(ctx), head))
    except GIT_ERRORS:
        return {test.split("::")[0] for test in tests}


def after_head(ctx, step, check, first, reported, note):
    tests = first["tests"]
    head = {test: reported[test] for test in tests if test in reported}
    changed = changed_files(ctx, first["head"], tests)
    left = [test for test in tests if head.get(test) in (checks.FAILED, checks.ERROR)]
    if not left:
        return settle(ctx, step, check, first, checks.classify(tests, head, {}, changed), note=note)
    ref = base_ref(ctx)
    try:
        commit = ctx.git.fork_point(ref, first["head"])
        folder = ctx.git.checkout_detached(commit, f"{first['folder']}-base", False)[0]
    except GIT_ERRORS as error:
        return settle(ctx, step, check, first, checks.classify(tests, head, {}, changed), note=f"the base could not be checked out: {error.__class__.__name__}")
    command = rerun_command(ctx).replace("{tests}", " ".join(shlex.quote(test) for test in left))
    setup = repository_value(ctx, "setup")
    if setup:
        command = f"({setup}) && ({command})"
    return start(ctx, step, BASE, folder, command, left, first, base=ref, base_commit=commit, head_outcomes=head,
                 base_folder=str(folder), stacked=stacked(ctx))


def after_base(ctx, step, check, first, info, reported, note):
    remove_base(ctx, info)
    tests, head = first["tests"], info["head_outcomes"]
    changed = changed_files(ctx, first["head"], tests)
    classes = checks.classify(tests, head, {test: reported[test] for test in info["tests"] if test in reported}, changed)
    blocker = info["stacked"]       # as the base rerun began: the blocker may be delivered since, which is a move of the base
    if classes["base"] and not classes["task"] and blocker:
        return wait_for_base(ctx, step, check, first, info, classes, note)
    return settle(ctx, step, check, first, classes, info.get("base_commit"), note, blocker)


def remove_base(ctx, info):
    folder = info.get("base_folder")
    if folder and Path(folder).exists():
        try:
            ctx.git.remove(None, folder)
        except GIT_ERRORS:
            pass


def moved_of(ctx, info):
    """What moved since the base was run: `base` (the base ref), `base_commit` (the commit the head forked at) and `head`; [] when nothing."""
    moved = []
    ref = base_ref(ctx)
    if ref != info["base"]:
        moved.append("base")
    else:
        try:
            if ctx.git.fork_point(ref, info["head"]) != info["base_commit"]:
                moved.append("base_commit")
        except GIT_ERRORS:
            moved.append("base_commit")
    if ctx.facts.head != info["head"]:
        moved.append("head")
    return moved


def wait_for_base(ctx, step, check, first, info, classes, note):
    """A stacked task whose blocker's branch fails the test waits for the blocker: the step itself ends the wait when the base or the head moved."""
    moved = moved_of(ctx, info)
    if moved:
        data = {**data_of(ctx, check, first, classes, info.get("base_commit"), note), "moved": moved}
        return Done("base moved", data, first.get("head"))
    return Pending(f"the base {ctx.facts.base} fails {', '.join(classes['base'])}")


def data_of(ctx, check, first, classes, base_commit, note):
    data = command_data(ctx, command_check(ctx), check, first.get("cleaned"))
    return {**data, "tests": classes, **({"base_commit": base_commit} if base_commit else {}), **({"note": note} if note else {})}


def settle(ctx, step, check, first, classes, base_commit=None, note="", blocker=False):
    """The result of the check once its failed tests are told apart: `failed` with the task's tests, else `passed`; the others are findings
    (a base failure of a stacked task is its blocker's, not entered)."""
    data = data_of(ctx, check, first, classes, base_commit, note)
    enter_findings(ctx, classes, blocker)
    return Done("failed" if classes["task"] else "passed", data, first.get("head"))


def enter_findings(ctx, classes, blocker):
    """A flaky test and a base failure are entered once as a finding of the repository, again when the earlier one is done."""
    items = [(test, f"`{test}` passed when run again") for test in classes["flaky"]]
    if not blocker:
        items += [(test, f"`{test}` fails without the change of a task") for test in classes["base"]]
    for test, seen in items:
        try:
            place = place_of_test(test, repository_value(ctx, "checks.test_place_from"))
            findings.enter(ctx.engine, findings.make(f"{test.split('::')[0]}:1", seen,
                                                     "a check that fails without a change sends every task back to its worker"),
                           place=place, workflow=ctx.flow.name, engine_test=True, again=True)
        except ValueError as error:
            ctx.journal.append({"note": f"the finding of {test} was not entered: {error}", "source": "engine"})
