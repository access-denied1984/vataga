"""What the journal says of a step that failed (`docs/adr/0021-the-scheme-says-what-a-failure-does.md`, decision 2): the one count the facts of the
conditions, the daemon and the core read. Pure.

A failure is a step that raised (`error`), was refused or lost (`aborted`) or has a `failed` result of a node tagged `retries`. A failure of a
service (a transient error of an adapter, a run its provider refused) and a conflict are none; a round pinned before the ADR (registry below 5)
still counts a conflict, so that its `gave up` bounds a conflict met again. A count ends with a result of the same step or with
an entry of the owner; the entries `started`, `waiting`, `note`, `notice`, `repair`, `released`, `asked` and `ended` change nothing."""
FORBIDDEN_WORD = "forbidden word"      # the result of a role run whose text holds one (ADR 0021, decision 6)
ERROR, REFUSED, LOST = "error", "refused", "lost"
SERVICE_KINDS = ("limit", "unavailable", "auth")      # a run its provider refused: ADR 0024
RUN_CAUSES = (LOST, "too large", "no result", "client")      # a run that ended outside the model, the service's refusals aside
FAILED_CAUSES = (ERROR, REFUSED)      # what `daemon.failures` bounds
ALL_BUT_LOST = (ERROR, REFUSED, *(cause for cause in RUN_CAUSES if cause != LOST))      # `failures_in_row`
NOT_A_RESULT = ("started", "asked", "ended", "aborted")
CONFLICT_REGISTRY = 5      # the pin registry from which a conflict is no failure


def cause_of(entry):
    """Why a run ended for a cause outside the model, from its `aborted` entry: a failure kind or "lost"; None for any other refusal.
    An entry of a lost run made before `cause` existed names only `lost`."""
    return entry.get("cause") or (LOST if entry.get("lost") else None)


def _counts_conflicts(entries):
    """Whether the round's pin is older than ADR 0021: its conditions have no other bound of a conflict than `gave up`."""
    pinned = next((e["scheme"] for e in reversed(entries) if isinstance(e.get("scheme"), dict) and "body" in e["scheme"]), None)
    return pinned is not None and pinned["registry"] < CONFLICT_REGISTRY


def failure(entry, retries, conflicts=False):
    """`(step, cause)` when `entry` is a failure, else None. `retries(step)`: whether a `failed` result of the step is one;
    `conflicts`: whether a conflict is one."""
    if step := entry.get("error"):
        return None if entry.get("transient") else (step, ERROR)
    step = entry.get("aborted")
    if isinstance(step, str):
        cause = cause_of(entry)
        if entry.get("spends") is False or (entry.get("conflict") and not conflicts) or entry.get("stage") or cause in SERVICE_KINDS:
            return None
        return step, cause or REFUSED
    if _result(entry) and entry["result"] == "failed" and retries(entry["step"]):
        return entry["step"], REFUSED
    return None


def _result(entry):
    return "step" in entry and "result" in entry and not any(key in entry for key in NOT_A_RESULT)


def in_row(entries, step, causes, retries=lambda step: True):
    """How many failures of `step` with one of `causes` end the journal: back to a result of the step, a read that worked (`step` "facts") or an
    entry of the owner."""
    found, conflicts = 0, _counts_conflicts(entries)
    for entry in reversed(entries):
        if entry.get("source") == "owner":
            break
        if failed := failure(entry, retries, conflicts):
            found += failed[0] == step and failed[1] in causes
        elif entry.get("read") == step or (_result(entry) and entry["step"] == step):
            break
    return found


def last(entries, retries):
    """`(entry, step, cause)` of the last failure while nothing came after it (a result of any step, a read that worked, an entry of the
    owner), else None."""
    for entry in reversed(entries):
        if entry.get("source") == "owner":
            break
        if failed := failure(entry, retries):
            return (entry, *failed)
        if "read" in entry or _result(entry):
            break
    return None


def words_in_row(entries, node):
    """The results `forbidden word` of `node` since its last other result."""
    found = 0
    for entry in reversed(entries):
        if _result(entry) and entry["step"] == node:
            if entry["result"] != FORBIDDEN_WORD:
                break
            found += 1
    return found
