"""The `choice` scope of model rules: facts over recorded readings, never a reader."""
from datetime import datetime, timedelta, timezone

import pytest

from vataga import shipped
from vataga.accounts.usage import Credits, Window, Windows
from vataga.engine import cel, choice_facts, fact_registry, providers, settings

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)      # a Friday
MACHINE = """
[providers.claude-personal]
kind = "subscription"
client = "claude"
config_dir = "~/.claude-personal"
[providers.claude-personal.limits]
five_hour_max = 85
weekly_max = 95
weekly_buffer = 10

[providers.box]
kind = "local"
url = "http://127.0.0.1:1/v1"
timeout = 2
"""


def windows(five, week, five_reset=2, week_reset=48, credits=None):
    return Windows(Window(five, NOW + timedelta(hours=five_reset)), Window(week, NOW + timedelta(hours=week_reset)), credits=credits)


def load(tmp_path, extra=""):
    (tmp_path / "engine.toml").write_text(MACHINE + extra)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def env_of(loaded, tmp_path, records=(), role="worker", now_=NOW, record=True):
    state = tmp_path / "state"
    for provider, reading in records:
        providers.record_reading(state, provider, reading, NOW)
    stored = providers.stored_readings(state, now_, loaded) if record else None
    return choice_facts.ChoiceEnv(choice_facts.Recorded(loaded, now_, stored), role, now_)


def run(text, loaded, env):
    expr = cel.parse(text)
    cel.check(expr, choice_facts.ChoiceScope(loaded))
    return cel.evaluate(expr, env)


def test_used_reads_the_recorded_window(tmp_path):
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path, [("claude-personal", windows(40, 70))])
    assert run("used('claude-personal', 'five_hour') == 40", loaded, env) is True
    assert env.call("used", ("claude-personal", "five_hour")) == 40
    assert env.call("used", ("claude-personal", "week")) == 70
    assert env.call("has_reading", ("claude-personal",)) is True


def test_a_reset_window_counts_as_zero(tmp_path):
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path, [("claude-personal", windows(40, 70, five_reset=-1))])
    assert env.call("used", ("claude-personal", "five_hour")) == 0
    assert env.call("used", ("claude-personal", "week")) == 70


def test_used_is_null_for_local_and_unrecorded(tmp_path):
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path)
    for provider in ("box", "claude-personal"):
        assert env.call("used", (provider, "week")) is None
        assert env.call("has_reading", (provider,)) is False


def test_open_follows_the_verdict_over_the_record(tmp_path):
    loaded = load(tmp_path)
    assert env_of(loaded, tmp_path, [("claude-personal", windows(10, 96))]).call("open", ("claude-personal",)) is False
    assert env_of(loaded, tmp_path / "b", [("claude-personal", windows(10, 10))]).call("open", ("claude-personal",)) is True
    assert env_of(loaded, tmp_path / "c").call("open", ("claude-personal",)) is False
    assert env_of(loaded, tmp_path / "d", record=False).call("open", ("claude-personal",)) is False


def test_credits_allowed_reads_the_setting(tmp_path):
    loaded = load(tmp_path, '[providers.codex]\ncredits = "allow"\n')
    env = env_of(loaded, tmp_path)
    assert env.call("credits_allowed", ("codex",)) is True
    assert env.call("credits_allowed", ("claude-personal",)) is False
    other = tmp_path / "x"
    other.mkdir()
    assert env_of(load(other), other).call("credits_allowed", ("codex",)) is False


def test_on_credits(tmp_path):
    loaded = load(tmp_path)
    past = Credits(ordinary_allowed=False, reached_type="primary", has_credits=True)
    assert env_of(loaded, tmp_path, [("codex", windows(100, 10, credits=past))]).call("on_credits", ("codex",)) is True
    within = windows(10, 10, credits=Credits())
    assert env_of(loaded, tmp_path / "b", [("codex", within)]).call("on_credits", ("codex",)) is False
    assert env_of(loaded, tmp_path / "c").call("on_credits", ("codex",)) is False


