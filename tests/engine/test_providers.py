"""Engine providers and limits: the first model of a role whose provider is within its limits; `engine providers`."""
from vataga import shipped
import json
from datetime import datetime, timedelta, timezone

import pytest

from vataga import cli
from vataga.accounts import endpoint
from vataga.accounts.usage import Credits as usage_credits, UsageError, Window, Windows
from vataga.engine import providers, runtimes, settings

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def windows(five, week, five_reset=2, week_reset=48):
    return Windows(Window(five, NOW + timedelta(hours=five_reset)), Window(week, NOW + timedelta(hours=week_reset)))


TIERS = '\n[model_tiers]\nm = "standard"\n'       # the made-up model of the providers these tests define


def load(tmp_path, machine=""):
    machine_file = tmp_path / "machine.toml"
    if machine:
        (tmp_path / "engine.toml").write_text(machine + (TIERS if "[model_tiers]" not in machine else ""))
    return settings.load(None, machine_file, shipped=shipped.DIR)


def readers(**by_client):
    return {client: (reading if callable(reading) else (lambda *a, _r=reading, **k: _r)) for client, reading in by_client.items()}


def test_the_first_model_within_limits_is_picked(tmp_path):
    loaded = load(tmp_path)
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(10, 10), codex=windows(0, 0)))
    assert isinstance(result, providers.Pick) and result.model == "claude:sonnet"


def test_the_first_model_over_limit_gives_the_second(tmp_path):
    loaded = load(tmp_path)
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(90, 10), codex=windows(0, 0)))
    assert isinstance(result, providers.Pick) and result.model == "codex:terra"


def test_all_over_limit_waits_for_the_earliest_reset(tmp_path):
    loaded = load(tmp_path)
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(90, 10, five_reset=3),
                                                                codex=windows(10, 96, week_reset=30)))
    assert isinstance(result, providers.Wait)
    assert result.until == NOW + timedelta(hours=3)
    assert "claude:sonnet" in result.reasons[0] and "codex:terra" in result.reasons[1]


def test_a_provider_over_both_windows_reopens_at_the_later_reset(tmp_path):
    loaded = load(tmp_path)
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(90, 99, five_reset=3, week_reset=40),
                                                                codex=windows(100, 100, five_reset=5, week_reset=20)))
    assert result.until == NOW + timedelta(hours=20)


def test_thresholds_are_settings_per_window(tmp_path):
    loaded = load(tmp_path, '[providers.claude.limits]\nfive_hour_max = 95\nweekly_max = 20\n')
    assert providers.choose("worker", loaded, NOW, readers(claude=windows(90, 10), codex=windows(0, 0))).model == "claude:sonnet"
    assert providers.choose("worker", loaded, NOW, readers(claude=windows(10, 25), codex=windows(0, 0))).model == "codex:terra"


def test_a_banned_model_is_never_used(tmp_path):
    loaded = load(tmp_path, '[models]\nbanned = ["claude:sonnet"]\n')
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(0, 0), codex=windows(0, 0)))
    assert result.model == "codex:terra"


def test_all_banned_waits_with_no_reset(tmp_path):
    loaded = load(tmp_path, '[models]\nbanned = ["claude:sonnet", "codex:terra"]\n')
    result = providers.choose("worker", loaded, NOW, readers(claude=windows(0, 0), codex=windows(0, 0)))
    assert isinstance(result, providers.Wait) and result.until is None and "banned" in result.reasons[0]


def test_an_unreadable_provider_is_closed_not_an_error(tmp_path):
    def broken(*args, **kwargs):
        raise UsageError("no network")

    loaded = load(tmp_path)
    result = providers.choose("worker", loaded, NOW, readers(claude=broken, codex=windows(0, 0)))
    assert result.model == "codex:terra"
    status = providers.status("worker", loaded, NOW, readers(claude=broken, codex=windows(0, 0)))
    assert "unreadable: no network" in status[0].reason


def test_a_provider_is_read_once_per_call(tmp_path):
    calls = []

    def reading(*args, **kwargs):
        calls.append(1)
        return windows(0, 0)

    loaded = load(tmp_path, '[roles.worker]\nmodels = ["claude:sonnet", "claude:opus"]\n')
    providers.status("worker", loaded, NOW, readers(claude=reading, codex=windows(0, 0)))
    assert len(calls) == 1


def test_the_config_dir_of_a_claude_provider_is_a_setting(tmp_path):
    seen = []
    loaded = load(tmp_path, '[providers.claude]\nconfig_dir = "~/.claude-alt"\n')
    providers.choose("worker", loaded, NOW, readers(claude=lambda loaded, provider, model, config_dir: seen.append(config_dir) or windows(0, 0),
                                                       codex=windows(0, 0)))
    assert seen == ["~/.claude-alt"]


LOCAL = '[providers.qwen]\nkind = "local"\ntimeout = 5\nurl = "http://127.0.0.1:1/v1"\n' \
        '[roles.worker]\nmodels = ["qwen:q", "codex:terra"]\n'


