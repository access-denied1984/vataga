"""The provider ledger (H11, C14): runners send readings through the real listener; the hub answers with the merged ledger."""
import json
import urllib.request
from datetime import timedelta
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.accounts.usage import Window, Windows
from vataga.engine import api, providers, settings
from vataga.engine.fleet import channel, ledger, runner as runner_, store

from tests.engine.test_fleet_channel import free_port, hub, joined, owner

SHARED = ('[providers.claude]\naccount = "shared"\n'
          '[providers.codex]\naccount = "other"\n')


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(channel, "SEEN", {})
    return tmp_path


def load(root, text):
    root.mkdir(exist_ok=True)
    (root / "engine.toml").write_text(text + SHARED)
    return settings.load(None, machine_file=root / "machine.toml", shipped=shipped.DIR)


@pytest.fixture
def server(folder):
    root = folder / "alpha"
    loaded = load(root, f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{root / "api.token"}"\n'
                        f'[hub]\nport = {free_port()}\npoll_wait = 1\n')
    found = api.Server(SimpleNamespace(state=root / "state"), loaded, ports=(0, 0))
    found.start()
    yield found
    found.stop()


def machine(folder, server, name):
    """A real `Runner` of the machine `name`, joined to the listening hub."""
    root = folder / name
    loaded = load(root, f'[machine]\nname = "{name}"\n[hub]\nurl = "http://127.0.0.1:{server.hub_port}"\n')
    token = joined(server, name, f"tok-{name}")
    (root / "hub-token").write_text(token + "\n")
    found = runner_.Runner(loaded, root / "state", root / "machine.toml")
    found.snapshot = {"leases": [], "begun": [], "begun_offsets": {}}       # what `publish` reports of an idle machine
    return found


def ago(**kwargs):
    return providers.now() - timedelta(**kwargs)


def record(state, provider, used, at, account=None):
    providers.record_reading(state, provider, Windows(Window(used, None), Window(used, None)), at, interval=1,
                             account=account)


def line(provider="claude", at=None, account="shared", used=10):
    return {"at": (at or ago(minutes=1)).isoformat(), "provider": provider, "account": account, "five_hour": used,
            "week": used, "five_hour_resets": None, "week_resets": None}


def stored(state):
    path = state / "fleet" / "readings.jsonl"
    return [json.loads(one) for one in path.read_text().splitlines()] if path.exists() else []


def test_two_machines_of_one_account_are_one_window(folder, server):
    beta, gamma = machine(folder, server, "beta"), machine(folder, server, "gamma")
    record(beta.state, "claude", 20, ago(minutes=10), "shared")
    record(gamma.state, "claude", 70, ago(minutes=5), "shared")
    beta.exchange()
    answer, _ = gamma.exchange()
    assert list(answer["ledger"]["latest"]) == ["shared"] and answer["ledger"]["latest"]["shared"]["week"] == 70
    assert answer["ledger"]["running"] == {} and answer["ledger"]["at"]
    answer, _ = beta.exchange()
    assert json.loads((beta.state / "fleet" / "ledger.json").read_text()) == answer["ledger"]
    assert providers.latest_readings(beta.state, beta.loaded)["claude"]["week"] == 70     # the runner sees the other's
    assert providers.latest_readings(server.daemon.state, server.loaded)["claude"]["week"] == 70      # and so does the hub


def test_hub_own_reading_is_in_the_ledger(folder, server):
    beta = machine(folder, server, "beta")
    record(server.daemon.state, "claude", 55, ago(minutes=1), "shared")
    answer, _ = beta.exchange()
    assert answer["ledger"]["latest"]["shared"]["week"] == 55
    assert providers.latest_readings(beta.state, beta.loaded)["claude"]["week"] == 55


def test_resend_after_a_lost_answer_adds_no_line(folder, server, monkeypatch):
    beta = machine(folder, server, "beta")
    record(beta.state, "claude", 20, ago(minutes=10), "shared")
    real = urllib.request.urlopen

    def lost(*args, **kwargs):
        real(*args, **kwargs).read()
        raise TimeoutError("the answer was lost")

    monkeypatch.setattr(runner_.urllib.request, "urlopen", lost)
    with pytest.raises(TimeoutError):
        beta.exchange()
    monkeypatch.setattr(runner_.urllib.request, "urlopen", real)
    assert beta.readings_ack is None
    beta.exchange()
    beta.exchange()
    assert [one["machine"] for one in stored(server.daemon.state)] == ["beta"]


def test_only_lines_from_the_ack_on_are_sent_and_the_ack_survives_a_restart(folder, server, monkeypatch):
    beta = machine(folder, server, "beta")
    old, new = ago(minutes=20), ago(minutes=10)
    record(beta.state, "claude", 20, old, "shared")
    record(beta.state, "claude", 30, new, "shared")
    beta.exchange()
    assert beta.readings_ack == new.isoformat()
    again = runner_.Runner(beta.loaded, beta.state, beta.machine_file)
    assert again.readings_ack == new.isoformat()
    assert [one["at"] for one in again.unsent_readings()] == [new.isoformat()]


def test_a_clock_moved_back_resets_the_ack(folder, server):
    beta = machine(folder, server, "beta")
    record(beta.state, "claude", 20, ago(minutes=1), "shared")
    beta.exchange()
    record(beta.state, "claude", 30, ago(minutes=30), "shared")       # written last, older than the ack
    assert len(beta.unsent_readings()) == 2 and beta.readings_ack is None
    beta.exchange()
    assert len(stored(server.daemon.state)) == 2


