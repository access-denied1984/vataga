"""The suite does not depend on the machine it runs on: no test reads or writes the machine's engine state, and no test
starts a real client to describe it (tests/conftest.py)."""
import pytest

from vataga import shipped
from vataga.engine import describe, settings
from vataga.engine.journal import state_root


def test_the_state_folder_is_the_tests_own(tmp_path_factory):
    assert state_root().is_relative_to(tmp_path_factory.getbasetemp())


def test_describe_starts_no_client(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    found = describe.of(loaded, "claude", {"binary": str(tmp_path / "no-such-client")}, 0.0)
    assert isinstance(found, dict) and found["protocol"] == 1 and found["capabilities"]["isolates"]


def test_an_adapter_with_its_own_program_is_described_for_real(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", '[agents.claude]\nprogram = ["/no/such/adapter"]\n', shipped=shipped.DIR)
    assert isinstance(describe.of(loaded, "claude", {}, 0.0), str)


def test_the_stand_in_lists_every_skill_a_shipped_role_names(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    named = {skill for key in loaded.values if key.startswith("roles.") and key.endswith(".skills") for skill in loaded.value(key)}
    found = describe.of(loaded, "codex", {"binary": "codex"}, 0.0)
    assert isinstance(found, dict)
    listed = found["skills"]
    assert named and all(any(entry == name or entry.endswith(f":{name}") for entry in listed) for name in named)


@pytest.mark.real_describe
def test_a_test_may_ask_for_the_real_describe(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    found = describe.of(loaded, "claude", {"binary": str(tmp_path / "no-such-client")}, 0.0)
    assert isinstance(found, str)       # the real program ran and could not start the missing client
