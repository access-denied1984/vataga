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
from vataga.dispatch.adapters import serve
from vataga.engine import command_node, inbox, machine_check, run, settings, stand_actions  # noqa: F401
from vataga.engine.journal import Journal
from vataga.engine import problems as problem_store
from tests.engine.test_machine_needs import load
from tests.engine.test_daemon import settle

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
UNMET = machine_check.unmet        # taken at import: the autouse `machine_ready` fixture stubs it for each test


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
    found = machine.core()
    settle(found)
    entries = machine.journal(1).read()
    assert not [e for e in entries if "error" in e]
    assert any(e.get("waiting_for") == "machine" and e.get("need") == "disk" for e in entries)
    assert [p.key for p in problem_store.open_problems(machine.state)] == ["need:disk"]


def test_a_need_never_checked_is_held_until_its_first_check():
    keeper, machine, store = cases.Keeper(), Fake(met=True), Store()
    keeper.before([need()], machine)
    assert machine.holds[-1] == {"n"}
    keep(keeper, machine, store)
    assert machine.holds[-1] == set()
    keeper.before([need()], machine)
    assert machine.holds[-1] == set()


def test_the_needs_still_to_be_mended_are_held_while_another_is_mended():
    class Both(Fake):
        def fix(self, one):
            self.during.append(self.holds[-1])
            return super().fix(one)
    machine = Both()
    machine.during = []
    keep(cases.Keeper(), machine, Store(), due=[need(name="a"), need(name="b")], known=("a", "b"))
    assert machine.during[0] == {"a", "b"}


@pytest.mark.parametrize("name, check, down, mending, may, skilled, expected", [
    ("n", "x", {"n": "why"}, set(), True, False, ("n", "why")),
    ("n", "x", {}, {"n"}, True, False, ("n", None)),
    ("n", "x", {"n": "why"}, {"n"}, False, False, None),
    ("n", "x", {}, set(), True, False, None),
    ("s", "skills", {"s": "why"}, set(), True, True, None),        # `skills_missing` asks for the role's own
    ("s", "skills", {}, {"s"}, True, True, ("s", None)),
    ("s", "skills", {}, {"s"}, True, False, None)])
def test_which_need_a_step_waits_for(name, check, down, mending, may, skilled, expected):
    one = SimpleNamespace(name=name, check=check)
    assert cases.blocking([one], down, mending, lambda _: may, skilled) == expected


@pytest.mark.parametrize("model, mending, waits", [
    ("claude:sonnet", False, True), ("codex:terra", False, False), ("claude:sonnet", True, True)])
def test_a_step_waits_only_for_a_need_its_run_has(tmp_path, monkeypatch, model, mending, waits):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text('[machine.needs.n]\ncheck = "true"\nfor = "agent == \'claude\'"\n')
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    if mending:
        machine_check.hold(tmp_path, {"n"})
    else:
        problem_store.wait(tmp_path, "need:n", cases.KIND, "n", "it is missing", None, NOW, 0)
    ctx = SimpleNamespace(engine=SimpleNamespace(state=tmp_path, repository="demo", now=lambda: NOW), loaded=loaded, model=model,
                          ref=SimpleNamespace(workflow="task", text=lambda: "demo#1"),
                          flow=SimpleNamespace(role_of_node=lambda step: "worker"))
    assert (run.need_unmet(ctx, "worker") is not None) is waits


