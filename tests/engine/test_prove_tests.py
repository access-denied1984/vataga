"""The action `prove tests`: each test of the tasks a role proposed is run on the target, and has to fail there. The action is
called as the scheme calls it, over a worktree folder and a command runner that answers from the test. The rules of a path
and of a report are asked of the functions that hold them."""
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import checks, run, settings
from vataga.findings.application import bug_tests
from vataga.engine.decisions import End
from tests.engine import test_finding_workflow as flow

STEP = "prove tests"
PATH = "tests/bugs/test_total.py"
TEXT = "def test_total():\n    assert total([]) == 0\n"
RERUN = "make rerun {tests}"


def item(path=PATH, text=TEXT, title="cart: the total of an empty cart"):
    return {"title": title, "test": {"path": path, "text": text}}


class Runner:
    """A command runner: `report` is the output of every run; `seen` holds, per start, the command and the text of each file it names."""
    def __init__(self):
        self.report, self.exit, self.seen, self.done, self.going = "", 1, [], {}, False

    def start(self, handle, folder, command, isolate=False):
        from pathlib import Path
        files = {word: (Path(folder) / word).read_text() for word in command.split()[2:]}
        self.seen.append((command, files))
        self.done[handle] = self.report

    def poll(self, handle):
        return "unknown" if handle not in self.done else "running" if self.going else "finished"

    def result(self, handle):
        return {"exit": self.exit, "tail": self.done[handle]}

    def output(self, handle):
        return self.done[handle]

    def stop(self, handle, force=False):
        return "gone"

    def kill(self, handle):
        return "gone"

    def age(self, handle):
        return 0


def context(tmp_path, items, rerun=RERUN):
    """The context of the step, after the verdict of `triage` that proposed `items`."""
    folder = tmp_path / "work"
    if not folder.exists():
        folder.mkdir()
    (tmp_path / "machine.toml").write_text("")
    line = f'rerun = "{rerun}"\n' if rerun else ""
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.demo]\nengine = "new"\ntracker = "github:a/b"\n{line}')
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    entries = [{"step": "triage", "result": "confirmed", "source": "triage", "role": "triage", "data": {"tasks": items}}]
    git = SimpleNamespace(checkout_detached=lambda start, name, fetch=True: (str(folder), "c0"),
                          clean=lambda where, keep: [])
    return SimpleNamespace(
        args={"from": "triage", "field": "tasks"}, entries=entries, journal=SimpleNamespace(append=entries.append),
        flow=SimpleNamespace(role_of_node=lambda step: "triage" if step == "triage" else None), loaded=loaded, git=git, subject=None,
        branch=None, folder_name=lambda: "finding-1", source=lambda: ("local", False), folder=folder,
        facts=SimpleNamespace(base="master", pr=None, mention=None, head=None),
        engine=SimpleNamespace(repository="demo", state=tmp_path / "state", command=Runner(), commit=""))


def started(ctx):
    return [entry for entry in ctx.entries if entry.get("started") == STEP]


def prove(ctx, report="", exit=1):
    """The result of the action: its start, then the look at the finished run."""
    action = run.ACTIONS[STEP]
    ctx.engine.command.report, ctx.engine.command.exit = report, exit
    found = action.run(ctx, STEP)
    if isinstance(found, run.Pending):
        found = action.recover(ctx, STEP, started(ctx))
    return found


def left_behind(ctx):
    return sorted(str(path.relative_to(ctx.folder)) for path in ctx.folder.rglob("*") )


def test_a_test_that_fails_on_the_target_is_proven(tmp_path):
    ctx = context(tmp_path, [item()])
    found = prove(ctx, f"FAILED {PATH}::test_total - assert 1 == 0\n")
    assert found.result == "ok"
    assert ctx.engine.command.seen == [(f"make rerun {PATH}", {PATH: TEXT})]
    assert left_behind(ctx) == []


