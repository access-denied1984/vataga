"""`run_failures.*`: the shipped table of decision 2 of ADR 0009 and what the load refuses."""
import pytest

from vataga import shipped
from vataga.engine import settings

KINDS = ("limit", "unavailable", "auth", "too large", "no result", "client", "lost")


def load(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(text)
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def test_the_shipped_table_is_the_one_of_the_decision(tmp_path):
    loaded = load(tmp_path)
    row = lambda kind: tuple(loaded.value(f"run_failures.{kind}.{key}") for key in ("closes", "lasts", "pause", "backoff", "pause_max", "again", "resume", "notice"))
    assert row("limit") == ("provider", "time", 600, 2, 3600, True, True, "held")
    assert row("unavailable") == ("provider", "time", 120, 2, 1800, True, True, "held")
    assert row("auth") == ("provider", "released", 0, 1, 0, True, False, "always")
    assert row("too large") == ("model", "step", 0, 1, 0, True, False, None)
    assert row("no result") == ("nothing", "time", 0, 1, 0, False, False, None)
    assert row("client") == ("nothing", "time", 0, 1, 0, False, False, None)
    assert row("lost") == ("nothing", "time", 0, 1, 0, True, True, None)
    assert "{kind}" in loaded.value("run_failures.continue_prompt")


def test_a_kind_that_is_not_known_stops_the_load(tmp_path):
    with pytest.raises(settings.SettingsError, match=r"run_failures\.timeout"):
        load(tmp_path, "[run_failures.timeout]\ncloses = \"provider\"\n")


@pytest.mark.parametrize("kind", ["client", "no result", "too large", "lost"])
def test_a_notice_of_a_kind_that_keeps_no_hold_stops_the_load(tmp_path, kind):
    with pytest.raises(settings.SettingsError, match=rf"run_failures\.{kind}\.notice"):
        load(tmp_path, f'[run_failures."{kind}"]\nnotice = "always"\n')


def test_a_notice_of_a_kind_made_to_close_something_is_allowed(tmp_path):
    loaded = load(tmp_path, '[run_failures.client]\ncloses = "provider"\nnotice = "always"\n')
    assert loaded.value("run_failures.client.notice") == "always"


def test_a_notice_of_a_kind_that_lasts_a_step_stops_the_load(tmp_path):
    with pytest.raises(settings.SettingsError, match=r"run_failures\.limit\.notice"):
        load(tmp_path, '[run_failures.limit]\nlasts = "step"\n')


@pytest.mark.parametrize("line", ['closes = "everything"', 'lasts = "forever"', "pause = -1", "backoff = 0.5", "pause_max = -1", 'again = "yes"', 'resume = 1', 'notice = "never"'])
def test_a_value_out_of_its_range_stops_the_load(tmp_path, line):
    key = line.split(" ")[0]
    with pytest.raises(settings.SettingsError, match=rf"run_failures\.limit\.{key}"):
        load(tmp_path, f"[run_failures.limit]\n{line}\n")


def test_the_continue_prompt_takes_only_kind_and_detail(tmp_path):
    with pytest.raises(settings.SettingsError, match=r"run_failures\.continue_prompt"):
        load(tmp_path, '[run_failures]\ncontinue_prompt = "go on {when}"\n')
