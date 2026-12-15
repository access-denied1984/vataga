"""C8: a notice of journal 0 may carry its own options."""
from types import SimpleNamespace

import pytest

from vataga.engine import api_json, inbox
from vataga.engine.journal import Journal
from tests.engine.test_inbox import LOADED, REPOSITORY

OPTIONS = ["retry down", "mark free"]


def state_of(tmp_path, **more):
    state = tmp_path / "state"
    Journal(REPOSITORY, "0", state).append({"asked": "stand app#1 did not stop", "token": "stand:x", "stand": "app", "slot": 1,
                                            "options": OPTIONS, "head": None, "reason": "boom", "source": "daemon", **more})
    return state


def engine_of(state):
    return SimpleNamespace(repository=REPOSITORY, state=state, loaded=LOADED)


def test_notice_options_in_inbox_items(tmp_path):
    state = state_of(tmp_path)
    (item,) = inbox.listing(state, lambda repository: None)
    assert (item.kind, item.options, item.output) == ("notice", OPTIONS, "boom")
    (row,) = api_json.items(state, lambda repository: None)
    assert row["options"] == OPTIONS and [c["key"] for c in row["choices"]] == ["e:retry down", "e:mark free"]


@pytest.mark.parametrize("option", OPTIONS)
def test_notice_takes_each_of_its_options(tmp_path, option):
    state = state_of(tmp_path)
    inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@0", option)
    closed = Journal(REPOSITORY, "0", state).read()[-1]
    assert {key: closed[key] for key in ("step", "result", "source")} == {"step": "stand app#1 did not stop", "result": option,
                                                                        "source": "owner"}
    assert inbox.listing(state, lambda repository: None) == []
    with pytest.raises(inbox.AnswerError, match="already answered"):
        inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@0", option)


@pytest.mark.parametrize("option", ["seen", "yes", None])
def test_notice_with_options_refuses_another(tmp_path, option):
    state = state_of(tmp_path)
    with pytest.raises(inbox.BadOption):
        inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@0", option)


def test_notice_default_option_seen_unchanged(tmp_path):
    state = tmp_path / "state"
    Journal(REPOSITORY, "0", state).append({"asked": "daemon: cannot update", "options": {}, "reason": "dirty", "source": "daemon"})
    (item,) = inbox.listing(state, lambda repository: None)
    assert item.options == ["seen"]
    with pytest.raises(inbox.BadOption):
        inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@0", "retry down")
    inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@0", "seen")
    assert Journal(REPOSITORY, "0", state).read()[-1] | {"at": 0} == {"step": "daemon: cannot update", "result": "seen",
                                                                    "source": "owner", "at": 0}


def test_a_stand_notice_does_not_hide_or_close_a_daemon_notice(tmp_path):
    state = tmp_path / "state"
    journal = Journal(REPOSITORY, "0", state)
    journal.append({"asked": "daemon: cannot update", "options": {}, "source": "daemon"})
    state_of(tmp_path)
    assert inbox.open_ask(journal.read())["asked"] == "daemon: cannot update"
    inbox.answer_qid(engine_of(state), f"{REPOSITORY}#0@1", "mark free")
    assert inbox.open_ask(journal.read())["asked"] == "daemon: cannot update"
