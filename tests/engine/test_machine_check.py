"""The machine is checked before a repository takes a task (limits read, tracker token works, disk has room, the checks can run);
a failed check takes nothing for the repository and gives the owner one notice per cause, closed when the cause clears."""
from vataga.dispatch.adapters.serve import Core
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.accounts.usage import UsageError, Window, Windows
from vataga.adapters.github.issues_transport import GitHubError
from vataga.engine import inbox, machine_check, providers, settings
from vataga.engine.journal import Journal
from vataga.engine.ports import QueueEntry
from tests.engine.test_daemon import REPOSITORY, machine  # noqa: F401  the fixture
from tests.engine.test_daemon import settle

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
GOOD = Windows(Window(10, None), Window(10, None))


def load(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(text + '\n[model_tiers]\nm = "standard"\n')
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def keys(found):
    return [one.key for one in found]


# ---- limits

def test_a_limit_that_cannot_be_read_is_a_cause_named_by_its_provider(tmp_path):
    def broken(*args, **kwargs):
        raise UsageError("not on the subscription")
    found = machine_check.limits(load(tmp_path), NOW, tmp_path, readers={"claude": broken, "codex": lambda *a, **k: GOOD})
    assert keys(found) == ["limits:claude"] and "not on the subscription" in found[0].text


def test_limits_that_read_are_no_cause_even_when_over_their_maximum(tmp_path):
    full = Windows(Window(100, None), Window(100, None))
    assert machine_check.limits(load(tmp_path), NOW, tmp_path, readers={"claude": lambda *a, **k: full, "codex": lambda *a, **k: GOOD}) == []


def test_a_recent_reading_is_reused_so_each_poll_does_not_read_the_limits_again(tmp_path):
    reads = []

    def counted(*args, **kwargs):
        reads.append(1)
        return GOOD
    loaded = load(tmp_path, "[report]\nreading_reuse = 600\n")
    readers = {"claude": counted, "codex": lambda *a, **k: GOOD}
    machine_check.limits(loaded, NOW, tmp_path, readers=readers)
    assert len(reads) == 1
    assert machine_check.limits(loaded, NOW, tmp_path, readers=readers) == []
    assert len(reads) == 1


# ---- the tracker's token

def test_a_refused_login_is_a_cause_of_the_tracker_and_a_transient_failure_is_not():
    refused = GitHubError("GET /repos: Bad credentials", status=401, reason="scope")
    assert machine_check.token_cause(refused).key == "tracker"
    assert machine_check.token_cause(GitHubError("timed out", reason="transient")) is None
    assert machine_check.token_cause(ValueError("Bad credentials")) is None


# ---- the disk

def test_a_disk_with_less_than_the_minimum_free_is_a_cause(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_check.os, "statvfs", lambda path: SimpleNamespace(f_files=0, f_favail=0, f_bavail=100 * 256, f_frsize=4096))
    found = machine_check.disk(load(tmp_path, "[daemon]\ndisk_min_mib = 512\n"), [("state", tmp_path)])
    assert keys(found) == ["disk:state"] and "100 MiB" in found[0].text


def test_a_disk_out_of_inodes_is_a_cause(tmp_path, monkeypatch):
    monkeypatch.setattr(machine_check.os, "statvfs", lambda path: SimpleNamespace(f_files=1000, f_favail=3, f_bavail=2 ** 30, f_frsize=1))
    found = machine_check.disk(load(tmp_path, "[daemon]\ninodes_min = 100\n"), [("tmp", tmp_path)])
    assert keys(found) == ["disk:tmp"] and "inodes" in found[0].text


def test_a_folder_that_cannot_be_written_is_a_cause_whatever_the_free_space_says(tmp_path):
    found = machine_check.disk(load(tmp_path), [("state", tmp_path / "gone" / "deeper")])
    assert keys(found) == ["disk:state"]


def test_a_disk_with_room_is_no_cause_and_zero_minimums_are_off(tmp_path, monkeypatch):
    assert machine_check.disk(load(tmp_path), [("state", tmp_path)]) == []
    monkeypatch.setattr(machine_check.os, "statvfs", lambda path: SimpleNamespace(f_files=10, f_favail=0, f_bavail=0, f_frsize=1))
    assert machine_check.disk(load(tmp_path, "[daemon]\ndisk_min_mib = 0\ninodes_min = 0\n"), [("state", tmp_path)]) == []


REAL_CAUSES = machine_check.causes      # taken at import: the autouse `machine_ready` fixture stubs it for each test


def test_causes_with_no_state_look_at_the_default_state_folder(tmp_path, monkeypatch):
    """The daemon runs with `state=None` (the default folder under `$XDG_STATE_HOME`): the disk check must still run there."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    seen = []
    monkeypatch.setattr(machine_check.os, "statvfs",
                        lambda path: seen.append(str(path)) or SimpleNamespace(f_files=0, f_favail=0, f_bavail=1, f_frsize=4096))
    found = REAL_CAUSES(load(tmp_path, "[daemon]\ndisk_min_mib = 512\n"), "r", None, NOW)
    assert "disk:state" in keys(found) and str(tmp_path / "xdg" / "vataga") in seen


def core_of(tmp_path, state, logged, causes):
    """A core with one repository `r`, as far as `check_machines` reads it."""
    engine = SimpleNamespace(loaded=load(tmp_path, "[daemon]\ndisk_min_mib = 512\n"), state=state)
    return SimpleNamespace(state=state, pulled={"r"}, engine=lambda repository: engine, next_check={}, pass_interval=lambda repository: 60,
                           token_causes={}, machine_causes={}, log=logged.append, check_machine_with=causes, tell_machine=lambda *args: None)


def test_the_core_checks_the_machine_with_no_state_and_logs_no_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(machine_check, "causes", REAL_CAUSES)
    monkeypatch.setattr(machine_check.os, "statvfs", lambda path: SimpleNamespace(f_files=0, f_favail=0, f_bavail=1, f_frsize=4096))
    logged = []
    me = core_of(tmp_path, None, logged, lambda *args: machine_check.causes(*args))
    Core.check_machines(me, NOW.timestamp())
    assert logged == [] and "disk:state" in keys(me.machine_causes["r"])


def test_the_cores_own_clock_checks_a_machine_with_an_earlier_reading(tmp_path, monkeypatch):
    """The default clock is local with no zone; the recorded readings have one."""
    monkeypatch.setattr(machine_check.os, "statvfs", lambda path: SimpleNamespace(f_files=0, f_favail=0, f_bavail=1, f_frsize=4096))
    monkeypatch.setitem(providers.READERS, "claude", lambda *a, **k: GOOD)
    monkeypatch.setitem(providers.READERS, "codex", lambda *a, **k: GOOD)
    providers.record_reading(tmp_path, "claude", GOOD, datetime.now(timezone.utc) - timedelta(days=1))
    logged = []
    me = core_of(tmp_path, tmp_path, logged, REAL_CAUSES)
    Core.check_machines(me, datetime.now(timezone.utc).timestamp())
    assert logged == [] and "disk:state" in keys(me.machine_causes["r"])
    assert [datetime.fromisoformat(line["at"]).utcoffset() for line in providers.readings(tmp_path) if line["provider"] == "claude"] == [timedelta(0)] * 2


# ---- the checks and the hook interpreter

def repository_with(tmp_path, check, how="command"):
    return load(tmp_path, f'[repositories.demo]\ncheck = {json.dumps(check)}\nchecks_from = "{how}"\n')


def test_a_check_command_whose_program_is_missing_is_a_cause(tmp_path):
    found = machine_check.checks(repository_with(tmp_path, "no-such-program-xyz --fast"), "demo")
    assert keys(found) == ["checks:no-such-program-xyz"]


def test_a_check_command_whose_program_exists_is_no_cause_and_no_check_command_is_none(tmp_path):
    assert machine_check.checks(repository_with(tmp_path, "sh -c true"), "demo") == []
    assert machine_check.checks(load(tmp_path), "demo") == []


@pytest.mark.parametrize("command", [
    "if [ -f Makefile ]; then make; fi",
    "for one in a b; do true; done",
    "! false",
    "{ true; }",
    "[ -d . ] && true",
    "cd sub && true",
    "export A=1; true",
    ". ./env.sh",
    "exit 0",
    "GIT_AUTHOR_NAME=check GIT_AUTHOR_EMAIL=check@example.org sh -c true",
    "A='two words' if true; then true; fi",
])
def test_a_check_command_that_begins_with_a_word_of_the_shell_is_no_cause(tmp_path, command):
    assert machine_check.checks(repository_with(tmp_path, command), "demo") == []


@pytest.mark.parametrize("command, program", [
    ("A=1 no-such-program-xyz --fast", "no-such-program-xyz"),
    ("A='two words' B= no-such-program-xyz", "no-such-program-xyz"),
    ("A=$HOME no-such-program-xyz", "no-such-program-xyz"),
    ("A=1 /no/such/dir/tool-xyz", "/no/such/dir/tool-xyz"),
])
def test_a_missing_program_after_assignments_is_a_cause(tmp_path, command, program):
    [found] = machine_check.checks(repository_with(tmp_path, command), "demo")
    assert found.key == f"checks:{os.path.basename(program)}" and f": {program} is not installed" in found.text


@pytest.mark.parametrize("command", [
    "$HOME/bin/no-such-xyz",
    "~/bin/no-such-xyz",
    "(cd x && make)",
    "no-such-xyz;true",
    ">log no-such-xyz",
    "./no-such-xyz.sh",                     # found from the task's folder, not from here
    "PATH=/opt/xyz/bin no-such-xyz",
    "A=1 PATH=$PWD/bin:$PATH no-such-xyz",
    "A=$(git rev-parse HEAD) true",         # the words of a substitution are no program
    "A=`git rev-parse HEAD` true",
    "A=${B:-one two three} true",
    "A=1;no-such-xyz two",
    "A=1",
    "no-such-xyz 'open quote",
    "-no-such-xyz",
])
def test_a_first_word_that_cannot_be_told_is_no_cause(tmp_path, command):
    assert machine_check.checks(repository_with(tmp_path, command), "demo") == []


@pytest.mark.parametrize("command", [
    "'A=1' no-such-program-xyz",
    "A=1 'B=2' no-such-program-xyz",
    r"A\=1 no-such-program-xyz",
])
def test_a_quoted_assignment_word_does_not_make_its_argument_the_program(tmp_path, command):
    assert machine_check.checks(repository_with(tmp_path, command), "demo") == []


def test_a_check_that_runs_on_the_code_host_needs_no_program_here(tmp_path):
    assert machine_check.checks(repository_with(tmp_path, "no-such-program-xyz", "codehost"), "demo") == []


def test_a_hook_interpreter_that_is_gone_is_a_cause(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "no-python"))
    assert keys(machine_check.checks(load(tmp_path), "demo")) == ["checks:interpreter"]


# ---- the daemon: nothing is taken, one notice per cause, and it goes on by itself

def notices(machine):
    return [e for e in inbox.open_asks(Journal(REPOSITORY, 0, machine.state).read()) if e["token"].startswith("machine:")]


def test_a_failed_check_takes_nothing_posts_one_notice_and_goes_on_when_it_clears(machine):
    causes = [machine_check.Cause("disk:tmp", "/tmp has 3 inodes left")]
    machine.tracker.add(1)
    found = machine.core(machine_check=lambda *args: list(causes))
    settle(found)
    settle(found)
    assert machine.calls == []
    [one] = notices(machine)
    assert one["token"] == "machine:disk:tmp" and "3 inodes" in one["asked"] and one["source"] == "core"
    machine.time += 61
    settle(found)
    assert len(notices(machine)) == 1                   # the cause stands: still the one notice
    causes.clear()
    machine.time += 61
    settle(found)
    assert machine.calls == [1] and notices(machine) == []


def test_two_causes_have_a_notice_each_and_a_restarted_daemon_does_not_repeat_them(machine):
    causes = [machine_check.Cause("disk:tmp", "tmp full"), machine_check.Cause("limits:claude", "limits unreadable")]
    machine.tracker.add(1)
    settle(machine.core(machine_check=lambda *args: causes))
    assert sorted(e["token"] for e in notices(machine)) == ["machine:disk:tmp", "machine:limits:claude"]
    machine.time += 61
    settle(machine.core(machine_check=lambda *args: causes))
    assert len(notices(machine)) == 2 and machine.calls == []


def test_a_refused_login_in_the_poll_takes_nothing_and_clears_when_the_poll_works(machine):
    machine.tracker.add(1)
    failing = [True]
    real = machine.tracker.queue_candidates

    def candidates():
        if failing[0]:
            raise GitHubError("Bad credentials", status=401, reason="scope")
        return real()
    machine.tracker.queue_candidates = candidates
    machine.tracker.queue = lambda: [QueueEntry('task', task=t) for t in candidates()]
    found = machine.core(machine_check=lambda *args: [])
    settle(found)
    assert machine.calls == [] and [e["token"] for e in notices(machine)] == ["machine:tracker"]
    failing[0] = False
    machine.time += 61
    settle(found)
    assert machine.calls == [1] and notices(machine) == []


def test_relative_path_entry_cannot_prove_a_program_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin:bin")
    assert machine_check.checks(repository_with(tmp_path, "task-local-program-xyz"), "demo") == []


def test_lookup_shell_that_cannot_start_is_no_cause(tmp_path, monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError("sh")
    monkeypatch.setattr(machine_check.subprocess, "run", unavailable)
    assert machine_check.checks(repository_with(tmp_path, "no-such-program-xyz"), "demo") == []
