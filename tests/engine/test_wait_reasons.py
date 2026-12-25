"""A `wait` node with `why` or `why_from`: its waiting entry, the reason on the row of the queue and, with `notice`, the notice in journal 0.
The wait here holds task 13 until it has the label `go`, and gives its labels as the reasons."""
import pytest

from tests.product import core_driver
from tests.product.steps.workflow_steps import serve
from tests.product.world import REPOSITORY
from vataga import shipped
from vataga.engine import application, run, settings
from vataga.engine.journal import Journal

TASK = f"{REPOSITORY}#13"
GATE = '''
[workflows.task]
start = "gate"
[workflows.task.nodes.gate]
kind = "wait"
until = "'go' in labels"
why = "not marked to go"
why_from = "labels"
interruptible = true
next = "{start}"
'''


def held(folder, notice):
    """A scene whose task 13 stands at the gate, labelled `red`."""
    start = settings.load(None, shipped=shipped.DIR).scheme(REPOSITORY, "task").start
    scene = serve(folder, extra=GATE.format(start=start) + ("notice = true\n" if notice else ""))
    scene.world.states[13], scene.world.queued = "open", [13]
    scene.world.task_labels[13] = ("red",)
    scene.daemon.poll()
    step(scene)
    return scene


@pytest.fixture(autouse=True)
def _closed():
    yield
    core_driver.close_all()


def step(scene):
    scene.daemon.tick()      # what the core already flies is taken in first
    outcome = scene.daemon.step_once(TASK)
    scene.daemon.tick()
    return outcome


def journal(scene):
    return Journal(REPOSITORY, "13", scene.folder / "state").read()


def inbox(scene):
    return [item for item in application.list_inbox(scene) if "#13" in str(item)]


def row(scene):
    found, = [one for one in application.list_tasks(scene) if one["number"] == 13]
    return found


def test_a_wait_with_a_notice_is_in_the_inbox_until_the_task_goes_on(tmp_path):
    scene = held(tmp_path, notice=True)
    item, = inbox(scene)
    assert "not marked to go: red" in str(item) and item["options"] == ["seen"]
    step(scene)
    assert [e["reason"] for e in journal(scene) if "waiting" in e] == ["not marked to go: red"]
    scene.world.task_labels[13] = ("red", "blue")
    step(scene)
    item, = inbox(scene)
    assert "not marked to go: red; blue" in str(item)
    scene.world.task_labels[13] = ("go",)
    step(scene)
    assert any("started" in e for e in journal(scene))
    assert inbox(scene) == []
    assert "not marked" not in str(row(scene))


def test_a_wait_without_one_is_told_in_the_queue_only(tmp_path):
    scene = held(tmp_path, notice=False)
    assert row(scene)["step"] == "waits: gate: not marked to go: red"
    assert inbox(scene) == []


def test_seen_puts_the_notice_away_until_the_reasons_change(tmp_path):
    scene = held(tmp_path, notice=True)
    item, = inbox(scene)
    application.answer_option(scene, item["qid"], "seen", None)
    step(scene)
    assert inbox(scene) == []
    scene.world.task_labels[13] = ("blue",)
    step(scene)
    item, = inbox(scene)
    assert "not marked to go: blue" in str(item)


def test_the_same_reasons_after_the_task_left_the_wait_are_told_again(tmp_path):
    scene = held(tmp_path, notice=True)
    application.answer_option(scene, inbox(scene)[0]["qid"], "seen", None)
    reasons = journal(scene)
    Journal(REPOSITORY, "13", scene.folder / "state").append({"waiting": "gate", "gone": True, "source": "engine"})
    Journal(REPOSITORY, "13", scene.folder / "state").append(next(e for e in reasons if "reasons" in e))
    scene.daemon.tick()
    assert len(inbox(scene)) == 1


def test_the_notice_closes_when_the_task_is_stopped(tmp_path):
    scene = held(tmp_path, notice=True)
    Journal(REPOSITORY, "13", scene.folder / "state").append({"action": "stop", "source": "owner"})
    scene.daemon.tick()
    assert inbox(scene) == []


def test_the_notice_closes_when_the_task_is_closed(tmp_path):
    scene = held(tmp_path, notice=True)
    scene.world.states[13] = "closed"
    step(scene)
    assert inbox(scene) == []


@pytest.mark.parametrize("after, left", [
    ([], True),
    ([{"notice": "gate"}], True),
    ([{"waiting": "gate", "gone": True, "source": "engine"}], False),
    ([{"waiting": "worker", "waiting_for": "pool", "reason": "no model"}], True),
    ([{"started": "worker", "handle": "h"}], False),
    ([{"step": "worker", "result": "done"}], False),
    ([{"asked": "worker", "options": {}}], False),
    ([{"action": "stop"}], False),
    ([{"ended": "done"}], False),
    ([{"started": "worker", "handle": "h", "token": "b"}], True),
])
def test_the_reasons_stay_until_the_task_leaves_the_wait(after, left):
    entry = {"waiting": "gate", "reasons": ["red"], "reason": "red"}
    assert bool(run.reason_waits([entry, *after])) is left


def test_a_wait_may_give_its_text_alone(tmp_path):
    start = settings.load(None, shipped=shipped.DIR).scheme(REPOSITORY, "task").start
    scene = serve(tmp_path, extra=GATE.format(start=start).replace('why_from = "labels"\n', ""))
    scene.world.states[13], scene.world.queued = "open", [13]
    scene.daemon.poll()
    step(scene)
    assert row(scene)["step"] == "waits: gate: not marked to go"
    step(scene)
    assert len([e for e in journal(scene) if "waiting" in e]) == 1


@pytest.mark.parametrize("table, problem", [
    ('why_from = "nothing"', "no fact"),
    ('why_from = "closed"', "no fact"),
])
def test_why_from_names_a_text_fact(tmp_path, table, problem):
    text = GATE.format(start=settings.load(None, shipped=shipped.DIR).scheme(REPOSITORY, "task").start).replace('why_from = "labels"', table)
    with pytest.raises(settings.SettingsError, match=problem):
        serve(tmp_path, extra=text)


def test_only_a_wait_has_a_notice(tmp_path):
    with pytest.raises(settings.SettingsError, match="only a wait"):
        serve(tmp_path, extra=f'[workflows.task.nodes.worker]\nnotice = true\n')


def test_the_end_of_a_wait_is_no_line_of_the_history_a_role_is_told(tmp_path):
    scene = held(tmp_path, notice=False)
    scene.world.task_labels[13] = ("go",)
    step(scene)
    entries = journal(scene)
    assert any(e.get("gone") for e in entries)
    assert not any(run.kept_line(e) for e in entries if "waiting" in e)
