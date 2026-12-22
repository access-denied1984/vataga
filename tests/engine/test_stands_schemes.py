"""The stand nodes of the shipped schemes: the QA region is entered through `stands up` and left through `stands down`."""
import time
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import command_node, interpret, run, scheme_check, settings, stands, tools  # noqa: F401
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.decisions import Ask, Step, Wait
from vataga.engine.ports import Epic, Facts, Task
from tests.engine import test_run
from tests.engine.cases import CHECKED, PR, e, facts
from tests.engine.test_settings import home  # noqa: F401
from tests.engine.test_stands_reconcile import context  # noqa: F401

FIXTURE = Path(__file__).parents[1] / "fixtures" / "stand" / "stand.sh"
REGION = {"qa", "qa again"}
UP = {"stands up", "stands up again"}
SHIPPED = ("task", "task local", "epic", "epic local", "epic close")
LOADED = settings.load(None, machine_text="", shipped=shipped.DIR)
LIVE = settings.SettingsLive(LOADED, "")

SCENARIOS = "## QA\n\nScenario: it works\n  Then it works\n"
PASS = ("pass", {"scenarios": [{"scenario": "it works", "steps": [{"step": "Then it works", "result": "pass", "evidence": "seen"}]}],
                 "findings": []})
FAIL = ("fail", {"scenarios": [{"scenario": "it works", "steps": [{"step": "Then it works", "result": "fail", "evidence": "seen"}]}],
                 "findings": [{"title": "t", "body": "b", "scenario": "it works", "step": "Then it works"}]})
BROKEN = ("pass", {})                       # no lists: the check answers `invalid verdict`
OTHER = ("demo", "demo#8", 0)               # another task that wants the stand


class Tracker(test_run.Tracker):
    def task(self, number):
        found = super().task(number)
        return Task(found.number, found.title, found.state, found.status, found.url, SCENARIOS, labels=("qa",))


def surfaces(tmp_path, up=None, down=None, roles='["qa"]'):
    command = lambda kind: f"env TMPDIR={tmp_path} sh {FIXTURE} {kind} {{stand}} {{slot}}"      # noqa: E731
    return (f'[stands.app]\nup = "{up or command("up")}"\ndown = "{down or command("down")}"\n'
            '[repositories.demo.live_check.surfaces.web]\nstand = "app"\n'
            f'[repositories.demo.live_check]\nroles = {roles}\n')


class Harness:
    def __init__(self, home, tmp_path, script, text=""):
        home.machine_layer(f'[skills]\nadapter = "none"\n[repositories.demo]\npath = "{tmp_path}"\n' + text)
        self.world, self.agent, self.engine = test_run.build(tmp_path, script)
        self.engine.loaded = home.load()
        self.engine.tracker = Tracker(self.world)
        self.engine.command = CommandCheck(state=tmp_path / "checks")
        self.tmp, self.woken = tmp_path, []

    def entries(self):
        return test_run.journal(self.tmp).read()

    def results(self, after="review status"):
        found = [(x["step"], x["result"]) for x in self.entries() if "result" in x and "step" in x]
        return found[[step for step, _ in found].index(after) + 1:]

    def reconcile(self):
        def journal_of(repository, ref):
            return self.entries()
        self.woken += stands.reconcile(self.engine.loaded, journal_of, run.command_runner(self.engine), time.time())

    def claims(self):
        return [(claim.ref, claim.state) for claim in stands.read(stands.folder(self.engine.loaded))]

    def other_takes(self):
        context = {"app": {"folder": str(self.tmp), "head": "x", "branch": "b", "ref": OTHER[1], "checkout": str(self.tmp), "down": ""}}
        return stands.take(stands.folder(self.engine.loaded), {"app": 1}, OTHER, context, time.time())

    def until(self, found):
        """Step (the reconcile running between steps) until `found(decision)`."""
        seen = None
        for _ in range(400):
            self.reconcile()
            seen = run.step(self.engine, test_run.TASK).decision
            if found(seen):
                self.reconcile()
                return seen
            if isinstance(seen, Wait):
                time.sleep(0.05)
        raise AssertionError(f"not reached: {seen} {self.entries()[-4:]}")

    def answer(self, node, option):
        test_run.journal(self.tmp).append({"step": node, "result": option, "head": self.world.local, "source": "owner"})

    def started(self, role):
        return sum(1 for one in self.agent.started if one["role"] == role)


def script(*qa, workers=4):
    return {"worker": [("done", {})] * workers, "reviewer": [("go", {})] * workers, "qa": list(qa)}