def test_facts_never_run_a_reader(tmp_path, monkeypatch):
    loaded = load(tmp_path)

    def boom(*args, **kwargs):
        raise AssertionError("a reader ran")
    monkeypatch.setattr(providers, "READERS", {"claude": boom, "codex": boom, "local": boom}, raising=False)
    env = env_of(loaded, tmp_path)
    for text in ("used('claude-personal', 'week') != 1", "has_reading('claude-personal')", "open('claude-personal')",
                 "on_credits('claude-personal')", "credits_allowed('claude-personal')", "open('box')",
                 "role == 'worker'", "hour >= 0", "weekday == 'fri'"):
        run(text, loaded, env)


def test_scope_refuses_names_outside_the_scope(tmp_path):
    loaded = load(tmp_path)
    scope = choice_facts.ChoiceScope(loaded)
    for text in ("checks == 'pass'", "used('nope', 'week') > 1", "used('claude-personal', 'month') > 1",
                 "used('claude-personal') > 1", "used(claude, 'week') > 1", "started('nope', 1) > 1"):
        with pytest.raises(cel.CelError):
            cel.check(cel.parse(text), scope)
    assert cel.check(cel.parse("hour >= 9 && weekday == 'mon'"), scope).type == "bool"


def test_the_clock_facts(tmp_path):
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path)
    assert run("hour == 12 && weekday == 'fri' && role == 'worker'", loaded, env) is True


@pytest.fixture
def zone():
    import os, time
    old = os.environ.get("TZ")

    def set_zone(name):
        os.environ["TZ"] = name
        time.tzset()
    yield set_zone
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def test_local_hour_uses_machine_zone(tmp_path, zone):
    zone("Etc/GMT-14")          # UTC+14: Friday 12:00 UTC is Saturday 02:00
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path)
    assert run("local_hour == 2 && local_weekday == 'sat'", loaded, env) is True
    zone("Etc/GMT+12")          # UTC-12: Friday 00:00
    assert run("local_hour == 0 && local_weekday == 'fri'", loaded, env_of(loaded, tmp_path)) is True


def test_local_weekday_enum_checked_at_load(tmp_path):
    loaded = load(tmp_path)
    scope = choice_facts.ChoiceScope(loaded)
    assert cel.check(cel.parse("local_hour >= 9 && local_weekday == 'mon'"), scope).type == "bool"
    with pytest.raises(cel.CelError):
        cel.check(cel.parse("local_weekday == 'monday'"), scope)


def test_hour_stays_utc(tmp_path, zone):
    zone("Etc/GMT-14")
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path)
    assert run("hour == 12 && weekday == 'fri'", loaded, env) is True


def test_null_follows_the_evaluator(tmp_path):
    loaded = load(tmp_path)
    env = env_of(loaded, tmp_path)
    for text in ("used('claude-personal','week') < 50", "used('claude-personal','week') >= 0", "used('claude-personal','week') == 5",
                 "has_reading('claude-personal') && used('claude-personal','week') != 5"):
        assert run(text, loaded, env) is not True
    assert run("used('claude-personal','week') != 5", loaded, env) is True
    assert run("!open('claude-personal')", loaded, env) is True


def test_every_choice_fact_declares_its_cost():
    assert choice_facts.CHOICE_FACTS
    assert all(isinstance(fact.cost, fact_registry.Cost) for fact in choice_facts.CHOICE_FACTS.values())


# ---- task facts (C20) -------------------------------------------------------------------------------------------------------------

PRODUCERS = """
[providers.laptop]
kind = "local"
url = "http://127.0.0.1:2/v1"
timeout = 2

[repositories."owner/app"]
mode = "always"
"""


def started(step, model, token=None):
    entry = {"started": step, "handle": f"h-{step}-{model}", "runs": "agent", "model": model, "head": "h0", "role": step,
             "at": "2026-12-04T10:00:00+00:00"}
    return {**entry, **({"token": token} if token else {})}


def ended(step, result, head="h0", **extra):
    return {"step": step, "result": result, "head": head, "at": "2026-12-04T10:10:00+00:00", **extra}


