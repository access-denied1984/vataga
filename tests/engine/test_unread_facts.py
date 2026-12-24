"""A read of the facts that fails is counted like a step that raised (ADR 0021, decision 8)."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import serve
from vataga.dispatch.application import failures
from vataga.engine import inbox, problems, refs, run, settings
from vataga.engine.decisions import Ask
from vataga.engine.journal import Journal, ReadOnly
from vataga.engine.daemon import Daemon
from vataga.engine.writes import gate
from vataga.intake.adapters.store import FactStore
from vataga.intake.domain.cache import Key, NeedsFacts
from tests.engine.test_daemon import REPOSITORY
from tests.engine.test_failure_ask import documented
from tests.product.world import build


class Unanswered(Exception):
    """A transient error of the code host."""
    reason, write = "transient", False


class Refused(Exception):
    rate_limited_until = 100.0


class LoggedOut(Exception):
    """A refused login of the code host."""
    reason, write = "login", False


def world_of(tmp_path, monkeypatch, error):
    """An engine whose tracker raises `error` for the task while `broken` is not empty."""
    _world, engine = build(tmp_path)
    answered, broken = engine.tracker.task, [error]

    def task(number):
        if broken:
            raise broken[0]
        return answered(number)
    monkeypatch.setattr(engine.tracker, "task", task)
    return engine, run.refs.of_name(engine.loaded, engine.repository, "1"), broken


def entries_of(engine):
    return Journal(engine.repository, "1", engine.state).read()


def test_the_third_failed_read_holds_the_task_and_a_good_read_after_an_hour_ends_it(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    outcomes = [run.step(engine, ref) for _ in range(4)]
    assert [outcome.decision.step for outcome in outcomes] == ["facts cannot be read"] * 2 + ["wait for repair"] * 2
    entries = entries_of(engine)
    assert sum(entry.get("error") == "facts" for entry in entries) == 3 and sum("repair" in entry for entry in entries) == 1

    broken.clear()
    start = engine.now()
    engine.now = lambda: start + timedelta(hours=2)
    run.step(engine, ref)
    entries = entries_of(engine)
    assert sum(entry.get("read") == "facts" for entry in entries) == 1 and not failures.unread(entries)
    assert any(entry.get("step") == "take task" for entry in entries), entries


@pytest.mark.parametrize("error", [Unanswered("502"), Refused("slow down"), LoggedOut("401")])
def test_a_failure_of_a_service_is_not_counted(tmp_path, monkeypatch, error):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, error)
    with pytest.raises(type(error)):
        run.step(engine, ref)
    assert not any("error" in entry for entry in entries_of(engine))


def test_reads_that_work_leave_no_entry(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    broken.clear()
    run.step(engine, ref)
    assert not any("read" in entry for entry in entries_of(engine))


def test_a_replica_journal_is_not_written_and_the_error_of_the_read_is_kept(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    replica = ReadOnly(engine.repository, "1", engine.state)
    with pytest.raises(LookupError):
        run.read_counted(engine, ref, replica, [])
    assert replica.read() == []


def giving(engine, ref, monkeypatch, holder=None, dropped=None):
    """A core of stubbed collaborators whose pass could not read what the task of `ref` waits for; `holder`: the machine with its lease."""
    monkeypatch.setattr(serve.events, "record_event", lambda *args: None)
    lease = SimpleNamespace(executor=SimpleNamespace(machine=holder)) if holder else None
    intake = SimpleNamespace(unread=[(ref.text(), object(), LookupError("404"))],
                             store=SimpleNamespace(drop_wanted=lambda key, reference: ([] if dropped is None else dropped).append(reference)))
    return SimpleNamespace(intake=intake, pulled={ref.repository}, engine=lambda repository: engine, state=engine.state,
                           store=SimpleNamespace(lease=lambda reference: lease), machine="alpha")


def test_the_failed_read_the_core_gives_to_a_task_not_begun_leaves_the_workflow_first(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    dropped = []
    core = giving(engine, ref, monkeypatch, dropped=dropped)
    serve.Core.give_unread(core, 0.0)
    entries = entries_of(engine)
    assert refs.recorded(entries) == ref.workflow and failures.unread(entries), entries
    assert len(dropped) == 1


def test_a_hub_writes_no_failed_read_of_a_task_another_machine_holds(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    core = giving(engine, ref, monkeypatch, holder="beta")
    serve.Core.give_unread(core, 0.0)
    assert entries_of(engine) == []


def polling(error, woken=None):
    """A daemon of stubbed collaborators that polls tasks 1 and 2: the read of task 1 raises `error`."""
    d = object.__new__(Daemon)
    d.known = {f"{REPOSITORY}#{number}": SimpleNamespace(repository=REPOSITORY, ref=number, ended=False, read_at=0.0, confirmed_at=0.0, facts=None,
                                                         held=False, quiet=False, rested=False, retry=False, retry_at=None) for number in (1, 2)}
    d.looks, d.busy, d.flying, d.woken = None, set(), set(), {f"{REPOSITORY}#1": woken} if woken else {}
    d.clock, d.value, d.log = lambda: 1000.0, lambda name: 60, lambda text: None
    d.journal = lambda engine, ref: SimpleNamespace(read=lambda: [])
    d.waits_in_tree = lambda repository, engine, known: False
    d.retried = []
    d.retry_later = d.retried.append

    def changed(engine, known):
        if known.ref == 1:
            raise error
        return True
    d.changed = changed
    return d


def test_the_poll_retries_a_task_that_cannot_be_read_and_goes_on_to_the_next():
    d = polling(LookupError("404"), woken="changed on the host")
    d.read_known(REPOSITORY, None, {}, set())
    first = d.known[f"{REPOSITORY}#1"]
    assert d.retried == [first] and first.read_at == 1000.0
    assert d.woken == {f"{REPOSITORY}#2": "changed on the host"}


def test_a_failed_read_of_the_poll_keeps_the_owners_answer_woken():
    d = polling(LookupError("404"))
    known = d.known[f"{REPOSITORY}#1"]
    d.woken[f"{REPOSITORY}#1"] = "inbox answer"
    d.read_failed(f"{REPOSITORY}#1", known, LookupError("404"))
    assert d.woken == {f"{REPOSITORY}#1": "inbox answer"} and d.retried == [known]


@pytest.mark.parametrize("error", [gate.WriteHeld("held", ()), gate.WriteRefused("refused")])
def test_the_poll_does_not_take_a_write_gate_exception_for_a_failed_read(error):
    d = polling(error)
    with pytest.raises(type(error)):
        d.read_known(REPOSITORY, None, {}, set())
    assert not d.retried


@pytest.mark.parametrize("error", [gate.WriteHeld("held", ()), gate.WriteRefused("refused")])
def test_write_gate_exceptions_are_not_recorded_as_failed_reads(tmp_path, monkeypatch, error):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, error)
    journal = Journal(engine.repository, ref.name(), engine.state)
    monkeypatch.setattr(run, "read", lambda *args: (_ for _ in ()).throw(error))
    with pytest.raises(type(error)):
        run.read_counted(engine, ref, journal, [])
    assert not any(entry.get("error") == "facts" for entry in journal.read())


def test_the_poll_wakes_a_task_with_a_failed_read_that_waits_with_no_due_time(monkeypatch):
    d = polling(LookupError("404"))
    monkeypatch.setattr("vataga.engine.daemon.failed_steps.unread", lambda entries: True)
    waiting, due = d.known[f"{REPOSITORY}#1"], d.known[f"{REPOSITORY}#2"]
    waiting.retry = due.retry = True      # `waiting`: a busy lock, which `try_again` never wakes
    due.retry_at = 2000.0
    d.read_known(REPOSITORY, None, {}, set())
    assert d.woken == {f"{REPOSITORY}#1": "facts not read"}


def behind_a_cache(engine):
    """`engine` as the core steps it: a step that has a cache to wrap its ports with (the ports stay the in-memory ones)."""
    return replace(engine, intake=SimpleNamespace(wrap=lambda engine, ref: replace(engine, intake=None)))


def pass_fails(engine, ref):
    """What `give_unread` does with a failed read of the core's pass: the entry, then the task is stepped."""
    run.record_unread(engine, ref, Journal(engine.repository, ref.name(), engine.state), LookupError("404"))
    return run.step(behind_a_cache(engine), ref)


