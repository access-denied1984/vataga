"""`sources.<adapter>.budget` and `sources.notice_after` (ADR 0016, Contract: Settings)."""
import pytest

from vataga import shipped
from vataga.engine import settings


def load(folder, text=""):
    (folder / "engine.toml").write_text(text)
    return settings.load(None, folder / "machine.toml", shipped=shipped.DIR)


def test_github_and_forgejo_ship_a_budget_and_a_reserve_for_writes(tmp_path):
    loaded = load(tmp_path)
    assert [loaded.source_value("github", f"budget.{key}") for key in ("requests", "window", "writes_reserve")] == [4000, 3600, 200]
    assert [loaded.source_value("forgejo", f"budget.{key}") for key in ("requests", "window", "writes_reserve")] == [3000, 3600, 150]


def test_an_adapter_that_sets_no_budget_has_none(tmp_path):
    assert load(tmp_path).source_value("tracko", "budget.requests") is None


def test_a_plugin_sets_its_budget_beside_its_poll_interval(tmp_path):
    loaded = load(tmp_path, "[sources.tracko]\npoll_interval = 120\n[sources.tracko.budget]\nrequests = 60\nwindow = 60\n")
    assert (loaded.source_value("tracko", "budget.requests"), loaded.source_value("tracko", "budget.window"),
            loaded.source_value("tracko", "poll_interval")) == (60, 60, 120)


def test_the_notice_after_is_shipped_and_set_in_the_sources_table(tmp_path):
    assert load(tmp_path).value("sources.notice_after") == 600
    assert load(tmp_path, "[sources]\nnotice_after = 30\n").value("sources.notice_after") == 30


@pytest.mark.parametrize("text", ["[sources.github.budget]\nrequests = 0\n", "[sources.github.budget]\nwindow = 0\n",
                                  "[sources.github.budget]\nwrites_reserve = -1\n", "[sources]\nnotice_after = -1\n",
                                  "[sources.github.budget]\nbogus = 1\n"])
def test_a_budget_out_of_range_or_with_an_unknown_key_is_refused(tmp_path, text):
    with pytest.raises(settings.SettingsError):
        load(tmp_path, text)
