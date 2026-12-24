"""Journal 0 keeps the waits a finding of a repair was entered for, and each reader changes only those of the repositories it looked at."""
from types import SimpleNamespace

import pytest

from vataga.engine import daemon, findings

A, B = "acme/a", "acme/b"
SERVED = {A, B}
KEY = "OSError:run.push"


@pytest.fixture
def target(tmp_path):
    return SimpleNamespace(repository="acme/engine", state=tmp_path)


@pytest.fixture
def entered(monkeypatch):
    found = []
    monkeypatch.setattr(findings, "enter", lambda engine, finding, **given: found.append(given["repair"]))
    return found


def look(target, repository, *waits):
    """A reader that looked at `repository` alone found `waits` there."""
    findings.enter_repair(target, KEY, "vataga/engine/run.py:7", None, list(waits), {repository}, SERVED)


def test_readers_with_disjoint_views_enter_one_finding(target, entered):
    look(target, A, "acme/a#1@0")
    look(target, B, "acme/b#2@0")
    look(target, A, "acme/a#1@0")

    assert entered == [KEY]


def test_readers_with_overlapping_views_enter_one_finding(target, entered):
    findings.enter_repair(target, KEY, "vataga/engine/run.py:7", None, ["acme/a#1@0", "acme/b#2@0"], SERVED, SERVED)
    look(target, B, "acme/b#2@0")
    look(target, A, "acme/a#1@0")

    assert entered == [KEY]


def test_the_finding_is_entered_again_once_the_waits_ended_in_every_view(target, entered):
    look(target, A, "acme/a#1@0")
    look(target, B, "acme/b#2@0")
    for repository in (A, B):       # a reader with no wait left for the cause still ends its own
        daemon.RepairProblems().enter(target, {repository}, SERVED, print)

    look(target, A, "acme/a#1@5")

    assert entered == [KEY, KEY]


def test_a_repository_that_left_the_reader_is_read_again_before_its_waits_are_judged(tmp_path, monkeypatch):
    """The core may have changed its waits meanwhile: what the reader remembers of it must not end a recorded one."""
    read = []
    monkeypatch.setattr(daemon.run, "journals_of", lambda engine: read.append(engine.repository) or [])
    monkeypatch.setattr(daemon, "retire_repair_notices", lambda *given: False)
    monkeypatch.setattr(daemon.problems, "repairs_held", lambda *given: False)
    repairs, engine = daemon.RepairProblems(), SimpleNamespace(repository=A, state=tmp_path)

    for engines in ({A: engine}, {}, {A: engine}):
        repairs.sync(engines, SERVED, [], tmp_path, "daemon", None)

    assert read == [A, A]
