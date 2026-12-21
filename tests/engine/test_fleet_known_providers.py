"""F2a: the providers other machines reported (C15) reach settings on the hub and on every runner through `fleet-providers.json` (C16)."""
import json
import threading
from datetime import datetime, timezone

import pytest

from tests.engine.test_fleet_runner import BASE, TOKEN, FakeHub, World, until
from vataga import shipped
from vataga.engine import settings
from vataga.engine.fleet import channel, known, keys, store

MAP = {"laptop": {"kind": "local", "models": ["qwen"], "machines": ["beta"]}}
ROLE = '[roles.worker]\nmodels = ["laptop:qwen"]\ntier_min = "local"\n'


def load(folder, text, repository=None):
    return settings.load(repository, folder / "machine.toml", text, shipped=shipped.DIR)


def put(folder, found=MAP):
    known.write(folder, found)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)


def test_role_names_runner_provider_loads_on_hub(tmp_path):
    put(tmp_path)
    loaded = load(tmp_path, f"[hub]\nport = 1\n{ROLE}")
    assert loaded.known_providers == MAP
    from vataga.engine import providers
    assert providers.tier_of(loaded, "laptop:qwen") == "local"      # no model_tiers entry: a local provider has the last tier
    assert providers.meets(loaded, "worker", "laptop:qwen")


def test_role_names_other_runner_provider_loads_on_runner(tmp_path):
    put(tmp_path)
    (tmp_path / "fleet.toml").write_text(BASE + ROLE)
    loaded = load(tmp_path, '[hub]\nurl = "https://alpha"\n')
    assert loaded.value("roles.worker.models") == ["laptop:qwen"]


def test_model_rule_and_choice_fact_name_known_provider(tmp_path):
    put(tmp_path)
    loaded = load(tmp_path, '[hub]\nport = 1\n[model_rules.far]\naction = "append"\nroles = ["worker"]\nmodels = ["laptop:qwen"]\n'
                            'when = "open(\'laptop\')"\n')
    assert loaded.value("model_rules.far.models") == ["laptop:qwen"]


def test_unknown_provider_refused_without_fleet(tmp_path):
    put(tmp_path)       # a file left behind does not count without a fleet
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, ROLE)
    assert "'laptop:qwen': unknown provider 'laptop' (known: " in str(error.value)


def test_never_reported_provider_refused_with_fleet(tmp_path):
    put(tmp_path)
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[hub]\nport = 1\n[roles.worker]\nmodels = ["desk:qwen"]\n')
    assert "unknown provider 'desk'" in str(error.value)


def test_status_closes_a_provider_not_on_this_machine(tmp_path):
    from vataga.engine import providers
    put(tmp_path)
    loaded = load(tmp_path, f"[hub]\nport = 1\n{ROLE}")
    found = providers.status("worker", loaded, datetime(2026, 12, 4, tzinfo=timezone.utc))
    assert [(v.model, v.open, v.reason) for v in found] == [("laptop:qwen", False, "provider laptop is not on this machine")]


def test_unreported_kind_is_not_usable(tmp_path):
    from vataga.engine import providers
    loaded = load(tmp_path, "")
    assert providers.tier_of(loaded, "ghost:x") is None
    assert not providers.meets(loaded, "worker", "ghost:x")


def test_poll_answer_carries_providers(tmp_path):
    state = tmp_path / "state"
    (tmp_path / "engine.toml").write_text('[machine]\nname = "alpha"\n[hub]\nport = 1\n')
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    store.save_machine(state, store.Machine("beta", "sha", "", None, capabilities={"providers": {"laptop": {"kind": "local", "models": ["qwen"], "account": "laptop"}}}))
    row = store.machines(state)["beta"]
    answer = channel.answer(state, loaded, row, {}, datetime.now(timezone.utc), None)
    assert answer["providers"]["laptop"] == MAP["laptop"]
    assert json.loads(known.file_of(tmp_path).read_text()) == answer["providers"]


def test_providers_elsewhere_covers_offline_machines_and_merges(tmp_path):
    state = tmp_path / "state"
    for name, models in (("beta", ["qwen"]), ("gamma", ["qwen", "phi"])):
        store.save_machine(state, store.Machine(name, "sha", "", None, capabilities={"providers": {"laptop": {"kind": "local", "models": models}}}))
    assert known.providers_elsewhere(state) == {"laptop": {"kind": "local", "models": ["qwen", "phi"], "machines": ["beta", "gamma"]}}


