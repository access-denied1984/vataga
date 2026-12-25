"""A planned task as its journal tells it.

`of` is the one place that says which steps are done and which is next: the facts, the step a run is given and the step `step tests` checks all
read it. The counts of the current round (`tries`, `uncounted_visits`) and the `{step}` part of the worker's prompt are here too.
"""
from ..plan.adapters import parser_named
from ..plan.application import progress, read, size_of
from .outcomes import pairs

ROLE, STEP, NOT_COMMITTED, PASSED = "worker", "step", "not committed", "passed"
GIVEN_BACK = (NOT_COMMITTED, "forbidden word")      # results whose next run finishes the same work: it is no new try


def passed_of(entries, key):
    """`(step, commit)` of the passed step tests of the plan `key`, in the whole journal."""
    return [(data["plan_step"], data["commit"]) for entry in entries
            if entry.get("result") == PASSED and isinstance(data := entry.get("data"), dict) and data.get("plan") == key and "commit" in data]


def parser_of(loaded, repository):
    """The task parser of `repository`: every reader of a plan asks this one."""
    name = loaded.repository_value(repository, "task_filing.parser")
    return loaded.derived(("task parser", name), lambda: parser_named(name))


def size_labels_of(loaded, repository):
    return loaded.repository_value(repository, "cards.size_labels") or {}


def filed_of(loaded, repository, body, labels):
    """A task of `repository` as its parser reads it."""
    return read(parser_of(loaded, repository), body, labels, size_labels_of(loaded, repository))


def of(git, filed, head, entries):
    """`(plan, problems, progress)` of a task as its parser read it (`filed_of`): `head` is the local head of its worktree (None without one),
    `entries` its whole journal. `plan` and `progress` are None without a plan the engine can read."""
    plan = filed.plan
    if plan is None:
        return None, filed.problems, None
    return plan, (), progress(plan, passed_of(entries, plan.key), lambda commit: head is not None and git.contains(commit, head, False))


def size_of_run(loaded, repository, labels, step):
    """The size of a worker run given `step` (None: it is given the whole task): the step's, else the task's size label's, else ""."""
    return size_of(step, tuple(labels), size_labels_of(loaded, repository))


def _worker_result(entry):
    return entry.get("role") == ROLE and "result" in entry and "step" in entry and entry.get("source") != "owner"


def tries(entries, key, number):
    """The runs given the step `number` of the plan `key` in these entries of a round that ended with a result, since its last passed step tests.
    A lost run has no result; the run after a `not committed` or a `forbidden word` is no try."""
    since = max((i for i, e in enumerate(entries) if e.get("result") == PASSED and isinstance(e.get("data"), dict)
                 and (e["data"].get("plan"), e["data"].get("plan_step")) == (key, number)), default=-1)
    found = 0
    for first, last, kind in pairs(entries):
        start = entries[first]
        if first <= since or kind != "result" or (start.get("role"), start.get("plan"), start.get("plan_step")) != (ROLE, key, number):
            continue
        before = next((e["result"] for e in reversed(entries[:first]) if _worker_result(e)), None)
        found += before not in GIVEN_BACK
    return found


def uncounted_visits(entries):
    """The uncounted visits of the worker in these entries of a round, the runs after a `not committed` or a `forbidden word` aside."""
    found, before = 0, None
    for entry in entries:
        if not _worker_result(entry):
            continue
        found += bool(entry.get("uncounted")) and before not in GIVEN_BACK
        before = entry["result"]
    return found


def stepped(entries):
    """The `data` of the latest `step` result in these entries, or None: the step `step tests` is to check."""
    return next((e.get("data") for e in reversed(entries) if _worker_result(e) and e["result"] == STEP), None)


def failed_check(entries, key, number):
    """The `data` of the latest step tests of the step when it failed, else None."""
    for entry in reversed(entries):
        data = entry.get("data")
        if entry.get("source") == "engine" and "result" in entry and isinstance(data, dict) and (data.get("plan"), data.get("plan_step")) == (key, number) \
                and "tests" in data:
            return data if entry["result"] == "failed" else None
    return None


def prompt_part(plan, step, done, entries, target_tag):
    """The `{step}` part of the worker's prompt: the one step of this run, what is done and, on another try, what failed (`entries`: the round's)."""
    total = len(plan.steps)
    lines = [f"This run does one step of the task's plan: step {step.number} of {total}. Do that step only; the other steps are other runs'.",
             f"Goal: {step.goal}",
             *([f"Files: {', '.join(step.files)}"] if step.files else []),
             f"Tests that show the step is done: {', '.join(step.green)}",
             f"Take `{target_tag}` off the examples these tests name.",
             f"Commit the step; end its commit message with the trailer `Step: {step.number}/{total}`."]
    if done:
        lines += ["Steps done:", *(f"{one.number}. {one.goal}" for one in plan.steps if one.number in done)]
    if failed := failed_check(entries, plan.key, step.number):
        lines += ["The tests of this step failed after your previous run of it:",
                  *(f"- {test}: {outcome.upper()}" for test, outcome in failed["tests"].items() if outcome != PASSED),
                  *(["Their output:", "```", failed["tail"], "```"] if failed.get("tail") else [])]
    return "\n".join(lines) + "\n"