def test_a_full_disk_in_a_step_of_the_core_waits_for_the_disk(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    core = SimpleNamespace(loaded=loaded, state=tmp_path, value=loaded.value, log=lambda text: None, started_at=None)
    flight = SimpleNamespace(ref=SimpleNamespace(repository="demo", name=lambda: 1), lease=SimpleNamespace(reference="demo#1"))
    error = OSError(errno.ENOSPC, "No space left on device")
    error.start = ("worker", "t")
    outcome = serve.Core.failed(core, flight, error, NOW.timestamp())
    entries = Journal("demo", 1, tmp_path).read()
    assert outcome.retry_at > NOW.timestamp() and not outcome.own_failure
    assert not [e for e in entries if "error" in e] and entries[-1]["need"] == "disk"
    assert [p.waiting for p in problem_store.open_problems(tmp_path)] == [("demo#1",)]


def test_a_role_with_skills_does_not_start_while_they_are_mended(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    machine_check.hold(tmp_path, {"skills"})
    ctx = SimpleNamespace(engine=SimpleNamespace(state=tmp_path, repository="demo", now=lambda: NOW), loaded=loaded, model="claude:sonnet",
                          ref=SimpleNamespace(workflow="task", text=lambda: "demo#1"),
                          flow=SimpleNamespace(role_of_node=lambda step: "worker"))
    assert "being mended" in run.need_unmet(ctx, "worker").note


@pytest.mark.parametrize("repository, expected", [("public", ("n", "why")), ("private", None)])
def test_a_need_unmet_for_some_repositories_stops_only_their_steps(repository, expected):
    one = SimpleNamespace(name="n", check="x")
    assert cases.blocking([one], {"n": "why"}, set(), lambda _: True, False, repository, {"n": ["public"]}) == expected


def step_context(tmp_path, repository="demo", model="claude:sonnet", text=""):
    (tmp_path / "engine.toml").write_text(text)
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    return SimpleNamespace(engine=SimpleNamespace(state=tmp_path, repository=repository, now=lambda: NOW), loaded=loaded, model=model,
                           ref=SimpleNamespace(workflow="task", text=lambda: f"{repository}#1"), answers=None,
                           flow=SimpleNamespace(role_of_node=lambda step: "worker"))


@pytest.mark.parametrize("repository, waits", [("demo", True), ("private", False)])
def test_a_step_of_another_repository_does_not_wait_for_an_unread_deny_list(tmp_path, monkeypatch, repository, waits):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(tmp_path / "none.txt"))
    ctx = step_context(tmp_path, repository, text="[repositories.demo]\npublic = true\n")
    [cause] = UNMET(ctx.loaded, {"demo": ctx.loaded, "private": ctx.loaded}, tmp_path, ["deny list"])
    problem_store.wait(tmp_path, cause.key, cases.KIND, "deny list", cause.text, None, NOW, 0)
    assert (run.need_unmet(ctx, "worker") is not None) is waits


@pytest.mark.parametrize("condition, waits", [("", True), ("agent == 'claude'", False), ("repository == 'demo'", True)])
def test_a_command_waits_for_a_need_of_its_run(tmp_path, monkeypatch, condition, waits):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(run, "boundary_wait", lambda *args: None)
    ctx = step_context(tmp_path, text=f'[machine.needs.n]\ncheck = "true"\nfor = "{condition}"\n')
    machine_check.hold(tmp_path, {"n"})
    found = run.command_wait(ctx, "checks", tmp_path)
    assert (found is not None) is waits
    if waits:
        assert found.wait == {"waiting_for": "machine", "need": "n"}


def test_a_stand_up_starts_only_once_its_need_is_met(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    started, journal = [], []
    monkeypatch.setattr(run, "boundary_wait", lambda *args: None)
    monkeypatch.setattr(run, "values_wait", lambda *args: None)
    monkeypatch.setattr(run, "isolation_mark", lambda ctx: {})
    monkeypatch.setattr(run, "isolated", lambda ctx: {})
    monkeypatch.setattr(run, "command_check", lambda ctx: SimpleNamespace(start_argv=lambda *args: started.append(args)))
    monkeypatch.setattr(stand_actions, "_command", lambda *args: (tmp_path, ["up"], {}))
    monkeypatch.setattr(stand_actions.stands, "folder", lambda loaded: tmp_path)
    monkeypatch.setattr(stand_actions.stands, "launch", lambda *args, handle, owner: args[-1](handle) or True)
    ctx = step_context(tmp_path, text='[machine.needs.n]\ncheck = "true"\n')
    ctx.journal = SimpleNamespace(append=journal.append)
    claim = SimpleNamespace(context={"folder": str(tmp_path)}, stand="app", slot=1)

    def launch():
        return stand_actions._launch(ctx, "stands", {}, claim, ("demo", "demo#1", 1))

    machine_check.hold(tmp_path, {"n"})
    waits, reason = launch()
    assert waits.wait == {"waiting_for": "machine", "need": "n"} and reason is None
    assert not started and not journal          # no handle in the journal: the wait does not use the need
    machine_check.hold(tmp_path, set())
    assert launch()[0].started and len(started) == 1 and journal[0]["handle"]


@pytest.mark.parametrize("wait, asks", [({"waiting_for": "machine", "need": "n"}, False), ({"waiting_for": "pool"}, True), ({}, True)])
def test_a_role_that_waits_for_the_machine_leaves_its_question_with_it(wait, asks):
    assert run.asks_owner(run.Pending("why", wait=wait)) is asks


def test_a_check_that_raises_is_its_own_unmet_need_and_keeps_the_others(tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("boom")
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setitem(machine_check.ENGINE_CHECKS, "disk", broken)
    ctx = step_context(tmp_path, text='[machine.needs.n]\ncheck = "false"\n')
    found = {cause.key: cause.text for cause in UNMET(ctx.loaded, {}, tmp_path / "state", ["disk", "n"])}
    assert sorted(found) == ["need:disk", "need:n"] and "boom" in found["need:disk"]


@pytest.mark.parametrize("condition, waiting_for", [("", "machine"), ("agent == 'codex'", "settings")])
def test_missing_skills_join_only_a_need_of_the_run(tmp_path, monkeypatch, condition, waiting_for):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(run.skills, "connect", lambda loaded: SimpleNamespace(check=lambda *args: (["tdd"], None), install=lambda adapter: ""))
    monkeypatch.setattr(run.agents, "client_of", lambda *args: {})
    monkeypatch.setattr(run, "notice", lambda *args: None)
    ctx = step_context(tmp_path, text=f'[machine.needs.skills]\nfor = "{condition}"\n')
    found = run.skills_missing(ctx, "worker")
    assert found.wait["waiting_for"] == waiting_for and "tdd" in found.note
    assert bool(problem_store.open_problems(tmp_path)) is (waiting_for == "machine")


@pytest.mark.parametrize("waiting", [[], ["a#1"]])
def test_a_need_of_a_runner_is_shown_and_settled_on_the_hub_as_the_need_is(tmp_path, waiting):
    loaded = load(tmp_path, '[machine.needs.tool]\ncheck = "true"\nshow = { queue = 0, telegram = 600 }\n')
    row = {"key": "need:tool", "kind": "machine", "name": "tool", "reason": "it is missing", "since": NOW.isoformat(), "waiting": waiting}
    reports = {"one": [problem_store.of_report(row)]}
    problem_store.reported(tmp_path, loaded, reports, NOW)
    problem_store.show_by(tmp_path, loaded, NOW)
    [found] = problem_store.open_problems(tmp_path)
    assert (found.name, set(found.shown)) == ("tool on one", {"queue"})
    [item] = inbox.problem_items(tmp_path, "queue")
    assert item.step == ("tool on one: 1 task waits" if waiting else "tool on one: the machine lacks it")
    problem_store.reported(tmp_path, loaded, {}, NOW)
    later = {**row, "since": (NOW + timedelta(seconds=1)).isoformat()}
    problem_store.reported(tmp_path, loaded, {"one": [problem_store.of_report(later)]}, NOW + timedelta(seconds=1))
    [found] = problem_store.open_problems(tmp_path)
    assert found.since == NOW + timedelta(seconds=1)      # mended and broken again is a new problem, as on the runner