def test_load_reads_no_network(tmp_path, monkeypatch):
    import socket
    put(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("settings.load opened a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    load(tmp_path, f"[hub]\nport = 1\n{ROLE}")


@pytest.fixture
def hub():
    found = FakeHub()
    yield found
    found.close()


def test_map_after_keys_runner_loads_keys(tmp_path, monkeypatch, hub):
    world = World(tmp_path, hub)
    try:
        daemon = world.daemon()
        sent = {"": BASE + ROLE}
        daemon.fleet.answers.put(("answer", {"keys": sent, "keys_sha": keys.sha(sent)}))
        daemon.tick()
        assert any("unknown provider 'laptop'" in line for line in world.logs)      # refused: the map is not here yet
        assert daemon.value("roles.worker.models") != ["laptop:qwen"]
        daemon.fleet.answers.put(("answer", {"providers": MAP}))
        daemon.tick()
        daemon.tick()       # the next tick sees the file change
        assert daemon.value("roles.worker.models") == ["laptop:qwen"]
        assert json.loads(known.file_of(tmp_path).read_text()) == MAP
    finally:
        world.stop()


def test_map_change_reloads(tmp_path, monkeypatch, hub):
    world = World(tmp_path, hub, BASE + ROLE)
    try:
        put(tmp_path)
        daemon = world.daemon()
        assert daemon.loaded.known_providers == MAP
        other = {**MAP, "desk": {"kind": "subscription", "models": ["opus"], "machines": ["gamma"]}}
        daemon.fleet.answers.put(("answer", {"providers": other}))
        daemon.tick()
        daemon.tick()
        assert daemon.loaded.known_providers == other
    finally:
        world.stop()


def test_unknown_provider_does_not_meet_role_without_floor(tmp_path):
    from vataga.engine import providers
    loaded = load(tmp_path, '')
    assert not providers.meets(loaded, 'missing-role', 'ghost:x')


def test_poll_answer_includes_hub_provider_for_runner(tmp_path):
    state = tmp_path / 'state'
    loaded = load(tmp_path, '[machine]\nname = "alpha"\n[hub]\nport = 1\n'
                            '[providers.hubmodel]\nkind = "local"\nurl = "http://localhost:1234"\n')
    row = store.Machine('beta', 'sha', '', None)
    store.save_machine(state, row)
    answer = channel.answer(state, loaded, row, {}, datetime.now(timezone.utc), None)
    assert answer['providers']['hubmodel'] == {'kind': 'local', 'models': [], 'machines': ['alpha']}
    runner_folder = tmp_path / 'runner'
    put(runner_folder, answer['providers'])
    (runner_folder / "fleet.toml").write_text('[roles.worker]\nmodels = ["hubmodel:qwen"]\ntier_min = "local"\n')
    runner = load(runner_folder, '[hub]\nurl = "https://alpha"\n')
    assert runner.value('roles.worker.models') == ['hubmodel:qwen']


def test_poll_writes_providers_before_loading_repository_settings(tmp_path):
    state = tmp_path / "state"
    (tmp_path / "engine.toml").write_text('[machine]\nname = "alpha"\n[hub]\nport = 1\n'
                                         '[repositories."owner/app"]\ndelivery = "pr"\n')
    keys.write(tmp_path, {"": "", "owner/app": ROLE})
    loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    row = store.Machine("beta", "sha", "", None, capabilities={"providers": {"laptop": {"kind": "local", "models": ["qwen"]}}})
    store.save_machine(state, row)
    answer = channel.answer(state, loaded, row, {}, datetime.now(timezone.utc), None)
    assert answer["providers"]["laptop"] == MAP["laptop"]
    assert "laptop:qwen" in answer["keys"]["owner/app"]


def test_status_closed_not_on_this_machine(tmp_path):
    test_status_closes_a_provider_not_on_this_machine(tmp_path)


def test_no_runner_reports_not_usable(tmp_path):
    test_unreported_kind_is_not_usable(tmp_path)
