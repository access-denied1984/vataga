from datetime import datetime, timezone
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import run, settings
from vataga.engine.fleet.hub import Hub
from vataga.engine.fleet.placement import Candidate, allowed, choose
from vataga.engine.fleet.ports import Elsewhere, Here, Hold
from vataga.engine.refs import Ref
from vataga.engine.scheme_flow import SchemeFlow

REF = Ref("owner/app", "task", "12")


def load(tmp_path, text=""):
    return settings.load(None, tmp_path / "machine.toml", text, shipped=shipped.DIR)


def cand(name, online=True, free=1, repositories=("owner/app",), models=("p:m",)):
    return Candidate(name, online, frozenset(repositories), free, frozenset(models))


def repo(body):
    return f'[repositories."owner/app"]\n{body}\n'


def test_default_is_hub_only(tmp_path):
    loaded = load(tmp_path)
    assert allowed(loaded, "alpha", "owner/app", "task") == ["alpha"]
    assert choose(loaded, "alpha", REF, {}, [cand("alpha"), cand("beta")]) == Here()


def test_machines_and_on_intersect(tmp_path):
    loaded = load(tmp_path, repo('machines=["alpha","beta"]\non=["beta","gamma"]'))
    assert allowed(loaded, "alpha", "owner/app", "task") == ["beta"]


def test_on_adds_beta(tmp_path):
    loaded = load(tmp_path, repo('machines=["alpha","beta"]\non=["alpha","beta"]'))
    assert allowed(loaded, "alpha", "owner/app", "task") == ["alpha", "beta"]


def test_newly_allowed_is_off(tmp_path):
    loaded = load(tmp_path, repo('machines=["alpha","beta"]'))
    assert allowed(loaded, "alpha", "owner/app", "task") == ["alpha"]
    loaded = load(tmp_path, repo('machines=["beta"]'))
    placement = choose(loaded, "alpha", REF, {}, [cand("alpha"), cand("beta")])
    assert placement == Hold("no machine on for owner/app: beta off")


def test_workflow_and_role_narrow(tmp_path):
    text = repo('machines=["alpha","beta","gamma"]\non=["alpha","beta","gamma"]') + '[repositories."owner/app".workflows.task]\nmachines=["beta","gamma"]\n[roles.worker]\nmachines=["gamma"]\n'
    loaded = load(tmp_path, text)
    assert allowed(loaded, "alpha", "owner/app", "task") == ["beta", "gamma"]
    placement = choose(loaded, "alpha", REF, {"worker": ["p:m"]}, [cand("alpha"), cand("beta"), cand("gamma")])
    assert placement == Elsewhere("gamma")


def test_prefer_then_free_slots(tmp_path):
    loaded = load(tmp_path, repo('machines=["alpha","beta","gamma"]\non=["alpha","beta","gamma"]'))
    candidates = [cand("alpha", free=1), cand("beta", free=2), cand("gamma", free=3)]
    assert choose(loaded, "alpha", REF, {}, candidates) == Elsewhere("gamma")
    loaded = load(tmp_path, repo('machines=["alpha","beta","gamma"]\non=["alpha","beta","gamma"]\nprefer=["beta"]'))
    assert choose(loaded, "alpha", REF, {}, candidates) == Elsewhere("beta")


def test_hold_reason_lists_each_machine(tmp_path):
    names = '["alpha","beta","gamma","delta","eps"]'
    loaded = load(tmp_path, repo(f'machines={names}\non=["alpha","beta","gamma","delta"]'))
    candidates = [cand("alpha", free=0), cand("beta", online=False), cand("gamma", repositories=()), cand("delta", models=()), cand("eps")]
    placement = choose(loaded, "alpha", REF, {"worker": ["p:x"]}, candidates)
    assert placement == Hold("no machine on for owner/app: alpha no model for role worker, beta offline, gamma no clone, delta no model for role worker, eps off")


def test_offline_preferred_falls_to_next_on(tmp_path):
    loaded = load(tmp_path, repo('machines=["alpha","beta"]\non=["alpha","beta"]\nprefer=["beta"]'))
    assert choose(loaded, "alpha", REF, {}, [cand("alpha"), cand("beta", online=False)]) == Here()


def test_no_model_for_role(tmp_path):
    loaded = load(tmp_path)
    placement = choose(loaded, "alpha", REF, {"worker": ["p:x", "q:y"]}, [cand("alpha")])
    assert placement == Hold("no machine on for owner/app: alpha no model for role worker")