def test_a_local_provider_is_open_while_its_endpoint_answers(tmp_path):
    loaded = load(tmp_path, LOCAL)
    up = readers(local=endpoint.Reading(True, "ok"), codex=windows(0, 0))
    assert providers.choose("worker", loaded, NOW, up).model == "qwen:q"
    down = readers(local=endpoint.Reading(False, "endpoint not answering (refused)"), codex=windows(0, 0))
    assert providers.choose("worker", loaded, NOW, down).model == "codex:terra"


def test_the_local_check_gets_the_url_and_timeout_of_the_settings(tmp_path):
    seen = []
    loaded = load(tmp_path, LOCAL.replace("timeout = 5", "timeout = 2"))
    providers.choose("worker", loaded, NOW, readers(local=lambda pool: seen.append(pool) or endpoint.Reading(True, "ok"),
                                                       codex=windows(0, 0)))
    assert seen[0].check_url == "http://127.0.0.1:1/v1" and seen[0].check_timeout == 2


API = '[providers.router]\nkind = "api_key"\nbudget = 10\nspent = {spent}\n' \
      '[roles.worker]\nmodels = ["router:m", "codex:terra"]\n'


def test_an_api_key_provider_is_open_under_its_budget(tmp_path):
    loaded = load(tmp_path, API.format(spent=3))
    assert providers.choose("worker", loaded, NOW, readers(codex=windows(0, 0))).model == "router:m"


def test_an_api_key_provider_over_its_budget_is_closed(tmp_path):
    loaded = load(tmp_path, API.format(spent=10))
    result = providers.choose("worker", loaded, NOW, readers(codex=windows(0, 0)))
    assert result.model == "codex:terra"
    assert "budget" in providers.status("worker", loaded, NOW, readers(codex=windows(0, 0)))[0].reason


def test_an_api_key_provider_without_a_budget_is_a_settings_error(tmp_path):
    loaded = load(tmp_path, '[providers.router]\nkind = "api_key"\n[roles.worker]\nmodels = ["router:m"]\n')
    with pytest.raises(settings.SettingsError, match="providers.router.budget"):
        providers.choose("worker", loaded, NOW, readers())


def test_a_subscription_without_limits_is_a_settings_error(tmp_path):
    loaded = load(tmp_path, '[providers.pro]\nkind = "subscription"\nclient = "claude"\n'
                            '[roles.worker]\nmodels = ["pro:m"]\n')
    with pytest.raises(settings.SettingsError, match="providers.pro.limits"):
        providers.choose("worker", loaded, NOW, readers(claude=windows(0, 0)))


def test_an_unknown_role_is_a_settings_error(tmp_path):
    with pytest.raises(settings.SettingsError, match="no role"):
        providers.choose("nobody", load(tmp_path), NOW, readers())


def test_the_command_prints_each_model_and_the_pick(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(providers, "READERS", readers(claude=windows(90, 10, five_reset=3), codex=windows(0, 0)))
    monkeypatch.setattr(providers, "now", lambda: NOW)
    code = cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "providers", "--role", "worker"])
    out = capsys.readouterr().out
    assert code == 0
    assert "claude:sonnet  closed" in out and "5h window at 90%" in out
    assert "codex:terra  open" in out
    assert "worker: codex:terra" in out


def test_the_command_prints_the_wait_and_exits_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(providers, "READERS", readers(claude=windows(90, 10, five_reset=3), codex=windows(95, 10, five_reset=4)))
    monkeypatch.setattr(providers, "now", lambda: NOW)
    code = cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "providers", "--role", "reviewer"])
    out = capsys.readouterr().out
    assert code == 1
    assert "reviewer: wait until 2026-12-04 15:00 UTC" in out


def codex_reading(credits, five=100, week=10, five_reset=3, week_reset=48):
    return windows(five, week, five_reset, week_reset).under("deny") if credits is None else \
        Windows(Window(five, NOW + timedelta(hours=five_reset)), Window(week, NOW + timedelta(hours=week_reset)), credits=credits)


CODEX_ONLY = '[roles.worker]\nmodels = ["codex:terra"]\n'


def test_out_of_plan_with_credits_denied_is_closed_until_the_blocking_window_resets(tmp_path):
    credits = usage_credits(ordinary_allowed=False, reached_type="primary", has_credits=True)
    loaded = load(tmp_path, CODEX_ONLY)
    result = providers.choose("worker", loaded, NOW, readers(codex=codex_reading(credits, five=40, week=40)))
    assert isinstance(result, providers.Wait) and "credits not allowed" in result.reasons[0]
    assert result.until == NOW + timedelta(hours=48)    # nothing is over its max: the later reset blocks


def test_out_of_plan_with_credits_allowed_and_left_is_open(tmp_path):
    credits = usage_credits(ordinary_allowed=False, reached_type="primary", has_credits=True)
    loaded = load(tmp_path, CODEX_ONLY + '[providers.codex]\ncredits = "allow"\n')
    assert providers.choose("worker", loaded, NOW, readers(codex=codex_reading(credits))).model == "codex:terra"


