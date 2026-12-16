"""A lost machine asks one question per loss (C16): one `lost` ask per lease and episode, closed when the machine is back."""
from tests.engine.fleet_test_ports import start_hub
import json
from datetime import datetime, timezone

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine import api, api_json, inbox
from vataga.engine.fleet import asks, channel, claims, store

REF = f"{REPOSITORY}#1"
TERM = (1, "alpha")
SEEN = "2026-12-01T10:00:00+00:00"


def config(tmp_path, extra=""):
    return (f'machines = ["alpha", "beta", "gamma", "delta"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
            f'[hub]\nport = 1\n{extra}[queue]\nparallel = 2\n')


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    online = {"alpha": True, "beta": True, "gamma": True, "delta": False}
    monkeypatch.setattr(channel, "online", lambda machine, loaded: online[machine.name])
    found = Machine(tmp_path)
    found.set(config(tmp_path))
    found.online = online
    return found


def join(state):
    for name in ("alpha", "beta", "gamma", "delta"):
        capabilities = {"providers": {"claude": {"kind": "subscription", "models": ["sonnet"]}}}
        store.save_machine(state, store.Machine(name, f"synthetic-{name}", store.now_text(), SEEN,
                                                hub=name == "alpha", capabilities=capabilities))
    store.grant(state, REF, "beta", TERM)


def started(world):
    join(world.state)
    daemon = world.daemon()
    daemon.fleet.start(daemon)
    return daemon


def lose(world, daemon, name="beta", seen=SEEN):
    store.touch_machine(world.state, name, f"synthetic-{name}", {"last_seen": seen})
    world.online[name] = False
    daemon.fleet.tick(daemon)


def test_a_lost_machine_asks_once_across_ticks_and_a_restart(world):
    daemon = started(world)
    lose(world, daemon)
    daemon.fleet.tick(daemon)
    [ask] = asks.open(world.state)
    assert ask["kind"] == "lost" and ask["reference"] == REF and ask["machines"] == ["beta"]
    assert set(ask["options"]) == {"wait", "stop", "move:alpha", "move:gamma"}      # delta is offline
    lease = store.leases(world.state)[REF]
    assert ask["lease"] == {"id": lease.id, "seq": lease.seq} and ask["id"].startswith(f"{lease.id}.")
    again = world.daemon()
    again.fleet.start(again)
    again.fleet.tick(again)
    assert asks.open(world.state) == [ask]


def test_back_closes_it_and_a_later_loss_asks_again(world):
    daemon = started(world)
    lose(world, daemon)
    [first] = asks.open(world.state)
    world.online["beta"] = True
    daemon.fleet.tick(daemon)
    assert asks.open(world.state) == []
    assert json.loads((store.folder(world.state) / "asks.json").read_text())["asks"][0]["answer"]["option"] == "back"
    lose(world, daemon, seen="2026-12-02T10:00:00+00:00")
    [second] = asks.open(world.state)
    assert second["id"] != first["id"]


def test_an_answer_closes_the_ask_and_it_stays_closed_in_the_episode(world):
    daemon = started(world)
    lose(world, daemon)
    [ask] = asks.open(world.state)
    inbox.ANSWERERS["fleet"](daemon, f"fleet:{ask['id']}", "wait", None)
    daemon.fleet.tick(daemon)
    assert asks.open(world.state) == []
    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.ANSWERERS["fleet"](daemon, f"fleet:{ask['id']}", "wait", None)


def test_wait_setting_asks_nothing_but_the_task_is_held(world):
    world.set(config(world.root, 'on_lost = "wait"\n'))
    daemon = started(world)
    lose(world, daemon)
    assert asks.open(world.state) == []
    assert daemon.fleet.offline_holds()[REF] == f"beta offline since {SEEN}"


def test_the_ask_is_in_the_inbox_and_answered_through_the_api(world, request):
    daemon = started(world)
    lose(world, daemon)
    [ask] = asks.open(world.state)
    qid = f"fleet:{ask['id']}"
    [item] = [one for one in api_json.items(world.state, daemon.engines().get) if one["qid"] == qid]
    assert item["ref"] == REF and {c["key"] for c in item["choices"]} == {f"e:{o}" for o in ask["options"]}
    assert daemon.open_item(qid) and daemon.still_open(qid)
    with pytest.raises(inbox.AnswerError, match="through the daemon's API"):
        inbox.answer_qid(daemon.engine(REPOSITORY), qid, "wait")
    server = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(server)
    request.addfinalizer(server.stop)
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "POST", "/api/answer", {}, headers, json.dumps({"qid": qid, "option": "nonsense"}).encode())
    assert status == 409
    status, _, content = api.route("local", "POST", "/api/answer", {}, headers, json.dumps({"qid": qid, "option": "wait"}).encode())
    assert status == 200 and asks.open(world.state) == [] and not daemon.still_open(qid)


def test_a_tap_answers_it(world):
    daemon = started(world)
    lose(world, daemon)
    [ask] = asks.open(world.state)
    assert daemon.answer_tap(f"fleet:{ask['id']}", "e:stop", 1) == "ok"
    assert asks.open(world.state) == []


def test_ensure_is_one_ask_for_one_key(tmp_path):
    first = asks.ensure(tmp_path, "lost", REF, ["beta"], {"id": "L1", "seq": 1}, SEEN, {"wait": "Wait"})
    assert asks.ensure(tmp_path, "lost", REF, ["beta"], {"id": "L1", "seq": 1}, SEEN, {"wait": "Wait"}) == first
    assert asks.close(tmp_path, first, "wait") and not asks.close(tmp_path, first, "wait")
    assert asks.ensure(tmp_path, "lost", REF, ["beta"], {"id": "L1", "seq": 1}, SEEN, {"wait": "Wait"}) == first
    assert asks.open(tmp_path) == []


