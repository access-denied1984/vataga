"""The notice of a hold: `open_ask_of` finds one token's notice in journal 0, and `model_wait` notes nothing of a task
when every closed model of its role is closed by a hold."""
from vataga.dispatch.adapters import notices
from vataga.engine import holds
from types import SimpleNamespace

from tests.engine.test_daemon import REPOSITORY, machine  # noqa: F401  (fixture)
from vataga.engine import daemon, inbox, providers, run
from vataga.engine.journal import Journal as JournalFile
from vataga.engine.journal import state_root
from tests.engine.test_daemon import settle

DAEMON = {"asked": "newer runs", "options": {}, "head": None, "source": "daemon"}
HOLD = {"asked": "held: nous: limit until 07:40", "options": {}, "head": None, "token": "hold:nous", "source": "daemon"}
HOLD_ENDS = {"step": "daemon", "result": "released", "token": "hold:nous", "source": "daemon"}


def test_the_notice_of_a_hold_does_not_hide_the_notice_of_the_daemon():
    entries = [DAEMON, HOLD]
    assert inbox.open_ask_of(entries) == DAEMON
    assert inbox.open_ask_of(entries, "hold:nous") == HOLD


def test_the_end_of_a_hold_closes_its_notice_only():
    entries = [DAEMON, HOLD, HOLD_ENDS]
    assert inbox.open_ask_of(entries, "hold:nous") is None
    assert inbox.open_ask_of(entries) == DAEMON


def test_a_close_of_the_daemon_leaves_the_notice_of_a_hold_open():
    entries = [DAEMON, HOLD, {"step": "daemon", "result": "taken over", "source": "daemon"}]
    assert inbox.open_ask_of(entries) is None
    assert inbox.open_ask_of(entries, "hold:nous") == HOLD


def test_a_held_write_does_not_hide_a_notice():
    entries = [DAEMON, {"asked": "write held", "write": "abc", "options": {}, "source": "engine"}]
    assert inbox.open_ask_of(entries) == DAEMON


def test_no_notice_gives_none():
    assert inbox.open_ask_of([]) is None
    assert inbox.open_ask_of([DAEMON], "hold:laptop") is None


class Journal:
    def __init__(self):
        self.entries = []

    def read(self):
        return list(self.entries)

    def append(self, entry):
        self.entries.append(entry)


def waiting(reasons):
    values = {"tiers": ["local", "standard"], "roles.worker.tier_min": "local"}
    ctx = SimpleNamespace(loaded=SimpleNamespace(value=values.get), journal=Journal(), facts=SimpleNamespace(head="h"))
    return ctx, run.model_wait(ctx, "worker", "worker", providers.Wait(None, tuple(reasons)))


def test_a_role_with_every_closed_model_held_notes_no_notice_and_still_waits_for_the_pool():
    ctx, pending = waiting(["nous:solar: held: limit: HTTP 429", "nous:hermes: held: unavailable"])
    assert ctx.journal.entries == []
    assert pending.wait["waiting_for"] == "pool" and pending.wait["pools"] == ["nous"]


def test_a_role_with_a_model_closed_for_another_reason_notes_the_notice():
    ctx, _ = waiting(["nous:solar: held: limit: HTTP 429", "laptop:qwen: banned"])
    assert [e["notice"] for e in ctx.journal.entries if "notice" in e] == \
        ["worker waits for a pool: no model of tier local or higher is open (nous, laptop)"]


def test_the_daemon_looks_at_the_holds_in_the_state_folder_of_the_machine(machine, monkeypatch):  # noqa: F811
    """As it is started for real: no state folder is given, to the daemon or to an engine."""
    monkeypatch.setenv("XDG_STATE_HOME", str(machine.root / "xdg"))
    machine.state = None
    lines = []
    found = machine.core()
    found.log = lines.append
    settle(found)
    assert [line for line in lines if "holds" in line] == []
    state_root().mkdir(parents=True, exist_ok=True)
    (state_root() / "holds.json").write_text("{}")
    assert found.core.holds_closed == {REPOSITORY} and holds.all_holds(None, machine.connect(found.loaded, REPOSITORY).now()) == []


def test_a_wait_for_held_models_names_them():
    _, pending = waiting(["nous:solar: held: limit: HTTP 429", "laptop:qwen: banned"])
    assert pending.wait["held_models"] == ["nous:solar"]


def test_a_notice_of_a_hold_an_earlier_engine_left_open_is_closed(machine):  # noqa: F811
    notices = JournalFile(REPOSITORY, 0, machine.state)
    for entry in (DAEMON, HOLD):
        notices.append(entry)

    machine.core().watch_holds()

    assert inbox.open_ask_of(notices.read(), "hold:nous") is None
    assert inbox.open_ask_of(notices.read()) is not None


def test_a_repository_whose_journals_cannot_be_read_does_not_stop_the_problems_of_another(machine, monkeypatch):  # noqa: F811
    lines, looked = [], []
    found = machine.core()
    found.log = lines.append
    found.core.pulled = {"broken", "fine"}
    monkeypatch.setattr(found.core, "engine", lambda repository: SimpleNamespace(state=None))

    def close(repository, state):
        if repository == "broken":
            raise OSError("unreadable")
        looked.append(repository)

    monkeypatch.setattr(notices, "close_hold_notices", close)

    found.watch_holds()

    assert looked == ["fine"]
    assert [line for line in lines if "broken" in line and "unreadable" in line]