def test_the_models_a_machine_must_offer_are_those_at_or_above_the_floor(tmp_path, monkeypatch):
    """A role's list with nothing that high stays whole: the machine that takes it records the wait for the settings."""
    (tmp_path / "engine.toml").write_text('[providers.box]\nkind = "local"\nurl = "http://127.0.0.1:1/v1"\ntimeout = 2\n'
                                          '[roles.worker]\ntier_min = "standard"\nmodels = ["claude:sonnet", "box:q"]\n'
                                          '[model_rules.cheap]\nroles = ["worker"]\naction = "replace"\nmodels = ["box:q"]\n'
                                          'when = "hour == 3"\n')
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    flow = SchemeFlow.__new__(SchemeFlow)
    flow.scheme = SimpleNamespace(nodes={"worker": None})
    flow.role_of_node = lambda node: node
    monkeypatch.setattr(run, "workflow_of", lambda engine, ref: flow)
    at = lambda hour: SimpleNamespace(loaded=loaded, now=lambda: datetime(2026, 12, 4, hour, tzinfo=timezone.utc))
    found = Hub.__new__(Hub)
    found.state = tmp_path / "state"
    assert found.roles_models(at(12), None) == {"worker": ["claude:sonnet"]}
    assert found.roles_models(at(3), None) == {"worker": ["box:q"]}


def test_rank_default_is_prefer_then_slots(tmp_path):
    loaded = load(tmp_path)
    assert loaded.value("placement.rank") == ["prefer", "slots"]
    body = repo('machines=["alpha","beta","gamma"]\non=["alpha","beta","gamma"]\nprefer=["gamma"]')
    candidates = [cand("alpha", free=1), cand("beta", free=5), cand("gamma", free=1)]
    assert choose(load(tmp_path, body), "alpha", REF, {}, candidates) == Elsewhere("gamma")


def test_rank_models_prefers_laptop_for_worker(tmp_path, monkeypatch):
    """Through `Hub.place`: the model that comes first in the role's list wins over the machine with more slots."""
    from vataga.engine.fleet import admission, claims
    text = ('[placement]\nrank = ["models", "prefer", "slots"]\n'
            + repo('machines=["hub","laptop"]\non=["hub","laptop"]'))
    loaded = load(tmp_path, text)
    found = Hub.__new__(Hub)
    found.name = "hub"
    found.state = tmp_path / "state"
    found.holder = lambda reference: None
    found.term = lambda: 1
    found.roles_models = lambda engine, ref, daemon=None: {"worker": ["local:big", "claude:sonnet"]}
    found.runners = lambda: [cand("laptop", free=1, models=("local:big", "claude:sonnet"))]
    daemon = SimpleNamespace(known={"owner/app#task-12": SimpleNamespace(ref=REF)}, served=lambda: ["owner/app"],
                             takes_slot=lambda reference: True, engine=lambda repository: SimpleNamespace(loaded=loaded))
    monkeypatch.setattr(claims, "admission", lambda state: __import__("contextlib").nullcontext())
    monkeypatch.setattr(admission, "grant_if_clear", lambda state, reference, machine, term: None)
    # the hub has no `local` provider: it offers only `claude:sonnet`, the laptop also `local:big`
    assert found.place(daemon, "owner/app#task-12", False, 3) == Elsewhere("laptop")
    plain = load(tmp_path, repo('machines=["hub","laptop"]\non=["hub","laptop"]'))
    daemon.engine = lambda repository: SimpleNamespace(loaded=plain)
    assert found.place(daemon, "owner/app#task-12", False, 3) == Here()


def test_rank_unknown_key_refused(tmp_path):
    import pytest
    for bad in ('["nope"]', '[]', '["slots","slots"]'):
        with pytest.raises(settings.SettingsError):
            load(tmp_path, f"[placement]\nrank = {bad}\n")


def test_slots_rank_ignores_prefer(tmp_path):
    text = '[placement]\nrank=["slots"]\n' + repo('machines=["alpha","beta"]\non=["alpha","beta"]\nprefer=["alpha"]')
    assert choose(load(tmp_path, text), "alpha", REF, {}, [cand("alpha", free=10), cand("beta", free=1)]) == Here()


def test_duplicate_list_validation_and_schema(tmp_path):
    loaded = load(tmp_path, '[web]\nsettings_edit=["local", "local"]\n')
    assert loaded.value("web.settings_edit") == ["local", "local"]
    rank = settings.schema()["properties"]["placement"]["properties"]["rank"]
    assert rank["uniqueItems"] is True