def test_what_does_not_show_the_bug_is_unproven_with_its_reason(tmp_path):
    cases = [                                                          # not parametrized: the plan names this test without an example
        (f"PASSED {PATH}::test_total\n", "it passes without the change"),
        (f"FAILED {PATH}::test_total - boom\nPASSED {PATH}::test_other\n", "it passes without the change"),
        ("PASSED tests/test_cart.py::test_total\n", "it was not reported when it was run on the target"),
        (f"ERROR {PATH} - ImportError: no module\n", "it was not reported when it was run on the target"),
        (f"ERROR {PATH}::test_total - fixture 'cart' not found\n", "it was not reported when it was run on the target"),
        (f"FAILED {PATH}::test_total - boom\nSKIPPED [1] {PATH}:7: not here\n", "it was not reported when it was run on the target"),
    ]
    pattern = run.repository_value(context(tmp_path, [item()]), "checks.outcome_from")
    for report, reason in cases:
        assert bug_tests.unshown(PATH, checks.outcomes(report, pattern), report) == reason, report


def test_a_run_that_was_killed_reports_no_test(tmp_path):
    found = prove(context(tmp_path, [item()]), f"FAILED {PATH}::test_total\n", exit=None)
    assert found.data["problems"] == [f"{PATH}: it was not reported when it was run on the target"]


@pytest.mark.parametrize("proposed, problem", [
    ({"title": "cart: no test"}, "cart: no test: it has no test"),
    ({"title": "cart: no text", "test": {"path": PATH, "text": " "}}, "cart: no text: it has no test"),
    ({"title": "cart: a string", "test": "test_total"}, "cart: a string: it has no test"),
    (item("tests/test_total.py"), "tests/test_total.py: it is outside of tests/bugs/"),
    (item("tests/bugs/../test_total.py"), "tests/bugs/../test_total.py: it is outside of tests/bugs/"),
    (item("/tmp/test_total.py"), "/tmp/test_total.py: it is outside of tests/bugs/"),
    (item("tests/bugs/conftest.py"), "tests/bugs/conftest.py: it is no test file"),
    (item("tests/bugs/test_old.py"), "tests/bugs/test_old.py: it exists already"),
    (item("tests/bugs/test_old.py/test_a.py"), "tests/bugs/test_old.py/test_a.py: it is no test file: a file stands in its path"),
])
def test_a_path_that_holds_no_new_test_is_a_problem_and_nothing_is_run(tmp_path, proposed, problem):
    old = tmp_path / "tests/bugs/test_old.py"
    old.parent.mkdir(parents=True)
    old.write_text("kept\n")
    assert run.proposed_tests(str(tmp_path), [proposed], "tests/bugs/") == ({}, [problem])


@pytest.mark.parametrize("first, second", [(PATH, f"{PATH}/test_a.py"), (f"{PATH}/test_a.py", PATH)])
def test_a_test_cannot_stand_in_the_path_of_another(tmp_path, first, second):
    tests, problems = run.proposed_tests(str(tmp_path), [item(first), item(second)], "tests/bugs/")
    assert list(tests) == [first] and problems == [f"{second}: it is no test file: a file stands in its path"]


def test_two_tasks_cannot_name_one_file_and_the_good_test_is_still_run(tmp_path):
    ctx = context(tmp_path, [item(), item(title="cart: again"), {"title": "cart: none"}])
    found = prove(ctx, f"PASSED {PATH}::test_total\n")
    assert found.data["problems"] == [f"{PATH}: it exists already", "cart: none: it has no test", f"{PATH}: it passes without the change"]
    assert len(ctx.engine.command.seen) == 1


def test_without_a_rerun_command_nothing_is_run(tmp_path):
    ctx = context(tmp_path, [item()], rerun="")
    assert prove(ctx).result == "not run" and ctx.engine.command.seen == []


def test_a_run_goes_on_after_a_restart(tmp_path):
    ctx = context(tmp_path, [item()])
    action = run.ACTIONS[STEP]
    ctx.engine.command.report, ctx.engine.command.going = f"FAILED {PATH}::test_total\n", True
    assert isinstance(action.run(ctx, STEP), run.Pending)
    [entry] = started(ctx)                                             # what a restarted daemon has: the journal
    assert entry["handle"] and isinstance(action.recover(ctx, STEP, [entry]), run.Pending)
    ctx.engine.command.going = False
    assert action.recover(ctx, STEP, [entry]).result == "ok"
    assert len(ctx.engine.command.seen) == 1 and left_behind(ctx) == []


