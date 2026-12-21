"""Steps of the features of a hold (`product/task-workflow/run-ended.feature`, the rule "A hold closes the provider or the model until it
reopens"): a machine layer with the providers "nous" and "laptop" and a worker over `nous:solar`, `nous:hermes` and `laptop:qwen`, the holds written
under the scene's state folder at one fixed moment, and the command run as the owner types it. `scene` comes from conftest."""
from datetime import datetime, timedelta, timezone

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import cli, shipped
from vataga.accounts import usage
from vataga.engine import holds, providers, settings
from tests.product.steps import settings_steps

NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
SOLAR, HERMES, LAPTOP = "nous:solar", "nous:hermes", "laptop:qwen"
MACHINE = """
[providers.nous]
kind = "api_key"
budget = 10
spent = 0
[providers.laptop]
kind = "api_key"
budget = 10
spent = 0
[roles.worker]
models = ["nous:solar", "nous:hermes", "laptop:qwen"]
tier_min = "local"
[model_tiers]
solar = "standard"
hermes = "standard"
qwen = "standard"
"""
HOURS = 5               # the age of a row of holds that "has reopened": the longest hold is an hour


def state_of(scene):
    return scene.tmp / "xdg" / "vataga"


def loaded_of(scene):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "engine.toml").write_text(MACHINE)
    return settings.load(None, scene.tmp / "machine.toml", shipped=shipped.DIR)


def failure(kind, scope=None, retry_after=None):
    return {"kind": kind, "scope": scope, "retry_after": retry_after, "stage": None, "detail": f"{kind} refused"}


def at_time(text):
    hour, minute = text.split(":")
    return NOW.replace(hour=int(hour), minute=int(minute))


def refuse(scene, model, kind, scope=None, retry_after=None, at=NOW, started=None):
    scene.last = holds.hold(state_of(scene), loaded_of(scene), model, failure(kind, scope, retry_after), "handle", at, started=started)
    scene.model = model
    return scene.last


def verdict_of(scene, model):
    found = {one.model: one for one in providers.status("worker", loaded_of(scene), NOW, state=state_of(scene))}
    return found[model]


# ---- holds written

@given(parsers.parse('the provider "{provider}" was held for "{kind}" for {seconds:d} seconds'))
def _held_for(scene, provider, kind, seconds):
    refuse(scene, f"{provider}:solar", kind, "provider", (NOW + timedelta(seconds=seconds)).timestamp())


@given(parsers.parse('the provider "{provider}" was held for "{kind}" until "{moment}"'))
def _held_until(scene, provider, kind, moment):
    refuse(scene, f"{provider}:solar", kind, "provider", at_time(moment).timestamp())


@given(parsers.re(r'the provider "(?P<provider>\w+)" was held for "(?P<kind>[^"]+)" (?P<times>\d+) times in a row( and has reopened)?'))
def _held_in_a_row(scene, provider, kind, times):
    for number in range(int(times)):
        refuse(scene, f"{provider}:solar", kind, "provider", at=NOW - timedelta(hours=HOURS * (int(times) - number)))
    scene.provider = provider


@given(parsers.parse('the streak of the holds of "{model}" is cleared'))
def _cleared(scene, model):
    holds.cleared(state_of(scene), model)


@given(parsers.parse('two runs on "{model}" started before the provider "{provider}" was held for "{kind}"'))
def _two_runs(scene, model, provider, kind):
    scene.started = NOW - timedelta(minutes=1)
    scene.model = model


@when(parsers.parse('the model "{model}" ends a run with the failure kind "{kind}" and the scope "{scope}"'))
def _ends(scene, model, kind, scope):
    refuse(scene, model, kind, None if scope == "none" else scope)


@when(parsers.parse('it is held for "{kind}" again with no reset time'))
def _again(scene, kind):
    refuse(scene, f"{scene.provider}:solar", kind, "provider")


@when(parsers.parse('both end with the failure kind "{kind}" and no reset time'))
def _both(scene, kind):
    refuse(scene, scene.model, kind, started=scene.started)
    refuse(scene, scene.model, kind, at=NOW + timedelta(seconds=5), started=scene.started)


