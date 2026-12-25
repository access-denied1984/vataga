"""The daemon's loop goes (#1298): `loop_left.toml` lists the tests that still drive it, `tests/loop_guard.py` refuses it to every other one."""
import ast
import tomllib
from pathlib import Path

import pytest

from tests import loop_guard
from vataga.engine import daemon

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("epics", "daemon", "fleet", "other")

#: deleted with the loop: they checked the loop itself, or the core's own test checks the same rule
DELETED = {
    "tests/dispatch/test_door.py": (
        "test_a_daemon_whose_last_repository_is_handed_to_the_core_starts_again",
        "test_a_daemon_with_a_repository_of_its_own_keeps_the_front_door",
        "test_a_daemon_with_no_repository_left_starts_no_front_door",
    ),
    "tests/dispatch/test_jobs.py": (
        "test_a_daemon_that_yielded_leaves_the_stands_to_the_core",
    ),
    "tests/engine/test_stands_reconcile.py": (
        "test_tick_reconciles_after_the_agents_are_watched",
    ),
    "tests/engine/test_webhooks.py": (
        "test_the_first_tick_is_a_full_poll_and_so_is_the_first_after_the_machine_slept",
    ),
    "tests/engine/test_daemon.py": (
        "test_a_read_of_a_task_asks_the_tracker_for_it_once",
        "test_a_task_is_known_at_a_start_from_its_journal_and_no_tracker_read",
        "test_a_task_whose_facts_did_not_change_is_read_again_only_every_quiet_poll_interval",
        "test_a_wake_in_a_watch_pass_makes_the_next_step_look_at_the_journal_again",
        "test_an_idle_daemon_makes_no_outside_call_and_reads_no_unchanged_journal_between_polls",
        "test_an_idle_watch_pass_looks_once_at_each_journal_and_asks_the_slots_once_per_repository",
        "test_an_outcome_that_counted_no_tokens_keeps_the_last_count",
        "test_engine_close_frees_and_wakes_without_read",
        "test_quiet_poll_reads_only_list_and_epics",
        "test_restart_does_not_read_every_task_in_one_later_tick",
        "test_restart_reads_a_changed_row",
        "test_restart_reads_no_unchanged_task",
        "test_restart_reads_tasks_waiting_on_checks",
        "test_serve_wakes_at_update_deadline_and_does_not_sleep_after_exit",
        "test_twenty_references_with_unchanged_versions_are_read_once_each_over_two_polls",
        "test_waiting_task_rests_without_reads",
        "test_woken_tasks_waiting_for_a_slot_do_not_read_their_journals_each_pass",
        "test_no_epic_reads_outside_the_tree",
        "test_a_poll_wakes_only_the_task_that_changed",
        "test_a_check_that_ends_wakes_its_task_once",
        "test_an_agent_that_exits_during_a_step_of_its_reference_still_wakes_it",
        "test_an_ended_reference_with_a_new_version_is_woken_after_a_daemon_restart",
        "test_an_inbox_answer_signals_the_daemon_which_wakes_that_task_only",
        "test_a_blocker_closed_by_hand_wakes_the_freed_task_at_the_poll",
    ),
    "tests/engine/test_daemon_fleet.py": (
        "test_place_is_told_the_local_slots_left_in_the_pass",
        "test_hold_keeps_task_woken_and_logs_once",
        "test_fleet_tick_before_dispatch",
        "test_held_queue_never_places_or_sends",
        "test_blocked_unbegun_leaves_woken_before_place",
        "test_no_free_slot_leaves_blocked_task_untouched_under_solo",
        "test_a_start_that_takes_the_last_slot_reads_no_blockers_of_the_tasks_after_it",
        "test_serve_starts_and_stops_fleet_around_loop",
    ),
    "tests/engine/test_fleet_hub.py": (
        "test_no_free_slot_holds_and_grants_nothing",
        "test_a_workflow_that_takes_no_slot_is_placed_with_none_free",
        "test_a_queued_task_is_stepped_on_the_hub_and_leased_to_nobody",
        "test_a_repository_the_hub_may_not_run_is_held",
    ),
    "tests/engine/test_answers.py": (
        "test_answer_wakes_the_daemon",
    ),
}


def left():
    return tomllib.loads(loop_guard.LIST.read_text())


def defined(file):
    """The names of the test functions of `file`."""
    path = ROOT / file
    if not path.exists():
        return set()
    return {node.name for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")}


def test_the_loop_is_refused_to_a_test_not_listed(loop_calls):
    for name in loop_guard.LOOP:
        with pytest.raises(loop_guard.LoopRefused, match=name):
            getattr(daemon.Daemon, name)(None)
    assert loop_calls == list(loop_guard.LOOP)
    loop_calls.clear()          # the calls above are what this test is about


def test_a_lifted_guard_refuses_nothing_though_another_patch_puts_it_back():
    """A test's `monkeypatch` may be undone after the guard: it then puts the refusing function back on the class."""
    loop = type("Loop", (), {name: lambda self, _name=name: _name for name in loop_guard.LOOP})
    calls, guard, of_a_test = [], pytest.MonkeyPatch(), pytest.MonkeyPatch()
    lift = loop_guard.refuse(guard, calls, loop)
    of_a_test.setattr(loop, "serve", lambda self: None)
    lift()
    of_a_test.undo()
    assert loop().serve() == "serve" and calls == []


@pytest.mark.parametrize("part", [part if part in ("epics", "daemon", "fleet") else
                                  pytest.param(part, marks=pytest.mark.xfail(strict=True, reason="a later step of #1298"))
                                  for part in PARTS])
def test_no_test_of_the_part_needs_the_loop(part):
    assert left()[part] == []


def test_the_list_names_tests_that_exist():
    listed = left()
    assert set(listed) == set(PARTS)
    missing = [entry for part in PARTS for entry in listed[part] if entry.split("::")[1] not in defined(entry.split("::")[0])]
    assert missing == []


def test_no_deleted_test_is_back():
    assert DELETED
    back = [f"{file}::{name}" for file, names in DELETED.items() for name in sorted(set(names) & defined(file))]
    assert back == []
