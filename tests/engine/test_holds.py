"""Holds (`vataga/engine/holds.py`): what a refused run closes, for how long, and how the owner lets it go."""
from datetime import datetime, timedelta, timezone

from vataga import shipped
from vataga.engine import holds, providers, settings

NOW = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
SOLAR, HERMES = "nous:solar", "nous:hermes"
LAYER = """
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


def load(tmp_path, extra=""):
    (tmp_path / "engine.toml").write_text(LAYER + extra)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def failure(kind="limit", scope=None, retry_after=None, detail="HTTP 429"):
    return {"kind": kind, "scope": scope, "retry_after": retry_after, "stage": None, "detail": detail}


def test_a_limit_with_no_scope_holds_the_provider_for_its_pause(tmp_path):
    made = holds.hold(tmp_path, load(tmp_path), SOLAR, failure(), "h1", NOW)
    assert (made.key, made.kind, made.until, made.streak) == ("nous", "limit", NOW + timedelta(seconds=600), 1)
    assert holds.held(tmp_path, HERMES, NOW).key == "nous"


def test_a_scope_of_model_holds_the_model_alone(tmp_path):
    holds.hold(tmp_path, load(tmp_path), SOLAR, failure(scope="model"), "h1", NOW)
    assert holds.held(tmp_path, SOLAR, NOW).key == SOLAR
    assert holds.held(tmp_path, HERMES, NOW) is None


def test_a_hold_that_has_reopened_holds_no_more(tmp_path):
    holds.hold(tmp_path, load(tmp_path), SOLAR, failure(), "h1", NOW)
    assert holds.held(tmp_path, SOLAR, NOW + timedelta(seconds=600)) is None
    assert holds.all_holds(tmp_path, NOW + timedelta(seconds=600)) == []


def test_the_reset_time_the_adapter_gave_is_the_reopening(tmp_path):
    reset = NOW + timedelta(minutes=40)
    made = holds.hold(tmp_path, load(tmp_path), SOLAR, failure(retry_after=reset.timestamp()), "h1", NOW)
    assert made.until == reset


def test_each_further_hold_in_a_row_lasts_longer_up_to_the_longest(tmp_path):
    loaded, lasted = load(tmp_path), []
    for number in range(5):
        at = NOW + timedelta(hours=number * 2)
        lasted.append(holds.hold(tmp_path, loaded, SOLAR, failure(), f"h{number}", at).until - at)
    assert [part.total_seconds() for part in lasted] == [600, 1200, 2400, 3600, 3600]


def test_a_valid_result_resets_the_streak_of_the_model_and_its_provider(tmp_path):
    loaded = load(tmp_path)
    for number in range(3):
        holds.hold(tmp_path, loaded, SOLAR, failure(), f"h{number}", NOW + timedelta(hours=number * 2))
    holds.cleared(tmp_path, SOLAR)
    later = NOW + timedelta(hours=10)
    assert holds.hold(tmp_path, loaded, SOLAR, failure(), "h9", later).until - later == timedelta(seconds=600)


def test_a_run_that_started_before_the_hold_keeps_it(tmp_path):
    loaded = load(tmp_path)
    first = holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW)
    again = holds.hold(tmp_path, loaded, SOLAR, failure(), "h2", NOW + timedelta(seconds=5), started=NOW - timedelta(seconds=30))
    assert (again.streak, again.until, again.handle) == (1, first.until, "h1")


def test_a_later_reset_time_moves_the_hold_of_a_run_that_started_before_it(tmp_path):
    loaded = load(tmp_path)
    holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW)
    reset = NOW + timedelta(hours=1)
    again = holds.hold(tmp_path, loaded, SOLAR, failure(retry_after=reset.timestamp()), "h2", NOW, started=NOW - timedelta(seconds=30))
    assert (again.streak, again.until) == (1, reset)


def test_an_earlier_reset_time_does_not_shorten_the_hold_in_force(tmp_path):
    loaded = load(tmp_path)
    first = holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW)
    again = holds.hold(tmp_path, loaded, SOLAR, failure(retry_after=(NOW + timedelta(seconds=60)).timestamp()), "h2", NOW,
                       started=NOW - timedelta(seconds=30))
    assert again.until == first.until


def test_an_auth_hold_lasts_until_the_owner_releases_it(tmp_path):
    made = holds.hold(tmp_path, load(tmp_path), SOLAR, failure("auth", "model"), "h1", NOW)
    assert (made.key, made.until) == (SOLAR, None)
    assert holds.held(tmp_path, SOLAR, NOW + timedelta(days=30)) is not None
    assert holds.release(tmp_path, SOLAR) is True
    assert holds.held(tmp_path, SOLAR, NOW) is None
    assert holds.release(tmp_path, SOLAR) is False


def test_a_kind_that_closes_nothing_or_lasts_a_step_writes_no_hold(tmp_path):
    loaded = load(tmp_path)
    assert holds.hold(tmp_path, loaded, SOLAR, failure("client", "provider"), "h1", NOW) is None
    assert holds.hold(tmp_path, loaded, SOLAR, failure("no result"), "h2", NOW) is None
    assert holds.hold(tmp_path, loaded, SOLAR, failure("too large", "model"), "h3", NOW) is None
    assert holds.all_holds(tmp_path, NOW) == []


def test_a_kind_set_to_close_the_model_holds_the_model_whatever_the_scope_is_not_given(tmp_path):
    loaded = load(tmp_path, '[run_failures.limit]\ncloses = "model"\n')
    assert holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW).key == SOLAR


def test_a_closed_model_has_the_reason_and_the_reopening(tmp_path):
    loaded = load(tmp_path)
    holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW)
    found = providers.status("worker", loaded, NOW, state=tmp_path)
    assert [(v.model, v.open) for v in found] == [(SOLAR, False), (HERMES, False), ("laptop:qwen", True)]
    assert found[0].reason == "held: limit: HTTP 429" and found[0].reopens == NOW + timedelta(seconds=600)
    assert providers.choose("worker", loaded, NOW, state=tmp_path).model == "laptop:qwen"


def test_held_given_to_status_closes_a_model_without_a_state(tmp_path):
    loaded = load(tmp_path)
    made = holds.Hold("nous", "auth", "denied", None, 1, "h1", NOW)
    found = providers.status("worker", loaded, NOW, held=lambda model: made if model.startswith("nous:") else None)
    assert found[0].reason == "held: auth: denied" and found[0].reopens is None


def test_a_held_provider_is_not_read(tmp_path):
    loaded = load(tmp_path)
    holds.hold(tmp_path, loaded, SOLAR, failure(), "h1", NOW)
    def never(*_):
        raise AssertionError("read")
    providers.status("worker", loaded, NOW, readers={"local": never}, state=tmp_path)


def test_the_report_lists_the_holds(tmp_path):
    loaded = load(tmp_path)
    holds.hold(tmp_path, loaded, SOLAR, failure(retry_after=(NOW + timedelta(minutes=40)).timestamp()), "h1", NOW)
    lines = []
    providers.report(["worker"], loaded, out=lines.append, state=tmp_path, at=NOW)
    assert any("nous" in line and "held" in line and "limit" in line and "2026-12-19 07:40" in line for line in lines)


def test_the_command_lists_the_holds_and_release_removes_one(tmp_path, monkeypatch, capsys):
    from vataga import cli
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(providers, "now", lambda: NOW)
    (tmp_path / "engine.toml").write_text(LAYER)
    run = lambda *words: cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "providers", *words])
    holds.hold(tmp_path / "state" / "vataga", load(tmp_path), SOLAR, failure("auth", "model"), "h1", NOW)
    run("--role", "worker")
    assert "hold nous:solar  held for auth" in capsys.readouterr().out
    assert run("release", SOLAR) == 0
    assert holds.held(tmp_path / "state" / "vataga", SOLAR, NOW) is None
    assert run("release", SOLAR) == 1
    assert "no hold" in capsys.readouterr().err
