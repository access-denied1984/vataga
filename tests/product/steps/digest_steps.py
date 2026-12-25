"""Steps of `product/inbox/digest.feature`: the shipped workflow `finding` files the tasks over the fake world, and the daemon tells the owner's phone at
a time the steps set. `scene` comes from conftest."""
from datetime import datetime

from pytest_bdd import given, parsers, then, when

from vataga.engine import findings, run
from vataga.engine.decisions import Ask, End, Wait
from tests.product.steps.workflow_steps import REFERENCE, serve, settings_of
from tests.product.world import REF1, REPOSITORY, RERUN, bug, bug_tests_fail

SETTINGS = '[repository_defaults]\nworkflows = ["task", "finding"]\n[repository_defaults.cards]\nconfirm = "none"\n[telegram]\nvia = "none"\n'
TRIAGE = {"cause": "c", "reproduction": "r", "reason": "it is broken", "tasks": [{"title": "fix it", "body": "b", "test": bug(1)}]}
VERDICTS = {("orchestrator", "finding"): ("investigate", {"outcome": "standalone", "reason": "no epic"}),
            ("triage", "finding"): ("confirmed", TRIAGE),
            ("worker", 1): ("ask_owner", {"question": "Who pays for the key?", "kind": "money", "options": [{"id": "me", "label": "You pay"}]})}


class Phone:
    def __init__(self):
        self.messages = []

    def send(self, item, open_url):
        self.messages.append(" ".join([item["ref"], item["step"], item["title"]]))
        return [{"chat": 1, "message": len(self.messages)}]

    def taps(self, timeout):
        return []

    def close(self, qid, sent, text):
        return None


def at(hour, minute=0, day=5):
    return datetime(2026, 1, day, hour, minute)


def set_time(scene, moment):
    scene.moment = moment
    scene.ctx.daemon.now = lambda: moment
    scene.ctx.engine.now = lambda: moment.astimezone()


def world(scene):
    if scene.ctx is None:
        scene.ctx = ctx = serve(scene.tmp, dict(VERDICTS), extra=RERUN + SETTINGS)
        bug_tests_fail(ctx.world)
        scene.phone = ctx.daemon.notifier = Phone()
        scene.filed, scene.later = [], []
        set_time(scene, at(10))
    return scene.ctx


def change_settings(scene, keys):
    """`keys` of `[telegram]` added to the settings; a change there makes the daemon connect a notifier again, so the phone is handed in anew."""
    ctx = world(scene)
    settings_of(ctx, keys)
    ctx.daemon.notifier, ctx.daemon.tapped = scene.phone, False
    ctx.engine.now = lambda: scene.moment.astimezone()


def notify(scene, moment=None):
    ctx = world(scene)
    if moment is not None:
        set_time(scene, moment)
    ctx.daemon.connect_notifier()
    ctx.daemon.notify_owner()


def step_until_it_rests(engine, ref):
    for _ in range(30):
        decision = run.step(engine, ref).decision
        if isinstance(decision, (End, Ask, Wait)):
            return decision
    raise AssertionError(f"{ref.text()} did not rest")


def file_tasks(scene, count):
    ctx = world(scene)
    for _ in range(count):
        number = len(scene.filed)
        ref, _new = findings.enter(ctx.engine, findings.make(f"vataga/engine/run.py:{100 + number}", f"defect {number}", "why"), task=None)
        assert step_until_it_rests(ctx.engine, ref) == End("done")
        scene.filed.append(ref.name())
        ctx.daemon.inbox_changed = True         # what the watcher of the journals does


def naming(scene, message):
    return [name for name in scene.filed if name in message]


@given(parsers.parse("the tasks of {count:d} findings were filed today"))
def _filed_today(scene, count):
    file_tasks(scene, count)
    notify(scene)


@given(parsers.parse('the digest is sent at "{first}" and "{second}"'))
def _times(scene, first, second):
    change_settings(scene, f'digest_at = ["{first}", "{second}"]\n')


@given("the tasks of a finding were filed at 08:00 and those of another at 12:00")
def _filed_twice(scene):
    world(scene)
    for hour in (8, 12):
        set_time(scene, at(hour))
        file_tasks(scene, 1)


@given("the settings put nothing into the digest")
def _nothing(scene):
    change_settings(scene, "digest = []\n")


@given('the worker of task 1 asks a question of the kind "money"')
def _asks(scene):
    assert isinstance(step_until_it_rests(world(scene).engine, REF1), Ask)


@when("the time of the digest comes")
def _digest_time(scene):
    notify(scene, at(9, day=6))


@when("the owner is notified")
def _notified(scene):
    world(scene).daemon.inbox_changed = True
    notify(scene)


@when("the day ends")
def _day_ends(scene):
    for moment in (at(9), at(18), at(23, 59)):
        notify(scene, moment)


@when(parsers.parse("the tasks of {count:d} findings are filed"))
def _are_filed(scene, count):
    file_tasks(scene, count)
    notify(scene)


@then(parsers.parse("the owner's phone got 1 message, and it names the {count:d} findings"))
def _one_naming(scene, count):
    [message] = scene.phone.messages
    assert len(naming(scene, message)) == count, message


@then("the owner's phone got that question before the digest")
def _question_first(scene):
    assert scene.moment == at(10) and [REFERENCE in message for message in scene.phone.messages] == [True], scene.phone.messages


@then(parsers.parse("the owner's phone got {count:d} messages, and each names one finding"))
def _each_one(scene, count):
    assert [len(naming(scene, message)) for message in scene.phone.messages] == [1] * count, scene.phone.messages


@then(parsers.parse("the owner's phone got {count:d} messages before the time of the digest"))
def _at_once(scene, count):
    assert scene.moment == at(10) and len(scene.phone.messages) == count, scene.phone.messages


@then("the owner's phone got no message")
def _none(scene):
    assert scene.phone.messages == []
