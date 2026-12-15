"""The `hermes` runtime is a known name that load refuses with the recorded reason (runtimes/hermes.py)."""
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import runtimes, settings

RECORDED = Path(__file__).parent / "data" / "hermes_runtime_recorded.txt"
REASON = "hermes cannot be used: the stock router sets its own window and retries failed loads until GPU memory runs out"
TIERS = '\n[model_tiers]\nq = "local"\n'


def load(tmp_path, text):
    return settings.load(None, tmp_path / "machine.toml", text + TIERS, shipped=shipped.DIR)


def test_hermes_runtime_refused_at_load(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[providers.h]\nkind = "local"\nruntime = "hermes"\n[roles.worker]\nmodels = ["h:q"]\n')
    assert "providers.h.runtime" in str(error.value) and REASON in str(error.value)
    assert "not a runtime" not in str(error.value)
    assert REASON in RECORDED.read_text()


def test_hermes_refused_through_the_default(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[provider_defaults]\nruntime = "hermes"\n[providers.h]\nkind = "local"\nurl = "http://127.0.0.1:1/v1"\n')
    assert REASON in str(error.value)


def test_other_runtimes_unchanged(tmp_path):
    assert set(runtimes.RUNTIMES) == {"external", "hermes", "system"}
    loaded = load(tmp_path, '[providers.l]\nkind = "local"\nurl = "http://127.0.0.1:1/v1"\ntimeout = 5\n[roles.worker]\nmodels = ["l:q"]\n')
    assert runtimes.of(loaded, "l").name == "external"
    with pytest.raises(settings.SettingsError, match="providers.l.runtime"):
        load(tmp_path, '[providers.l]\nkind = "local"\nurl = "http://127.0.0.1:1/v1"\nruntime = "nope"\n')