def waits_for_a_later_read(ctx):
    raise NeedsFacts("tracker", [Key("tracker", "task", (7,))])


def test_a_read_after_the_facts_that_the_pass_cannot_make_holds_the_task_on_the_third_failure(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    broken.clear()      # the facts are read; the step needs one thing more
    monkeypatch.setattr(run, "advance", waits_for_a_later_read)
    run.step(behind_a_cache(engine), ref)
    outcomes = [pass_fails(engine, ref) for _ in range(3)]
    assert outcomes[-1].decision.step == "wait for repair", [outcome.decision.step for outcome in outcomes]
    assert not any("read" in entry for entry in entries_of(engine))


@pytest.mark.parametrize("failed_reads", [1, 3])
def test_the_core_ends_the_count_at_the_first_step_that_gets_past_its_reads(tmp_path, monkeypatch, failed_reads):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    broken.clear()
    advance = run.advance
    monkeypatch.setattr(run, "advance", waits_for_a_later_read)
    for _ in range(failed_reads):
        pass_fails(engine, ref)
    monkeypatch.setattr(run, "advance", advance)
    start = engine.now()
    engine.now = lambda: start + timedelta(hours=2)      # the wait for repair is over
    for _ in range(2):
        outcome = run.step(behind_a_cache(engine), ref)
        assert getattr(outcome.decision, "step", None) != "wait for repair"
    entries = entries_of(engine)
    assert sum(entry.get("read") == "facts" for entry in entries) == 1 and not failures.unread(entries), entries


def test_a_step_that_raises_after_its_reads_ends_the_count_too(tmp_path, monkeypatch):
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    broken.clear()

    def raises(ctx):
        raise RuntimeError("push failed")
    monkeypatch.setattr(run, "advance", raises)
    with pytest.raises(RuntimeError):
        pass_fails(engine, ref)
    assert not failures.unread(entries_of(engine))


def test_the_failed_read_of_one_repository_leaves_the_row_of_another_that_waits_for_the_key(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    store, key = FactStore(tmp_path / "core.db"), Key("host", "pr", (1,))
    for reference in (ref.text(), "o/b#1"):
        store.add_wanted(key, reference, 1000.0)
    core = giving(engine, ref, monkeypatch)
    core.intake = SimpleNamespace(unread=[(ref.text(), key, LookupError("404"))], store=store)
    serve.Core.give_unread(core, 0.0)
    assert store.wanted() == [(key, "o/b#1")]
    store.close()


def test_a_wanted_row_of_a_workflow_gone_from_the_settings_does_not_end_the_cores_loop(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    core = giving(engine, ref, monkeypatch)
    core.intake.unread.insert(0, (f"{ref.repository}#gone:1", object(), LookupError("404")))
    core.log = lambda text: None
    serve.Core.give_unread(core, 0.0)
    assert failures.unread(entries_of(engine))      # the next failed read is still given


def asked_world(tmp_path, monkeypatch):
    """`world_of` for a repository that leads the failure interrupt to an ask, as docs/engine-settings.md shows it."""
    engine, ref, broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    engine.loaded = settings.load(engine.repository, tmp_path / "machine.toml", documented(), shipped=shipped.DIR)
    return engine, ref, broken


def test_a_task_whose_facts_cannot_be_read_is_asked_about_where_the_interrupt_leads_to_an_ask(tmp_path, monkeypatch):
    engine, ref, _broken = asked_world(tmp_path, monkeypatch)
    outcomes = [run.step(engine, ref) for _ in range(6)]
    assert [type(outcome.decision) for outcome in outcomes[2:]] == [Ask] * 4
    entries = entries_of(engine)
    [asked] = [entry for entry in entries if "asked" in entry]
    assert asked["asked"] == "step failed" and asked["holds"]
    # one read after the question says the answering role cannot be given the task; then it is the owner's and nothing is read again
    assert sum(entry.get("error") == "facts" for entry in entries) == 4


def test_the_owner_s_retry_of_that_question_reads_the_facts_again(tmp_path, monkeypatch):
    engine, ref, broken = asked_world(tmp_path, monkeypatch)
    for _ in range(5):
        run.step(engine, ref)
    broken.clear()
    inbox.apply_answer(engine, inbox.sole_qid(ref.text(), entries_of(engine)), {"option": "retry", "text": None})
    run.step(engine, ref)
    entries = entries_of(engine)
    assert any(entry.get("step") == "take task" for entry in entries), entries


def test_the_failed_reads_the_core_gave_lead_to_the_question_before_the_step_reads(tmp_path, monkeypatch):
    engine, ref, _broken = asked_world(tmp_path, monkeypatch)
    journal = Journal(engine.repository, "1", engine.state)
    for _ in range(3):
        run.record_unread(engine, ref, journal, LookupError("404"))

    def lacking(*_args):
        raise NeedsFacts("github", [])              # behind a cache the step has no error of its own: the pass made the reads
    monkeypatch.setattr(run, "read", lacking)

    assert isinstance(run.step(engine, ref).decision, Ask)
    assert [entry["asked"] for entry in entries_of(engine) if "asked" in entry] == ["step failed"]


def test_a_step_that_could_not_read_the_facts_is_no_answer_of_a_service_and_its_task_waits_for_none(tmp_path, monkeypatch):
    engine, ref, _broken = world_of(tmp_path, monkeypatch, LookupError("404"))
    moment = engine.now()
    for waiting in (ref.text(), f"{ref.repository}#2"):
        problems.wait(engine.state, "service:github", "service", "github", "does not answer", waiting, moment, 0)

    for _ in range(3):      # the third failed read holds the task
        problems.stepped(engine, None, ref.text(), run.step(engine, ref), moment)
        [found] = problems.open_problems(engine.state)
        assert found.waiting == (f"{ref.repository}#2",) and found.answered_at is None