def test_credits_allowed_but_none_left_is_closed(tmp_path):
    credits = usage_credits(ordinary_allowed=False, reached_type="primary", has_credits=False)
    loaded = load(tmp_path, CODEX_ONLY + '[providers.codex]\ncredits = "allow"\n')
    assert isinstance(providers.choose("worker", loaded, NOW, readers(codex=codex_reading(credits))), providers.Wait)


def test_a_reached_spend_control_is_closed_under_allow(tmp_path):
    credits = usage_credits(ordinary_allowed=False, reached_type="primary", has_credits=True, spend_control_reached=True)
    loaded = load(tmp_path, CODEX_ONLY + '[providers.codex]\ncredits = "allow"\n')
    result = providers.choose("worker", loaded, NOW, readers(codex=codex_reading(credits)))
    assert isinstance(result, providers.Wait) and "spend control" in result.reasons[0]


def test_credits_must_be_deny_or_allow(tmp_path):
    with pytest.raises(settings.SettingsError, match="providers.codex.credits"):
        load(tmp_path, '[providers.codex]\ncredits = "maybe"\n')


def test_a_model_of_an_undefined_provider_is_a_settings_error(tmp_path):
    loaded = load(tmp_path)
    loaded.values["roles.worker.models"] = (["ghost:m"], "shipped")     # bypasses the load-time check
    with pytest.raises(settings.SettingsError, match="no provider 'ghost'"):
        providers.choose("worker", loaded, NOW, readers())


def test_the_schema_says_spent_is_entered_by_hand():
    assert "by hand" in settings.schema()["properties"]["providers"]["additionalProperties"]["properties"]["spent"]["description"]


def test_a_local_provider_without_a_timeout_is_a_settings_error(tmp_path):
    loaded = load(tmp_path, LOCAL.replace("timeout = 5\n", ""))
    with pytest.raises(settings.SettingsError, match="providers.qwen.timeout"):
        providers.choose("worker", loaded, NOW, readers(local=endpoint.Reading(True, "ok"), codex=windows(0, 0)))


def test_an_api_key_provider_without_spent_is_a_settings_error(tmp_path):
    loaded = load(tmp_path, API.replace("spent = {spent}\n", "").format())
    with pytest.raises(settings.SettingsError, match="providers.router.spent"):
        providers.choose("worker", loaded, NOW, readers(codex=windows(0, 0)))


def test_a_codex_provider_without_credits_is_a_settings_error(tmp_path):
    loaded = load(tmp_path, '[providers.plus]\nkind = "subscription"\nclient = "codex"\n'
                            '[providers.plus.limits]\nfive_hour_max = 85\nweekly_max = 95\nweekly_buffer = 10\n'
                            '[roles.worker]\nmodels = ["plus:m"]\n')
    with pytest.raises(settings.SettingsError, match="providers.plus.credits"):
        providers.choose("worker", loaded, NOW, readers(codex=windows(0, 0)))


def test_nothing_is_banned_by_a_shipped_setting_and_an_empty_ban_list_is_valid(tmp_path):
    assert load(tmp_path).value("models.banned") == []
    assert load(tmp_path, "[models]\nbanned = []\n").value("models.banned") == []


def test_provider_status_reads_one_provider_whatever_the_roles(tmp_path):
    loaded = load(tmp_path)
    verdict = providers.provider_status(loaded, "claude", NOW, readers(claude=windows(90, 10)))
    assert not verdict.open and verdict.reopens == NOW + timedelta(hours=2)
    assert providers.provider_status(loaded, "codex", NOW, readers(codex=windows(0, 0))).open


def test_provider_status_closes_a_provider_with_a_missing_field(tmp_path):
    loaded = load(tmp_path, '[providers.mine]\nkind = "local"\nurl = "http://127.0.0.1:1/v1"\n')      # no timeout; a missing url is refused at load (runtime external needs it)
    verdict = providers.provider_status(loaded, "mine", NOW, readers())
    assert not verdict.open and verdict.reason.startswith("incomplete: ")
    assert providers.choose("worker", loaded, NOW, readers(claude=windows(10, 10), codex=windows(0, 0))).model == "claude:sonnet"


def test_provider_status_closes_an_unreadable_provider(tmp_path):
    def broken(*args, **kwargs):
        raise UsageError("no usage file")
    verdict = providers.provider_status(load(tmp_path), "claude", NOW, readers(claude=broken))
    assert not verdict.open and verdict.reason.startswith("unreadable: ")


def readings_of(state):
    path = state / "providers.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def claude_readings(state):
    return [r for r in readings_of(state) if r["provider"] == "claude"]


def test_reading_recorded_once_per_interval(tmp_path):
    loaded = load(tmp_path)
    state, found = tmp_path / "state", readers(claude=windows(10, 20), codex=windows(0, 0))
    providers.choose("worker", loaded, NOW, found, state=state)
    providers.choose("worker", loaded, NOW + timedelta(seconds=100), found, state=state)
    assert len(claude_readings(state)) == 1
    providers.choose("worker", loaded, NOW + timedelta(seconds=400), found, state=state)
    lines = claude_readings(state)
    assert [r["at"] for r in lines] == [NOW.isoformat(), (NOW + timedelta(seconds=400)).isoformat()]
    assert lines[0] == {"at": NOW.isoformat(), "provider": "claude", "account": "claude", "five_hour": 10, "week": 20,
                        "five_hour_resets": (NOW + timedelta(hours=2)).isoformat(), "week_resets": (NOW + timedelta(hours=48)).isoformat()}


