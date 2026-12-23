"""Steps of the examples of `product/findings/looked-into.feature` about a finding nothing looks into: what journal 0 records, the notice of the inbox,
the owner's phone and the notices of the daemon beside it. The world is the plan's (`rules_steps`); the roles are scripted by `finding_steps`."""
import re
from datetime import datetime

from pytest_bdd import given, parsers, then, when

from tests.product.steps.finding_steps import say
from tests.product.steps.rules_steps import plan_of, world_of
from tests.product.steps.workflow_steps import settings_of
from tests.product.world import REPOSITORY
from vataga.engine import api_json, application, daemon, findings, inbox, notify
from vataga.engine.journal import NOTICES, Journal

NOTICE = findings.NOT_LOOKED_INTO


def notices_journal(scene):
    ctx = world_of(scene)
    return Journal(REPOSITORY, NOTICES, ctx.folder / "state")


def quoted(text):
    return re.findall(r'"([^"]*)"', text)


@given('the repository runs only the workflow "task"')
def _only_task(scene):
    plan_of(scene).runs = ["task"]


@given(parsers.parse("the repository's findings.notice_lines is {lines:d}"))
def _notice_lines(scene, lines):
    plan_of(scene).repo.append(f"findings.notice_lines = {lines}")


@given(parsers.parse('the repository\'s findings.not_looked_into is "{value}"'))
def _not_looked_into(scene, value):
    plan_of(scene).repo.append(f'findings.not_looked_into = "{value}"')


@given(parsers.parse('the finding "{location}" was not looked into and the owner has answered "seen" to its notice'))
def _seen(scene, location):
    engine = world_of(scene).engine
    findings.record_not_entered(engine, [findings.NotEntered(location, f"seen at {location}", "it looks wrong", "the repository runs no workflow for findings")],
                                "worker", f"{REPOSITORY}#1")
    entries = notices_journal(scene).read()
    inbox.answer_qid(engine, f"{REPOSITORY}#{NOTICES}@{inbox.open_ask_index(entries, NOTICE)}", "seen")
    assert inbox.open_ask_of(notices_journal(scene).read(), NOTICE) is None


@given("journal 0 of the repository holds an open notice that nothing has started")
def _idle_open(scene):
    notices_journal(scene).append({"asked": f"{daemon.IDLE}: nothing has started for 600 seconds", "token": daemon.IDLE_TOKEN, "options": {}, "head": None,
                                   "reason": "a slot is free and a task could start", "source": "daemon"})


@given("the journal of task 1 holds an open question of a guard with its token")
def _guard_open(scene):
    ctx = world_of(scene)
    ctx.engine.tracker.w.queued = [1]       # task 1 is in the queue: without its question the daemon would start its worker
    Journal(REPOSITORY, 1, ctx.folder / "state").append({"asked": "worker: forbidden word", "token": "guard", "options": {}, "head": "h1",
                                                         "reason": "a word the rules forbid", "source": "guard"})
    ctx.daemon.poll()


@when("the daemon checks that nothing has started")
def _check_idle(scene):
    ctx = world_of(scene)
    idle, value = ctx.daemon, ctx.daemon.value      # a slot is free and a task could start, but none has started for long
    idle.value = lambda key: 60 if key == "daemon.idle_notice" else value(key)
    idle.may_start = lambda repository: True
    idle.free_for = lambda repository: 1
    idle.could_start = lambda repository, engine: True
    idle.moved_to = idle.update_asked = idle.paused_until = None
    idle.started[REPOSITORY] = 0.0
    idle.watch_idle(1000.0)


class Phone:
    """A notifier that keeps what it was asked to send."""

    def __init__(self):
        self.sent = []

    def send(self, item, open_url):
        self.sent.append(item)
        return [{"chat": 1, "message": len(self.sent)}]

    def close(self, qid, messages, text):
        pass


@when("the daemon tells the owner's phone")
def _tell(scene):
    ctx = world_of(scene)
    if getattr(scene, "phone", None) is None:
        settings_of(ctx, '[telegram]\nvia = "none"\n')
        scene.phone, scene.sent = Phone(), notify.Sent(ctx.folder / "state")
    items = api_json.items(ctx.folder / "state", ctx.daemon.engines().get, ctx.daemon.facts().get, ctx.loaded)
    notify.run(ctx.loaded, scene.phone, scene.sent, items, datetime(2026, 12, 1, 12, 0), lambda text: None, lambda qid: True)


def notice_rows(scene, text=NOTICE):
    return [row for row in scene.items if row["kind"] == "notice" and row["ref"] == f"{REPOSITORY}#{NOTICES}" and row["step"].startswith(text)]


def the_notice(scene):
    rows = notice_rows(scene)
    assert len(rows) == 1, [row["step"] for row in scene.items]
    return rows[0]


@then(parsers.parse('the inbox holds one notice "findings not looked into" of the repository'))
def _one_notice(scene):
    the_notice(scene)


@then(parsers.parse('the inbox holds no notice "findings not looked into"'))
def _no_notice(scene):
    assert notice_rows(scene) == []


@then(parsers.re(r"its output says that (?P<count>\d+) findings? (?:was|were) not looked into"))
def _says(scene, count):
    first = the_notice(scene)["output"].splitlines()[0]
    assert re.match(rf"{count} findings? of {REPOSITORY} (was|were) not looked into:", first), first


@then(parsers.re(r"its output names (?P<names>.+)"))
def _names(scene, names):
    output = the_notice(scene)["output"]
    wanted, _, unwanted = names.partition(" and not ")
    for name in quoted(wanted):
        assert name in output, (name, output)
    for name in quoted(unwanted):
        assert name not in output, (name, output)


@then("no finding was entered")
def _none_entered(scene):
    assert findings.of_command(world_of(scene).engine, "finding", "") == []


@then(parsers.parse('journal 0 of the repository records the finding "{location}" as not looked into'))
def _records(scene, location):
    records = [entry for entry in notices_journal(scene).read() if "not_looked_into" in entry]
    assert [entry["not_looked_into"]["location"] for entry in records] == [location]


@then('the inbox holds the notice that nothing has started and the notice "findings not looked into"')
def _both(scene):
    assert len(notice_rows(scene, daemon.IDLE)) == 1
    the_notice(scene)


@then("journal 0 of the repository holds one notice that nothing has started, still open")
def _idle_still_open(scene):
    entries = notices_journal(scene).read()
    asked = [entry for entry in entries if "asked" in entry and entry.get("token") == daemon.IDLE_TOKEN]
    assert len(asked) == 1
    assert inbox.open_ask_of(entries, daemon.IDLE_TOKEN) == asked[0]


@then("task 1 was not stepped")
def _not_stepped(scene):
    ctx = world_of(scene)
    for step in list(ctx.daemon.busy.values()):      # a step the tick started runs in the pool: its effect is there once it returns
        step.result(timeout=5)
    assert ctx.engine.agent.runs("worker", 1) == 0
    assert not [entry for entry in Journal(REPOSITORY, 1, ctx.folder / "state").read() if "step" in entry or "started" in entry]


@then("the owner's phone got one message about findings not looked into")
def _phone(scene):
    assert [item["step"] for item in scene.phone.sent if item["step"] == NOTICE] == [NOTICE]
