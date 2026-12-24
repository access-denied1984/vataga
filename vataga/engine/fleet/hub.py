"""A machine that runners join: it places the tasks of the repositories only it runs, on itself. A repository a runner is on for is pulled, and its
tasks are leased from the core's store (`vataga.dispatch`).

A repository another machine writes to is asked of that machine by commands (`RelayWriter`). A writer the settings change is handed its predecessor's
ledger first (`hand_over_writers`). It also tells the former hub of a promotion until it answers (`tell_former`).
"""
import http.client
import json
import threading
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from ...plan.domain import plan_of
from .. import problems, providers, settings
from ..journal import Journal, state_root
from ..scheme_flow import SchemeFlow
from ..settings import SettingsError, machine_name
from ..writes import context, ledger
from . import channel, claims, clock, placement, reconcile, remote_writer, replica, store, writers
from .ports import Here, Hold

FORMER_FILE = "former-hub.json"     # {term, url}: the hub this machine replaced, told the term until it answers

# What the fleet's files raise when they cannot be read: the daemon goes on, and `place` grants nothing unchecked.
UNREADABLE = (claims.ClaimStoreError, OSError, ValueError)


@dataclass(frozen=True)
class Unanswered(ledger.Held):
    """The writer gave no answer: `/api/hub/write` answers `pending`."""


class RelayWriter:
    """`gate.Writer` over the commands `admit`, `settle` and `fence` (C7) to the writer `machine`. Fence is queued
    without waiting; other commands wait up to `hub.relay_wait`. An `admit` not answered in time is withdrawn: one the machine has not taken yet grants nothing later;
    one it took may be granted, and that late grant is settled `failed` when
    its result arrives (`channel.take`). `settle` and `fence` stay queued until the
    machine takes them."""

    def __init__(self, state, machine, loaded, *, log=print):
        self.state, self.machine, self.loaded, self.log = state, machine, loaded, log

    def admit(self, op, reference):
        silent = f"writer {self.machine} has not answered"
        from . import relay       # relay imports the inbox, which imports this package
        try:
            status, body = self._call("admit", {"op": asdict(op), "reference": reference})
            if status == 202:
                late = store.withdraw(self.state, body["command"], self.loaded.value("hub.result_keep"))
                if late is None:
                    return Unanswered(silent, ())
                status, body = relay.answer_of(self.machine, late)
            if status == 200:
                return remote_writer.parsed(op.id, body)
            return Unanswered(f"{silent}: {body.get('error')}", ())
        except (OSError, ValueError, KeyError, TypeError) as error:
            return Unanswered(f"{silent}: {type(error).__name__}: {error}", ())

    def settle(self, repository, id, outcome, result):
        """Never raises: the call it reports was made already. True when the settle reached the writer or its queue."""
        return self._tell("settle", {"repository": repository, "id": id, "outcome": outcome, "result": result})

    def fence(self, repository, reference, generation):
        try:
            store.enqueue(self.state, self.machine, "fence",
                          {"repository": repository, "reference": reference, "generation": list(generation)})
        except (OSError, ValueError, TypeError) as error:
            self.log(f"fleet: fence did not reach the writer {self.machine}: {type(error).__name__}: {error}")

    def _tell(self, kind, args):
        try:
            status, body = self._call(kind, args, queue=True)
        except (OSError, ValueError, TypeError) as error:
            status, body = None, {"error": f"{type(error).__name__}: {error}"}
        if status not in (200, 202):
            self.log(f"fleet: {kind} did not reach the writer {self.machine}: {body.get('error')}")
        return status in (200, 202)

    def _call(self, kind, args, queue=False):
        from . import relay       # relay imports the inbox, which imports this package
        return relay.call(SimpleNamespace(state=self.state, loaded=self.loaded), self.machine, kind, args, queue=queue)


def _hold_row(ack):
    return {"incident": ack.incident, "runner": ack.runner, "epoch": ack.epoch, "open": list(ack.open)}


def _hold_name(hold):
    return "/".join((hold["incident"], hold["runner"], hold["epoch"]))


def _holds_of(body, writer):
    """The holds a handoff answer lists, or None when it is not from `writer` or any of them is not well formed."""
    found = body.get("holds")
    if body.get("writer") != writer or not isinstance(found, list):
        return None
    rows = []
    for hold in found:
        if not (isinstance(hold, dict) and all(isinstance(hold.get(name), str) and hold[name] for name in ("incident", "runner", "epoch"))
                and isinstance(hold.get("open"), list) and all(isinstance(id, str) for id in hold["open"])):
            return None
        rows.append({name: hold[name] for name in ("incident", "runner", "epoch", "open")})
    return rows


