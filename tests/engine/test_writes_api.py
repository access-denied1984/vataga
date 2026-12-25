"""Held writes on the owner's surfaces (#836): `GET /api/writes`, `POST /api/writes/recheck`, the notice of journal 0 and its
answers (`vataga/engine/writes/held.py`)."""
import json
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from tests.engine import test_daemon as machine_tests
from tests.engine.conftest import problems
from vataga import cli
from vataga.engine import api, inbox, settings
from vataga.engine.fleet import runner, store
from vataga.engine.writes import held, ledger, scopes, verify

REPO = machine_tests.REPOSITORY
ID, OTHER = "1" * 32, "2" * 32
NOTE = "outside writes of people and integrations vataga does not run are not covered"


class Read:
    """The verifier of `host.merge`: proves nothing until `proven`; keeps the evidence of every call."""

    def __init__(self):
        self.proven, self.seen = set(), []

    def __call__(self, engine, op, evidence):
        self.seen.append((op.id, evidence))
        return (True, True) if op.id in self.proven else (False, None)


class World:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.delenv("VATAGA_CONFIG", raising=False)
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
        self.state = tmp_path / "xdg" / "vataga"
        self.machine = machine_tests.Machine(tmp_path, "[writes]\nnotice_after = 60\n")
        self.machine.state = self.state
        self.read = Read()
        monkeypatch.setitem(verify.VERIFY, ("host", "merge"), self.read)
        self.daemon = self.machine.core()
        self.server = SimpleNamespace(daemon=self.daemon, loaded=self.daemon.loaded)

    def held(self, id=ID, pr=1, method="merge", port="host"):
        one = scopes.Op(id, REPO, port, method, (f"pr:{pr}",), (0, "", 0), "digest-value", {"pr": pr, "head": "head-value"})
        ledger.admit(self.state, one, "a/b#7")

    def open(self):
        return [found.op.id for found in ledger.open_ops(self.state, REPO)]

    def tick(self, after=61):
        at = max((datetime.fromisoformat(f.at).timestamp() for f in ledger.open_ops(self.state, REPO)), default=self.machine.time)
        self.machine.time = at + after
        machine_tests.settle(self.daemon)

    def inbox(self):
        status, found = api.get_inbox(self.server, {}, {}, b"")
        assert status == 200 and problems("GET /api/inbox", status, found) == []
        return [one for one in found if one["id"] == "0"]

    def answer(self, qid, **body):
        status, found = api.post_answer(self.server, {}, {}, json.dumps({"qid": qid, **body}).encode())
        assert problems("POST /api/answer", status, found) == []
        return status, found

    def cli(self, *args):
        return cli.run(["--config", str(self.machine.machine), "engine", *args])


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


# ---- GET /api/writes

def test_the_api_lists_open_operations_without_argument_values(world):
    world.held()
    world.held(OTHER, pr=2, port="run")
    status, found = api.get_writes(world.server, {}, {}, b"")
    assert status == 200 and problems("GET /api/writes", status, found) == []
    (row,) = found
    assert row["repository"] == REPO and row["writer"] == settings.machine_name(world.daemon.loaded)
    assert row["writer_online"] is True and row["handoff"] is None
    first, second = row["open"]
    assert {k: first[k] for k in ("id", "method", "reference", "scopes", "legacy", "verifiable")} == {
        "id": ID, "method": "merge", "reference": "a/b#7", "scopes": ["pr:1"], "legacy": False, "verifiable": True}
    assert datetime.fromisoformat(first["since"]) and second["legacy"] is True and second["verifiable"] is False
    assert "head-value" not in json.dumps(found) and "digest-value" not in json.dumps(found)


def test_a_repository_with_nothing_open_is_listed(world):
    assert api.get_writes(world.server, {}, {}, b"")[1][0]["open"] == []


# ---- POST /api/writes/recheck

def recheck(world, **body):
    status, found = api.post_writes_recheck(world.server, {}, {}, json.dumps(body).encode())
    assert problems("POST /api/writes/recheck", status, found) == []
    return status, found


def test_the_api_recheck_settles_only_what_a_read_proves(world):
    world.held()
    world.held(OTHER, pr=2)
    world.read.proven = {OTHER}
    assert recheck(world, repository=REPO) == (200, {"settled": {ID: False, OTHER: True}})
    assert world.open() == [ID]


def test_the_api_recheck_passes_the_evidence_of_one_operation(world):
    world.held()
    world.held(OTHER, pr=2)
    assert recheck(world, repository=REPO, id=ID, evidence="42") == (200, {"settled": {ID: False}})
    assert world.read.seen == [(ID, "42")]


