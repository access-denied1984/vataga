"""The rules and the pass of keeping the machine ready (vataga/dispatch: ADR 0025), and the engine's side of them."""
import errno
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.application import needs as cases
from vataga.dispatch.application import problems
from vataga.dispatch.domain import needs as rules
from vataga.engine import inbox, machine_check, settings
from vataga.engine import problems as problem_store

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("checked, now, due", [(None, 0, True), (100, 3699, False), (100, 3700, True)])
def test_a_check_is_due_every_so_often(checked, now, due):
    assert rules.check_due(checked, 3600, now) is due


@pytest.mark.parametrize("tried, now, commit, may", [
    (None, 100, "a", True), ((100, "a"), 3699, "a", False), ((100, "a"), 3700, "a", True), ((100, "a"), 101, "b", True)])
def test_a_command_that_mends_runs_once_until_it_is_due_again(tried, now, commit, may):
    assert rules.may_fix(tried, 3600, now, commit) is may


class Store:
    def __init__(self):
        self.rows = {}

    def read(self):
        return dict(self.rows)

    @contextmanager
    def changing(self):
        yield self.rows


class Fake:
    def __init__(self, met=False, mends=False, used=False):
        self.met, self.mends, self.used = met, mends, used
        self.fixes, self.kept, self.holds = [], {}, []

    def unmet(self, names):
        return {} if self.met else {name: "it is missing" for name in names}

    def fix(self, need):
        self.fixes.append(need.name)
        self.met = self.mends
        return "the installer said no"

    def in_use(self, need):
        return self.used

    def tried(self, name):
        return self.kept.get(name)

    def record(self, name, at, commit, output):
        self.kept[name] = (at, commit, output)

    def hold(self, names):
        self.holds.append(set(names))


def need(fix="mend", name="n"):
    return SimpleNamespace(name=name, fix=fix, every=3600)


def keep(keeper, machine, store, at=NOW, due=None, known=("n",)):
    return keeper.keep([need()] if due is None else due, set(known), machine, store, at, "a")


def test_an_unmet_need_is_mended_once_and_the_output_stays_with_its_problem():
    keeper, machine, store = cases.Keeper(), Fake(), Store()
    keep(keeper, machine, store)
    keep(keeper, machine, store, NOW + timedelta(seconds=60))
    assert machine.fixes == ["n"]
    [problem] = problems.open_problems(store)
    assert (problem.key, problem.kind) == ("need:n", "machine")
    assert "it is missing" in problem.reason and "the installer said no" in problem.reason
    keep(keeper, machine, store, NOW + timedelta(seconds=3600))
    assert machine.fixes == ["n", "n"]


def test_a_need_that_is_mended_opens_no_problem():
    machine, store = Fake(mends=True), Store()
    keep(cases.Keeper(), machine, store)
    assert machine.fixes == ["n"] and problems.open_problems(store) == []


def test_a_need_that_meets_its_check_is_not_mended():
    machine = Fake(met=True)
    keep(cases.Keeper(), machine, Store())
    assert machine.fixes == []


def test_the_tasks_that_waited_are_told_when_the_check_passes():
    keeper, machine, store = cases.Keeper(), Fake(), Store()
    keep(keeper, machine, store, due=[need(fix="")])
    problems.wait(store, "need:n", cases.KIND, "n", "it is missing", "app#1", NOW, 0)
    machine.met = True
    assert keep(keeper, machine, store, due=[need(fix="")]) == {"app#1"}
    assert problems.open_problems(store) == []


def test_a_need_in_use_is_mended_after_the_run():
    keeper, machine, store = cases.Keeper(), Fake(mends=True, used=True), Store()
    keep(keeper, machine, store)
    assert machine.fixes == [] and machine.holds[-1] == {"n"} and problems.open_problems(store) == []
    assert keeper.due([need()], store, machine.in_use, NOW.timestamp() + 1) == []
    machine.used = False
    assert [one.name for one in keeper.due([need()], store, machine.in_use, NOW.timestamp() + 2)] == ["n"]
    keep(keeper, machine, store)
    assert machine.fixes == ["n"] and machine.holds[-1] == set()


def test_a_report_of_a_step_is_checked_at_once_and_only_once():
    keeper, machine, store = cases.Keeper(), Fake(met=True), Store()
    keep(keeper, machine, store)
    later = NOW.timestamp() + 1
    problems.wait(store, "need:n", cases.KIND, "n", "missing", "app#1", NOW, 0)
    assert [one.name for one in keeper.due([need()], store, machine.in_use, later)] == ["n"]
    keep(keeper, machine, store)
    problems.wait(store, "need:n", cases.KIND, "n", "missing", "app#1", NOW, 0)
    assert keeper.due([need()], store, machine.in_use, later + 1) == []


def test_a_need_taken_out_of_the_settings_holds_nothing_any_more():
    keeper, machine, store = cases.Keeper(), Fake(), Store()
    problems.wait(store, "need:gone", cases.KIND, "gone", "missing", "app#1", NOW, 0)
    assert keep(keeper, machine, store, due=[], known=()) == {"app#1"}
    assert problems.open_problems(store) == []


def test_the_command_that_mends_keeps_why_it_failed_and_what_it_said():
    said = machine_check.mend(SimpleNamespace(fix="echo no network >&2; exit 3", timeout=10))
    assert "exited 3" in said and "no network" in said


@pytest.mark.parametrize("condition, env, expected", [
    ("", {}, True),
    ("agent == 'claude'", {"agent": "claude"}, True),
    ("agent == 'claude'", {"agent": "codex"}, False),
    ("agent == 'claude'", {"repository": "a"}, True)])
def test_a_need_applies_by_its_condition(condition, env, expected):
    assert machine_check.applies(SimpleNamespace(condition=condition), env) is expected


def test_what_is_kept_of_the_needs_survives(tmp_path):
    machine_check.record(tmp_path, "n", 5.0, "a", "out")
    machine_check.hold(tmp_path, {"n"})
    assert machine_check.tried(tmp_path, "n") == (5.0, "a", "out") and machine_check.held(tmp_path) == {"n"}
    machine_check.hold(tmp_path, set())
    assert machine_check.held(tmp_path) == set()


def test_a_problem_of_the_machine_is_shown_also_when_no_task_waits(tmp_path):
    problem_store.wait(tmp_path, "need:n", cases.KIND, "n", "it is missing", None, NOW, 0)
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    problem_store.show_by(tmp_path, loaded, NOW)
    [item] = inbox.problem_items(tmp_path, "inbox")
    assert item.step == "n: the machine lacks it" and "it is missing" in item.output


def test_a_full_disk_in_a_step_is_the_need_of_the_disk_and_is_not_counted(tmp_path, monkeypatch):
    from tests.engine.test_daemon import Machine
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = Machine(tmp_path)

    def full(engine, number):
        machine.journal(number).append({"started": "worker", "source": "engine"})
        raise OSError(errno.ENOSPC, "No space left on device")
    machine.behaviour = full
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    entries = machine.journal(1).read()
    assert not [e for e in entries if "error" in e]
    assert any(e.get("waiting_for") == "machine" and e.get("need") == "disk" for e in entries)
    assert [p.key for p in problem_store.open_problems(machine.state)] == ["need:disk"]