def waits_for(name):
    return lambda decision: isinstance(decision, Wait) and decision.step == name


def asks(name):
    return lambda decision: isinstance(decision, Ask) and decision.step == name


@pytest.fixture
def harness(home, tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "pick", lambda *args: "ok")

    def make(found, text=""):
        return Harness(home, tmp_path, found, text)
    yield make
    for slot in ("1",):
        import subprocess
        subprocess.run(["sh", str(FIXTURE), "down", "app", slot], env={"TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin"})


# ---- the graph

@pytest.mark.parametrize("workflow", sorted(LOADED.names("workflows")))
def test_scheme_check_clean(workflow):
    scheme = LOADED.scheme(None, workflow)
    assert scheme is not None
    assert [p for p in scheme_check.check(scheme, LIVE) if p.level == "error"] == []


@pytest.mark.parametrize("workflow", SHIPPED)
def test_region_edges_go_through_stands(workflow):
    scheme = LOADED.scheme(None, workflow)
    assert REGION | UP | {"stands down", "stands up: failed", "stands up: no tool"} <= set(scheme.nodes)
    for edge in scheme.edges:
        if edge.to in REGION:
            assert edge.from_ in REGION | UP, edge.id
        if edge.from_ in REGION:
            assert edge.to in REGION | {"stands down"} or (edge.to == "@owner" and edge.id == f"{edge.from_}: else"), edge.id
        if edge.to == "stands down":
            assert edge.from_ in REGION, edge.id
    assert not {i.to for i in scheme.interrupts} & REGION
    assert scheme.nodes["stands up"].args == {"role": "qa"} and scheme.nodes["stands down"].args == {"role": "qa"}
    assert scheme.nodes["stands up again"].args == {"role": "qa", "without": True}
    assert scheme.nodes["stands up"].per == scheme.nodes["stands up again"].per == scheme.nodes["qa"].per


@pytest.mark.parametrize("workflow", SHIPPED)
def test_every_shipped_scheme_names_the_ways_of_stands_up(workflow):
    scheme = LOADED.scheme(None, workflow)
    ways = {(edge.when, edge.to) for edge in scheme.edges_from("stands up")}
    assert {("passed()", "qa"), ("", "@owner"), ("result == 'no scenario'", "qa: no scenario"), ("result == 'failed'", "stands up: failed"),
            ("result == 'no tool'", "stands up: no tool")} == ways
    assert scheme.nodes["stands up: failed"].options == ("retry", "QA without it", "stop")
    assert scheme.nodes["stands up: no tool"].options == ("retry", "stop")


@pytest.mark.parametrize("workflow", ["task", "task local"])
def test_a_kind_of_the_walk_stays_the_owners_after_stands_down(workflow):
    scheme = LOADED.scheme(None, workflow)
    live = settings.SettingsLive(settings.load(None, shipped=shipped.DIR, machine_text=
                                               '[repository_defaults.questions]\nanswered_by = "orchestrator"\n'), "demo")
    base = CHECKED if workflow == "task" else CHECKED[:3] + [e("worker", "done", "h1"), e("reviewer", "go", "h1"), e("checks", "passed", "h1")]
    found = facts(task=Task(1, "a task", "open", None, labels=("qa",)), **(PR if workflow == "task" else {}))
    for kind, expected in ((None, "orchestrator"), ("money", "qa: no scenario")):
        journal = base + [e("stands up", "none", "h1", "engine"), e("qa", "no scenario", "h1", data={"kind": kind} if kind else {}),
                          e("stands down", "ok", "h1", "engine")]
        decision = interpret.decide(scheme, found, journal, live)[0]
        assert (decision.name if isinstance(decision, Step) else decision.step) == expected


# ---- the shipped task, run

def test_without_surfaces_journal_as_today(harness):
    h = harness(script(PASS))
    h.until(waits_for("owner yes on merge"))
    assert h.results() == [("stands up", "none"), ("qa", "pass"), ("stands down", "ok")]
    assert h.claims() == []


def test_fail_goes_through_stands_down_to_worker(harness, tmp_path):
    h = harness(script(FAIL, PASS), surfaces(tmp_path))
    h.until(waits_for("owner yes on merge"))
    assert h.results()[:4] == [("stands up", "ok"), ("qa", "fail"), ("stands down", "ok"), ("worker", "done")]
    assert h.results()[-3:] == [("stands up", "ok"), ("qa", "pass"), ("stands down", "ok")]
    assert h.claims() == []