@pytest.mark.parametrize("body,status", [({}, 400), ({"repository": 1}, 400), ({"repository": REPO, "id": 2}, 400),
                                         ({"repository": REPO, "evidence": []}, 400), ({"repository": "no/such"}, 404)])
def test_the_api_recheck_refuses_a_bad_request(world, body, status):
    assert recheck(world, **body)[0] == status


# ---- the notice

def test_one_notice_per_old_operation_with_the_same_id_everywhere(world, capsys):
    world.held()
    world.tick(after=59)
    assert world.inbox() == []
    world.tick()
    world.tick(after=500)
    (item,) = world.inbox()
    assert item["kind"] == "notice" and item["options"] == ["recheck", "seen"] and item["answer_text"] is True
    assert item["step"] == f"write held: merge of a/b#7 waits for {ID} (outcome unknown)"
    assert NOTE in item["output"].lower()
    assert [c["key"] for c in item["choices"]] == ["e:recheck", "e:seen"]
    assert api.get_writes(world.server, {}, {}, b"")[1][0]["open"][0]["id"] == ID
    capsys.readouterr()
    assert world.cli("writes") == 0 and ID in capsys.readouterr().out
    assert world.cli("inbox") == 0
    out = capsys.readouterr().out
    assert ID in out and f"vataga engine answer {REPO}#0 <option> [text]" in out


def test_two_held_operations_are_two_notices_beside_another_notice(world, capsys):
    notices = machine_tests.Journal(REPO, 0, world.state)
    notices.append({"asked": "idle: nothing has started for 9 seconds", "options": {}, "head": None, "source": "daemon"})
    world.held()
    world.held(OTHER, pr=2)
    world.tick()
    found = world.inbox()
    assert [(one["options"], one["answer_text"]) for one in found] == [
        (["seen"], False), (["recheck", "seen"], True), (["recheck", "seen"], True)]
    assert inbox.open_ask(notices.read())["asked"].startswith("idle")     # the daemon still finds its own notice
    capsys.readouterr()
    assert world.cli("inbox") == 0
    assert f"vataga engine answer {found[2]['qid']} <option> [text]" in capsys.readouterr().out
    assert world.answer(found[0]["qid"], option="seen")[0] == 200
    assert [one["qid"] for one in world.inbox()] == [found[1]["qid"], found[2]["qid"]]


def test_recheck_of_the_notice_keeps_it_open_until_a_read_proves_the_operation(world):
    world.held()
    world.tick()
    qid = world.inbox()[0]["qid"]
    assert world.answer(qid, option="recheck") == (200, {"ok": True, "settled": False})
    (item,) = world.inbox()
    assert item["qid"] == qid and "still open" in item["output"] and world.open() == [ID]
    world.read.proven = {ID}
    assert world.answer(qid, option="recheck") == (200, {"ok": True, "settled": True})
    assert world.inbox() == [] and world.open() == []
    assert world.answer(qid, option="recheck")[0] == 409


@pytest.mark.parametrize("body", [{"option": "recheck", "text": " 42 "}, {"text": "42"}])
def test_a_text_through_the_api_is_evidence(world, body):
    world.held()
    world.tick()
    assert world.answer(world.inbox()[0]["qid"], **body)[0] == 200
    assert world.read.seen[-1] == (ID, "42")


def test_a_read_that_fails_keeps_the_notice_and_says_so(world, monkeypatch):
    world.held()
    world.tick()

    def broken(engine, op, evidence):
        raise OSError("unreachable")

    monkeypatch.setitem(verify.VERIFY, ("host", "merge"), broken)
    assert world.answer(world.inbox()[0]["qid"], option="recheck")[1]["settled"] is False
    assert "read failed" in world.inbox()[0]["output"]


def test_seen_closes_the_notice_and_it_does_not_come_back(world):
    world.held()
    world.tick()
    assert world.answer(world.inbox()[0]["qid"], option="seen") == (200, {"ok": True})
    world.tick(after=2000)
    assert world.inbox() == [] and world.open() == [ID]


def test_a_bad_option_of_the_notice_is_refused(world):
    world.held()
    world.tick()
    status, found = world.answer(world.inbox()[0]["qid"], option="stop")
    assert status == 409 and found["options"] == ["recheck", "seen"]


