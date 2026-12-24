"""Choosing a model and recording the agent start are one step per machine (vataga/engine/model_choice.py)."""
import fcntl
import multiprocessing
from datetime import datetime, timezone

from vataga import shipped
from vataga.engine import model_use, providers, run, settings
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref

from tests.engine.test_run import REPOSITORY, SCRIPT, Agent, Git, Host, Tracker, World, build

SETTINGS = """
[skills]
adapter = "none"
[providers.local]
kind = "api_key"
budget = 1
spent = 0
[providers.cloud]
kind = "api_key"
budget = 1
spent = 0
[roles.worker]
models = ["local:q", "cloud:c"]
[model_tiers]
q = "standard"
c = "standard"
[model_rules.one_local]
when = "running('local') >= 1"
action = "remove"
models = ["local:q"]
"""


def limited(tmp_path):
    (tmp_path / "engine.toml").write_text(SETTINGS)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def engine_of(loaded, tmp_path, number, choose=providers.choose):
    """An engine of reference `number` with its own fake world and branch, over the state root every one of them shares."""
    folder = tmp_path / f"world-{number}"
    folder.mkdir(exist_ok=True)
    world = World(folder)
    world.branch = f"feat/sp-{number}/x"
    agent = Agent(world, {"worker": [("done", {})]}, running=1)
    return run.Engine(loaded, REPOSITORY, Tracker(world), Host(world), Git(world), agent, state=tmp_path / "state", choose=choose)


def ref(number):
    return Ref(REPOSITORY, "task", str(number), "")


def starts(tmp_path, number):
    return [e for e in Journal(REPOSITORY, str(number), tmp_path / "state").read() if e.get("runs") == "agent"]


def to_the_worker(loaded, tmp_path, number):
    """Step reference `number` up to the worker's start, where no model is open."""
    closed = lambda role, loaded_, now, **kwargs: providers.Wait(None, ("closed for now",))
    engine = engine_of(loaded, tmp_path, number, closed)
    for _ in range(10):
        if "no model is open" in run.step(engine, ref(number)).note:
            return
    raise AssertionError("the worker was not reached")


def test_two_processes_one_local_capacity(tmp_path, monkeypatch):
    loaded = limited(tmp_path)
    numbers = (7, 8)
    for number in numbers:
        to_the_worker(loaded, tmp_path, number)
    context = multiprocessing.get_context("fork")
    both_chose = context.Barrier(len(numbers), timeout=30)
    real = run.skills_missing          # the last thing `role_ready` does, after the choice

    def wait_for_the_other(ctx, step):
        both_chose.wait()
        return real(ctx, step)

    monkeypatch.setattr(run, "skills_missing", wait_for_the_other)
    processes = [context.Process(target=run.step, args=(engine_of(loaded, tmp_path, number), ref(number))) for number in numbers]
    for process in processes:
        process.start()
    for process in processes:
        process.join(60)
    assert [process.exitcode for process in processes] == [0, 0]
    monkeypatch.setattr(run, "skills_missing", real)

    assert [e["model"] for number in numbers for e in starts(tmp_path, number)] == ["local:q"]
    other, = [number for number in numbers if not starts(tmp_path, number)]
    run.step(engine_of(loaded, tmp_path, other), ref(other))
    assert [e["model"] for e in starts(tmp_path, other)] == ["cloud:c"]
    assert model_use.running(tmp_path / "state", "local") == 1


def test_unchanged_choice_starts_once(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    for _ in range(10):
        run.step(engine, ref(7))
        if agent.started:
            break
    assert [e["model"] for e in starts(tmp_path, 7)] == ["claude:sonnet"]
    assert [one["model"] for one in agent.started] == ["claude:sonnet"]


def test_a_changed_choice_records_no_start(tmp_path):
    answers = []

    def choose(role, loaded, now, **_):
        answers.append(role)
        return providers.Pick("claude:sonnet" if len(answers) == 1 else "codex:terra")

    world, agent, engine = build(tmp_path, SCRIPT, choose=choose)
    notes = []
    while not answers:
        notes.append(run.step(engine, ref(7)).note)
    assert notes[-1] == "model choice changed while preparing; chosen again"
    assert starts(tmp_path, 7) == [] and agent.started == []
    run.step(engine, ref(7))
    assert [e["model"] for e in starts(tmp_path, 7)] == ["codex:terra"]


def test_a_changed_choice_is_tried_again_within_the_poll_interval(tmp_path):
    answers, at = [], datetime(2026, 12, 23, 21, 17, tzinfo=timezone.utc)

    def choose(role, loaded, now, **_):
        answers.append(role)
        return providers.Pick("claude:sonnet" if len(answers) == 1 else "codex:terra")

    world, agent, engine = build(tmp_path, SCRIPT, choose=choose)
    engine.now = lambda: at
    while not answers:
        outcome = run.step(engine, ref(7))
    assert outcome.note == "model choice changed while preparing; chosen again"
    assert outcome.retry and outcome.retry_at == at.timestamp() + engine.loaded.value("daemon.poll_interval")


def test_the_second_choice_keeps_the_tools_lacked(tmp_path, monkeypatch):
    lacks = lambda model: None
    monkeypatch.setattr(run.tools, "needed", lambda *args: ["browser"])
    monkeypatch.setattr(run.tools, "lacking", lambda *args: lacks)
    monkeypatch.setattr(run, "capability_lacks", lambda ctx, role=None: None)       # the client's own closures are tested in test_capability_lacks
    seen = []

    def choose(role, loaded, now, lacks=None, demote=()):
        seen.append(lacks)
        return providers.Pick("claude:sonnet")

    world, agent, engine = build(tmp_path, SCRIPT, choose=choose)
    agent.start = lambda *args, **kwargs: None
    while not seen:
        run.step(engine, ref(7))
    assert seen == [lacks, lacks]


def test_choice_lock_is_not_held_during_agent_start(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    free, real = [], agent.start

    def start(*args, **kwargs):
        with open(tmp_path / "state" / "model-choice.lock", "r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            free.append(True)
        return real(*args, **kwargs)

    agent.start = start
    for _ in range(10):
        run.step(engine, ref(7))
        if free:
            break
    assert free == [True]