def task_env(loaded, tmp_path, entries=(), labels=(), repository="owner/app", role="worker"):
    env = env_of(loaded, tmp_path, role=role)
    env.task = choice_facts.TaskFacts(repository, tuple(labels), tuple(entries))
    return env


def test_no_task_defaults(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    env = env_of(loaded, tmp_path)
    assert env.name(("has_task",)) is False
    assert env.name(("repository",)) is None
    assert env.name(("labels",)) == []
    assert env.call("tries", ("laptop",)) == 0
    assert env.call("failures", ("laptop",)) == 0


def test_labels_rule_keeps_small_on_laptop(tmp_path):
    loaded = load(tmp_path, PRODUCERS + """
[model_rules.small]
when = "'small' in labels"
action = "replace"
models = ["laptop:qwen"]
roles = ["worker"]
""")
    now = NOW
    assert providers.plan("worker", loaded, now, tmp_path / "state").models == loaded.value("roles.worker.models")
    task = choice_facts.TaskFacts("owner/app", ("small",), ())
    assert providers.plan("worker", loaded, now, tmp_path / "state", task=task).models == ["laptop:qwen"]
    other = choice_facts.TaskFacts("owner/app", ("big",), ())
    assert providers.plan("worker", loaded, now, tmp_path / "state", task=other).models == loaded.value("roles.worker.models")


def test_failures_counts_rejected_producer_runs(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    entries = [started("worker", "laptop:qwen"), ended("worker", "done"), ended("reviewer", "no_go"),
               started("worker", "laptop:qwen"), ended("worker", "done", head="h1"), ended("reviewer", "go", head="h1")]
    env = task_env(loaded, tmp_path, entries)
    assert env.call("failures", ("laptop",)) == 1
    assert env.call("tries", ("laptop",)) == 2
    assert env.call("failures", ("claude-personal",)) == 0
    assert env.name(("has_task",)) is True


def test_failures_reviewer_no_go_not_counted(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    entries = [started("reviewer", "laptop:qwen"), ended("reviewer", "no_go")]
    env = task_env(loaded, tmp_path, entries)
    assert env.call("failures", ("laptop",)) == 0


def test_failures_reviewer_crash_not_counted(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    entries = [started("reviewer", "laptop:qwen"), ended("reviewer", "failed"), started("reviewer", "laptop:qwen")]
    env = task_env(loaded, tmp_path, entries)
    assert env.call("failures", ("laptop",)) == 0


def test_repository_literal_checked_at_load(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    scope = choice_facts.ChoiceScope(loaded)
    cel.check(cel.parse("repository == 'owner/app'"), scope)
    with pytest.raises(cel.CelError):
        cel.check(cel.parse("repository == 'other/app'"), scope)
    with pytest.raises(settings.SettingsError, match="other/app"):
        load(tmp_path, PRODUCERS + "\n[model_rules.r]\nwhen = \"repository == 'other/app'\"\naction = \"remove\"\nmodels = [\"laptop:qwen\"]\n")


def test_repository_ne_true_without_task(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    env = env_of(loaded, tmp_path)
    assert run("repository != 'owner/app'", loaded, env) is True
    assert run("repository == 'owner/app'", loaded, env) is False
    assert run("has_task", loaded, env) is False
    task = task_env(loaded, tmp_path)
    assert run("repository == 'owner/app' && has_task", loaded, task) is True


def test_size_is_the_fact_of_the_task_and_empty_without_one(tmp_path):
    loaded = load(tmp_path, PRODUCERS)
    assert env_of(loaded, tmp_path).name(("size",)) == ""
    env = task_env(loaded, tmp_path)
    assert env.name(("size",)) == ""
    env.task = choice_facts.TaskFacts("owner/app", (), (), size="m")
    assert env.name(("size",)) == "m"


def test_size_is_compared_with_the_sizes_only(tmp_path):
    scope = choice_facts.ChoiceScope(load(tmp_path, PRODUCERS))
    cel.check(cel.parse("size != 's' && size in ['m', 'l', '']"), scope)
    with pytest.raises(cel.CelError, match="xl"):
        cel.check(cel.parse("size == 'xl'"), scope)