def test_a_text_alone_answers_only_a_notice_of_a_held_write(world):
    notices = machine_tests.Journal(REPO, 0, world.state)
    notices.append({"asked": "idle: x", "options": {}, "head": None, "source": "daemon"})
    (item,) = world.inbox()
    assert world.answer(item["qid"], text="42")[0] == 409
    assert world.answer(f"{REPO}#5@0", text="42")[0] == 400


def test_the_notice_closes_when_the_operation_is_settled(world):
    world.held()
    world.tick()
    ledger.settle(world.state, REPO, ID, "done", True)
    world.tick()
    assert world.inbox() == []


def test_the_api_recheck_closes_the_notice_of_what_it_settled(world):
    world.held()
    world.tick()
    world.read.proven = {ID}
    recheck(world, repository=REPO)
    assert world.inbox() == []


@pytest.mark.parametrize("port,reason", [("run", "a legacy run is under way"), ("git", "no read can prove it")])
def test_the_reason_of_a_notice(world, port, reason):
    world.held(port=port, method="unknown")
    world.tick()
    assert world.inbox()[0]["step"].endswith(f"({reason})")


def test_the_command_line_answers_the_notice_with_evidence(world, capsys):
    world.held()
    world.tick()
    capsys.readouterr()
    assert world.cli("answer", f"{REPO}#0", "recheck", "42") == 0
    assert "still open" in capsys.readouterr().out and world.read.seen[-1] == (ID, "42")
    world.read.proven = {ID}
    assert world.cli("answer", world.inbox()[0]["qid"], "recheck") == 0
    assert "settled" in capsys.readouterr().out and world.inbox() == []
    assert world.cli("answer", f"{REPO}#0", "recheck") == 2


def test_a_tap_and_a_reply_of_the_bot_reach_the_verifier(world):
    world.held()
    world.tick()
    qid = world.inbox()[0]["qid"]
    assert world.daemon.answer_tap(qid, "e:recheck", 42) == "still open"
    assert world.daemon.answer_tap(qid, "e:recheck", 42, "42") == "still open"
    assert world.read.seen[-1] == (ID, "42")
    world.read.proven = {ID}
    assert world.daemon.answer_tap(qid, "e:recheck", 42) == "ok"


def test_an_answer_relayed_by_the_hub_says_whether_it_settled(world):
    world.held()
    world.tick()
    args = {"qid": world.inbox()[0]["qid"], "option": "recheck", "text": "42"}
    assert runner.handle_answer(world.daemon, args) == ("ok", {"status": 200, "body": {"ok": True, "settled": False}})


def test_notice_after_has_a_floor_and_a_shipped_value(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    machine = machine_tests.Machine(tmp_path)
    assert machine.core().value("writes.notice_after") == 900
    with pytest.raises(settings.SettingsError):
        settings.validate(machine.machine, "[writes]\nnotice_after = 59\n")


def test_a_text_for_the_notice_of_another_machine_is_relayed_to_it(world):
    store.save_machine(world.state, store.Machine("beta", "hash", "2026-01-01T00:00:00+00:00", None))      # offline: queued
    world.daemon.front.fleet = SimpleNamespace(holder=lambda reference: "", name="hub", state=world.state)
    status, found = world.answer(f"{REPO}#0@0~beta", text="42")
    assert status == 202 and found["queued"] is True
    queued = json.loads((store.folder(world.state) / "commands.json").read_text())
    assert [(one["machine"], one["args"]) for one in queued] == [("beta", {"qid": f"{REPO}#0@0", "option": None, "text": "42"})]


@pytest.mark.parametrize("qid", [f"{REPO}#5@0~beta", f"{REPO}#0@0~Not A Name"])
def test_a_text_alone_for_a_bad_qid_of_another_machine_is_refused(world, qid):
    assert world.answer(qid, text="42")[0] == 400


def test_two_threads_write_one_notice_per_operation(world, monkeypatch):
    world.held()
    after = datetime.fromisoformat(ledger.open_ops(world.state, REPO)[0].at).timestamp() + 61
    listed = machine_tests.Journal.listed

    def slow(journal):
        found = listed(journal)
        time.sleep(0.2)     # both threads have read before either writes, unless one waits for the other
        return found

    monkeypatch.setattr(machine_tests.Journal, "listed", slow)
    threads = [threading.Thread(target=held.sync, args=(world.state, REPO, 60, after)) for _ in range(2)]
    for one in threads:
        one.start()
    for one in threads:
        one.join()
    monkeypatch.setattr(machine_tests.Journal, "listed", listed)
    assert len([e for e in machine_tests.Journal(REPO, 0, world.state).read() if "asked" in e]) == 1