def test_readings_cut_to_keep(tmp_path):
    state = tmp_path / "state"
    old, recent = NOW - timedelta(days=130), NOW - timedelta(days=10)
    providers.record_reading(state, "claude", windows(1, 1), old)
    providers.record_reading(state, "claude", windows(2, 2), recent, interval=300, keep=120)
    providers.record_reading(state, "claude", windows(3, 3), NOW, interval=300, keep=120)
    assert [r["five_hour"] for r in readings_of(state)] == [2, 3]


def counting(reading_of_call):
    calls = []

    def reader(*args, **kwargs):
        calls.append(args)
        return reading_of_call(len(calls))
    return reader, calls


def test_fresh_reading_reused_without_running_reader(tmp_path):
    loaded, state = load(tmp_path), tmp_path / "state"
    providers.record_reading(state, "claude", windows(10, 20), NOW)
    reader, calls = counting(lambda n: windows(99, 99))
    verdicts = providers.status("worker", loaded, NOW + timedelta(seconds=60), readers(claude=reader, codex=windows(0, 0)), state=state)
    assert calls == [] and verdicts[0].open


def test_old_reading_runs_reader_and_records(tmp_path):
    loaded, state = load(tmp_path), tmp_path / "state"
    providers.record_reading(state, "claude", windows(10, 20), NOW)
    reader, calls = counting(lambda n: windows(30, 20))
    later = NOW + timedelta(seconds=400)
    providers.status("worker", loaded, later, readers(claude=reader, codex=windows(0, 0)), state=state)
    assert len(calls) == 1
    assert [r["five_hour"] for r in claude_readings(state)] == [10, 30]


def test_passed_reset_time_runs_reader(tmp_path):
    loaded, state = load(tmp_path), tmp_path / "state"
    providers.record_reading(state, "claude", windows(90, 20, five_reset=0.01), NOW)
    reader, calls = counting(lambda n: windows(0, 20))
    verdicts = providers.status("worker", loaded, NOW + timedelta(seconds=60), readers(claude=reader, codex=windows(0, 0)), state=state)
    assert len(calls) == 1 and verdicts[0].open


def test_failed_read_not_reused(tmp_path):
    loaded, state = load(tmp_path), tmp_path / "state"

    def fail(n):
        raise UsageError("boom")
    reader, calls = counting(fail)
    found = readers(claude=reader, codex=windows(0, 0))
    providers.status("worker", loaded, NOW, found, state=state)
    providers.status("worker", loaded, NOW + timedelta(seconds=10), found, state=state)
    assert len(calls) == 2 and claude_readings(state) == []


def test_no_state_reads_every_time(tmp_path):
    loaded = load(tmp_path)
    reader, calls = counting(lambda n: windows(10, 20))
    found = readers(claude=reader, codex=windows(0, 0))
    providers.status("worker", loaded, NOW, found)
    providers.status("worker", loaded, NOW + timedelta(seconds=10), found)
    assert len(calls) == 2


def test_zero_setting_reads_every_time(tmp_path):
    loaded, state = load(tmp_path, "[report]\nreading_reuse = 0\n"), tmp_path / "state"
    providers.record_reading(state, "claude", windows(10, 20), NOW)
    reader, calls = counting(lambda n: windows(10, 20))
    providers.status("worker", loaded, NOW + timedelta(seconds=10), readers(claude=reader, codex=windows(0, 0)), state=state)
    assert len(calls) == 1


def test_three_choices_in_a_minute_read_each_provider_once(tmp_path):
    loaded = load(tmp_path, '[providers.claude2]\nkind = "subscription"\nclient = "claude"\nconfig_dir = "~/.claude2"\n'
                  '[providers.claude2.limits]\nfive_hour_max = 80\nweekly_max = 80\nweekly_buffer = 10\n'
                  '[roles.worker]\nmodels = ["claude:sonnet", "claude2:sonnet"]\n')
    state = tmp_path / "state"
    reader, calls = counting(lambda n: windows(10, 10))
    found = readers(claude=reader, codex=windows(0, 0))
    for seconds in (0, 20, 40):
        providers.choose("worker", loaded, NOW + timedelta(seconds=seconds), found, state=state)
    assert len(calls) == 2


def test_closed_by_cached_reading_reports_reopen_time(tmp_path):
    loaded, state = load(tmp_path), tmp_path / "state"
    found = readers(claude=windows(90, 10, five_reset=3), codex=windows(0, 0))
    live = providers.status("worker", loaded, NOW, found, state=state)[0]
    reader, calls = counting(lambda n: windows(0, 0))
    cached = providers.status("worker", loaded, NOW + timedelta(seconds=30), readers(claude=reader, codex=windows(0, 0)), state=state)[0]
    assert calls == [] and not cached.open
    assert (cached.reason, cached.reopens) == (live.reason, live.reopens) and cached.reopens == NOW + timedelta(hours=3)


