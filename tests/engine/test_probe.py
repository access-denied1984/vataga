"""`probe.run` starts its role with the effort of the settings."""
import pytest

from vataga import shipped
from vataga.engine import agents, probe, settings
from vataga.engine.agent import FINISHED


class Agent:
    def __init__(self):
        self.efforts = []

    def start(self, role, model, folder, prompt, effort="medium"):
        self.efforts.append(effort)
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
