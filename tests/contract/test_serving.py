"""What serves a machine is what the examples run: `vataga engine core` starts an engine of `SERVING`, and no other."""
import pytest

from tests.contract import stand
from vataga import cli


class Started(BaseException):
    """Raised in place of the first turn: it says which class would serve."""


def served(monkeypatch, tmp_path):
    """The class of the engine the command makes, caught as it is made."""
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(stand.SETTINGS)

    def caught(self, *args, **kwargs):
        raise Started(type(self))
    for one in stand.SERVING:
        monkeypatch.setattr(one, "__init__", caught)
    with pytest.raises(Started) as found:
        cli.main(["--config", str(machine), "engine", "core"])
    return found.value.args[0]


def test_the_command_starts_an_engine_the_examples_run(monkeypatch, tmp_path):
    assert served(monkeypatch, tmp_path) in stand.SERVING


def test_another_engine_in_its_place_is_noticed(monkeypatch, tmp_path):
    from vataga.dispatch.adapters import serve
    other = type("Other", (serve.Core,), {})
    monkeypatch.setattr(serve, "Core", other)
    assert served(monkeypatch, tmp_path) not in stand.SERVING