def _agrees(hold, body):
    """Whether an acknowledgement is of this very hold: installed (`held`) or there (`already`), with the ids it carried."""
    return (body.get("result") in ("held", "already") and body.get("open") == hold["open"]
            and all(body.get(name) == hold[name] for name in ("incident", "runner", "epoch")))


class Hub:
    def __init__(self, loaded, state, machine_file):
        self.loaded = loaded
        self.state = Path(state) if state is not None else state_root()
        self.name = machine_name(loaded)
        self.noticed_at = None
        self.notice = None          # the thread of the term notice to the former hub
        self.baseline = None        # the generation of this process's writes of a task no fence was recorded for

    # the port

    def discovers(self, repository): return True
    def notifies(self): return True

    def stop(self):
        context.set_generation_source(None)

    def here(self, reference):
        return self.holder(reference) in (None, self.name)

    def root_of(self, reference):
        holder = self.holder(reference)
        return None if holder in (None, self.name) else replica.root_of(self.state, holder)

    def start(self, daemon):
        from . import routes       # routes imports the API, which imports this package
        self.loaded = daemon.loaded
        self.log = daemon.log
        context.set_generation_source(self.generation)
        routes.ensure_self(daemon.loaded, self.state)
        self.term()

    def tick(self, daemon):
        self.loaded = daemon.loaded
        self.hand_over_writers(daemon)
        try:
            self.tell_former(daemon)
        except UNREADABLE as error:
            daemon.log(f"fleet: the former hub is not told: {error}")
        reconcile.step(self, self.name, daemon.log)

    # the problems of the runners

    def runner_problems(self):
        """ADR 0024: what the online runners reported with their latest polls, which joins the hub's own problems."""
        reports = {}
        for name, machine in store.machines(self.state).items():
            if name == self.name or machine.hub or not channel.online(machine, self.loaded):
                continue
            found = [problem for row in machine.problems if (problem := problems.of_report(row)) is not None]
            reports[name] = [replace(problem, waiting=tuple(ref for ref in problem.waiting if self.still_waits(ref, name)))
                             for problem in found]
        return reports

    def still_waits(self, reference, machine):
        """Whether the task `reference` can still wait at the runner `machine`, which does not learn that another took it: no other
        machine holds its lease, and none recorded anything of it after the runner did."""
        if self.holder(reference) not in (None, machine):
            return False
        repository, _, name = reference.rpartition("#")
        last = {}
        for other, root in replica.roots(self.state):
            try:
                entries = Journal(repository, name, root).read()
            except (ValueError, OSError):
                continue
            if entries:
                last[other or self.name] = str(entries[-1].get("at", ""))
        return machine not in last or max(last.values()) <= last[machine]

    # the hub this machine replaced

    def tell_former(self, daemon):
        """C17: `POST <former hub url>/api/hub/term` with this machine's own token every `hub.retry_wait` seconds until the former
        hub answers: 200 (it is a runner now) or 409 (it holds a term at least as high). An error or no answer is tried again."""
        root = store.folder(self.state)
        saved = store.read(root, FORMER_FILE, None)
        if not isinstance(saved, dict) or not isinstance(saved.get("url"), str) or not saved["url"] or "term" not in saved:
            return
        now = clock.elapsed()
        if self.noticed_at is not None and now - self.noticed_at < self.loaded.value("hub.retry_wait"):
            return
        if self.notice is not None and self.notice.is_alive():
            return              # the call of an earlier tick is still waiting: the step never waits for the former hub
        self.noticed_at = now
        path = settings.path_of(self.loaded, "hub.token_file", self.loaded.files[settings.MACHINE])
        token = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        body = {"term": saved["term"], "hub_url": self.loaded.value("hub.listen_url")}
        request = urllib.request.Request(f"{saved['url'].rstrip('/')}/api/hub/term", data=json.dumps(body).encode(), method="POST",
                                         headers={"Authorization": f"Machine {token}", "Content-Type": "application/json"})
        timeout = self.loaded.value("hub.request_timeout")
        self.notice = threading.Thread(target=self.send_notice, args=(daemon, request, timeout, saved), name="former-hub-notice", daemon=True)
        self.notice.start()

    def send_notice(self, daemon, request, timeout, saved):
        try:
            with urllib.request.urlopen(request, timeout=timeout):
                pass
        except urllib.error.HTTPError as error:
            if error.code != 409:
                daemon.log(f"fleet: the former hub answered {error.code} to the term notice")
                return
        except (OSError, http.client.HTTPException) as error:
            daemon.log(f"fleet: the former hub is not reached: {type(error).__name__}")
            return
        try:
            with store.locked(self.state) as locked:
                if store.read(locked, FORMER_FILE, None) == saved:
                    (locked / FORMER_FILE).unlink(missing_ok=True)
        except UNREADABLE as error:
            daemon.log(f"fleet: the former hub is not told: {error}")

    # a changed writer

    def hand_over_writers(self, daemon):
        """Move each writer the settings now resolve to another machine, one step a call. Each step may be repeated, so a
        crash between them loses nothing."""
        self.loaded = daemon.loaded
        try:
            table = writers.table(self.state)
        except UNREADABLE as error:
            daemon.log(f"fleet: the writers are not read: {error}")
            return
        for repository, current in table.items():
            if repository not in self.loaded.names("repositories"):
                continue
            try:
                self._hand_over(daemon, repository, current)
            except (*UNREADABLE, SettingsError, ledger.LedgerError) as error:
                daemon.log(f"fleet: the writer of {repository} is not handed over: {error}")

    def _hand_over(self, daemon, repository, current):
        row = writers.handoffs(self.state).get(repository)
        to = row["to"] if row and row["sent"] else writers.resolved(self._layer(repository), repository, self.name)
        if to == current:
            writers.set_handoff(self.state, repository, None)
            return
        row = dict(row) if row and row["to"] == to else {"to": to, "sent": False, "command": None, "reason": ""}

        def wait(reason):
            writers.set_handoff(self.state, repository, {**row, "reason": reason})

        machines = store.machines(self.state)
        for name in (current, to):
            if name != self.name and name not in machines:
                return wait(f"{name} is not a joined machine")
        if row.get("transfer") is None:
            if current == self.name:
                row["sent"] = True
                wait("handing over")
                answer, held = ledger.handover(self.state, repository, to)
                holds = [_hold_row(ack) for ack in held]
            else:
                queued, result = (False, None) if row["command"] is None else store.command_state(self.state, row["command"])
                if result is None:
                    if not channel.online(machines[current], self.loaded):
                        return wait(f"writer {current} is offline")
                    said = row.get("answer") or f"writer {current} has not answered"     # asking again keeps the last answer
                    if not queued:
                        row["sent"] = True
                        wait(said)      # first: the command is never sent unrecorded
                        row["command"] = store.enqueue(self.state, current, "handoff", {"repository": repository, "to": to}).id
                    return wait(said)
                body = result.detail.get("body")
                body = body if result.outcome == "ok" and isinstance(body, dict) else {}
                answer, holds = body.get("result"), _holds_of(body, current)
            row["command"] = None
            if answer == "open ops":
                row["sent"] = False         # nothing was handed: the setting may name another machine again
                row["answer"] = f"writer {current} has open operations"
                return wait(row["answer"])
            if answer not in ("handed", "already"):
                if result.outcome in ("unknown command", "refused"):
                    row["sent"] = False     # the command did not run
                row["answer"] = f"writer {current}: {result.detail.get('reason') or result.outcome}"
                return wait(row["answer"])
            if holds is None:       # the holds the old writer carries are not known: the new one must not admit; ask again
                row["answer"] = f"writer {current}: its holds cannot be read"
                return wait(row["answer"])
            row["transfer"] = {"holds": holds, "commands": {}}
            wait("carrying the holds")
        reason = self._carry(repository, to, row, wait)
        if reason is not None:
            return wait(reason)
        self._move(repository, to)
        getattr(daemon, "cache", {}).pop(repository, None)     # its engine was connected to the old writer

    def _carry(self, repository, to, row, wait):
        """Install every hold of the old writer at the new one, as it was (`carried`), and see each acknowledged before the
        table names the new writer; None when all are, else why not. The old ledger keeps its holds. A hold is installed
        again as often as needed (`already`), and the row, kept on disk, says which command each waits on."""
        transfer = row["transfer"]
        for hold in transfer["holds"]:
            name = _hold_name(hold)
            args = {"repository": repository, **hold}
            if to == self.name:
                ack = ledger.hold(self.state, repository, hold["incident"], hold["runner"], hold["epoch"], carried=hold["open"])
                if _agrees(hold, {**_hold_row(ack), "result": ack.status}):
                    continue
                return f"the hold {name} is acknowledged with other ids by {to}"
            command = transfer["commands"].get(name)
            queued, result = (False, None) if command is None else store.command_state(self.state, command)
            if result is None:
                if command is None or not queued:
                    machines = store.machines(self.state)
                    if not channel.online(machines[to], self.loaded):
                        return f"writer {to} is offline"
                    transfer["commands"][name] = store.enqueue(self.state, to, "hold", args).id
                    wait("carrying the holds")
                return f"writer {to} has not acknowledged the hold {name}"
            body = result.detail.get("body")
            if result.outcome == "ok" and isinstance(body, dict) and body.get("writer") == to and _agrees(hold, body):
                continue
            del transfer["commands"][name]      # asked again at the next tick
            why = result.detail.get("reason") or result.outcome
            wait("carrying the holds")
            return f"writer {to} did not acknowledge the hold {name}: {why}"
        return None

    def _move(self, repository, to):
        """Give the new writer its ledger back and the generation of every lease, then name it in the table. A command to
        it is taken in the order queued, ahead of any `admit` the new table sends it."""
        from ...dispatch.adapters import hub as leasing       # which imports this package
        with claims.admission(self.state):
            if to == self.name:
                ledger.take_over(self.state, repository)
            else:
                store.enqueue(self.state, to, "handoff", {"repository": repository, "to": to})
            for reference, generation in leasing.generations_held(self.state, self.loaded).items():
                if reference.rpartition("#")[0] != repository:
                    continue
                if to == self.name:
                    ledger.fence(self.state, repository, reference, generation)
                else:
                    store.enqueue(self.state, to, "fence",
                                  {"repository": repository, "reference": reference, "generation": list(generation)})
            writers.move(self.state, repository, to)

    def _layer(self, repository):
        """The settings with the layer of `repository`, loaded once for each version of the daemon's."""
        return self.loaded.derived(f"fleet.writer.{repository}", lambda: settings.load(
            repository, machine_file=self.loaded.files[settings.MACHINE], shipped=self.loaded.shipped, others_stop=True))

    def place(self, daemon, reference, begun, local_slots):
        holder = self.holder(reference)
        if holder is not None:
            return Here() if holder == self.name else Hold(f"on {holder}")
        if begun:
            return Here()       # begun here stays here, whatever was switched since
        try:
            return self.choose(daemon, reference, local_slots)
        except SettingsError as error:
            return Hold(str(error))

    # what it decides with

    def holder(self, reference):
        """The machine that holds the lease of the task; only a task of a pulled repository is leased."""
        if not settings.pulled(self.loaded, reference.rpartition("#")[0]):
            return None
        from ...dispatch.adapters import hub as leasing       # which imports this package
        return leasing.holder(self.state, self.loaded, reference)

    def term(self):
        """The fleet's term; the first one is this machine's."""
        found = store.term(self.state)
        if found is None:
            found = (1, self.name)
            store.set_term(self.state, *found, self.loaded.value("hub.listen_url") or "")
        return found

    def generation(self, reference):
        """F13: the generation of a write of this hub's daemon. A task of a pulled repository: that of this machine's lease, none without one,
        so a write at another holder's fence is refused. Any other task: the fence recorded for it (a lease of an earlier release left one),
        else one newer than every grant before this process wrote."""
        repository = reference.rpartition("#")[0]
        if settings.pulled(self.loaded, repository):
            from ...dispatch.adapters import hub as leasing       # which imports this package
            held = leasing.generations_held(self.state, self.loaded).get(reference)
            return held if held is not None and self.holder(reference) == self.name else context.NO_GENERATION
        found = ledger.fence_of(self.state, repository, reference)
        if found is not None:
            return found
        if self.baseline is None:
            self.baseline = (*self.term(), store.next_seq(self.state))
        return self.baseline

    def choose(self, daemon, reference, local_slots):
        ref = daemon.known[reference].ref
        engine = daemon.engine(ref.repository)
        roles = self.roles_models(engine, ref, daemon)
        # A workflow that takes no slot runs however many are taken.
        slots = local_slots if daemon.takes_slot(reference) else max(local_slots, 1)
        here = placement.Candidate(self.name, True, frozenset(daemon.served()), slots,
                                   frozenset(model for models in roles.values() for model in models
                                             if model.partition(":")[0] in engine.loaded.names("providers")))
        return placement.choose(engine.loaded, self.name, ref, roles, [here])

    def runners(self):
        """The joined runners as candidates: online (C9), the repositories, the models (`provider:model` of a provider that is
        up) and the free slots they reported in their latest poll."""
        found = []
        for name, machine in store.machines(self.state).items():
            if name == self.name or machine.hub:
                continue
            caps = machine.capabilities if isinstance(machine.capabilities, dict) else {}
            repositories = caps.get("repositories")
            providers_ = caps.get("providers") if isinstance(caps.get("providers"), dict) else {}
            local = caps.get("local") if isinstance(caps.get("local"), dict) else {}
            models = set()
            for provider, info in providers_.items():
                if not isinstance(info, dict) or not isinstance(info.get("models"), list):
                    continue
                if info.get("kind") == "local":
                    seen = local.get(provider)
                    if not isinstance(seen, dict) or not (seen["open"] is True if "open" in seen else seen.get("up") is True):
                        continue
                models.update(f"{provider}:{model}" for model in info["models"] if isinstance(model, str))
            found.append(placement.Candidate(name, channel.online(machine, self.loaded),
                                             frozenset(r for r in repositories if isinstance(r, str)) if isinstance(repositories, list) else frozenset(),
                                             machine.slots_free, frozenset(models)))
        return found

    def roles_models(self, engine, ref, daemon=None):
        """`{role: its models after the model rules}` of the roles the workflow of `ref` runs. A node whose setting names no
        role (`questions.answered_by = "owner"`) runs no agent. With a `daemon`, a role whose rules read a task fact is planned
        with the facts of the task (`task_keywords`), as the machine that runs it will choose; one whose run may be given
        several steps is a `placement.EveryStep`."""
        from .. import run
        flow = run.workflow_of(engine, ref)
        if not isinstance(flow, SchemeFlow):
            return {}
        roles = dict.fromkeys(flow.role_of_node(node) for node in flow.scheme.nodes)
        found = {}
        for role in roles:
            if role not in engine.loaded.names("roles"):
                continue
            each = []
            for keyword in self.task_keywords(daemon, engine, ref, role):
                models = providers.plan(role, engine.loaded, engine.now(), self.state, **keyword).models
                # A list with nothing at or above the floor stays whole: the machine that takes it records the wait for the settings.
                each.append([model for model in models if providers.meets(engine.loaded, role, model)] or models)
            found[role] = each[0] if all(models == each[0] for models in each) else placement.EveryStep(each)
        return found

    def task_keywords(self, daemon, engine, ref, role):
        """The keywords of each choice placement makes for `role`: `{"task": TaskFacts}` when its rules read a task fact and the
        daemon knows the task, one for each size the run may have, else one empty."""
        from .. import choice_facts, model_rules, plan_steps
        if daemon is None or ref is None or not model_rules.reads_task(engine.loaded, role):
            return [{}]
        reference = ref.text()
        known = daemon.known.get(reference)
        task = getattr(getattr(known, "facts", None), "task", None)
        listed = daemon.listed_tasks.get(reference)
        labels = task.labels if task is not None else listed.labels if listed is not None else ()
        entries = tuple(self.journal_entries(ref, reference))
        sizes = [""]
        if role == plan_steps.ROLE:
            body = getattr(task if task is not None else listed, "body", "")
            sizes = [plan_steps.size_of_run(engine.loaded, ref.repository, labels, step) for step in self.possible_steps(body, entries)]
        return [{"task": choice_facts.TaskFacts(ref.repository, tuple(labels), entries, size)} for size in dict.fromkeys(sizes)]

    @staticmethod
    def possible_steps(body, entries):
        """The steps the next worker run of the task may be given (None: the whole task). The hub may hold no branch of the task, so
        it cannot tell whether a recorded passed step is still in it: with one recorded, every step of the plan is possible, and the
        whole task is always possible for answers and excursions."""
        from .. import plan_steps
        plan = plan_of(body or "")[0]
        if plan is None:
            return [None]
        passed = {number for number, _ in plan_steps.passed_of(entries, plan.key)}
        if not passed:
            return [plan.steps[0], None]
        return [*plan.steps, None]

    def journal_entries(self, ref, reference):
        """The entries of the journal of the machine that last ran the task: the lease's machine while a lease holds, else the
        journal (this machine's own or a replica's) whose last entry is the latest; `[]` when no journal is readable. Entry times
        are whole seconds, so on equal times the longer journal wins, and on equal length the machine name (this machine's own
        journal, named '', first): the choice is the same on every call."""
        holder = self.holder(reference)
        if holder is not None:
            root = self.state if holder == self.name else replica.root_of(self.state, holder)
            return self.read_journal(ref, root)
        best, latest = None, []
        for machine, root in replica.roots(self.state):
            found = self.read_journal(ref, root)
            if not found:
                continue
            key = (str(found[-1].get("at", "")), len(found), machine)
            if best is None or key > best:
                best, latest = key, found
        return latest

    @staticmethod
    def read_journal(ref, root):
        try:
            return Journal(ref.repository, ref.name(), root).read()
        except (ValueError, OSError):
            return []
