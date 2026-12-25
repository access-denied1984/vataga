"""The settings of the core (Contract): the keys, and the refusal of a pull that is not handed over."""
import pytest

from vataga import shipped
from vataga.engine import settings


def load(tmp_path, text, repository=None):
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(text)
    return settings.load(repository, tmp_path / "machine.toml", shipped=shipped.DIR)


def test_the_shipped_core_settings(tmp_path):
    loaded = load(tmp_path, "")
    assert [loaded.value(f"core.{key}") for key in ("step_timeout", "spare_threads", "watch_interval", "run_check_interval", "events_keep")] == [1800, 4, 1, 30, 10000]


@pytest.mark.parametrize("key, low", [("step_timeout", 60), ("spare_threads", 1), ("watch_interval", 1), ("run_check_interval", 5), ("events_keep", 100)])
def test_a_core_key_below_its_minimum_is_refused(tmp_path, key, low):
    with pytest.raises(settings.SettingsError, match=f"core.{key}"):
        load(tmp_path, f"[core]\n{key} = {low - 1}\n")


def test_a_pulled_repository_that_is_handed_over_loads(tmp_path):
    loaded = load(tmp_path, '[repositories.alpha]\nengine = "new"\ncore = "pull"\n', "alpha")
    assert loaded.value("repositories.alpha.core") == "pull"


def test_the_key_core_is_never_refused_and_hands_nothing_over(tmp_path):
    loaded = load(tmp_path, '[repositories.alpha]\ncore = "pull"\n')
    assert not settings.handed_over(loaded, "alpha") and [key for _, key in loaded.dead_keys()] == ["repositories.alpha.core"]


def test_only_pull_is_a_value_of_core(tmp_path):
    with pytest.raises(settings.SettingsError, match="repositories.alpha.core"):
        load(tmp_path, '[repositories.alpha]\nengine = "new"\ncore = "push"\n')


def test_a_pulled_repository_on_the_hub_alone_loads(tmp_path):
    load(tmp_path, '[machine]\nname = "hub"\n[repositories.alpha]\nengine = "new"\ncore = "pull"\non = ["hub"]\n')