@pytest.mark.parametrize("qa_result, target", [(PASS, "owner yes on merge"), (FAIL, "worker")])
def test_failed_down_preserves_qa_destination(harness, tmp_path, qa_result, target):
    h = harness(script(qa_result), surfaces(tmp_path, down="false"))
    h.until(lambda d: any(x.get("step") == "stands down" and x.get("result") == "failed" for x in h.entries())
            and ((isinstance(d, Wait) and d.step == target) or (isinstance(d, Step) and d.name == target)))
    assert h.results()[-2:] == [("qa", qa_result[0]), ("stands down", "failed")]
    assert h.claims() == [("demo#7", "dirty")]


def test_one_more_round_retakes_stand(harness, tmp_path):
    h = harness(script(FAIL, FAIL, FAIL, PASS), surfaces(tmp_path))
    h.until(lambda d: isinstance(d, Step) and d.name == "qa")
    assert h.claims() == [("demo#7", "held")] and h.other_takes() is None
    stands.add_waiter(stands.folder(h.engine.loaded), "app", "demo", OTHER[1])
    h.until(asks("qa: round limit"))
    assert h.claims() == [] and OTHER[1] in h.woken
    h.answer("qa: round limit", "one more round")
    h.until(lambda d: isinstance(d, Step) and d.name == "qa")
    assert h.claims() == [("demo#7", "held")]
    h.until(waits_for("owner yes on merge"))
    assert h.claims() == []


def test_invalid_verdict_twice_frees_stand_before_ask(harness, tmp_path):
    h = harness(script(BROKEN, BROKEN), surfaces(tmp_path))
    h.until(lambda d: isinstance(d, Step) and d.name == "qa")
    assert h.other_takes() is None
    stands.add_waiter(stands.folder(h.engine.loaded), "app", "demo", OTHER[1])
    h.until(asks("qa: invalid verdict"))
    assert h.results()[-4:] == [("stands up", "ok"), ("qa", "invalid verdict"), ("qa again", "invalid verdict"), ("stands down", "ok")]
    assert OTHER[1] in h.woken and h.other_takes() is not None


def test_failed_asks_three_options(harness, tmp_path):
    h = harness(script(PASS), surfaces(tmp_path, up="false"))
    found = h.until(asks("stands up: failed"))
    assert list(found.options) == ["retry", "QA without it", "stop"]
    assert h.started("qa") == 0 and h.claims() == []
    h.answer("stands up: failed", "stop")
    h.until(lambda d: getattr(d, "reason", None) == "stop")


def test_retry_takes_the_stand_again(harness, tmp_path):
    h = harness(script(PASS), surfaces(tmp_path, up="false"))
    h.until(asks("stands up: failed"))
    h.answer("stands up: failed", "retry")
    h.until(asks("stands up: failed"))
    assert [x for x in h.results() if x[0] == "stands up"] == [("stands up", "failed")] * 2


def test_qa_without_it_runs_qa(harness, tmp_path):
    h = harness(script(PASS), surfaces(tmp_path, up="false"))
    h.until(asks("stands up: failed"))
    h.answer("stands up: failed", "QA without it")
    h.until(waits_for("owner yes on merge"))
    assert h.results()[-3:] == [("stands up again", "ok"), ("qa", "pass"), ("stands down", "ok")]
    assert h.started("qa") == 1 and h.claims() == []


@pytest.mark.parametrize("roles", ['["qa"]', "[]"])
def test_shipped_down_node_role_bound(harness, tmp_path, roles):
    ran = tmp_path / "downs"
    h = harness(script(PASS), surfaces(tmp_path, down=f"sh -c 'echo {{stand}} >>{ran}'", roles=roles))
    h.until(waits_for("owner yes on merge"))
    assert h.claims() == []
    assert h.results()[-1] == ("stands down", "ok")
    if roles == "[]":
        assert not ran.exists() and not (tmp_path / "stand-app-1").exists()
        assert h.results()[0] == ("stands up", "none")
    else:
        assert ran.read_text() == "app\n"


# ---- a moved head: the stand of the old one is not walked

def recording(harness, tmp_path, found, up="true"):
    ran = tmp_path / "ran"
    return harness(found, surfaces(tmp_path, up=f"sh -c 'echo up {{head}} >>{ran}; {up}'",
                                   down=f"sh -c 'echo down >>{ran}'")), ran


def move_head(h, head="h9"):
    h.world.local = head
    h.world.remote = {branch: head for branch in h.world.remote}