@when(parsers.parse('the provider "{provider}" is held for "{kind}" with the reset time "{moment}"'))
def _with_reset(scene, provider, kind, moment):
    refuse(scene, f"{provider}:solar", kind, "provider", at_time(moment).timestamp())
    scene.provider = provider


# ---- what the holds close

@when("the models of the worker are listed")
def _listed(scene):
    scene.verdicts = providers.status("worker", loaded_of(scene), NOW, state=state_of(scene))


@then(parsers.parse('"{model}" is closed as held for "{kind}" and reopens {seconds:d} seconds later'))
def _closed_reopens(scene, model, kind, seconds):
    found = verdict_of(scene, model)
    assert not found.open and found.reason.startswith(f"held: {kind}"), found
    assert found.reopens == NOW + timedelta(seconds=seconds), found


@then(parsers.parse('"{model}" is closed as held for "{kind}" with no reopening'))
def _closed_forever(scene, model, kind):
    found = verdict_of(scene, model)
    assert not found.open and found.reason.startswith(f"held: {kind}") and found.reopens is None, found


@then(parsers.parse('"{model}" is closed as held for "{kind}"'))
def _closed(scene, model, kind):
    found = verdict_of(scene, model)
    assert not found.open and found.reason.startswith(f"held: {kind}"), found


@then(parsers.parse('"{model}" is open'))
def _open(scene, model):
    assert verdict_of(scene, model).open


@then(parsers.parse('the worker is given "{model}"'))
def _given(scene, model):
    assert providers.choose("worker", loaded_of(scene), NOW, state=state_of(scene)).model == model


@then(parsers.parse("the hold lasts {seconds:d} seconds"))
def _lasts(scene, seconds):
    assert scene.last.until - NOW == timedelta(seconds=seconds)


@then(parsers.parse('the hold of "{provider}" lasts {seconds:d} seconds and its streak is {streak:d}'))
def _lasts_streak(scene, provider, seconds, streak):
    found = holds.held(state_of(scene), f"{provider}:solar", NOW + timedelta(seconds=5))
    assert (found.until - found.at, found.streak) == (timedelta(seconds=seconds), streak), found


@then(parsers.parse('the hold of "{provider}" reopens at "{moment}"'))
def _reopens(scene, provider, moment):
    assert holds.held(state_of(scene), f"{provider}:solar", NOW).until == at_time(moment)


# ---- the owner's command

def command(scene, monkeypatch, capsys, line):
    words = line.split()
    assert words[0] == "vataga"
    monkeypatch.setenv("XDG_STATE_HOME", str(scene.tmp / "xdg"))
    monkeypatch.setattr(providers, "now", lambda: NOW)
    unread = lambda *args, **kwargs: (_ for _ in ()).throw(usage.UsageError("not read in an example"))
    monkeypatch.setattr(providers, "READERS", {"claude": unread, "codex": unread, "local": unread})
    loaded_of(scene)
    scene.code = cli.run(["--config", str(scene.tmp / "machine.toml"), *words[1:]])
    scene.output = capsys.readouterr().out


@when(parsers.parse('the owner runs "{line}"'))
def _runs(scene, monkeypatch, capsys, line):
    command(scene, monkeypatch, capsys, line)


@then(parsers.parse('its output shows "{provider}" held for "{kind}" until "{moment}"'))
def _shows(scene, provider, kind, moment):
    lines = [line for line in scene.output.splitlines() if f" {provider} " in f" {line} " and f"held for {kind}" in line]
    assert any(f"until {when_}" in line for line in lines for when_ in [f"{NOW:%Y-%m-%d} {moment}"]), scene.output


# ---- the settings that name them

@given(parsers.parse('the settings set "{key}" to "{value}"'))
def _set(scene, key, value):
    *table, leaf = settings.parse_key(key)
    settings_steps._layer(scene, f"[{settings.toml_key(table)}]\n{leaf} = \"{value}\"\n")


@given(parsers.parse('the settings hold the table "{key}"'))
def _table(scene, key):
    settings_steps._layer(scene, f"[{settings.toml_key(settings.parse_key(key))}]\n")


@then(parsers.parse('the load stops with a problem that names "{key}"'))
def _names(scene, key):
    if scene.refused is None:
        pytest.fail("the settings loaded")
    assert key in str(scene.refused), scene.refused