# M4: an answer acts on the current lease only

def ask_of(world, daemon):
    lose(world, daemon)
    [ask] = asks.open(world.state)
    return ask, f"fleet:{ask['id']}"


def test_a_stale_ask_is_refused_and_stays_open(world):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)
    store.drop_lease(world.state, REF)
    store.grant(world.state, REF, "beta", TERM)         # the task moved meanwhile: a new lease of the same reference
    for option in ("wait", "stop", "move:alpha"):
        with pytest.raises(inbox.AnswerError, match="stale"):
            inbox.ANSWERERS["fleet"](daemon, qid, option, None)
    assert [row["id"] for row in asks.open(world.state)] == [ask["id"]]


def test_the_ask_keeps_the_count_ahead_it_was_asked_with(world):
    daemon = started(world)
    store.touch_machine(world.state, "beta", "synthetic-beta", {"ahead": {REF: {"count": 3, "at": SEEN}}})
    ask, _ = ask_of(world, daemon)
    assert ask["ahead"] == 3


def test_stop_marks_the_lease_releasing_and_queues_release_for_the_return(world):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)
    assert daemon.answer_tap(qid, "e:stop", 1) == "ok"
    lease = store.leases(world.state)[REF]
    assert lease.machine == "beta" and lease.releasing
    [command] = [one for one in store.pending(world.state, "beta") if one.kind == "release"]
    assert command.args == {"reference": REF}
    assert asks.open(world.state) == []
    daemon.fleet.tick(daemon)
    assert asks.open(world.state) == [] and [one.kind for one in store.pending(world.state, "beta")] == ["release"]


def test_move_runs_the_move_with_the_stored_count(world, monkeypatch):
    daemon = started(world)
    store.touch_machine(world.state, "beta", "synthetic-beta", {"ahead": {REF: {"count": 2, "at": SEEN}}})
    ask, qid = ask_of(world, daemon)
    calls = []
    monkeypatch.setattr(type(daemon.fleet), "move", lambda self, d, engine, ref, target, seen: calls.append((ref.text(), target, seen)) or (200, {"ok": True}))
    inbox.ANSWERERS["fleet"](daemon, qid, "move:gamma", None)
    assert calls == [(REF, "gamma", 2)] and asks.open(world.state) == []


def test_a_move_the_hub_refuses_leaves_the_ask_open(world, monkeypatch):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)
    monkeypatch.setattr(type(daemon.fleet), "move", lambda *args: (409, {"error": "ahead changed"}))
    with pytest.raises(inbox.AnswerError, match="ahead changed"):
        inbox.ANSWERERS["fleet"](daemon, qid, "move:gamma", None)
    assert [row["id"] for row in asks.open(world.state)] == [ask["id"]]


# each option through the API and through a bot tap

def by_api(daemon, world, request, qid, option):
    server = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(server)
    request.addfinalizer(server.stop)
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, _ = api.route("local", "POST", "/api/answer", {}, headers, json.dumps({"qid": qid, "option": option}).encode())
    return status == 200


def by_tap(daemon, world, request, qid, option):
    return daemon.answer_tap(qid, f"e:{option}", 1) == "ok"


@pytest.mark.parametrize("way", [by_api, by_tap])
def test_wait_closes_the_ask_through_either_way(world, request, way):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)
    assert way(daemon, world, request, qid, "wait")
    assert asks.open(world.state) == []
    daemon.fleet.tick(daemon)
    assert asks.open(world.state) == [] and store.leases(world.state)[REF].releasing is None      # no new ask in this episode


@pytest.mark.parametrize("way", [by_api, by_tap])
def test_move_runs_the_move_through_either_way(world, request, monkeypatch, way):
    daemon = started(world)
    store.touch_machine(world.state, "beta", "synthetic-beta", {"ahead": {REF: {"count": 4, "at": SEEN}}})
    ask, qid = ask_of(world, daemon)
    calls = []
    monkeypatch.setattr(type(daemon.fleet), "move", lambda self, d, engine, ref, target, seen: calls.append((target, seen)) or (200, {"ok": True}))
    assert way(daemon, world, request, qid, "move:gamma")
    assert calls == [("gamma", 4)] and asks.open(world.state) == []


@pytest.mark.parametrize("way", [by_api, by_tap])
def test_stop_through_either_way_and_release_comes_first_on_return(world, request, way):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)
    assert way(daemon, world, request, qid, "stop")
    assert store.leases(world.state)[REF].releasing
    world.online["beta"] = True             # the machine is back and polls
    beta = store.machines(world.state)["beta"]
    answer = channel.answer(world.state, daemon.loaded, beta, {}, datetime.now(timezone.utc), None)
    assert [one["kind"] for one in answer["commands"]] == ["release"] and answer["commands"][0]["args"] == {"reference": REF}
    assert answer["leases"] == {}           # nothing is leased to it to start


def test_a_move_answered_after_the_task_left_leaves_no_wrong_close(world, monkeypatch):
    daemon = started(world)
    ask, qid = ask_of(world, daemon)

    def gone(self, d, engine, ref, target, seen):
        asks.close(world.state, ask["id"], "gone")      # the change the move made closed the ask already
        return 200, {"ok": True}
    monkeypatch.setattr(type(daemon.fleet), "move", gone)
    inbox.ANSWERERS["fleet"](daemon, qid, "move:gamma", None)
    assert asks.open(world.state) == []