def recorded(h, step, result):
    """Stop right after the step's result: what comes next has not started."""
    return lambda decision: [(x.get("step"), x.get("result")) for x in h.entries() if "result" in x][-1:] == [(step, result)]


@pytest.mark.parametrize("before,result", [("stands up", "ok"), ("qa", "invalid verdict")])
def test_moved_head_brings_the_stand_up_again(harness, tmp_path, before, result):
    h, ran = recording(harness, tmp_path, script(*([BROKEN] if before == "qa" else []), PASS))
    h.until(recorded(h, before, result))
    old = h.world.local
    move_head(h)
    h.until(waits_for("owner yes on merge"))
    assert ran.read_text().splitlines() == [f"up {old}", "down", "up h9", "down"]
    assert h.claims() == []


def test_moved_head_after_a_failed_stand_retakes_the_held_one(harness, tmp_path):
    ran = tmp_path / "ran"
    text = surfaces(tmp_path, up=f"sh -c 'echo up {{head}} >>{ran}'", down=f"sh -c 'echo down >>{ran}'")
    text += '[stands.bad]\nup = "false"\ndown = "true"\n[repositories.demo.live_check.surfaces.api]\nstand = "bad"\n'
    h = harness(script(PASS), text)
    h.until(asks("stands up: failed"))
    old = h.world.local
    move_head(h)
    h.answer("stands up: failed", "QA without it")     # an answer after the head moved: `stands up` runs again
    h.until(lambda d: isinstance(d, Ask) and ran.read_text().splitlines() == [f"up {old}", "down", "up h9"])


# ---- the epic that closes

SET, GREW = "11:closed,12:closed", "11:closed,12:closed,14:closed"


def close_step(head, members, journal):
    subject = Epic("10", "an epic", "open", None, body=SCENARIOS)
    found = Facts(task=None, head=head, base="master", pr=None, checks="none", closed=False, subject=subject, target="master",
                  members_open=(), members_set=members, commit=head)
    decision = interpret.decide(LOADED.scheme(None, "epic close"), found, journal, LIVE)[0]
    return decision.name if isinstance(decision, Step) else getattr(decision, "step", None) or decision.reason


def test_epic_close_per_members():
    def entry(step, result, members=SET, head="t1", source="engine"):
        return e(step, result, head, source, per={"members": members})
    done = [entry("checkout target", "ok"), entry("stands up", "none"), entry("qa", "pass", source="role"), entry("stands down", "ok")]
    assert close_step("t1", SET, done[:1]) == "stands up"
    assert close_step("t1", SET, done[:2]) == "qa"
    assert close_step("t1", SET, done[:3]) == "stands down"
    assert close_step("t1", SET, done) == "epic status: done"
    assert close_step("t9", SET, done) == "epic status: done"                 # the target moved: the stand is not taken again
    assert close_step("t2", GREW, done) == "checkout target"
    again = done + [entry("checkout target", "ok", GREW, "t2")]
    assert close_step("t2", GREW, again) == "stands up"


@pytest.mark.parametrize("result", ["pass", "fail"])
def test_nothing_preempts_stands_down(result):
    """A member added or a target moved during the walk: the stand is left before the run goes anywhere else."""
    per = {"members": SET}
    walked = [e("checkout target", "ok", "t1", "engine", per=per), e("stands up", "ok", "t1", "engine", per=per), e("qa", result, "t1", per=per)]
    assert close_step("t2", GREW, walked) == "stands down"
    subject = Epic("10", "an epic", "open", None, body=SCENARIOS)
    open_member = Facts(task=None, head="t1", base="master", pr=None, checks="none", closed=False, subject=subject, target="master",
                        members_open=(14,), members_set="11:closed,12:closed,14:open", commit="t1")
    assert interpret.decide(LOADED.scheme(None, "epic close"), open_member, walked, LIVE)[0] == Step("stands down")
    task = Task(1, "a task", "open", None, labels=("qa",))
    journal = CHECKED + [e("stands up", "ok", "h1", "engine"), e("qa", result, "h1")]
    for found in (facts(task=task, head="h2", **PR), facts(task=task, conflict=True, **PR)):
        assert interpret.decide(LOADED.scheme(None, "task"), found, journal, LIVE)[0] == Step("stands down")

