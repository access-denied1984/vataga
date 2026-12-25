"""The notices of what holds tasks back, over their journals: a held provider, a long wait for the tracker and a journal that cannot be read.

The daemon calls them for the tasks it looked at, the core for the tasks of its store.
"""
from datetime import datetime

from vataga.engine import holds, inbox, problems, refs, run
from vataga.engine import entries as entries_module
from vataga.engine.journal import Journal

RULES_WAIT = "rules-wait:"            # the token of the notice of a long wait for the tracker: `rules-wait:<journal>:<index of the wait>`
UNREADABLE = "journal:"               # the token of the notice of a journal that cannot be read: `journal:<journal>`


def close_hold_notices(repository, state) -> bool:
    """Close the notices of holds an earlier engine left open in journal 0; whether one was closed."""
    notices = Journal(repository, 0, state)
    found = [entries_module.token_of(ask) for ask in inbox.open_asks(notices.read())]
    closed = [token for token in found if token.startswith("hold:")]
    for token in closed:
        notices.append({"step": "daemon", "result": "released", "token": token, "source": "daemon"})
    return bool(closed)


def machine(repository, state, causes, source, log) -> bool:
    """One inbox notice per cause that stops the repository from taking a task (`machine_check.Cause`), in its journal 0 (token `machine:<key>`):
    opened once while the cause lasts and closed when it is gone; whether one changed."""
    wanted = {f"machine:{cause.key}": cause for cause in causes}
    notices, changed = Journal(repository, 0, state), False
    entries = notices.read()
    for token, cause in wanted.items():
        if inbox.open_ask_of(entries, token) is None:
            notices.append({"asked": f"the machine is not ready: {cause.text}", "options": {}, "head": None,
                            "reason": f"{repository} takes no task until it is", "token": token, "source": source})
            log(f"{repository}: the machine is not ready: {cause.text}")
            changed = True
    for ask in inbox.open_asks(entries):
        token = entries_module.token_of(ask)
        if token.startswith("machine:") and token not in wanted:
            notices.append({"step": "daemon", "result": "cleared", "token": token, "source": source})
            changed = True
    return changed


def unreadable_journals(repository, state, unread, source, answer_wait, log) -> bool:
    """One notice in journal 0 of the repository for each task whose journal cannot be read (`unread`: `{journal: (reference, path, why)}`,
    token `journal:<journal>`): told once while that lasts, also when the owner has seen it, and closed when the file can be read again;
    whether one was opened or closed."""
    wanted = {f"{UNREADABLE}{name}": found for name, found in unread.items()}
    notices = Journal(repository, 0, state)

    def changes(entries):
        told = {}       # token -> its ask, while the file has not been read since
        for entry in entries:
            token = entries_module.token_of(entry)
            if not token.startswith(UNREADABLE):
                continue
            if "asked" in entry:
                told[token] = entry
            elif entry.get("result") == "readable":
                told.pop(token, None)
        return {token: found for token, found in wanted.items() if token not in told}, [ask for token, ask in told.items() if token not in wanted]

    if not any(changes(notices.listed())):
        return False
    with inbox.step_lock(notices, answer_wait):
        opened, closed = changes(notices.read())
        for token, (reference, path, why) in opened.items():
            notices.append({"asked": f"{reference}: its journal cannot be read: {path}", "options": [inbox.SEEN], "head": None,
                            "reason": f"{why}. Nothing is started for {reference} until the file can be read", "token": token, "source": source})
            log(f"{reference}: its journal cannot be read: {why}")
        for ask in closed:
            notices.append(inbox.closing_step(ask, source, "readable"))
    return bool(opened or closed)


def waits_for_held(engine, state, journals) -> tuple[list, dict]:
    """`(waits, held)` of the tasks `journals` yields, `(reference, entries)`: the models each waits for and those of them that are held."""
    waits, held = [], {}
    if not holds.all_holds(state, engine.now()):
        return waits, held      # nothing is held: no journal is read
    for reference, entries in journals:
        for _, wait in run.waits_in_force(entries, "pool"):
            models = wait.get("held_models") or []
            waits.append((reference, models))
            for model in models:
                if found := holds.held(state, model, engine.now()):
                    held[model] = found
    return waits, held


def held_providers(state, loaded, waits, held, moment) -> bool:
    """One problem of the store for each provider whose hold tasks wait for, answered when none does (ADR 0024); whether one changed."""
    return problems.held_providers(state, loaded, waits, held.get, moment)


class RulesWaits:
    """One notice in journal 0 of a repository for a wait for the tracker older than `rules.wait_notice_after` seconds. Its token names the
    wait by its index in the reference's journal, so a notice is opened once per wait, also across restarts and after `seen`; it closes when
    its own journal says the wait is over.

    `waits(engine, reference, ref)`: the waits for the tracker in force; `over(reference)`: whether the task has ended or is not this
    machine's; `unknown(reference)`: whether its waits cannot be read now, so that a notice stays as it is."""

    def __init__(self, waits, over, source, answer_wait, log, unknown=lambda reference: False):
        self.waits, self.over, self.source, self.answer_wait, self.log = waits, over, source, answer_wait, log
        self.unknown = unknown

    def watch(self, repository, engine, state, tasks, now) -> bool:
        """`tasks`: `(reference, ref)` of the tasks of the repository that have not ended; whether a notice was opened or closed."""
        notices = Journal(repository, 0, state)
        after = engine.loaded.repository_value(repository, "rules.wait_notice_after")
        due = {}
        for reference, ref in tasks:
            for index, entry in self.waits(engine, reference, ref):
                if now >= datetime.fromisoformat(entry["at"]).timestamp() + after:
                    due[f"{RULES_WAIT}{ref.name()}:{index}"] = (reference, entry)

        def changes(entries):
            asked = {entries_module.token_of(entry) for entry in entries if "asked" in entry}
            closed = [ask for ask in inbox.open_asks(entries)
                      if entries_module.token_of(ask).startswith(RULES_WAIT) and not self.still_waits(repository, engine, ask["token"])]
            return {token: found for token, found in due.items() if token not in asked}, closed

        if not any(changes(notices.listed())):
            return False
        with inbox.step_lock(notices, self.answer_wait):
            opened, closed = changes(notices.read())
            for token, (reference, wait) in opened.items():
                notices.append({"asked": f"{reference} waits for the tracker", "reason": wait["reason"], "options": [inbox.SEEN],
                                "head": None, "token": token, "source": self.source})
                self.log(f"{reference}: waits for the tracker: {wait['reason']}")
            for ask in closed:
                notices.append({"step": ask["asked"], "result": "resolved", "token": ask["token"], "source": self.source})
        return bool(opened or closed)

    def still_waits(self, repository, engine, token) -> bool:
        """Whether the wait a notice's token names is still in force, by the reference's journal alone: nothing is read from the tracker."""
        name, _, index = token.removeprefix(RULES_WAIT).rpartition(":")
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:
            return False
        if self.over(ref.text()):
            return False
        if self.unknown(ref.text()):
            return True
        return any(found == int(index) for found, _ in self.waits(engine, ref.text(), ref))