def test_two_providers_with_the_same_at_are_both_stored(folder, server):
    beta = machine(folder, server, "beta")
    at = ago(minutes=1)
    record(beta.state, "claude", 20, at, "shared")
    record(beta.state, "codex", 40, at, "other")
    beta.exchange()
    assert sorted(one["provider"] for one in stored(server.daemon.state)) == ["claude", "codex"]
    by = {row["name"]: row for row in owner(server, "/api/machines")[1]}
    assert {name: one["week"] for name, one in by["beta"]["readings"].items()} == {"claude": 20, "codex": 40}


def test_the_runner_offline_chooses_by_its_own_readings(folder, server):
    beta = machine(folder, server, "beta")
    record(beta.state, "claude", 20, ago(minutes=10), "shared")
    beta.exchange()
    server.stop()
    record(beta.state, "claude", 90, ago(minutes=1), "shared")
    with pytest.raises(OSError):
        beta.exchange()
    assert providers.latest_readings(beta.state, beta.loaded)["claude"]["week"] == 90


def test_an_old_file_without_account_is_still_read_and_sent_with_one(folder, server):
    beta = machine(folder, server, "beta")
    old = line(used=33)
    del old["account"]
    beta.state.mkdir(exist_ok=True)
    (beta.state / "providers.jsonl").write_text(json.dumps(old) + "\n")
    assert [one["account"] for one in beta.unsent_readings()] == ["shared"]
    beta.exchange()
    assert stored(server.daemon.state)[0]["account"] == "shared"
    server.daemon.state.mkdir(exist_ok=True)
    (server.daemon.state / "providers.jsonl").write_text(json.dumps({**old, "provider": "claude"}) + "\n")
    assert ledger.latest(server.daemon.state, server.loaded)["claude"]["week"] == 33


def test_machines_rows_carry_the_newest_line_of_each_machine(folder, server):
    token = joined(server, "beta", "tok-beta")
    hub(server, "/api/hub/poll", {"machine": "beta", "readings": [line(used=1, at=ago(minutes=9)), line(used=2)]}, token)
    record(server.daemon.state, "codex", 8, ago(minutes=2), "other")
    by = {row["name"]: row for row in owner(server, "/api/machines")[1]}
    assert by["beta"]["readings"]["claude"]["week"] == 2 and set(by["beta"]["readings"]) == {"claude"}
    assert by["alpha"]["readings"]["codex"]["week"] == 8 and set(by["alpha"]["readings"]) == {"codex"}


@pytest.mark.parametrize("bad", [
    None, 5, "line", {},
    {**line(), "at": "yesterday"}, {**line(), "at": "2026-01-01T00:00:00"}, {**line(), "at": 5},
    {**line(), "provider": ""}, {**line(), "provider": 3}, {**line(), "account": ["x"]},
    {**line(), "five_hour": "10"}, {**line(), "week": True}, {**line(), "week_resets": "soon"},
    {key: value for key, value in line().items() if key != "five_hour_resets"},
    {**line(), "credits": "yes"},
])
def test_an_invalid_line_is_skipped(tmp_path, bad):
    good = line()
    assert ledger.ingest(tmp_path, "beta", [bad, good], 120) == good["at"]
    assert stored(tmp_path) == [{**good, "machine": "beta"}]


def test_ingest_answers_the_newest_stored_at_of_that_machine(tmp_path):
    assert ledger.ingest(tmp_path, "beta", [], 120) is None
    assert ledger.ingest(tmp_path, "beta", "not a list", 120) is None
    newer, older = line(at=ago(minutes=1)), line(at=ago(minutes=9))
    assert ledger.ingest(tmp_path, "beta", [newer, older], 120) == newer["at"]
    assert ledger.ingest(tmp_path, "gamma", [older], 120) == older["at"]      # the same line of another machine is its own
    assert ledger.ingest(tmp_path, "beta", [], 120) == newer["at"]
    assert len(stored(tmp_path)) == 3


def test_lines_older_than_readings_keep_are_cut(tmp_path):
    old, fresh = line(at=ago(days=10)), line()
    ledger.ingest(tmp_path, "beta", [old], 120)
    assert ledger.ingest(tmp_path, "beta", [fresh], 5) == fresh["at"]
    assert stored(tmp_path) == [{**fresh, "machine": "beta"}]
    assert ledger.ingest(tmp_path, "gamma", [old], 5) is None


def test_an_answer_without_a_ledger_keeps_the_last_one(folder, server, monkeypatch):
    beta = machine(folder, server, "beta")
    record(server.daemon.state, "claude", 55, ago(minutes=1), "shared")
    beta.exchange()
    before = (beta.state / "fleet" / "ledger.json").read_text()
    real = urllib.request.urlopen

    class Reply:
        def __init__(self, body): self.body = body
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps(self.body).encode()

    def emptied(*args, **kwargs):
        return Reply(json.loads(real(*args, **kwargs).read()) | {"ledger": {}})

    monkeypatch.setattr(runner_.urllib.request, "urlopen", emptied)
    beta.exchange()
    assert (beta.state / "fleet" / "ledger.json").read_text() == before


def test_a_single_machine_reads_no_fleet_ledger(folder):
    loaded = load(folder / "solo", "")
    state = folder / "solo" / "state"
    (state / "fleet").mkdir(parents=True)
    (state / "fleet" / "ledger.json").write_text(json.dumps({"latest": {"shared": line()}}))
    assert providers.latest_readings(state, loaded) == {}