@pytest.mark.parametrize("members,open_members,after", [
    ("11:closed,12:closed,14:open", (14,), Wait("members gate")),
    (GREW, (), Step("checkout target")),
])
def test_changed_members_release_held_stand_before_wait_or_checkout(context, tmp_path, members, open_members, after):
    from tests.engine.test_stands_reconcile import bring_up, reconcile

    ctx = context(up="true", down="sh stand.sh")
    marker = tmp_path / "down-ran"
    (ctx.worktree / "version").write_text("old")
    (ctx.worktree / "stand.sh").write_text(f'cat version > {marker}\n')
    checkout = e("checkout target", "ok", "abc", "engine", per={"members": SET},
                 data={"head": "abc", "folder": str(ctx.worktree)})
    ctx.journal.append(checkout)
    bring_up(ctx)
    ctx.journal.append(e("stands up", "ok", "abc", "engine", per={"members": SET}))
    ctx.entries = ctx.journal.read()
    subject = Epic("10", "an epic", "open", None, body=SCENARIOS)
    found = Facts(task=None, head="abc", base="master", pr=None, checks="none", closed=False, subject=subject,
                  target="master", members_open=open_members, members_set=members, commit="abc")
    scheme = LOADED.scheme(None, "epic close")
    assert interpret.decide(scheme, found, ctx.entries, LIVE)[0] == Step("stands down")
    result = run.ACTIONS["stands down"].run(ctx, "stands down")
    for _ in range(300):
        reconcile(ctx)
        ctx.entries = ctx.journal.read()
        result = run.ACTIONS["stands down"].recover(ctx, "stands down", ctx.entries)
        if not isinstance(result, run.Pending):
            break
        time.sleep(0.05)
    assert result.result == "ok"
    assert marker.read_text() == "old"
    assert stands.read(stands.folder(ctx.loaded)) == []
    ctx.journal.append(e("stands down", "ok", "abc", "engine"))
    assert interpret.decide(scheme, found, ctx.journal.read(), LIVE)[0] == after


@pytest.mark.parametrize("members,open_members,after", [
    ("11:closed,12:closed,14:open", (14,), Wait("members gate")),
    (GREW, (), Step("checkout target")),
])
@pytest.mark.parametrize("answer", ["retry", "QA without it"])
def test_changed_members_release_partial_start_after_answer(context, tmp_path, members, open_members, after, answer):
    from tests.engine.test_stands_reconcile import reconcile

    extra = ('[stands.bad]\nup = "false"\ndown = "true"\n'
             '[repositories."owner/app".live_check.surfaces.api]\nstand = "bad"\n')
    ctx = context(up="true", down="sh stand.sh", extra=extra)
    marker = tmp_path / "down-ran"
    (ctx.worktree / "version").write_text("old")
    (ctx.worktree / "stand.sh").write_text(f'cat version > {marker}\n')
    ctx.journal.append(e("checkout target", "ok", "abc", "engine", per={"members": SET},
                         data={"head": "abc", "folder": str(ctx.worktree)}))
    ctx.entries = ctx.journal.read()
    result = run.ACTIONS["stands up"].run(ctx, "stands up")
    for _ in range(300):
        reconcile(ctx)
        ctx.entries = ctx.journal.read()
        if not isinstance(result, run.Pending):
            break
        result = run.ACTIONS["stands up"].recover(ctx, "stands up", ctx.entries)
        time.sleep(0.05)
    assert result.result == "failed"
    assert [(c.stand, c.state) for c in stands.read(stands.folder(ctx.loaded))] == [("app", "held")]
    ctx.journal.append(e("stands up", "failed", "abc", "engine", per={"members": SET}, data=result.data))
    ctx.journal.append(e("stands up: failed", answer, "abc", "owner"))
    subject = Epic("10", "an epic", "open", None, body=SCENARIOS)
    found = Facts(task=None, head="abc", base="master", pr=None, checks="none", closed=False, subject=subject,
                  target="master", members_open=open_members, members_set=members, commit="abc")
    scheme = LOADED.scheme(None, "epic close")
    ctx.entries = ctx.journal.read()
    assert interpret.decide(scheme, found, ctx.entries, LIVE)[0] == Step("stands down")
    result = run.ACTIONS["stands down"].run(ctx, "stands down")
    for _ in range(300):
        reconcile(ctx)
        ctx.entries = ctx.journal.read()
        result = run.ACTIONS["stands down"].recover(ctx, "stands down", ctx.entries)
        if not isinstance(result, run.Pending):
            break
        time.sleep(0.05)
    assert result.result == "ok"
    assert marker.read_text() == "old"
    assert stands.read(stands.folder(ctx.loaded)) == []
    ctx.journal.append(e("stands down", "ok", "abc", "engine"))
    assert interpret.decide(scheme, found, ctx.journal.read(), LIVE)[0] == after
