"""The open tasks of a repair join the order the queue is read in (ADR 0022): which they are, and what the core's read makes of them."""
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import serve
from vataga.engine import findings, run, settings, take
from vataga.engine.journal import Journal
from vataga.engine.ports import Task
from tests.engine.test_run_split import Tracker as SplitTracker, ctx_for, tasks as parts

ENGINE = "acme/engine"


def engine_of(tmp_path, queue='take = "order"', repairs=f'repository = "{ENGINE}"'):
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(f'[repositories."{ENGINE}"]\nengine = "new"\ntracker = "fake:e"\nbase = "main"\n'
                                          f"[queue]\n{queue}\n[repairs]\n{repairs}\n")
    loaded = settings.load(ENGINE, machine, shipped=shipped.DIR)
    return SimpleNamespace(loaded=loaded, repository=ENGINE, state=tmp_path / "state", tracker=Tracker())


class Tracker:
    """Task 10 is open, task 11 is closed; the queue status holds no card."""

    def task(self, number):
        return Task(number, f"task {number}", "closed" if number == 11 else "open", "later", "u", "body")

    def queue(self):
        return []

    def blockers(self, number):
        return []

    def epic_tasks(self, number):
        return []


def filed(engine, name, numbers, **record):
    journal = Journal(ENGINE, name, engine.state)
    journal.append({"finding": {"location": "a.py:1"}, "source": "engine", **record})
    journal.append({"step": "add tasks", "result": "ok", "data": {"tasks": numbers}, "source": "engine"})


def test_the_tasks_of_a_finding_of_a_repair_are_named(tmp_path):
    engine = engine_of(tmp_path)
    filed(engine, "finding-a", [10, 11], repair="push")
    filed(engine, "finding-b", [12])       # a finding of anything else
    assert findings.repair_tasks(engine) == [f"{ENGINE}#10", f"{ENGINE}#11"]


@pytest.mark.parametrize("options", [
    {"queue": 'take = "status"'},
    {"repairs": f'repository = "{ENGINE}"\nqueue = "none"'},
    {"repairs": 'repository = ""'},
    {"repairs": 'repository = "acme/other"'},
])
def test_no_task_joins_where_the_settings_say_so(tmp_path, options):
    engine = engine_of(tmp_path, **options)
    filed(engine, "finding-a", [10], repair="push")
    assert findings.repair_tasks(engine) == []


def test_the_core_reads_the_open_tasks_of_a_repair_as_cards_of_the_queue(tmp_path):
    engine = engine_of(tmp_path)
    filed(engine, "finding-a", [10, 11], repair="push")
    read = serve.read_queue(engine, 0.0)
    assert [entry.task.number for entry in read.entries] == [10]


@pytest.mark.parametrize("place, taken", [("first", [100, 101, 20]), ("last", [20, 100, 101])])
def test_the_parts_of_a_split_task_of_a_repair_keep_its_place(tmp_path, place, taken):
    engine = engine_of(tmp_path, queue='take = "order"\norder = ["acme/engine#20"]',
                       repairs=f'repository = "{ENGINE}"\nqueue = "{place}"')
    filed(engine, "finding-a", [9], repair="push")
    engine.tracker = tracker = SplitTracker()
    ctx = ctx_for(tracker, parts(None, [0]))
    ctx.loaded, ctx.engine = engine.loaded, engine
    written = (tmp_path / "engine.toml").read_text()

    result = run.run_split(ctx, "split task")

    assert (result.result, tracker.closed) == ("ok", {9: "completed"})
    assert (tmp_path / "engine.toml").read_text() == written
    entries, _ = take.named(engine.loaded, ENGINE, tracker, findings.repair_tasks(engine))
    assert [entry.task.number for entry in entries] == taken
