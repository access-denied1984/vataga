"""`probe.run` starts its role with the effort of the settings."""
import pytest

from vataga import shipped
from vataga.engine import agents, probe, settings
from vataga.engine.agent import FINISHED


class Agent:
    def __init__(self):
        self.efforts = []

    def start(self, spec, handle=None):
        self.efforts.append(spec.effort)
        return "h"

    def poll(self, handle):
        return FINISHED

    def result(self, handle):
        return {"verdict": "go"}


@pytest.mark.parametrize("effort", ["high", None])
def test_probe_uses_role_effort_and_has_no_fallback(tmp_path, monkeypatch, effort):
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n[roles.reviewer]\neffort = "high"\n')
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    if effort is None:      # past the load check: the probe must not make one up
        del loaded.values["roles.reviewer.effort"]
    agent = Agent()
    monkeypatch.setattr(agents, "connect", lambda *args, **kwargs: agent)
    probe.run("reviewer", "claude:sonnet", str(tmp_path), loaded, out=lambda line: None)
    assert agent.efforts == [effort]


@pytest.mark.parametrize("model, expected", [("claude:sonnet", "end with your result as one JSON object"), ("hermes:m", "end with your result as one JSON object")])
def test_role_probe_uses_finish_text(tmp_path, monkeypatch, model, expected):
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n[providers.hermes]\nagent = "hermes"\n')
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    started = []

    class Seen(Agent):
        def start(self, spec, handle=None):
            started.append(spec.prompt)
            return "h"
    monkeypatch.setattr(agents, "connect", lambda *args, **kwargs: Seen())
    probe.run("reviewer", model, str(tmp_path), loaded, out=lambda line: None)
    assert expected in started[0] and started[0].rstrip().endswith(agents.finish_text(loaded, model, loaded.value("roles.reviewer.verdicts")).rstrip())