def test_a_start_whose_process_never_ran_leaves_no_file_and_is_run_again(tmp_path):
    ctx = context(tmp_path, [item()])
    action = run.ACTIONS[STEP]
    action.run(ctx, STEP)
    ctx.engine.command.done.clear()                                    # the engine died before the process: the file is there
    assert action.recover(ctx, STEP, started(ctx)) is None
    assert left_behind(ctx) == []


def test_an_unproven_test_goes_back_to_triage_with_its_reason(tmp_path):
    """The shipped workflow: nothing is filed on a test that passes; `triage` runs again, told why, and the proven one is filed."""
    again = {**flow.TRIAGE, "cause": "the second look"}
    engine, agent = flow.world_of(tmp_path, {"orchestrator": [flow.investigate("standalone")], "triage": [("confirmed", flow.TRIAGE), ("confirmed", again)]})
    engine.command.reports = [f"PASSED {flow.BUG_TEST}::test_retry\n"]        # the first run; the next one fails as it must
    ref = flow.enter(engine, task=7)
    assert flow.settle(engine, ref) == End("done")
    ran = [entry for entry in flow.steps(engine, ref) if entry[0] in ("triage", STEP) and entry[1]]
    assert ran == [("triage", "confirmed"), (STEP, "unproven"), ("triage", "confirmed"), (STEP, "ok")]
    told = [spec["prompt"] for spec in agent.started if spec["role"] == "triage"]
    assert f"{flow.BUG_TEST}: it passes without the change" in told[1]
    [issue] = engine.tracker.issues.values()
    assert bug_tests.read(issue["body"]) == flow.TRIAGE["tasks"][0]["test"]


def unrun(tmp_path):
    """The shipped workflow of a repository with no rerun command, at the question to the owner."""
    engine, _ = flow.world_of(tmp_path, {"orchestrator": [flow.investigate("standalone")], "triage": [("confirmed", flow.TRIAGE)]})
    (tmp_path / "machine" / "engine.toml").write_text(
        (tmp_path / "machine" / "engine.toml").read_text().replace('rerun = "rerun {tests}"\n', ""))
    engine.loaded = settings.load(None, machine_file=tmp_path / "machine" / "machine.toml", shipped=shipped.DIR)
    ref = flow.enter(engine, task=7)
    asked = flow.drive(engine, ref)
    assert asked.step == f"{STEP}: not run" and list(asked.options) == ["file standalone", "stop"]
    assert engine.tracker.issues == {}
    return engine, ref


@pytest.mark.parametrize("choice, filed", [("file standalone", 1), ("stop", 0)])
def test_a_test_that_was_not_run_is_filed_only_on_the_owners_word_and_says_so(tmp_path, choice, filed):
    engine, ref = unrun(tmp_path)
    flow.answer_of(engine, ref, choice)
    flow.settle(engine, ref)
    bodies = [issue["body"] for issue in engine.tracker.issues.values()]
    assert len(bodies) == filed
    for body in bodies:
        assert run.NOT_RUN_NOTE in body and bug_tests.read(body) == flow.TRIAGE["tasks"][0]["test"]
    assert not any(entry.get("token") == f"filed:{ref.name()}" for entry in flow.Journal(flow.REPOSITORY, 0, engine.state).read())


def test_the_load_warns_of_findings_without_a_rerun_command(tmp_path):
    # One test, not a parametrized one: the plan names it without a case.
    for repository, warned in [
        ('', True),
        ('rerun = "make rerun {tests}"\n', False),
        ('enabled_workflows = ["task"]\n', False),
    ]:
        (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.demo]\nengine = "new"\ntracker = "github:a/b"\n{repository}')
        loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
        found = [(p.path, p.key) for p in loaded.warnings if "rerun" in p.message]
        assert found == ([("repositories.demo", "rerun")] if warned else []), repository
