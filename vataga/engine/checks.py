"""The registry of result checks: `roles.<r>.check = "<name>"` names the entry that reads what the role gives back.

An entry is a module with `NAME`, `NONE` (the verdict of a role that is not started), `INVALID` (the verdict of a report that fails the
check), `SETTINGS` (its table, named as the check: `name: (kind, empty, description)` or a sub-table), `TEMPLATES` (the settings that hold `{fields}`, and which), and the functions `select(ctx, role, folder)`,
`refusal(ctx, selection)` (the reasons not to start; `[]` starts), `prompt(ctx, selection, last_checks, tail_lines)`,
`record(selection, mask)` (what the start journals) and `problems(verdict, data, record)`. The engine calls these, never a module by name.
"""
import re

from . import answer_check, cards_check, question_check, walk

CHECKS = {walk.NAME: walk, cards_check.NAME: cards_check, question_check.NAME: question_check, answer_check.NAME: answer_check}


# ---- the failed tests of a check command (docs/adr/0012-a-test-that-fails-on-the-base-is-not-the-tasks.md)

TABLE = "checks"       # the settings table that says how the failed tests are read and run again (`checks.failures_from`, ...)
FAILED, ERROR, PASSED = "failed", "error", "passed"


def failed_ids(text, pattern):
    """The ids of the failed tests in `text`: group 1 of `pattern` matched per line, each once, in the order they appear."""
    return list(dict.fromkeys(re.findall(pattern, text, re.MULTILINE)))


def failed_count(text, patterns):
    """How many tests `text` says failed: every match of every pattern (one group, a number), summed."""
    return sum(int(number) for pattern in patterns for number in re.findall(pattern, text))


def outcomes(text, pattern):
    """`{id: outcome}` of a rerun's output: `pattern` has the groups outcome and id; the outcome is lowercase, the last report of an id counts."""
    return {one[1]: one[0].lower() for one in re.findall(pattern, text, re.MULTILINE)}


def classify(failed, head, base, changed):
    """`{task, flaky, base}`: the failed tests told apart by their reruns. `head` and `base` map an id to the outcome its rerun reported (an id
    that is not there was not reported); `changed` is the set of files the task changed. A test is the task's unless it is flaky (passed on the
    head, in no changed file) or a base failure (failed or error on the head and on the base)."""
    found = {"task": [], "flaky": [], "base": []}
    broken = (FAILED, ERROR)
    for test in failed:
        on_head = head.get(test)
        if on_head == PASSED and test.split("::")[0] not in changed:
            found["flaky"].append(test)
        elif on_head in broken and base.get(test) in broken:
            found["base"].append(test)
        else:
            found["task"].append(test)
    return found
