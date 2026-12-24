"""What the journal says of a step that failed (raised, refused, lost): the one count the facts of the
conditions, the daemon and the core read. Pure.

A failure is a step that raised (`error`), was refused or lost (`aborted`) or has a `failed` result of a node tagged `retries`. A failure of a
service (a transient error of an adapter, a run its provider refused) and a conflict are none; a round pinned with a registry below 5
still counts a conflict, so that its `gave up` bounds a conflict met again. A count ends with a result of the same step or with
an entry of the owner; the entries `started`, `waiting`, `note`, `notice`, `repair`, `released`, `asked` and `ended` change nothing."""
FORBIDDEN_WORD = "forbidden word"      # the result of a role run whose text holds one
ERROR, REFUSED, LOST = "error", "refused", "lost"
SERVICE_KINDS = ("limit", "unavailable", "auth")      # a run its provider refused
RUN_CAUSES = (LOST, "too large", "no result", "client")      # a run that ended outside the model, the service's refusals aside
FAILED_CAUSES = (ERROR, REFUSED)      # what `daemon.failures` bounds
ALL_BUT_LOST = (ERROR, REFUSED, *(cause for cause in RUN_CAUSES if cause != LOST))      # `failures_in_row`
FACTS = "facts"      # the step an `error` entry names when the facts of a task cannot be read; `{"read": FACTS}` ends its count
NOT_A_RESULT = ("started", "asked", "ended", "aborted")
CONFLICT_REGISTRY = 5      # the pin registry from which a conflict is no failure


def cause_of(entry):
    """Why a run ended for a cause outside the model, from its `aborted` entry: a failure kind or "lost"; None for any other refusal.
    An entry of a lost run made before `cause` existed names only `lost`."""
    return entry.get("cause") or (LOST if entry.get("lost") else None)


def _counts_conflicts(entries):
    """Whether the round's pin is older than registry 5: its conditions have no other bound of a conflict than `gave up`."""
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


def unread(entries):
    """Whether the last reads of the facts failed: no read has worked since, and the owner has not answered."""
    return in_row(entries, FACTS, (ERROR,)) > 0


def counts_unread(service, limited_until, refused_token):
    """Whether a failed read of the facts is a failure of the task. A failure of a service is none: `service` is the reason an adapter gives
    for one, `limited_until` says until when a source takes no requests, `refused_token` why a token was refused; each is None when not so."""
    return service is None and limited_until is None and refused_token is None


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


def waiting(entries, retries):
    """The `repair` entry of the wait for repair that still stands, else None. It stands until its step has a result, its read works, the
    owner answers or acts, or the round stops or ends: a try that fails again is the same wait."""
    found = None
    for entry in entries:
        if "repair" in entry:
            found = entry
        elif found and (entry.get("source") == "owner" or "stopping" in entry or "ended" in entry or entry.get("read") == found["repair"]
                        or (_result(entry) and entry["step"] == found["repair"] and not failure(entry, retries))):
            found = None
    return found


def key(entry, step, cause):
    """The key of the cause of a failure `entry`: tasks with one key wait for one cause. A raised step: the place recorded with it (the
    type of the error and the function), whatever the step; else the step and the cause."""
    return (cause == ERROR and entry.get("place")) or f"{step}:{cause}"


def untold(waits, told):
    """What the notices of the causes need. `waits`: `{key: tasks that wait}`; `told`: `{key: tasks the standing notice named}`. Returns
    `(tell, over)`: the keys whose notice is to be written, for a task it did not name, and the keys no task waits for any more."""
    return (sorted(k for k, tasks in waits.items() if set(tasks) - set(told.get(k, ()))),
            sorted(k for k in told if not waits.get(k)))


def words_in_row(entries, node):
    """The results `forbidden word` of `node` since its last other result."""
    found = 0
    for entry in reversed(entries):
        if _result(entry) and entry["step"] == node:
            if entry["result"] != FORBIDDEN_WORD:
                break
            found += 1
    return found


def standing_question(entries, asks, answering):
    """`(asked entry, left to the owner)` of the question of an ask a failure leads to (`asks`) while it stands, else None. It is held (`holds`)
    until the ask has a result, or the owner stops the task, or the round ends. The answering role (its nodes, `answering`) is not started
    again for it once it raised, was refused or was lost, returned `failed`, or the facts could not be read."""
    found, left = None, False
    for entry in entries:
        if entry.get("holds") and entry.get("asked") in asks:
            if found is None or found["asked"] != entry["asked"]:
                found, left = entry, False
        elif found:
            if (_result(entry) and entry["step"] == found["asked"]) or entry.get("action") == "stop" or "ended" in entry:
                found = None
            else:
                left = left or _gave_no_answer(entry, answering, found["asked"])
    return (found, left) if found else None


def _gave_no_answer(entry, answering, ask):
    """Whether `entry` says the answering role will give no answer to `ask`."""
    if entry.get("error") in (*answering, "facts"):
        return not entry.get("transient")
    aborted = entry.get("aborted")
    if isinstance(aborted, str) and aborted in answering:
        return entry.get("spends") is not False and not entry.get("stage")
    return _result(entry) and entry["step"] in answering and entry["result"] == "failed" and entry.get("answers") == ask