def test_a_cached_codex_reading_keeps_its_credits_state(tmp_path):
    credits = usage_credits(ordinary_allowed=False, reached_type="primary", has_credits=True)
    loaded, state = load(tmp_path, CODEX_ONLY + '[providers.codex]\ncredits = "allow"\n'), tmp_path / "state"
    providers.status("worker", loaded, NOW, readers(codex=codex_reading(credits, five=40, week=40)), state=state)
    reader, calls = counting(lambda n: windows(0, 0))
    verdict = providers.status("worker", loaded, NOW + timedelta(seconds=30), readers(codex=reader), state=state)[0]
    assert calls == [] and verdict.open and verdict.reason == "on credits"


# --- readings by account -------------------------------------------------------------------------------------------------------

SHARED = ('[providers.claude]\naccount = "team"\n'
          '[providers.claude2]\nkind = "subscription"\nclient = "claude"\naccount = "team"\n')


def line(provider, five, at, **more):
    return {"at": at.isoformat(), "provider": provider, "five_hour": five, "week": 0,
            "five_hour_resets": None, "week_resets": None} | more


def write_lines(state, *lines):
    state.mkdir(parents=True, exist_ok=True)
    (state / "providers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))


def test_account_of_a_provider(tmp_path):
    loaded = load(tmp_path, SHARED)
    assert providers.account_of(loaded, "claude2") == "team"
    assert providers.account_of(loaded, "codex") == "codex"


def test_a_reading_is_written_with_its_account(tmp_path):
    state = tmp_path / "state"
    providers.record_reading(state, "claude", windows(1, 1), NOW, account="team")
    providers.record_reading(state, "codex", windows(1, 1), NOW)
    assert [r["account"] for r in readings_of(state)] == ["team", "codex"]


def test_a_choice_records_the_account_of_its_provider(tmp_path):
    loaded, state = load(tmp_path, SHARED), tmp_path / "state"
    providers.choose("worker", loaded, NOW, readers(claude=windows(10, 20), codex=windows(0, 0)), state=state)
    assert claude_readings(state)[0]["account"] == "team"


def test_two_providers_on_one_account_see_one_newest_window(tmp_path):
    loaded, state = load(tmp_path, SHARED), tmp_path / "state"
    providers.record_reading(state, "claude", windows(10, 20), NOW - timedelta(seconds=60), account="team")
    providers.record_reading(state, "claude2", windows(90, 20), NOW, account="team")
    latest = providers.latest_readings(state, loaded)
    assert latest["claude"] == latest["claude2"] and latest["claude"]["five_hour"] == 90
    stored = providers.stored_readings(state, NOW, loaded)
    assert stored("claude", "claude")[0].used_pct == stored("claude2", "claude")[0].used_pct == 90
    assert providers.cached_reading(state, "claude", "claude", NOW, 300, loaded)[0].used_pct == 90
    reader, calls = counting(lambda n: windows(0, 0))
    verdicts = providers.status("worker", loaded, NOW, readers(claude=reader, codex=windows(0, 0)), state=state)
    assert calls == [] and not verdicts[0].open


def test_different_accounts_never_share_a_reading(tmp_path):
    loaded, state = load(tmp_path, '[providers.claude]\naccount = "one"\n'
                         '[providers.claude2]\nkind = "subscription"\nclient = "claude"\naccount = "two"\n'), tmp_path / "state"
    providers.record_reading(state, "claude", windows(90, 20), NOW, account="one")
    assert set(providers.latest_readings(state, loaded)) == {"claude"}
    assert providers.stored_readings(state, NOW, loaded)("claude2", "claude") is None
    assert providers.cached_reading(state, "claude2", "claude", NOW, 300, loaded) is None


def test_a_line_of_another_account_is_not_the_providers(tmp_path):
    loaded, state = load(tmp_path, SHARED), tmp_path / "state"
    write_lines(state, line("claude", 10, NOW, account="former"))
    assert providers.latest_readings(state, loaded) == {}


def test_a_line_without_account_counts_as_its_providers(tmp_path):
    state = tmp_path / "state"
    write_lines(state, line("claude", 10, NOW))
    assert providers.latest_readings(state, load(tmp_path))["claude"]["five_hour"] == 10
    shared = load(tmp_path, '[providers.claude2]\nkind = "subscription"\nclient = "claude"\naccount = "claude"\n')
    assert providers.latest_readings(state, shared)["claude2"]["five_hour"] == 10


def test_the_newest_line_by_time_wins_over_a_later_one(tmp_path):
    loaded, state = load(tmp_path, SHARED), tmp_path / "state"
    write_lines(state, line("claude", 90, NOW, account="team"),
                line("claude2", 10, NOW - timedelta(seconds=60), account="team"))
    assert providers.latest_readings(state, loaded)["claude2"]["five_hour"] == 90


def test_of_lines_with_one_time_the_later_one_wins(tmp_path):
    loaded, state = load(tmp_path, SHARED), tmp_path / "state"
    write_lines(state, line("claude", 90, NOW, account="team"), line("claude2", 10, NOW, account="team"))
    assert providers.latest_readings(state, loaded)["claude"]["five_hour"] == 10


# --- model rules named in the command and kept out of the way without them ------------------------------------------------------

RULE = '[model_rules.night]\nwhen = "role == \'worker\'"\naction = "prepend"\nmodels = ["codex:terra"]\n'


def test_engine_providers_prints_rules_and_notes(tmp_path):
    loaded = load(tmp_path, RULE + '[model_rules.gone]\nwhen = "has_reading(\'claude\') && used(\'claude\', \'week\') > 50"\n'
                  'action = "remove"\nmodels = ["codex:terra"]\n')
    lines = []
    providers.report(["worker"], loaded, lines.append, readers(claude=windows(10, 10), codex=windows(0, 0)), state=tmp_path / "state")
    assert "rules: night" in lines
    assert lines[-1] == "worker: codex:terra"


def test_report_prints_a_note_for_a_rule_with_no_reading(tmp_path):
    loaded = load(tmp_path, '[model_rules.cold]\nwhen = "used(\'claude\', \'week\') > 50"\naction = "remove"\nmodels = ["codex:terra"]\n')
    lines = []
    providers.report(["worker"], loaded, lines.append, readers(claude=windows(10, 10), codex=windows(0, 0)), state=tmp_path / "state")
    assert any("not evaluated" in line and "claude" in line for line in lines), lines
    assert not any(line.startswith("rules:") for line in lines)


def test_without_rules_the_output_is_unchanged(tmp_path):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    providers.record_reading(state, "claude", windows(99, 99), NOW - timedelta(minutes=1))      # stale, conflicts with the live reader
    plain, with_state = [], []
    live = readers(claude=windows(10, 10), codex=windows(0, 0))
    providers.report(["worker"], loaded, plain.append, live)
    providers.report(["worker"], loaded, with_state.append, live, state=state)
    assert plain == with_state
    assert plain[-1] == "worker: claude:sonnet" and not any(line.startswith("rules:") for line in plain)


def test_report_evaluates_rules_once(tmp_path, monkeypatch):
    loaded = load(tmp_path, RULE)
    real, calls = providers.plan, []

    def spy(*args, **kwargs):
        calls.append(1)
        edited = real(*args, **kwargs)
        return edited if len(calls) == 1 else __import__("vataga.engine.model_rules", fromlist=["Edited"]).Edited(["claude:sonnet"], (), ())
    monkeypatch.setattr(providers, "plan", spy)
    lines = []
    providers.report(["worker"], loaded, lines.append, readers(claude=windows(10, 10), codex=windows(0, 0)), state=tmp_path / "state")
    assert len(calls) == 1
    assert "rules: night" in lines and lines[-1] == "worker: codex:terra" and any("codex:terra  open" in l for l in lines)


# --- tiers and tier_min ------------------------------------------------------------------------------------------------------------

from vataga.engine import model_rules, run
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref
from tests.engine.test_run import REPOSITORY, Agent, Git, Host, Tracker, World

ACCOUNTS = """
[providers.claude-personal]
kind = "subscription"
[providers.codex-work]
kind = "subscription"
[providers.box]
kind = "local"
url = "http://127.0.0.1:1/v1"
timeout = 2
"""
# `api_key` providers: open or closed by settings alone, no reader and no network
PAID = """
[skills]
adapter = "none"
[providers.one]
kind = "api_key"
budget = 1
spent = {spent}
[providers.two]
kind = "api_key"
budget = 1
spent = {spent}
[providers.box]
kind = "local"
url = "http://127.0.0.1:1/v1"
timeout = 2
[roles.worker]
tier_min = "standard"
models = ["one:sonnet", "two:terra", "box:q"]
"""
LOWER = """
[model_rules.cheap]
when = "role == 'worker'"
roles = ["worker"]
action = "replace"
models = ["box:q"]
"""


def test_tier_is_by_model_name_whatever_account(tmp_path):
    loaded = load(tmp_path, ACCOUNTS)
    assert providers.tier_of(loaded, "claude-personal:opus") == "strongest"
    assert providers.tier_of(loaded, "codex-work:sol") == "strongest"
    assert providers.tier_of(loaded, "claude:sonnet") == providers.tier_of(loaded, "codex:terra") == "standard"


def test_local_provider_models_are_local(tmp_path):
    loaded = load(tmp_path, ACCOUNTS)
    assert providers.tier_of(loaded, "box:anything") == providers.tier_of(loaded, "box:opus") == "local"
    assert providers.tier_of(loaded, "box:q") == loaded.value("tiers")[-1]


def test_shipped_floors(tmp_path):
    loaded = load(tmp_path)
    assert loaded.value("tiers") == ["strongest", "standard", "local"]
    assert {role: loaded.value(f"roles.{role}.tier_min") for role in loaded.names("roles")} == {
        "worker": "local", "fixer": "local", "reviewer": "standard", "orchestrator": "standard", "triage": "standard",
        "qa": "standard", "splitter": "standard", "pr reviewer": "standard"}


@pytest.mark.parametrize("machine, path", [
    ('[roles.worker]\nmodels = ["claude:mystery"]\n', "roles.worker.models"),
    ('[model_rules.r]\naction = "append"\nmodels = ["claude:mystery"]\n', "model_rules.r.models"),
])
def test_model_without_tier_refused_at_load(tmp_path, machine, path):
    with pytest.raises(settings.SettingsError) as raised:
        load(tmp_path, machine)
    assert raised.value.path == path and "model_tiers.mystery" in str(raised.value)


def test_a_model_a_rule_only_removes_needs_no_tier(tmp_path):
    load(tmp_path, '[model_rules.r]\naction = "remove"\nmodels = ["claude:mystery"]\n')


@pytest.mark.parametrize("machine, path", [
    ('[model_tiers]\nopus = "best"\n', "model_tiers.opus"),
    ('[roles.reviewer]\ntier_min = "best"\n', "roles.reviewer.tier_min"),
    ('tiers = ["strongest", "strongest", "standard", "local"]\n', "tiers"),
])
def test_a_tier_that_is_none_of_tiers_is_refused(tmp_path, machine, path):
    with pytest.raises(settings.SettingsError) as raised:
        load(tmp_path, machine)
    assert raised.value.path == path


def test_role_whose_reachable_models_never_meet_floor_refused(tmp_path):
    with pytest.raises(settings.SettingsError) as raised:
        load(tmp_path, '[roles.reviewer]\ntier_min = "strongest"\n')
    assert raised.value.path == "roles.reviewer.tier_min" and "claude:sonnet" in str(raised.value)
    loaded = load(tmp_path, '[roles.reviewer]\ntier_min = "strongest"\n'
                            '[model_rules.up]\nroles = ["reviewer"]\naction = "prepend"\nmodels = ["claude:opus"]\n')
    assert model_rules.reachable(loaded, "reviewer") == ["claude:sonnet", "codex:terra", "claude:opus"]
    assert model_rules.reachable(loaded, "worker") == ["claude:sonnet", "codex:terra"]


def test_a_model_below_the_floor_is_never_picked_nor_read(tmp_path):
    loaded = load(tmp_path, PAID.format(spent=1))
    result = providers.choose("worker", loaded, NOW, readers(local=lambda *a: pytest.fail("read below the floor")))
    assert isinstance(result, providers.Wait) and (result.cause, result.rules) == ("pool", ())
    assert [reason.partition(":")[0] for reason in result.reasons] == ["one", "two"]
    assert "below tier_min standard" in providers.status("worker", loaded, NOW)[2].reason


def test_replace_rule_cannot_lower_below_floor(tmp_path):
    loaded = load(tmp_path, PAID.format(spent=0) + LOWER)
    result = providers.choose("worker", loaded, NOW, readers(local=endpoint.Reading(True, "ok")))
    assert isinstance(result, providers.Wait) and (result.cause, result.rules) == ("settings", ("cheap",))


def stepped(tmp_path, machine):
    """The entries of a task stepped until its worker waits for a model."""
    world = World(tmp_path)
    engine = run.Engine(load(tmp_path, machine), REPOSITORY, Tracker(world), Host(world), Git(world),
                        Agent(world, {"worker": [("done", {})]}, running=1), state=tmp_path / "state")
    for _ in range(10):
        outcome = run.step(engine, Ref(REPOSITORY, "task", "7", ""))
        if "no model is open" in outcome.note:
            break
    return engine, outcome, Journal(REPOSITORY, "7", tmp_path / "state")


def test_closed_eligible_pools_wait_for_pool(tmp_path):
    engine, outcome, journal = stepped(tmp_path, PAID.format(spent=1))
    assert outcome.retry
    run.step(engine, Ref(REPOSITORY, "task", "7", ""))
    entries = journal.read()
    [waiting] = [e for e in entries if e.get("waiting") == "worker"]
    assert (waiting["waiting_for"], waiting["tier_min"], waiting["pools"]) == ("pool", "standard", ["one", "two"])
    [notice] = [e["notice"] for e in entries if "notice" in e]
    assert "worker" in notice and "one, two" in notice


def test_conditional_rule_leaving_only_lower_tiers_waits_for_settings(tmp_path):
    engine, outcome, journal = stepped(tmp_path, PAID.format(spent=0) + LOWER)
    assert not outcome.retry
    [waiting] = [e for e in journal.read() if e.get("waiting") == "worker"]
    assert (waiting["waiting_for"], waiting["rules"]) == ("settings", ["cheap"])
    [notice] = [e["notice"] for e in journal.read() if "notice" in e]
    assert "worker" in notice and "cheap" in notice


BUSY = ('\n[model_rules.busy]\nwhen = "true"\nroles = ["worker"]\naction = "remove"\n'
        'models = ["one:sonnet", "two:terra", "box:q"]\n')


def test_a_list_the_rules_emptied_waits_for_a_pool(tmp_path):
    """A rule's condition reads live state and may clear by itself: the poll tries again, no settings change is asked for."""
    engine, outcome, journal = stepped(tmp_path, PAID.format(spent=0) + BUSY)
    assert outcome.retry
    [waiting] = [e for e in journal.read() if e.get("waiting") == "worker"]
    assert (waiting["waiting_for"], waiting["pools"]) == ("pool", [])
    [notice] = [e["notice"] for e in journal.read() if "notice" in e]
    assert "busy" in notice and "settings change" not in notice and "tier" not in notice


NIGHT = """
[roles.worker]
tier_min = "strongest"
models = ["one:sonnet"]
[model_rules.night]
when = "false"
roles = ["worker"]
action = "prepend"
models = ["one:opus"]
"""


@pytest.mark.parametrize("other, matched", [
    ("", ()),
    ('[model_rules.keep]\naction = "remove"\nmodels = ["one:terra"]\n', ("keep",)),
])
def test_a_rule_that_may_still_add_a_high_enough_model_is_waited_for_by_the_poll(tmp_path, other, matched):
    machine = PAID.format(spent=0).split("[roles.worker]")[0] + NIGHT + other
    result = providers.choose("worker", load(tmp_path, machine), NOW)
    assert isinstance(result, providers.Wait)
    assert (result.cause, result.rules, result.adds) == ("pool", matched, ("night",))
    engine, outcome, journal = stepped(tmp_path, machine)
    assert outcome.retry
    [waiting] = [e for e in journal.read() if e.get("waiting") == "worker"]
    assert (waiting["waiting_for"], waiting["tier_min"], waiting["pools"]) == ("pool", "strongest", [])
    [notice] = [e["notice"] for e in journal.read() if "notice" in e]
    assert "night" in notice and "strongest" in notice and "settings change" not in notice


MANAGED = ('[providers.box]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/m/q.gguf"\nwindow = 4096\n'
           '[roles.worker]\nmodels = ["box:q"]\n')


def managed(tmp_path, monkeypatch, **fields):
    """A managed provider `box` whose runtime is a fake that reports the state file and counts its checks."""
    calls = []

    class Fake:
        name, can, needs, refuses = "system", frozenset({"window", "slots", "port", "idle_unload"}), (), ()

        def check(self, loaded, provider, state):
            calls.append(provider)
            found = runtimes.read(state, provider)
            return runtimes.RuntimeState(found["state"], found["url"], found.get("reason"), NOW.isoformat())

    monkeypatch.setitem(runtimes.RUNTIMES, "system", Fake())
    state = tmp_path / "state"
    runtimes.update(state, "box", lambda found: {**found, **fields})
    return load(tmp_path, MANAGED + '[model_tiers]\n'), state, calls


def box(loaded, state, **kwargs):
    return providers.status("worker", loaded, NOW, state=state, **kwargs)[0]


def test_a_stopped_managed_provider_is_open(tmp_path, monkeypatch):
    loaded, state, calls = managed(tmp_path, monkeypatch)
    assert box(loaded, state).open and calls == ["box"]


def test_a_failed_attempt_closes_the_provider_until_retry_after(tmp_path, monkeypatch):
    attempt = {"at": (NOW - timedelta(seconds=100)).isoformat(), "result": "failed", "reason": "no memory", "seconds": 1.0}
    loaded, state, _ = managed(tmp_path, monkeypatch, attempt=attempt)
    verdict = box(loaded, state)
    assert (verdict.open, verdict.reason, verdict.reopens) == (False, "start failed: no memory", NOW + timedelta(seconds=500))
    old = {**attempt, "at": (NOW - timedelta(seconds=601)).isoformat()}
    runtimes.update(state, "box", lambda found: {**found, "attempt": old})
    assert box(loaded, state).open


def test_a_failed_state_closes_the_provider_with_its_reason(tmp_path, monkeypatch):
    loaded, state, _ = managed(tmp_path, monkeypatch, state="failed", reason="the server does not answer /health")
    verdict = box(loaded, state)
    assert (verdict.open, verdict.reason) == (False, "the server does not answer /health")


def test_starting_places_fill_the_slots_but_not_the_one_of_the_caller(tmp_path, monkeypatch):
    loaded, state, _ = managed(tmp_path, monkeypatch, starting={"mine": {"since": datetime.now(timezone.utc).isoformat()}})
    assert box(loaded, state).reason == "all 1 slots in use" and not box(loaded, state).open
    assert box(loaded, state, starting_of="mine").open


def test_a_stored_verdict_never_runs_the_check(tmp_path, monkeypatch):
    loaded, state, calls = managed(tmp_path, monkeypatch)
    assert providers.provider_status(loaded, "box", NOW, stored=lambda *a: None, state=state).open
    assert calls == []


def test_a_demoted_model_is_picked_only_when_no_other_is_open(tmp_path):
    loaded = load(tmp_path)
    open_ = readers(claude=windows(10, 10), codex=windows(0, 0))
    assert providers.choose("worker", loaded, NOW, open_, demote=("claude:sonnet",)).model == "codex:terra"
    only = readers(claude=windows(10, 10), codex=windows(100, 100))
    assert providers.choose("worker", loaded, NOW, only, demote=("claude:sonnet",)).model == "claude:sonnet"
