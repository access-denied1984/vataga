"""What the daemon and the core supply to the facts of a failed step (ADR 0021, `Facts`): the commit of the code they run, and the time."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.dispatch.unstarted_core import Inline
from tests.engine import test_run as base
from vataga.dispatch.adapters import serve
from vataga.engine import daemon, run
from vataga.engine.fact_registry import FACTS

CHECKOUT = SimpleNamespace(head=lambda: "c1", folder=None)
REFERENCE = base.TASK.text()


class Broken(Exception):
    failed_step = ("worker", "")


def under_daemon(machine, state, connect):
    """A step of the task raises under a daemon; returns the engine the daemon made."""
    found = daemon.Daemon(machine, state=state, connect=connect, checkout=CHECKOUT, pool=Inline(), log=lambda text: None)
    found.known[REFERENCE] = daemon.Known(base.TASK)
    found.failed(REFERENCE, Broken("boom"))
    return found.engine(base.REPOSITORY)


def under_core(machine, state, connect):
    """The same under a core."""
    found = serve.Core(machine, state=state, connect=connect, checkout=CHECKOUT, pool=Inline(), log=lambda text: None)
    engine = found.engine(base.REPOSITORY)
    flight = SimpleNamespace(lease=SimpleNamespace(reference=REFERENCE), ref=base.TASK, engine=engine)
    found.failed(flight, Broken("boom"), 0.0)
    return engine


@pytest.mark.parametrize("serving", [under_daemon, under_core], ids=["daemon", "core"])
def test_a_condition_reads_the_commit_and_the_age_of_a_step_that_raised(tmp_path, monkeypatch, serving):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{base.REPOSITORY}]\nengine = "new"\ntracker = "github:acme/demo"\n')
    _, _, fake = base.build(tmp_path)
    engine = serving(machine, fake.state, lambda loaded, repository: fake)
    entries = base.journal(tmp_path).read()
    [error] = [entry for entry in entries if "error" in entry]
    replay = SimpleNamespace(entries=entries, scheme=run.workflow_of(engine, base.TASK).scheme)

    def read(later):
        """`(failed_on, engine_commit, failure_age)` of the facts read `later` seconds after the failure."""
        engine.now = lambda: datetime.fromisoformat(error["at"]) + timedelta(seconds=later)
        facts = run.read(engine, base.TASK, entries)
        return FACTS["failed_on"].read(replay), FACTS["engine_commit"].read(facts), FACTS["failure_age"].read(replay, facts=facts)

    assert read(0) == ("c1", "c1", 0)
    assert read(120) == ("c1", "c1", 120)
