"""`vataga engine step <repository>#<task>`: read the facts and the journal, decide, do one step, record it.

Nothing but the facts (tracker, code host, git) and the journal holds state; a step is one call and the engine may die
between any two lines of it. So:
- an outside action is recorded before (`{started, head, source}`) and after (`{step, result, head, source}`, the entry
  the interpreter replays); a role also records its agent's handle right after starting it;
- a step found started but not finished is checked against the facts, not repeated: a role by its handle (running: wait;
  finished: read its result), an action by what it changed (a PR open, a PR merged); an action with nothing to look at
  is repeated, because every port action first looks whether it is done;
- one lock per reference: a second `step` of the same reference meanwhile does nothing and says so;
- what a reference works on is the registry entry its workflow names (`works_on.WORKS_ON`): its facts, its branch, the "what you work on" block of a role's prompt.
  Two references may work on one branch: a step takes the branch under a file lock (`{branch, run: taken}`), waits (`branch busy: <ref>`) while another
  runs on it, and gives it back (`released`) when its round waits on an ask or a fact and when it ends; `cleanup` leaves a worktree another round still keeps (`kept`).

A node kind is a registry entry: `KINDS` (kind -> `Kind`): `role` (an agent), `command` (a process of the scheme's own), `action` (one entry of
`ACTIONS`, which runs a git, code host or tracker action) and `ask` (a question for the owner; the entry `{asked, options, head}` is what an
inbox reads). What flows where (counts, orders, what a result leads to) is the scheme of the settings; this module only does the node the
interpreter names.

The engine names an agent's handle and journals it before the agent starts, so a kill at any point leaves either no agent
(the adapter says `unknown` for the handle: the step starts again under a new one) or one known by its handle.

A step that changes the worktree (a writing role, `merge base`) pushes nothing: its result entry records `data: {commit, remote, folder}`
(the folder's HEAD after, the remote branch head when it started) and the step `push` publishes, over that remote head and never forced;
a question records the `commit` (and the `per` values) it was asked for, and its answer counts for them only.
A role's started entry records the `per` values of its node, and its result takes them from there, also after a restart (not `commit`: the role makes it).

A base conflict is left in the worktree by `merge base` (recorded as an aborted step, not a result); the settings route
`base conflict` to a role (shipped: the worker), whose prompt then says it resolves the unfinished merge; `merge base`
goes on after it. A write refused for a forbidden word (guard.py) aborts the step and asks the owner (`<step>: forbidden word`).
Before that, a role run whose answer or commit messages hold one ends as `forbidden word` and only the places are recorded (`words_held`):
the scheme runs the role again twice, then asks `<node>: forbidden word`.
Step `checks` follows the setting `checks_from`: the code host's checks, the repository's `check` command run in the task's
worktree as a process of its own (adapters/command_check.py; its result is journalled with `data: {exit, head, tail}`), or both.
A task is stacked on the blocker whose open PR holds the heads of its other blockers' open PRs (`ports.stacking`): its branch
starts from that blocker's branch and its PR is opened against it; when that PR is no longer open the engine retargets the
task's PR onto the base wanted then (step `retarget`) and merges the base in. The action `split task` creates the parts of a role's `split` (`data.tasks`) as sub-tasks
through the tracker; no shipped workflow runs it, a repository's own may.
When the task ends (any `End`), the engine's own work on it is cleaned up once (`cleanup`, a git action).
"""
import fcntl
import hashlib
import json
import re
import shlex
import subprocess
import threading
import traceback
import types
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace, field
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

from ..adapters.github.git_tools import git as run_git
from ..agents.protocol import Endpoint
from ..adapters.github.issues_transport import SERVICE_REASONS
from ..dispatch.application import failures, needs as need_cases
from ..findings.application import bug_tests, repair as repairs
from ..questions import application as questions
from . import machine_check, problems as problem_store
from . import adapter_agent, agent_hooks, answer_check, answer_schema, agents, checks, question_check, choice_facts, epics, guard, includes, inputs, isolation, languages, model_choice, model_rules, model_use, probe, processes, providers, refs, runtimes, settings, settings_view, skills, targets, test_runs, tools
from . import pr_body as pr_body_text
from .agent import FAILED, FINISHED, RUNNING, UNKNOWN, AgentError
from . import entries as entries_module
from . import rules as rules_module
from . import trackers as trackers_module
from ..plan.application import SIZES, without_plan
from ..ports.tracker import TrackerError
from . import findings as findings_module
from . import remainders
from . import flow as flow_module
from . import interpret, outcomes, pin, plan_steps, scheme_check, vocabulary, surfaces, take
from .vocabulary import APPROVAL, APPROVALS
from .pin import PinnedJournal
from . import holds as holds_module
from .scheme_flow import SchemeFlow
from .writes import context, gate, ledger, legacy
from .decisions import Ask, End, Step, Wait
from .per import PER, entry_value, recorded_value, resolution_name, resolutions
from .rounds import begun, last_ended, restart_cut, rounds_closed
from .journal import Journal, ReadOnly, state_root
from . import branches, ports
from .ports import Facts, KeepFailed, LockTimeout, MissingLabels, PushContentRefused, PushRefused, RemoteMoved, StaleHead, read_facts, subject_id
from .rounds import stopping_of
from .fact_registry import FACTS
from .works_on import WORKS_ON
from ..intake.domain.budget import RateLimited, busy_text

from . import works_on as works_on_module
from ..intake.domain.cache import NeedsFacts


@dataclass
class Engine:
    loaded: object              # the settings
    repository: str
    tracker: object
    host: object
    git: object
    agent: object
    state: object = None        # the journal's root (None: the user's state directory)
    choose: object = providers.choose
    now: object = providers.now
    workflow: object = None     # a `Flow` that stands for the workflow of every reference; None: the scheme the settings hold for it
    command: object = None      # runs the repository's check command (adapters/command_check.py); None: on the user's state directory
    writer: object = None       # who admits its outside writes (`gate.protect` sets it); None: none is admitted through one
    hold: bool = False          # nothing new is begun (`queue.mode`, a drain): only a step already started is finished or run again
    commit: str = ""           # the commit of the code the serving process runs (the fact `engine_commit`); "" outside a daemon or a core
    intake: object = None       # the cache the core's steps read from (`vataga.intake.adapters.wrapped.Intake`); None: a step reads the sources itself
    noted: object = None       # `noted(engine, ref, facts)` is told what a read of a reference's facts found; a core keeps it for its task list

    def __post_init__(self):
        if self.choose is providers.choose:          # the readings of the providers are noted under the state
            self.choose = partial(providers.choose, state=self.state if self.state is not None else state_root())


WAITS_FOR_FACTS = "waits for facts"      # the reason of a wait whose step asked a source for what it has not read


@dataclass(frozen=True)
class Outcome:
    decision: object            # Step (done or started), Wait, Ask or End
    result: str | None = None   # the journalled result of a step that ran
    note: str = ""
    more: bool = False          # another Step stays launchable (a fork's other branch)
    tokens: int = 1             # how many tokens are active
    retry: bool = True          # a wait with a note: the daemon tries it again at its next poll
    retry_at: float | None = None   # a wait that is due at this time (a busy source): the core steps the task again then
    own_failure: bool = False   # the step stopped at a failure of the task: it waits for no service, and none has answered it


@dataclass(frozen=True)
class Done:
    result: str
    data: dict | None = None
    head: str | None = None     # the head the result counts for (None: read now)
    source: str = "engine"
    session: str | None = None
    usage: dict | None = None   # the tokens a role run used
    model: str | None = None    # the model a role ran on
    note: str = ""
    commit: str | None = None   # an owner's yes counts for this local commit only


@dataclass(frozen=True)
class Pending:
    note: str
    started: bool = False       # the step has just begun and goes on without the engine (an agent)
    wait: dict = field(default_factory=dict)        # more keys of the `waiting` entry
    retry: bool = True          # False: the poll does not try it again, a settings change does
    retry_at: float | None = None   # the wait is due at this time (seconds): the daemon steps the task again then


@dataclass(frozen=True)
class Aborted:
    reason: str                 # the action was refused, nothing happened
    spends: bool = True         # False: closing an old start that never ran; it spends no failure round of the daemon
    lost: str | None = None     # "process gone" | "daemon gone": a lost run, not a refusal
    handle: str | None = None
    cause: str | None = None    # a run that ended for a cause outside the model: a failure kind, or "lost"; the step runs again
    held: str | None = None     # the key (`<provider>` or `<provider>:<model>`) the refused run closed
    until: str | None = None    # when that hold ends (ISO time); None: until the owner lets it go, or only for the step
    session: str | None = None  # the session of the refused run, which the run that starts again may resume
    stage: str | None = None    # "resume": the client refused the session to resume; nothing is held and the step starts afresh
    conflict: bool = False      # a merge left open for a role: no failure


@dataclass(frozen=True)
class Kind:
    run: object                 # (ctx, step) -> Done | Pending | Aborted
    recover: object = None      # (ctx, step, started) -> Done | Pending | None (None: nothing to look at, run it again)
    ready: object = None        # (ctx, step) -> Pending | None; a Pending stops before anything is recorded or done


def flow_of_settings(loaded, name, repository=None):
    """The `Flow` of workflow `name` built from the settings alone: no engine, no host. A workflow that is no scheme is a `ValueError`."""
    found = loaded.scheme(repository, name)
    if found is None:
        raise ValueError(f"workflow {name!r} is not a scheme: it has no nodes")
    return SchemeFlow(found, settings.SettingsLive(loaded, repository), False)


def runs_something(engine, ref):
    """Whether the workflow of `ref` has a flow: an injected one, or a scheme in the settings. A workflow of old `steps` leaves only runs
    nothing, and its leftover journal is no task for any list."""
    return engine.workflow is not None or engine.loaded.scheme(engine.repository, ref.workflow) is not None


def workflow_of(engine, ref):
    """The current `Flow` of `ref`'s workflow: the engine's own (one injected), else the scheme the settings hold."""
    if engine.workflow is not None:
        return engine.workflow
    return flow_of_settings(engine.loaded, ref.workflow, engine.repository)


PIN_REFUSED = pin.REFUSED


def _asks_pin_refused(entries):
    """Whether the question `pin refused` is open now, as the inbox counts it: not closed by a step, a start or the owner's stop, and not
    replaced by a later question of the same token."""
    from . import inbox
    return any(entry.get("asked") == PIN_REFUSED for entry in inbox.open_asks(entries))


def flow_of(engine, ref, entries, journal=None):
    """The `Flow` that decides the round of `entries`: an injected one as `workflow_of`; a scheme flow on the scheme the round's pin holds,
    else (no pin: scheme 0, spec §8) on the current one. A pin this engine cannot serve is an `Outcome` that waits, after one question to
    the owner (`pin refused`, with the reason; the owner may `repin` to the settings' structure). None is written in a `ReadOnly` replica
    journal: the question is its machine's to write."""
    flow = workflow_of(engine, ref)
    if not isinstance(flow, SchemeFlow) or engine.workflow is not None:
        return flow
    found = pin.pin_of(entries)
    if found is None:
        return flow
    if (why := pin.refusal(found)) is not None:
        journal = journal or Journal(engine.repository, ref.name(), engine.state)
        if not isinstance(journal, ReadOnly) and not _asks_pin_refused(journal.read()):    # a replica is another machine's: the question is that machine's to write
            journal.append({"asked": PIN_REFUSED, "options": {}, "head": None, "reason": why, "shows": why, "source": "engine"})
        return Outcome(Wait(PIN_REFUSED), None, why)
    return SchemeFlow(pin.pinned_scheme(ref.workflow, found), flow.live, True)


def works_on_of(engine, ref):
    """The `WORKS_ON` entry the workflow of `ref` works on (its setting `works_on`)."""
    name = engine.loaded.workflow_value(ref.repository, ref.workflow, "works_on")
    if name not in WORKS_ON:
        raise ValueError(f"engine: the workflow {ref.workflow!r} of {ref.text()} has no works_on of the registry (it is {name!r})")
    return WORKS_ON[name]


class Ctx:
    def __init__(self, engine, ref, journal, entries, facts, workflow=None):
        self.engine, self.ref, self.journal, self.entries, self.facts = engine, ref, journal, entries, facts
        self.flow = workflow or workflow_of(engine, ref)
        self.round = self.flow.round_of(facts, entries)[0]
        self.loaded, self.tracker, self.host, self.git, self.agent = (
            engine.loaded, engine.tracker, engine.host, engine.git, engine.agent)
        self.works = works_on_of(engine, ref)
        self.task, self.subject, self.branch, self.model = facts.task, facts.subject, self.works.branch(engine, facts), None
        self.rules, self.commits = (), ()
        self.lacks = None   # what `role_ready` passed to `choose` as `lacks` (None: nothing can close a model)
        self.role = None    # the role `role_ready` chose a model for
        self.endpoint = None    # `{"url", "model"}` of the model server `role_run` started for a managed provider (None: none)
        self.tools = []     # the tools the role being started needs (`role_ready` sets them): handed to `Agent.start`
        self.args = {}      # the arguments of the node being run (the scheme runner sets them)
        self.do = ""        # the action of the node being run or recovered: its name, unless a scheme's node names another by `do`
        self.via = ""       # the interrupt the step being run is an excursion for
        self.token = ""     # the token the step being run is for ("" = main): its entries carry it
        self.answers = ""   # the node whose question the answering role is being run for
        self.uncounted = False      # the step being run is a visit that does not count toward its node's limit

    def source(self):
        """`(base_from, fetch)` of this reference's workflow: passed to every git call that reads the base."""
        return (self.loaded.workflow_value(self.ref.repository, self.ref.workflow, "base_from", "remote"),
                self.loaded.workflow_value(self.ref.repository, self.ref.workflow, "fetch", True))

    def folder_name(self):
        """Where the worktree of a reference that is no task goes: its workflow's `folder` with the id, else the reference's name."""
        template = self.loaded.workflow_value(self.ref.repository, self.ref.workflow, "folder")
        return template.format(id=self.ref.id) if template else self.ref.name()

    def local(self):
        """Whether this reference's workflow reads its base from the local branches: it asks no code host."""
        return self.source()[0] == "local"

    def begun(self):
        """Whether the round has begun since the last restart: before it, the task has no branch to read."""
        return branches.begun_since_restart(self.entries, self.flow.on_end())

    def fresh_head(self):
        if self.branch is None:         # a reference with no branch of its own (a PR to review): the head the facts read
            return self.facts.head
        if self.local():
            return self.git.branch_head(self.branch, "local")
        if not self.begun():
            return self.facts.head
        if self.works is WORKS_ON["task"] and (found := self.git.local_head(self.branch)):
            return found
        pr = self.host.pr_for_branch(self.branch)
        return pr.head if pr else self.host.branch_head(self.branch)

    def per(self, head):
        """`{fact: value}` of the facts the workflow's `per` names except `head`, as an entry made now records them."""
        now = replace(self.facts, head=head, commit=self.git.commit(self.branch))
        if {"change", "resolution"} & set(self.flow.per_facts()):       # the fork of the head the entry records, not of the one the facts were read at
            now = replace(now, fork=works_on_module.fork_of(self.engine, now.base, self.source()[0], head))
        if "remote_head" in self.flow.per_facts() and self.works is WORKS_ON["task"] and self.branch and not self.local() and self.begun():
            now = replace(now, remote_head=ports.remote_head_of(self.host, self.host.pr_for_branch(self.branch), self.branch))     # read again: the step may have pushed
        if SETUP in self.flow.per_facts() and not now.no_setup:
            now = replace(now, setup_mark=setup_mark(self.engine, self.works, now))       # read again: the step wrote its marker after the facts were read
        return {fact: recorded_value(fact, now, self.round) for fact in self.flow.per_facts() if fact != "head" and PER[fact].applies(now)}


# ---- tracker actions

KEPT = "kept"       # the result of `cleanup` when another reference still uses the worktree
TAKEN, RELEASED = "taken", "released"       # `{branch, run}`: a reference running on a branch, and giving it back
PR_BODY = "pr_body"         # a journal entry `{pr_body: <digest of the text>, head}`: the body the PR has had since its last write
REVIEW_CHECKOUT = "review checkout"
CLOSE = "close task"        # closes the merged task in the tracker, with the reason of the setting `close_reason`


def needs_of(item):
    """The indices a part of a `split` verdict waits for: the integers of its `needs`."""
    found = item.get("needs")
    return [n for n in found if isinstance(n, int) and not isinstance(n, bool)] if isinstance(found, list) else []


def part_body(item):
    """The body of a part: its `result` (what is true when it is done) as the first line `Result: …`, then its `body`."""
    body, result = item.get("body") or "", item.get("result")
    return "\n\n".join(p for p in (f"Result: {result.strip()}" if isinstance(result, str) and result.strip() else "", body) if p)


def split_tasks(entries):
    """The tasks the last `split` verdict listed: `[{title, body, needs, size?}]` (a plain string is a title); [] when it listed none."""
    for entry in reversed(entries):
        found = (entry.get("data") or {}).get("tasks") if entry.get("result") == "split" else None
        if isinstance(found, list):
            tasks = [{"title": item, "body": "", "needs": []} if isinstance(item, str) else
                     {"title": item.get("title"), "body": part_body(item), "needs": needs_of(item),
                      **({"size": item["size"]} if isinstance(item.get("size"), str) else {})} for item in found
                     if isinstance(item, str) or isinstance(item, dict)]
            return [task for task in tasks if isinstance(task["title"], str) and task["title"].strip()]
    return []


def epic_members(ctx):
    """The tasks delivered into the epic's branch as of the head its delivering step delivered (a task added later is no one's of these)."""
    entry = next((e for e in reversed(ctx.entries) if epics.delivering(ctx.flow, e)), None)
    return epics.members_in(ctx.engine, ctx.branch, entry["head"], ctx.local()) if entry and entry.get("head") else ()


def service_error(error):
    """The error of `error` (itself, or what it was raised from) that says a service failed, else None. An action raises such a failure and
    never makes a result of it: the step waits, and its next try goes on after what was written."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if getattr(error, "reason", None) in SERVICE_REASONS and hasattr(error, "write"):
            return error
        error = error.__cause__ or error.__context__
    return None


def run_members(ctx, node):
    return write_members(ctx, ctx.args["what"])


def write_members(ctx, what):
    """`done` on each task in the epic's branch, or closing each, and each read back; the ones that were refused make the result `partial` (written again at
    the next step: a task already as wanted is skipped), a failure of the service is raised (`service_error`)."""
    failed = []
    for number in epic_members(ctx):
        try:
            found = ctx.tracker.task(number)
            if found.state == "closed":
                continue
            if what == "done":
                if found.status != "done":
                    with context.item(number):
                        ctx.tracker.set_status(number, "done")
                    if ctx.tracker.task(number).status != "done":
                        raise RuntimeError("the status was not read back as done")
            else:
                with context.item(number):
                    ctx.tracker.close(number, ctx.loaded.repository_value(ctx.engine.repository, "close_reason"))
                if ctx.tracker.task(number).state != "closed":
                    raise RuntimeError("the task was not read back as closed")
        except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
            raise
        except Exception as error:      # a tracker write or read failed: the others still go, this one is tried again
            if service_error(error):
                raise
            failed.append({"task": number, "reason": str(error)})
    return Done("partial", {"failed": failed}, note=f"{len(failed)} of the epic's tasks were not written") if failed else Done("ok")


PART_QUEUED = "queue"      # the event of the settings' status of a part: the queue itself holds a task back while a blocker is open, so a part that needs others is queued too


def split_with_sizes(ctx, tasks):
    """`(numbers, unlabelled)`: the parts made through the tracker, each with the label `cards.size_labels` gives its `size`. A label the
    repository lacks (`MissingLabels`, nothing made yet) is left off the parts that want it, which are then made without labels: their titles are
    `unlabelled` and one notice names the labels. A size that is no key of the setting gives no label."""
    sizes = ctx.loaded.repository_value(ctx.engine.repository, "cards.size_labels")
    sizes = {key: label for key, label in sizes.items() if isinstance(label, str) and label.strip()} if isinstance(sizes, dict) else {}
    sent = [{key: value for key, value in task.items() if key != "size"} | ({"labels": [sizes[task["size"]]]} if sizes.get(task.get("size")) else {}) for task in tasks]
    try:
        return ctx.tracker.split(ctx.task.number, sent), []
    except MissingLabels as error:
        absent = set(error.names)
        unlabelled = [one["title"] for one in sent if absent & set(one.get("labels", ()))]
        notice(ctx, f"size labels missing in {ctx.engine.repository}: {', '.join(error.names)}")
        return ctx.tracker.split(ctx.task.number, [{key: value for key, value in one.items() if key != "labels"} if one["title"] in unlabelled else one for one in sent]), unlabelled


def run_split(ctx, node):
    """The parts enter the queue in order: a blocker for each of a part's `needs`, every task the split task blocks blocked by every part, every part queued (one with `needs` waits on its blockers there), then the split task closed. Each write is read back; the ones that were refused make the result `partial` (written
    again at the next step: what is already as wanted is skipped), a failure of the service is raised (`service_error`), and the split task stays open
    until every write stands."""
    tasks = split_tasks(ctx.entries)
    if not tasks:
        return Aborted("the split lists no tasks: data.tasks of the role's verdict is empty")
    parts, unlabelled = split_with_sizes(ctx, tasks)
    extra = {"unlabelled": unlabelled} if unlabelled else {}
    edges = [(parts[i], parts[need]) for i, task in enumerate(tasks) for need in task["needs"] if 0 <= need < len(parts) and need != i]
    edges += [(dependent, part) for dependent in ctx.tracker.blocking(ctx.task.number) for part in parts]
    failed = []

    def attempt(what, write, stands):
        try:
            with context.item(what):
                write()
            if not stands():
                raise RuntimeError(f"{what} was not read back")
        except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
            raise
        except Exception as error:      # a tracker write or read failed: the others still go, this one is tried again
            if service_error(error):
                raise
            failed.append({"task": what, "reason": str(error)})

    for number, blocker in edges:
        attempt(f"#{number} blocked by #{blocker}", lambda: ctx.tracker.add_blocker(number, blocker), lambda: blocker in ctx.tracker.blockers(number))
    for part in parts:
        attempt(f"#{part} status", lambda part=part: ctx.tracker.set_status(part, PART_QUEUED),
                lambda part=part: ctx.tracker.task(part).status == ctx.tracker.statuses[PART_QUEUED])
    if failed:
        return Done("partial", {"tasks": parts, "failed": failed, **extra}, note=f"{len(failed)} writes of the split were not made")
    attempt("the split parts admitted", lambda: take.admit_split(ctx.loaded, ctx.engine.repository, ctx.task.number, parts, ctx.tracker,
            lambda: findings_module.split_repair(ctx.engine, ctx.task.number, parts, ctx.loaded)), lambda: True)
    if failed:
        return Done("partial", {"tasks": parts, "failed": failed, **extra}, note="the split parts were not admitted")
    said = "split into " + ", ".join(f"#{part}" for part in parts)       # for the note and the journal entry: the tracker is sent only the word of the setting
    reason = ctx.loaded.repository_value(ctx.engine.repository, "close_reason")
    attempt("the split task closed", lambda: ctx.tracker.close(ctx.task.number, reason), lambda: ctx.tracker.task(ctx.task.number).state == "closed")
    return Done("partial", {"tasks": parts, "failed": failed, **extra}, note=f"{said}; the split task was not closed") if failed else Done("ok", {"tasks": parts, **extra}, note=said)


ADD_MARKER = "<!-- vataga add-tasks {subject} {generation} {index} -->"      # in the body of the task of one finding: how a retry finds it


def role_findings(ctx, role, field="findings"):
    """`(g, items)` of the last verdict of `role`: `g` is the journal index of its entry, `items` the list its `data[field]` holds; `(None, [])` when it gave none."""
    for index in range(len(ctx.entries) - 1, -1, -1):
        entry = ctx.entries[index]
        if entries_module.is_role_source(entry) and ctx.flow.role_of_node(entry.get("step")) == role:
            found = (entry.get("data") or {}).get(field)
            return index, found if isinstance(found, list) else []
    return None, []


def role_data(ctx, role):
    """The data of the last verdict of `role` (a dict, empty when it gave none)."""
    for entry in reversed(ctx.entries):
        if entries_module.is_role_source(entry) and ctx.flow.role_of_node(entry.get("step")) == role:
            return entry.get("data") if isinstance(entry.get("data"), dict) else {}
    return {}


def placed_note(ctx, role):
    """The line of a created task's text that says where a role placed it and why (`outcome`, `reason` of its last verdict); "" when it said neither."""
    data = role_data(ctx, role)
    outcome, reason = str(data.get("outcome") or "").strip(), str(data.get("reason") or "").strip()
    if not (outcome or reason):
        return ""
    return f"Placed by {role}: {outcome or 'no outcome named'}" + (f". Why: {reason}" if reason else "")


def finding_task(finding, number, body_fields=("body",)):
    """`(title, body)` of the task of one finding. One without a title is not dropped: its first line of text names it. The body is the field `body`
    as it is and each other field of `body_fields` as a line `Name: value`, in the order of the list."""
    finding = finding if isinstance(finding, dict) else {"title": str(finding)}
    text = str(finding.get("body") or "")
    title = str(finding.get("title") or "").strip() or next((line.strip() for line in text.splitlines() if line.strip()), f"Finding {number}")
    lines = "\n".join(f"{name.title()}: {finding[name]}" for name in body_fields if name != "body" and finding.get(name))
    parts = [text if "body" in body_fields else "", lines]
    return title, "\n\n".join(part for part in parts if part)


def origin_epic(ctx, origin):
    """The id of the epic of the origin task: the one the facts recorded, else the tracker's; None when it is in none."""
    return getattr(ctx.facts, "origin_epic", None) or ctx.tracker.epic_of(origin)


def tracker_id(value):
    return int(value) if str(value).isdigit() else value      # an adapter takes the id as the tracker names it


def card_size_labels(ctx):
    """`{size: label}` of the repository's `cards.size_labels`; empty without a settings view."""
    loaded = getattr(ctx, "loaded", None)
    sizes = loaded.repository_value(ctx.engine.repository, "cards.size_labels") if loaded is not None else None
    return {key: label for key, label in sizes.items() if isinstance(label, str) and label.strip()} if isinstance(sizes, dict) else {}


def create_card(ctx, title, body, labels, size_label):
    """The task made with `labels` and the card's size label. A size label the repository lacks (`MissingLabels`, nothing made yet) is left off with a
    notice; a node label it lacks is an error as before."""
    if not size_label or size_label in labels:
        return ctx.tracker.create_task(title, body, labels)
    try:
        return ctx.tracker.create_task(title, body, (*labels, size_label))
    except MissingLabels as error:
        if set(error.names) != {size_label}:
            raise
        notice(ctx, f"size labels missing in {ctx.engine.repository}: {size_label}")
        return ctx.tracker.create_task(title, body, labels)


def with_tests(text, items):
    """`text` ending with the section of the test of each of `items` that has one. A test is written as it was proposed (`own_paths`
    does not touch it): what was run is what the task holds."""
    for item in items if isinstance(items, list) else []:
        test = item.get("test") if isinstance(item, dict) else None
        if isinstance(test, dict) and all(isinstance(test.get(key), str) and test[key].strip() for key in ("path", "text")):
            text = bug_tests.write(text, test["path"], test["text"])
    return text


NOT_RUN_NOTE = "The engine did not run the test below: the repository names no `rerun` command."


def run_add_tasks(ctx, node):
    """Each item of the list `args.field` (default `findings`) of the last verdict of the role `args.from` becomes a task, with the status of the event
    `args.status`; the subject stays open. `args.parent`: `subject` (default; a sub-task of the subject), `none` (standing alone) or `epic` (a sub-task of the
    epic of the origin task, standing alone when it is in none or its epic is closed). `args.blocked_by`: `none` (default), `source` (the origin task blocks the
    new one) or `epic` (the origin task's epic does); a blocker already closed counts as written. The origin is the task of the reference, else `facts.origin`.
    `args.body_fields` (default `["body"]`) names the fields of an item that make the body; `args.labels` (default none) go on the new task;
    `args.placed_by` names a role whose `outcome` and `reason` end the body, so the owner can overrule the placement. The body of an
    item with a `test` ends with its section `## Test`, after `NOT_RUN_NOTE` when `prove tests` did not run it.
    The task of an item is found by its marker before it is created, so a retry after a lost answer makes no second one (nor a second blocker edge);
    a new verdict has new markers. A reference without a subject is marked by its own name. Attachment, blocker and status are read back; what was refused
    makes the result `partial`, a failure of the service is raised (`service_error`). A retry sets no status on a task that is closed, taken or done."""
    role, event = ctx.args.get("from"), ctx.args.get("status", PART_QUEUED)
    if not role:
        return Aborted("add tasks: the node's args name no role in `from`")
    parent_of, blocked_by = ctx.args.get("parent", "subject"), ctx.args.get("blocked_by", "none")
    if parent_of not in ("subject", "none", "epic"):
        return Aborted(f"add tasks: `parent` is {parent_of!r}, not subject, none or epic")
    if blocked_by not in ("none", "source", "epic"):
        return Aborted(f"add tasks: `blocked_by` is {blocked_by!r}, not none, source or epic")
    if parent_of == "subject" and ctx.subject is None:
        return Aborted("add tasks: parent = subject needs a reference with a task or an epic")
    origin = None
    if parent_of == "epic" or blocked_by != "none":
        origin = ctx.facts.task.number if getattr(ctx.facts, "task", None) is not None else ctx.facts.origin
        if origin is None and blocked_by != "none":
            return Aborted(f"add tasks: blocked_by = {blocked_by} needs a reference with an origin task")
    generation, findings = role_findings(ctx, role, ctx.args.get("field", "findings"))
    if not findings:
        return Done("none")
    labels, body_fields = ctx.args.get("labels") or [], ctx.args.get("body_fields") or ["body"]
    for name, value in (("labels", labels), ("body_fields", body_fields)):
        if not isinstance(value, list) or not all(isinstance(one, str) for one in value):
            return Aborted(f"add tasks: `{name}` must be a list of strings")
    labels, body_fields = tuple(labels), tuple(body_fields)
    size_labels = card_size_labels(ctx)
    wrong = [f"card {index + 1}: size is one of {', '.join(SIZES)}, not {card['size']!r}" for index, card in enumerate(findings)
             if isinstance(card, dict) and "size" in card and card["size"] not in SIZES]
    if wrong:
        return Aborted("add tasks: " + "; ".join(wrong))
    placed = placed_note(ctx, ctx.args["placed_by"]) if ctx.args.get("placed_by") else ""
    unrun = any(entry.get("result") == "not run" and is_engine_entry(entry) for entry in getattr(ctx, "entries", [])[generation + 1:])
    subject = subject_id(ctx.subject) if ctx.subject is not None else ctx.ref.name()
    parent = tracker_id(subject) if parent_of == "subject" else None      # an adapter takes the epic's id as the tracker names it
    blocker, blocker_written = None, False
    if parent_of == "epic" or blocked_by == "epic":
        epic = origin_epic(ctx, origin)
        if blocked_by == "epic" and epic is None:
            return Aborted("add tasks: blocked_by = epic needs an origin task that is in an epic")
        open_epic = epic is not None and ctx.tracker.epic(epic).state != "closed"
        if parent_of == "epic" and open_epic:
            parent = tracker_id(epic)
        if blocked_by == "epic":
            blocker, blocker_written = tracker_id(epic), not open_epic        # a closed epic blocks nothing
    if blocked_by == "source":
        try:
            closed = ctx.tracker.task(origin).state == "closed"
        except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
            raise
        except Exception as error:      # unread: write the blocker and read it back below
            if service_error(error):
                raise
            closed = False
        blocker, blocker_written = origin, closed
    attached = None if parent is None else str(parent)
    tasks, failed = [], []
    for index, finding in enumerate(findings):
        marker = ADD_MARKER.format(subject=subject, generation=generation, index=index)
        title, body = finding_task(finding, index + 1, body_fields)
        title, body = own_paths(ctx, title, "\n\n".join(part for part in (body, placed) if part))
        if unrun and with_tests("", [finding]):
            body = "\n\n".join(part for part in (body, NOT_RUN_NOTE) if part)
        body = with_tests(body, [finding])
        what = f"finding {index + 1}"
        try:
            found = ctx.tracker.find_marked(marker)
            if found:
                number = min(found)
            else:
                with context.item(f"{index} create"):
                    number = create_card(ctx, title, f"{marker}\n\n{body}", labels, size_labels.get(finding.get("size")) if isinstance(finding, dict) else None)
            tasks.append(number)
            what = f"#{number}"
            if parent is not None:
                with context.item(f"{index} attach"):
                    ctx.tracker.attach(parent, number)
                if str(ctx.tracker.epic_of(number)) != attached:
                    raise RuntimeError(f"the attachment to #{parent} was not read back")
            if blocker is not None and not blocker_written and str(blocker) not in map(str, ctx.tracker.blockers(number)):
                with context.item(f"{index} blocker"):
                    ctx.tracker.add_blocker(number, blocker)
                if str(blocker) not in map(str, ctx.tracker.blockers(number)):
                    raise RuntimeError(f"the blocker #{blocker} was not read back")
            current = ctx.tracker.task(number)
            moved_on = current.state == "closed" or current.status in {ctx.tracker.statuses.get(e) for e in ("taken", "review", "done")} - {None}
            if not (found and moved_on):
                with context.item(f"{index} status"):
                    ctx.tracker.set_status(number, event)
                if ctx.tracker.task(number).status != ctx.tracker.statuses[event]:
                    raise RuntimeError("the status was not read back")
        except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
            raise
        except Exception as error:      # a tracker write or read failed: the others still go, this one is tried again
            if service_error(error):
                raise
            failed.append({"task": what, "reason": str(error)})
    if failed:
        return Done("partial", {"tasks": tasks, "failed": failed}, note=f"{len(failed)} of the findings' tasks were not written")
    return Done("ok", {"tasks": tasks})


def run_close(ctx, node):      # a task the code host closed with the merge is left as it is
    ctx.works.close(ctx.engine, ctx.facts, ctx.loaded.repository_value(ctx.engine.repository, "close_reason"))
    return Done("ok")


def linked_tasks(entries):
    """The numbers of the tasks the last entry of the engine that made or named some holds (`tasks` of its data)."""
    for entry in reversed(entries):
        found = (entry.get("data") or {}).get("tasks") if is_engine_entry(entry) and isinstance(entry.get("data"), dict) else None
        if isinstance(found, list) and found:
            return found
    return []


def own_paths(ctx, *texts):
    """`texts` with the machine's paths of this run turned into the repository's: the run's worktree folder and the repository's checkout are cut off the
    paths under them (`<checkout>/.venv/bin/python` is `.venv/bin/python`), the folder itself is `.`. What a role's data says goes to the tracker through this,
    before the guard sees it; any other path stays as it is."""
    git = getattr(ctx, "git", None)
    roots = [] if git is None else [workspace(ctx), git.main_checkout()]
    roots = sorted({str(root).rstrip("/") for root in roots if root and str(root).rstrip("/")}, key=len, reverse=True)
    if not roots:
        return texts
    pattern = re.compile("(?:" + "|".join(re.escape(root) for root in roots) + r")(?:(/)|(?![\w.\-]))")
    return tuple(pattern.sub(lambda found: "" if found.group(1) else ".", text) for text in texts)


def run_comment_task(ctx, node):
    """Comments on the open task that the verdict of the role `args.from` names (`task` of its data) with the finding, what the role `args.facts_from`
    found out (`cause`, `reproduction`), where and why the first one placed it, and the tests of its `tasks`. A verdict that names no task, or one not open, comments nowhere: the result is `no task` and the scheme routes it (shipped: the owner)."""
    role = ctx.args.get("from")
    if not role:
        return Aborted("comment on task: the node's args name no role in `from`")
    number = role_data(ctx, role).get("task")
    if isinstance(number, str) and number.lstrip("#").isdigit():
        number = int(number.lstrip("#"))
    if not isinstance(number, int) or isinstance(number, bool):
        return Done("no task", {"reason": f"the verdict of {role} names no task in `task`"})
    if ctx.tracker.task(number).state != "open":
        return Done("no task", {"reason": f"#{number} is not open", "task": number})
    found = role_data(ctx, ctx.args["facts_from"]) if ctx.args.get("facts_from") else {}
    lines = [f"A finding is about the same as this task. ({ctx.ref.name()})", "", getattr(ctx.facts, "finding", "")]
    lines += [f"{name.title()}: {found[name]}" for name in ("cause", "reproduction") if found.get(name)]
    lines += ["", placed_note(ctx, role)]
    [text] = own_paths(ctx, "\n".join(lines).strip())
    text = with_tests(text, found.get("tasks"))
    comment = ctx.tracker.comment(number, text)
    return Done("ok", {"tasks": [number], "comment": comment})


def run_comment(ctx, node):
    """Writes one comment on the task of the reference: `args.text`, then a line for each string of the fact `args.why_from`. It needs no
    recover of its own: a step found started runs again, and the write gate answers for the write that was already made. The gate
    refuses that write with another text, so the text is journalled before it is sent and a step that runs again sends the same one."""
    if ctx.works is not WORKS_ON["task"]:
        return Aborted("comment: the reference is no task")
    write = context.current()[2]
    text = next((e["text"] for e in reversed(ctx.entries) if e.get("comment_of") == write), None)
    if text is None:
        name = ctx.args.get("why_from")
        reasons = FACTS[name].read(ctx.facts) if name else ()
        text = "\n\n".join(part for part in (ctx.args.get("text"), "\n".join(f"- {one}" for one in reasons)) if part)
        if not text:
            return Aborted("comment: the node's args give no `text`, and `why_from` no reason")
        ctx.journal.append({"comment_of": write, "text": text, "source": "engine"})
    try:
        return Done("ok", {"comment": ctx.tracker.comment(ctx.facts.task.number, text)})
    except Exception as error:
        if isinstance(error, gate.NOTHING_WRITTEN) or getattr(error, "write", None) == "none":      # nothing to repeat: the next try
            ctx.journal.append({"comment_of": write, "text": None, "source": "engine"})             # reads the reasons anew
        raise


def note_filed(ctx, role, tasks, unless_asked):
    """The notice `filed:<finding>` in journal 0: the tasks of the finding were filed with nobody asked. It asks nothing of
    the finding, which ends; the notice closes when the owner was told, or by `seen`. `unless_asked`: the steps at which the owner
    saw the tasks or chose their place. Written once."""
    from . import inbox         # the inbox imports this module
    nodes, steps = ctx.flow.scheme.nodes, [entry for entry in ctx.entries if "step" in entry]
    added = any(entry.get("result") == "ok" and entry["step"] in nodes and nodes[entry["step"]].do == "add tasks" for entry in steps)
    if not added or any(entry["step"] in unless_asked for entry in steps):
        return
    token = f"filed:{ctx.ref.name()}"
    given = role_data(ctx, role).get("tasks")
    titles = [item.get("title", "") if isinstance(item, dict) else str(item) for item in given] if isinstance(given, list) else []
    reason = "\n".join(f"#{number} {titles[at] if at < len(titles) else ''}".rstrip() for at, number in enumerate(tasks))
    journal = Journal(ctx.engine.repository, 0, ctx.engine.state)
    with inbox.step_lock(journal, ctx.loaded.value("inbox.answer_wait")):
        if any(entry.get("token") == token and entry.get("reason") == reason for entry in journal.read() if "asked" in entry):
            return
        journal.append({"asked": f"filed: {ctx.ref.name()}: {findings_module.record_of(ctx.entries).seen}", "token": token, "options": {},
                        "head": None, "reason": reason, "since": ctx.engine.now().isoformat(), "source": "engine"})


def run_close_finding(ctx, node):
    """Closes the finding with the `reason` of the verdict of the role `args.from` and the tasks it ended in (the last `tasks` the engine recorded).
    A finding that came as a tracker issue gets a comment with them and is closed; the journal holds them for every other source.
    With `args.unless_asked` (the steps at which the owner is asked about the tasks) tasks filed with none of them passed are a notice
    (`note_filed`)."""
    role = ctx.args.get("from")
    if not role:
        return Aborted("close finding: the node's args name no role in `from`")
    reason = str(role_data(ctx, role).get("reason") or "").strip() or f"{role} gave no reason"
    tasks = linked_tasks(ctx.entries)
    issue = findings_module.issue_of(ctx.entries)
    data = {"reason": reason, **({"tasks": tasks} if tasks else {}), **({"issue": issue} if issue is not None else {})}
    if issue is not None and ctx.tracker.task(issue).state == "open":
        [text] = own_paths(ctx, "\n".join([reason, *(f"Task: #{number}" for number in tasks)]))
        ctx.tracker.comment(issue, text)
        ctx.tracker.close(issue, ctx.loaded.repository_value(ctx.engine.repository, "close_reason"))
    if tasks and isinstance(unless := ctx.args.get("unless_asked"), list):     # a scheme pinned by an earlier release has its own ask
        note_filed(ctx, role, tasks, unless)
    return Done("ok", data)


def run_set_status(ctx, node):
    """`args.optional`: an event the repository's `statuses` do not map is skipped, the tracker is not asked for it."""
    event = ctx.args["status"]
    if ctx.args.get("optional") and not ctx.loaded.value(f"repositories.{ctx.engine.repository}.statuses.{event}", ""):
        return Done("ok", {"skipped": True})
    ctx.works.set_status(ctx.engine, ctx.facts, ctx.args["status"])
    return Done("ok")


# ---- git actions

def has_mention(ctx):
    return getattr(ctx.facts, "mention", None) is not None


def workspace(ctx, base=None):
    """The folder of the reference's worktree, made when missing: a task's by its folder setting, any other reference's by its workflow's."""
    if checked := epics.checkout_entry(ctx.entries):        # the run checked its target out: later steps work in that worktree
        return checked["folder"]
    if ctx.subject is not None:
        folder = ctx.works.folder(ctx.engine, ctx.facts) if ctx.works.folder else None
        if folder is None:
            return ctx.git.prepare(ctx.branch, ctx.facts.folder, base or ctx.facts.base, *ctx.source())
        base_from, fetch = ctx.source()
        return ctx.git.worktree(ctx.branch, folder, targets.ref_of(repository_value(ctx, "remote"), base or ctx.facts.base, base_from), fetch=fetch)
    if ctx.branch is None and ctx.facts.pr is not None:      # a PR of somebody else: a detached worktree at exactly the head the facts read
        return ctx.git.checkout_commit(f"pull/{ctx.facts.pr}/head", ctx.facts.head, ctx.folder_name())
    base_from, fetch = ctx.source()
    if ctx.branch is None and not has_mention(ctx):      # no task, no branch, no PR (a remainder): a detached worktree at the base
        return ctx.git.checkout_detached(targets.ref_of(repository_value(ctx, "remote"), base or ctx.facts.base, base_from), ctx.folder_name(), fetch)[0]
    start = targets.ref_of(repository_value(ctx, "remote"), base or ctx.facts.base, base_from)
    return ctx.git.worktree(ctx.branch, ctx.folder_name(), start, fetch=fetch)


def git_branch(ctx, step, journal=True):
    """The worktree of the branch; for a task, first its target: the journalled one, else the repository's `base` resolved now, and
    recorded in the result as `data.target` so that a newer release branch never moves a task under way. The node's `journal_target`
    argument replaces `journal`."""
    journal = ctx.args.get("journal_target", journal)
    if not journal or ctx.task is None:
        workspace(ctx)
        return Done("ok")
    if ctx.facts.epic is not None:
        return epic_member_branch(ctx)
    try:
        target = ctx.facts.target or targets.of_settings(ctx.loaded, ctx.engine.repository, ctx.ref.workflow, ctx.git, ctx.host)
    except targets.NoTarget as error:
        return Done("no target", note=f"{error}: set repositories.{ctx.engine.repository}.base to a branch, or to a glob that matches one")
    base = ctx.facts.wanted or target
    workspace(ctx, base)
    return Done("ok", {"target": target, **branch_data(ctx, base)})


def branch_data(ctx, base):
    """What the step `branch` journals about the round's branch: its `name`, the `base` it starts on and, for a fresh round's branch, its `n`."""
    n = 1
    if branches.cut_of(ctx.entries) is not None:        # only after a restart on a fresh branch is there a round number to tell
        # the number the facts gave the branch and its folder: the remote is not asked again, it may have changed since
        number = int(ctx.ref.id)
        n = next((found for found in range(1, 1000) if ctx.git.folder(number, found) == ctx.facts.folder), 1)
    return {"name": ctx.branch, "base": base, **({"n": n} if n > 1 else {})}


def git_pr_branch(ctx, step):
    """The worktree of a PR's branch: no target to journal, unless the node's `journal_target` says so."""
    return git_branch(ctx, step, journal=False)


def make_epic_branch(ctx, epic):
    """`(target, branch)` of `epic` with the branch made where the workflow reads its base from: chosen now when nobody has (journalled in the epic's journal),
    made when missing and published when that is the remote; a `Done("no target")` when the target cannot be known."""
    try:
        target, name = epics.choose(ctx.engine, ctx.ref, epic)
    except targets.NoTarget as error:
        return Done("no target", note=f"{error}: set repositories.{ctx.engine.repository}.base to a branch, or to a glob that matches one")
    base_from, _ = ctx.source()
    start = targets.ref_of(repository_value(ctx, "remote"), target, base_from)
    with ctx.git.integration_lock(ctx.loaded.value("daemon.lock_wait")):
        ctx.git.ensure_branch(name, start, base_from == "remote")
    return target, name


def epic_member_branch(ctx):
    """The branch of a member of an epic whose branch is its target: it starts from the epic branch. The task's own `data.target` stays the epic's
    target, which its statuses use."""
    made = make_epic_branch(ctx, ctx.facts.epic)
    if isinstance(made, Done):
        return made
    target, name = made
    stacked = ctx.facts.wanted not in ("", target, name)        # on a blocker's PR: outside the epic (today's rule), or a member's with `stack_in_epic`
    base = ctx.facts.wanted if stacked else name
    workspace(ctx, base)
    return Done("ok", {"target": target, "epic": ctx.facts.epic, "epic_branch": name, **branch_data(ctx, base)})


def git_epic_branch(ctx, step):
    """The step of an epic: its branch exists (the reference is the epic's id)."""
    made = make_epic_branch(ctx, ctx.ref.id)
    return made if isinstance(made, Done) else Done("ok", {"target": made[0], "epic_branch": made[1]})


def remote_head(ctx):
    """The head of the branch on the code host; None for a workflow that asks none."""
    return None if ctx.local() else ctx.host.branch_head(ctx.branch)


def pr_of(engine, ref, branch, loaded=None):
    """The open PR of `branch` for a workflow that has a code host, else None (a local workflow shows no PR and asks no host)."""
    if not branch or (loaded or engine.loaded).workflow_value(ref.repository, ref.workflow, "base_from", "remote") != "remote":
        return None
    return engine.host.pr_for_branch(branch)


def git_merge_base(ctx, step):
    folder = workspace(ctx)
    if ctx.works.sync and (stopped := ctx.works.sync(ctx, folder)) is not None:
        return stopped
    remote = remote_head(ctx)
    before = ctx.git.commit(ctx.branch)
    with context.at_most(TARGET_AGE):
        merged = ctx.git.merge_base(folder, ctx.facts.base, *ctx.source())
    if merged == "conflict":        # left in the folder for the role that the settings route it to
        return Aborted("the base conflicts: the merge is left unfinished in the worktree", conflict=True)
    data = changed(ctx, folder, remote)
    clean = clean_merge_of(ctx, before, data["commit"])
    # A merge a git hook altered is not clean: it is a resolution as well.
    return Done("ok", {**data, **(clean or (resolution_of(ctx, before, data["commit"]) if before else {}))})


def open_resolution(ctx):
    """The `started` entry of the first run on the merge of the base whose resolution is still open, else None. It is open until the task goes past the gate of its
    review, to its checks or its push, or until the rules check sends it back: what the worker fixes then is a new change."""
    found = None
    for entry in ctx.entries[branches.cut_of(ctx.entries) or 0:]:
        if "started" in entry and entry.get("merging"):
            found = found or entry
        elif "step" in entry and ({"publishes", "pr_checks"} & (tags := set(ctx.flow.tags(entry["step"]))) or "rules_check" in tags and entry.get("result") == "changed"):
            found = None
    return found


def resolution_of(ctx, of, commit):
    """`{resolution: ...}` of the head `commit` made of the merge of the base into `of`; {} when `commit` took nothing of the base in, or when the workflow reads
    no `resolution`: a head it steps over would get no review."""
    if commit == of or "resolution" not in ctx.flow.per_facts():
        return {}
    base, base_from = ctx.facts.base, ctx.source()[0]
    fork, taken = (works_on_module.fork_of(ctx.engine, base, base_from, head) for head in (of, commit))
    if not fork or not taken or fork == taken:
        return {}
    return {"resolution": {"of": of, "base_commit": taken, "fork": fork, "commit": commit}}


def clean_merge_of(ctx, before, after):
    """`{clean_of, base_commit, fork}` when the merge the step just made is the one git makes of the head it began at and a commit of the base; else `{}`.
    The engine writes it, never a role: what a review and a yes counted for stays when only such a merge came on top."""
    if not before or after == before:
        return {}
    base, base_from = ctx.facts.base, ctx.source()[0]
    second = ctx.git.branch_head(base, base_from)
    if not second or not ctx.git.clean_merge(after, before, second):
        return {}
    fork = works_on_module.fork_of(ctx.engine, base, base_from, before)
    return {"clean_of": before, "base_commit": second, "fork": fork} if fork else {}


def changed(ctx, folder, remote):
    """`data` of a step that changed the worktree: the folder's HEAD now, the remote branch head when the step started, the folder.
    Nothing is pushed by it: the step `push` publishes."""
    return {"commit": ctx.git.commit(ctx.branch), "remote": remote, "folder": str(folder)}


def act_of(ctx, step):
    """The `ACTIONS` entry of the action node `step`, None when it runs none."""
    found = action_of(ctx.flow, step)
    return ACTIONS.get(found[0] if found else step)


def owner_yes(ctx, step):
    """The owner's latest answer to the asks that approve `step`'s write (its ask node, `<step>: approval`) of the round, when it is `yes`."""
    asks = {ask for ask in (ctx.flow.approver_of(step), step + APPROVAL) if ask}
    found = next((e for e in reversed(ctx.round) if e.get("step") in asks and e.get("source") == "owner" and "action" not in e), None)
    return found if found is not None and found.get("result") == "yes" else None


def gives_yes(loaded, repository, key):
    """Whether the standing-yes setting `key` gives the owner's yes: `true` or `none`; any other value (`owner`) leaves it to him."""
    held = loaded.repository_value(repository, key)
    return held is True or held == "none"


def standing_yes(ctx, act):
    """The setting that is a standing yes for `act` while it holds (`merge_without_owner = true`, `approvals.<action> = "none"`), else ""."""
    return act.standing if act.standing and gives_yes(ctx.loaded, ctx.engine.repository, act.standing) else ""


def ask_stands(loaded, repository, flow, ask):
    """Whether the settings give the yes of the ask node `ask`: its `auto_yes` holds (any set value but `owner`), or every write it approves has
    its `approvals.<action>` at `none`."""
    if (auto := flow.auto_yes(ask)) and (held := loaded.repository_value(repository, auto)) and held != "owner":
        return True
    if not isinstance(flow, SchemeFlow):
        return False
    writes = [ACTIONS.get(action_of(flow, node)[0]) for node in flow.scheme.nodes if flow.node_kind(node) == "action" and flow.approver_of(node) == ask]
    return bool(writes) and all(act is not None and act.standing.startswith(APPROVALS) and gives_yes(loaded, repository, act.standing) for act in writes)


def bound_yes(ctx, step):
    """The owner's yes the write of `step` is held to: none where `approvals.<action>` asks for no yes, so an earlier answer binds nothing."""
    act = act_of(ctx, step)
    if act is not None and act.standing.startswith(APPROVALS) and standing_yes(ctx, act):
        return None
    return owner_yes(ctx, step)


def approval(ctx, step):
    """What authorizes `step`'s write now: `{"standing": key}`, else the owner's `yes` (never a role's or a setting's entry) to exactly the
    payload the write would publish, else None."""
    act = act_of(ctx, step)
    if act is not None and (key := standing_yes(ctx, act)):
        return {"standing": key}
    found = owner_yes(ctx, step)
    if found is None or act is None:
        return found
    if act.on_head and found.get("step") == step + APPROVAL and found.get("head") != ctx.facts.head:
        return None             # the same texts over another head: the write would end `stale`, no ask of the scheme comes again
    return found if act.payload is None or found.get("payload") == act.payload(ctx) else None


def says_stale(ctx, step):
    """Whether `step` runs on the yes to `<step>: approval` of another head only to say `stale`: its payload is still the approved one and it has not
    said so since that answer. Afterwards the yes is spent."""
    act, found = act_of(ctx, step), owner_yes(ctx, step)
    if not act.on_head or found is None or found.get("step") != step + APPROVAL or found.get("payload") != act.payload(ctx):
        return False
    return next(e for e in reversed(ctx.round) if e is found or (e.get("step"), e.get("result")) == (step, "stale")) is found


def held_write(ctx, step):
    """The `Outcome` of a gated write that may not run yet (the owner is asked at it, once per payload), else None. A write is gated when its
    action is `gated` or the workflow holds the ask that approves it."""
    act = act_of(ctx, step) if ctx.flow.node_kind(step) == "action" else None
    if act is None or not (act.gated or ctx.flow.approver_of(step)) or approval(ctx, step) is not None or says_stale(ctx, step):
        return None
    payload = act.payload(ctx) if act.payload else None
    if act.payload and not payload:
        return None             # there is no head to write: the action says so itself
    found = owner_yes(ctx, step) if act.refuses_moved else None
    if found and found.get("step") != step + APPROVAL and found.get("commit") not in (None, payload):
        return None             # the yes of the scheme's ask is for another commit: the action writes nothing and says `changed`, back to the ask
    asked = step + APPROVAL
    question(ctx, asked, ["yes", "stop"], text=f"Approve the write of `{step}`?", **preview(ctx, act.consumes))
    return Outcome(Wait(asked), None, "options: yes, stop")


def approved_payload(ctx, ask):
    """`{"payload": digest}` of what the write approved by the question `ask` would publish now, `{}` when it approves none."""
    if not isinstance(ctx.flow, SchemeFlow):
        return {}
    nodes = [ask[:-len(APPROVAL)]] if ask.endswith(APPROVAL) else [n for n in ctx.flow.scheme.nodes if ctx.flow.approver_of(n) == ask]
    for node in nodes:
        act = act_of(ctx, node)
        if act is not None and act.payload and (found := act.payload(ctx)):
            return {"payload": found}
    return {}


def digest_of(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def head_payload(ctx):
    """What a yes to a merge is bound to: the change where the workflow reads it, else the head."""
    if "change" not in ctx.flow.per_facts():
        return ctx.facts.head
    resolved = PER["resolution"](ctx.facts, ctx.round) if "resolution" in ctx.flow.per_facts() else ""
    return " ".join(filter(None, (PER["change"](ctx.facts, ctx.round), resolved)))


def commit_payload(ctx):
    return ctx.git.commit(ctx.branch)


def target_payload(ctx):
    return ctx.git.branch_head(ctx.facts.wanted or ctx.facts.target, "local")


def split_payload(ctx):
    return digest_of(split_tasks(ctx.entries))


def replies_payload(ctx):
    found = generation(ctx, "replies")
    return digest_of(found[1]["data"]["replies"] if found else None)


def draft_payload(ctx):
    return digest_of(consumed(ctx, "draft"))


def expected_remote(ctx):
    """The remote branch head the push goes over: the one the earliest step that changed the worktree since the last `push: ok`
    saw; for a result recorded before `data.remote` existed (the old code pushed it), the remote branch head now. A restart on a fresh
    branch starts the search anew: what an earlier round saw is the head of another branch."""
    published = max((i for i, e in enumerate(ctx.entries) if flow_module.tagged(ctx.flow, [e], "publishes", "ok")), default=-1)
    since = [e for e in ctx.entries[max(published + 1, branches.cut_of(ctx.entries) or 0):] if "step" in e]
    first = next((e for e in since if "remote" in (e.get("data") or {})), None)
    return first["data"]["remote"] if first else ctx.host.branch_head(ctx.branch)


def last_pushed(ctx):
    """The head the engine pushed last: `data.commit` of the latest `ok` of a step tagged `publishes`, after the last restart on a fresh branch; None before the first."""
    since = ctx.entries[branches.cut_of(ctx.entries) or 0:]
    found = flow_module.tagged(ctx.flow, since, "publishes", "ok")
    return (found[-1].get("data") or {}).get("commit") if found else None


def git_push(ctx, step):
    folder = workspace(ctx)
    commit = ctx.git.commit(ctx.branch)
    answer = bound_yes(ctx, step)
    approved = None if answer is None else answer.get("commit")
    if approved is not None and approved != commit:
        return Done("changed", {"approved": approved, "commit": commit}, head=ctx.facts.head)
    if ctx.args.get("take_in"):
        last = last_pushed(ctx)
        found, remote = ctx.git.take_in(folder, ctx.branch, last)
        if found == "conflict":     # left open in the folder for the role the settings route it to
            return Aborted(f"the commits somebody else pushed to {ctx.branch} conflict: the merge is left unfinished in the worktree", conflict=True)
        commit = ctx.git.commit(ctx.branch)
        if found in ("rewritten", "dropped"):
            side = "the remote branch was written anew without" if found == "rewritten" else "the worktree took out"
            return Done(found, {"commit": commit, "remote": remote, "pushed": last}, head=ctx.facts.head,
                        note=f"{side} the head the engine pushed last ({last}): the worktree is at {commit}, the remote branch at {remote}")
        if found == "forward":      # a commit somebody else pushed on top is taken in; it is reviewed as any new commit
            return Done("ok", {"commit": commit, "taken": True}, head=commit)
        if approved is not None and approved != commit:     # the merge is a commit the owner's yes was not to
            return Done("changed", {"approved": approved, "commit": commit}, head=ctx.facts.head)
        expected = remote
    else:
        remote = ctx.host.branch_head(ctx.branch)
        expected = expected_remote(ctx)
    if remote == commit:                                   # published already (the engine died after the push)
        return head_shown(ctx, commit)
    try:
        ctx.git.push(folder, expected)
    except RemoteMoved as error:
        return Done("moved", {"reason": str(error)}, head=ctx.facts.head)
    except PushContentRefused as error:
        return Done("content refused", {"reason": str(error)}, head=ctx.facts.head)
    except PushRefused as error:
        return Done("refused", {"reason": str(error)}, head=ctx.facts.head)
    ctx.journal.append({"pushed": commit, "source": "engine", **marks_token(ctx)})
    return head_shown(ctx, commit)


def head_shown(ctx, commit):
    """`ok` once the pull request shows the head the engine pushed (or has none to show it); until `APPEAR_WAIT` seconds after the push the code host is
    waited for, after that the result is `not shown`."""
    pull = None if ctx.local() else ctx.host.pr_for_branch(ctx.branch)
    if pull is None or pull.state != "open" or pull.head == commit:
        return Done("ok", {"commit": commit}, head=commit)
    entry = next((e for e in reversed(ctx.journal.read()) if e.get("pushed") == commit and e.get("at")), None) \
        or ctx.journal.append({"pushed": commit, "source": "engine", **marks_token(ctx)})
    due = datetime.fromisoformat(entry["at"]).timestamp() + APPEAR_WAIT
    now = seconds(ctx.engine.now())
    if now < due:
        return Pending("the pull request shows no pushed head yet", retry_at=min(due, now + ctx.loaded.value("daemon.poll_interval")))
    return Done("not shown", {"commit": commit, "shown": pull.head}, head=ctx.facts.head)


def git_review_checkout(ctx, step):
    """The detached worktree of the PR at the head the facts read; the round's head for the review and its post."""
    try:
        workspace(ctx)
    except ValueError as error:         # the head moved on before it was fetched: the next step reads the new one
        return Aborted(str(error))
    return Done("ok", head=ctx.facts.head)


def git_checkout_target(ctx, step):
    """A detached worktree at the head of the run's target (the remote's or the local one per `base_from`), recorded as `{head, folder}`."""
    target = ctx.facts.wanted or ctx.facts.target
    if not target:
        return Done("no target", note="the run has no target to check out")
    if ctx.subject is not None and epics.pair(ctx.engine, ctx.ref.id):      # the epic's own worktree is its checkout: this one would move it
        return Done("no target", note="the epic has a branch of its own: nothing to check out")
    base_from, fetch = ctx.source()
    folder, commit = ctx.git.checkout_detached(targets.ref_of(repository_value(ctx, "remote"), target, base_from), ctx.folder_name(), fetch)
    return Done("ok", {"head": commit, "folder": folder}, head=commit)


def git_cleanup(ctx, step):
    if checked := epics.checkout_entry(ctx.entries):
        ctx.git.remove(None, checked["folder"])
    if ctx.subject is not None and ctx.works.folder and ctx.works.folder(ctx.engine, ctx.facts):
        if not epics.finished(ctx):      # an epic that did not end delivered keeps its branch and worktree: with `local` they hold the only copy of its tasks' work
            where = epics.kept_where(ctx)
            notice(ctx, f"cleanup: the branch {where['branch']} and its worktree {where['folder']} are kept: the epic was not delivered")
            return Done(KEPT, where)
        ctx.git.remove(ctx.branch, ctx.works.folder(ctx.engine, ctx.facts))
    elif ctx.subject is not None:
        if ctx.branch and not ctx.local() and ctx.git.unpushed(ctx.branch):       # only the worktree goes
            ctx.git.remove(None, ctx.git.worktree_of(ctx.branch) or ctx.facts.folder)
            return Done("ok", {"kept_branch": ctx.branch}, note=f"the local branch {ctx.branch} is kept: the remote lacks a commit of it")
        ctx.git.remove(ctx.branch, ctx.facts.folder)
    elif ctx.branch or ctx.facts.pr is not None or not has_mention(ctx):      # a reference with neither has its detached worktree at the base; a mention has no worktree
        ctx.git.remove(ctx.branch, ctx.folder_name())
    return Done("ok")


def merge_text(ctx):
    """The message of a merge commit the engine makes: the setting `merge_message` of the task."""
    return ctx.loaded.repository_value(ctx.engine.repository, "merge_message").format(number=subject_id(ctx.subject), title=ctx.subject.title)


def notice(ctx, text):
    note_once(ctx.journal, text, ctx.facts.head)


def note_once(journal, text, head):
    """`{notice, head}` for the inbox, once: not again while the journal's last notice is this text for this head and no step entry came after it."""
    entries = journal.read()
    last = next((i for i in range(len(entries) - 1, -1, -1) if "notice" in entries[i]), None)
    if last is not None and entries[last]["notice"] == text and entries[last].get("head") == head \
            and not any("step" in e for e in entries[last + 1:]):
        return
    journal.append({"notice": text, "head": head, "source": "engine"})


def merged_locally(ctx, target, merged, head):
    return Done("ok", {"target": target, "merged": merged, "head": head}, head=head)


def git_merge_locally(ctx, step):
    """C5: under the integration lock, the checked head becomes a merge commit on the target (a compare-and-swap of the ref) and the main
    checkout's files follow. The journal gets `{started, old, new, checkout}` between the plan and the swap, so a kill is settled by `git_recover`."""
    target, head = merge_target(ctx, "merge locally"), ctx.facts.head
    if not target or not head:
        return Aborted("there is no target or no checked head to merge")
    wait = ctx.loaded.value("daemon.lock_wait")
    try:
        with epic_delivery(ctx) as stopped:
            if stopped is not None:
                return stopped
            with merge_lock(ctx.engine, target), ctx.git.integration_lock(wait):
                return off_under_lock(ctx, head) or note_merged(ctx, merge_under_lock(ctx, step, target, head))
    except LockTimeout:
        return Pending(f"the integration lock is held (waited {wait}s)")


@contextmanager
def epic_delivery(ctx):
    """A member delivered into its epic's branch is delivered under the epic's lock, after the order is looked at again: yields the `Done`/`Pending` that
    stops the delivery (the epic was delivered or the branch changed meanwhile: `changed`; an earlier member is not in yet: wait), else None."""
    if ctx.works.recheck:           # the reference is itself delivered whole (an epic): its last read of its tasks and its branch head, under the epic's lock
        with epics.lock(ctx.engine, subject_id(ctx.subject)):
            found = ctx.works.recheck(ctx)
            if found is None:
                yield None
            elif found[0] == "changed":
                yield Done("changed", {"reason": found[1], "head": ctx.facts.head}, head=ctx.facts.head)
            else:
                yield Pending(found[1])
        return
    if not ctx.facts.in_epic_branch:
        yield None
        return
    with epics.lock(ctx.engine, ctx.facts.epic):
        found = epics.recheck(ctx)
        if found is None:
            yield None
        elif found[0] == "changed":
            yield Done("changed", {"reason": found[1], "wanted": ctx.facts.wanted}, head=ctx.facts.head)
        else:
            yield Pending(found[1])


def delivery_checkout(ctx, target):
    """The checkout a local merge updates: the epic's worktree for a member of an epic (made when missing), else the repository's own checkout."""
    if not ctx.facts.in_epic_branch:
        return ctx.git.main_checkout()
    folder = repository_value(ctx, "epic_folder").format(number=ctx.facts.epic)
    return ctx.git.worktree(target, folder, targets.ref_of(repository_value(ctx, "remote"), target, "local"), fetch=False)


def merge_under_lock(ctx, step, target, head):
    git, checkout = ctx.git, delivery_checkout(ctx, target)
    plan = git.prepare_merge(target, head, merge_text(ctx), ctx.loaded.repository_value(ctx.engine.repository, "require_up_to_date"), checkout)
    if plan.outcome == "already":
        return already_merged(ctx, step, target, head, plan.old, checkout)
    if plan.outcome == "busy":
        notice(ctx, f"{step}: checkout_busy")
        return Pending(f"{checkout} is not on {target} or has changes")
    if plan.outcome == "behind":
        return Done("behind", {"target": target, "old": plan.old}, head=head)
    if plan.outcome == "conflict":      # nothing was merged: the target is taken in at `merge base`, and the conflict is met there
        return Done("behind", {"target": target, "old": plan.old}, head=head)
    ctx.journal.append({"started": step, "target": target, "old": plan.old, "new": plan.new, "checkout": checkout, "head": head,
                        "branch": ctx.branch, "source": "engine", **marks_token(ctx)})
    return settled_merge(ctx, target, head, plan.old, plan.new, git.apply_merge(target, plan.old, plan.new, checkout))


def settled_merge(ctx, target, head, old, new, found):
    if found == "moved":
        return Done("behind", {"target": target, "old": old}, head=head)
    if found == "applied":
        return merged_locally(ctx, target, new, head)
    return Done("checkout not updated", {"target": target, "old": old, "merged": new, "head": head,
                                         "reason": f"the target is {new} but the files of the checkout are not: reconcile them by hand, then retry"}, head=head)


def already_merged(ctx, step, target, head, now, checkout):
    """The head is in the target already (merged by an earlier run whose entry was lost, or by hand): `ok` when the checkout shows the target (or is
    not on it); else the last merge of this journal that began is settled; with none the owner is asked, nothing is overwritten."""
    if ctx.git.checkout_state(target, checkout) is not False:
        return merged_locally(ctx, target, now, head)
    begun = next((e for e in reversed(ctx.entries) if e.get("started") == step and "new" in e and e.get("target") == target), None)
    if begun is None:
        return settled_merge(ctx, target, head, now, now, "checkout not updated")
    return settled_merge(ctx, target, head, begun["old"], begun["new"], ctx.git.recover_merge(target, begun["old"], begun["new"], checkout))


def git_recover(ctx, step, started):
    """A `merge locally` found started: the last `{old, new}` it recorded is looked at under the lock (`recover_merge`); `not applied` runs the step again."""
    begun = [e for e in started if "new" in e]
    if not begun:
        return None
    info = begun[-1]
    try:
        with ctx.git.integration_lock(ctx.loaded.value("daemon.lock_wait")):
            found = ctx.git.recover_merge(info["target"], info["old"], info["new"], info["checkout"])
    except LockTimeout:
        return Pending("the integration lock is held")
    if found == "not applied":
        return None
    return settled_merge(ctx, info["target"], info["head"], info["old"], info["new"], found)


def git_push_target(ctx, step):
    """The local target published to the remote: the commit the owner's yes approved (the local target head when its ask is not listed), as that exact
    commit, over the remote head just read. The target head must still be the approved one (another local merge since: `changed`), the remote head must be
    in it (else `diverged`: a question); a remote that moved meanwhile is `moved`."""
    target = ctx.facts.wanted or ctx.facts.target
    local = ctx.git.branch_head(target, "local")
    answer = bound_yes(ctx, step)
    approved = answer["commit"] if answer is not None and answer.get("commit") else local
    if not local or approved != local:
        return Done("changed", {"approved": approved, "local": local}, head=ctx.facts.head)
    ctx.git.fetch(target)
    remote = ctx.git.branch_head(target, "remote")
    if remote is not None and remote != approved and not ctx.git.contains(remote, approved, False):
        return Done("diverged", {"target": target, "remote": remote, "local": approved,
                                 "reason": f"the remote {target} has commits the local one lacks: bring them in, then retry"}, head=ctx.facts.head)
    try:
        ctx.git.push_branch(target, approved, remote)
    except RemoteMoved as error:
        return Done("moved", {"reason": str(error)}, head=ctx.facts.head)
    except PushRefused as error:
        return Done("refused", {"target": target, "reason": str(error)}, head=ctx.facts.head)
    return Done("ok", {"remote_before": remote, "pushed": approved}, head=ctx.facts.head)



# ---- code host actions

def checks_from(loaded, repository, workflow):
    """Where the checks of `workflow` come from: its own `checks_from`, else the repository's."""
    return loaded.workflow_value(repository, workflow, "checks_from") or loaded.repository_value(repository, "checks_from")


def command_runner(engine):
    if engine.command is None:
        from .adapters.command_check import CommandCheck
        engine.command = CommandCheck(launch_wait=engine.loaded.value("daemon.launch_wait", 30),
                                      launch_grace=engine.loaded.value("daemon.launch_grace", 5), loaded=engine.loaded,
                                      env=test_runs.run_env(engine.loaded, engine.repository))
    return engine.command


def command_check(ctx):
    return command_runner(ctx.engine)


NEWER_RUNS = "a newer release started runs here"
NEWER_RUNS_TOKEN = "newer runs"
_NEWER_LOCK = threading.Lock()      # the steps of two tasks may add to one notice


def newer_format(engine, handle):
    """Whether the run `handle`, an agent's or a command's, was started by a release newer than this one."""
    homes = []
    if home := getattr(getattr(engine, "agent", None), "home", None):
        homes.append(home(handle))
    if state := getattr(getattr(engine, "command", None) or command_runner(engine), "state", None):
        homes.append(Path(state) / handle)
    return any(processes.format_of(one) > processes.FORMAT for one in homes)


def newer_handles(engine, ref, entries):
    """The runs a newer release started that the unfinished starts of `ref` wait on: those the journal names, and the `up` and `down`
    of the stands they record (`ref` None: no claims are read)."""
    handles = []
    for started in unfinished(entries).values():
        handles += [entry["handle"] for entry in started if entry.get("handle")]
        if ref is not None and any("stands" in entry for entry in started):
            handles += stand_actions.handles_of_claims(engine, ref, entries, started)
    return [handle for handle in dict.fromkeys(handles) if newer_format(engine, handle)]


def newer_run(ctx, handle):
    """One open notice of the repository, in its journal 0, names every run a newer release started."""
    note_newer(ctx.engine, handle)


def note_newer(engine, handle):
    """`newer_run` for a caller with no step context (a chat turn)."""
    from . import inbox         # the inbox imports this module
    with _NEWER_LOCK:
        journal = Journal(engine.repository, 0, engine.state)
        ask = inbox.open_ask_of(journal.read(), NEWER_RUNS_TOKEN, NEWER_RUNS)
        named = ask["handles"] if ask else []
        if handle in named and ask.get("token"):
            return
        if ask and not ask.get("token"):        # asked by an earlier release: closed, so that this one is the one notice
            journal.append(inbox.closing_step(ask, "daemon", "taken over"))
        named = [*(one for one in named if one != handle and newer_format(engine, one)), handle]
        journal.append({"asked": NEWER_RUNS, "token": NEWER_RUNS_TOKEN, "options": {}, "head": None, "handles": named, "source": "daemon",
                        "reason": f"update this machine's release, or wait for the newer one: {', '.join(named)}"})


def newer_wait(ctx, handle):
    """The recover of a step whose run a newer release started: nothing is recorded, the step waits."""
    newer_run(ctx, handle)
    return Pending(f"a newer release started the run {handle}")


def newer_turn_wait(handle):
    """The step waits, like a recover of a newer run: a chat turn that a newer release started is still open."""
    return Pending(f"a newer release started the chat turn {handle}")


def isolated(ctx):
    """The keyword of a start: `isolate` when the repository's runs must be inside the boundary."""
    return {"isolate": True} if isolation.required(ctx.loaded, ctx.engine.repository) else {}


def isolation_mark(ctx):
    """What a `started` entry says of the boundary its run is in."""
    return {"isolation": ctx.loaded.value("isolation.adapter") if isolated(ctx) else "none"}


def boundary_wait(ctx, folder):
    """The wait of a step whose run must be inside the boundary while it may not be used in `folder`, else None."""
    reason = isolation.check(ctx.loaded, folder) if isolated(ctx) else None
    return Pending(f"isolation required for {ctx.engine.repository}: {reason}") if reason else None


def values_wait(ctx, env, words=None):
    """The wait of a step whose run inside the boundary would be given a protected credential value, else None. `env`: the
    variables of this launch (a protected name does not get in); `words`: `{name: value}` put into its command."""
    if not isolated(ctx):
        return None
    try:
        name = isolation.holding(ctx.loaded, {**isolation.kept_env(ctx.loaded, {}, env), **(words or {})})
        reason = f"credential value in variable {name}" if name else None
    except (isolation.IsolationUnavailable, settings.SettingsError) as error:
        reason = str(error)
    return Pending(f"isolation required for {ctx.engine.repository}: {reason}") if reason else None


def session_of(ctx, handle):
    """The session a finished run named (the outcome's, else the adapter's `session` file); None when it named none or cannot be read."""
    try:
        session = ctx.agent.result(handle).get("session")
    except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
        raise
    except Exception:
        return None
    return session if isinstance(session, str) and session else None


def lost_run(ctx, step, handle, why, stop):
    """A lost run of `step`: what is left of it is stopped first (`stop(handle, force)`), then the loss is recorded (`Aborted`).
    While it is being stopped: `Pending`, and `force` at the next pass. `LeftoverUnknown`, which leaves the start open so that no
    second run is started beside what is left, when its owner cannot be told or it outlives that."""
    waited = [e for e in ctx.entries if e.get("waiting") == step and e.get("leftover") == handle]
    state = stop(handle, bool(waited))
    if state == "gone":
        return Aborted(f"the run was lost: {why}", lost=why, handle=handle, cause="lost", session=session_of(ctx, handle))
    if state == "unknown" or any(e.get("forced") for e in waited):
        raise processes.LeftoverUnknown(f"a process of the lost run {handle} is left: it cannot be told apart or stopped")
    if waited:
        return Pending(f"run {handle} was lost: what is left of it is being killed", wait={"leftover": handle, "forced": True})
    return Pending(f"run {handle} was lost: what is left of it is being stopped", wait={"leftover": handle})


def host_failures(ctx, head):
    """The `data` of checks the code host calls failed: what failed there, which the worker's history tells it. A host that has no
    `failed_checks` (not a method of the port: only GitHub's has it) or refuses the read still gives a reason: the result stands. A failure of
    the service is raised (`service_error`)."""
    read = getattr(ctx.host, "failed_checks", None)
    if read is None:
        return {"reason": f"the checks of {head} failed on the code host"}
    try:
        return {"failed": read(head)}
    except Exception as error:
        if service_error(error):
            raise
        return {"reason": f"the checks of {head} failed on the code host; what failed was not read: {error}"}


TARGET_AGE = 15         # the oldest read of the target, in seconds, that `merge base` and a merge may rest on
APPEAR_WAIT = 120       # seconds a code host gets to show the checks of a head the engine just pushed


def appearing(ctx, head):
    """The time (seconds) up to which a head the engine pushed may show no checks yet, else None: the head was not pushed by the engine, or
    the code host had `APPEAR_WAIT` seconds already."""
    pushed = next((e for e in reversed(flow_module.tagged(ctx.flow, ctx.entries, "publishes", "ok")) if e.get("head") == head and e.get("at")), None)
    if pushed is None:
        return None
    due = datetime.fromisoformat(pushed["at"]).timestamp() + APPEAR_WAIT
    return due if seconds(ctx.engine.now()) < due else None


def host_checks(ctx, step):
    """`checks_from`: the code host's result (`codehost`); the repository's `check` command run in the task's worktree
    (`command`); both: the host first, a failed or pending host result ends the step, else the command decides."""
    head, source = ctx.facts.head, checks_from(ctx.loaded, ctx.engine.repository, ctx.flow.name)
    if not head:
        return Done("none", head=head)
    if source != "command":
        result = ctx.host.checks(head)
        if result == "pending":
            return Pending("checks are pending")
        if result == "none" and (due := appearing(ctx, head)) is not None:
            return Pending("the code host shows no checks yet", retry_at=min(due, seconds(ctx.engine.now()) + ctx.loaded.value("daemon.poll_interval")))
        if source == "codehost" or result == "failed":
            return Done(result, host_failures(ctx, head) if result == "failed" else None, head=head)
    command = ctx.loaded.value(f"repositories.{ctx.engine.repository}.check")
    if not command and source == "command":
        return Done("none", head=head)                  # nothing ran: there is no command to run
    if not command:
        return Aborted(f"checks_from is {source!r} but [repositories.{ctx.engine.repository}] has no `check` command")
    folder = workspace(ctx)
    commit = ctx.facts.commit
    if ctx.works.exact_head and commit != head:
        return Done("changed", {"reason": f"the worktree is at {commit}, the head to check is {head}", "commit": commit}, head=head)
    if (why := unbound(ctx, folder, commit)) is not None:
        return Done("changed", {"reason": why, "commit": commit}, head=head)
    if stop := command_wait(ctx, step, folder):
        return stop
    cleaned = ctx.git.clean(folder, [STATUS_EXCLUSION])        # the command runs on the commit: what is not in it is not there
    handle = uuid.uuid4().hex
    ctx.journal.append({"started": step, "handle": handle, "runs": "command", "folder": folder, "head": head, "commit": commit,
                        "branch": ctx.branch, "source": "engine", **({"cleaned": cleaned} if cleaned else {}), **isolation_mark(ctx), **marks(ctx, step)})   # known before the process exists
    command_check(ctx).start(handle, folder, command, **isolated(ctx))
    return Pending(f"command {handle}", started=True)


def unbound(ctx, folder, commit):
    """Why a command's result would not be bound to the files it ran on, else None: the worktree's HEAD is not `commit` or the worktree has
    modified or staged files (untracked files are removed around the command, ignored ones, `.venv`, do not count)."""
    now = ctx.git.commit(ctx.branch) if ctx.branch else run_git(folder, "rev-parse", "HEAD").strip()
    if now != commit:
        return f"HEAD is {now}, not {commit}"
    changes = run_git(folder, "status", "--porcelain", "--untracked-files=no").strip()
    return f"the worktree has uncommitted changes: {changes[:300]}" if changes else None


def command_data(ctx, runner, info, cleaned=None):
    """The `data` of the result of the check command that `info` started: its command, exit, output and what was cleaned around it."""
    found = runner.result(info["handle"])
    data = {"command": ctx.loaded.value(f"repositories.{ctx.engine.repository}.check"), **found}
    if found["exit"] is None:
        data["reason"] = "the command was killed"
    return {**data, **({"cleaned": cleaned} if cleaned else {})}


def command_recover(ctx, step, started):
    """The run a started entry names: still going (wait) or ended (its result, for the head it was started on). The entries of the reruns of a failed
    check (`purpose`, check_reruns.py) follow the start of the check command; the last one is the run looked at."""
    begun = [e for e in started if e.get("handle")]
    if not begun:
        return None
    if stopping_of(ctx.entries):
        return Pending("stopping")          # the owner stopped the round: no result is recorded for a run being stopped
    info, runner = begun[-1], command_check(ctx)
    if newer_format(ctx.engine, info["handle"]):
        return newer_wait(ctx, info["handle"])
    state = runner.poll(info["handle"])
    if state == "unknown":
        return None             # the engine died before the process was started: nothing runs under this handle
    if info.get("purpose"):
        from . import check_reruns      # it imports this module
        return check_reruns.recover(ctx, step, begun, info, state)
    if state != "finished":
        return Pending(f"command {info['handle']} is running")
    found = runner.result(info["handle"])
    if found.get("lost"):
        return lost_run(ctx, step, info["handle"], found["lost"], runner.stop)
    after = ctx.git.clean(info["folder"], [STATUS_EXCLUSION]) if Path(info["folder"]).is_dir() else []
    cleaned = {**({"before": info["cleaned"]} if info.get("cleaned") else {}), **({"after": after} if after else {})}
    data = command_data(ctx, runner, info, cleaned)
    if info.get("commit") is not None and (why := unbound(ctx, info["folder"], info["commit"])) is not None:
        return Done("changed", {**data, "reason": why}, info.get("head"))      # the files changed under it: never `passed`
    if found["exit"] == 0:
        return Done("passed", data, info.get("head"))
    from . import check_reruns
    return check_reruns.begin(ctx, step, info, runner, cleaned) or Done("failed", data, info.get("head"))


def step_to_check(ctx):
    """`(plan, data)` of the step `step tests` checks: the next step of the plan the body holds now, when it is the one the round's latest `step` run
    was given; else None (no step, another plan, or a step the head does not hold the commits before)."""
    if ctx.subject is None or not ctx.branch:
        return None
    given = plan_steps.stepped(ctx.round)
    plan, _, progress = plan_steps.of(ctx.git, filed_subject(ctx), ctx.git.commit(ctx.branch), ctx.entries)
    if not given or plan is None or progress.next is None or (given.get("plan"), given.get("plan_step")) != (plan.key, progress.next.number):
        return None
    return plan, progress.next


def step_tests_run(ctx, step):
    """The `Green:` tests of the step the worker was given, run with the repository's rerun command on the commit the worktree holds. Without a rerun command the step is done by its commit."""
    found = step_to_check(ctx)
    if found is None:
        return Done("none", {"reason": "there is no step to check"})
    plan, current = found
    folder = workspace(ctx)
    commit = ctx.git.commit(ctx.branch)
    data = {"plan_step": current.number, "plan": plan.key, "commit": commit}
    command = ctx.loaded.value(f"repositories.{ctx.engine.repository}.rerun")
    if not command:
        return Done("passed", {**data, "tests": {}, "note": "no rerun command"})
    if (why := unbound(ctx, folder, commit)) is not None:
        return Done("changed", {**data, "reason": why})
    if stop := command_wait(ctx, step, folder):
        return stop
    cleaned = ctx.git.clean(folder, [STATUS_EXCLUSION])        # as the check command: what is not in the commit is not there
    handle = uuid.uuid4().hex
    ctx.journal.append({"started": step, "handle": handle, "runs": "command", **data, "tests": list(current.green), "folder": folder,
                        "head": ctx.facts.head, "branch": ctx.branch, "source": "engine", **({"cleaned": cleaned} if cleaned else {}),
                        **isolation_mark(ctx), **marks(ctx, step)})   # known before the process exists
    command_check(ctx).start(handle, folder, command.replace("{tests}", " ".join(shlex.quote(test) for test in current.green)), **isolated(ctx))
    return Pending(f"command {handle}", started=True)


def reported_outcome(test, reported):
    """The outcome of the test a plan names: an id without brackets stands for every reported test of that name, so it passed when at least one
    was reported and all of them passed; an id with brackets is itself alone."""
    found = [outcome for one, outcome in reported.items() if one == test or ("[" not in test and one.startswith(test + "["))]
    return next((outcome for outcome in found if outcome != checks.PASSED), checks.PASSED) if found else "not reported"


def step_tests_recover(ctx, step, started):
    """The tests a started entry names: going (killed after `checks.rerun_timeout`) or ended: `passed` when each id passed (`reported_outcome`)."""
    begun = [e for e in started if e.get("handle")]
    if not begun:
        return None
    if stopping_of(ctx.entries):
        return Pending("stopping")          # the owner stopped the round: no result is recorded for a run being stopped
    info, runner = begun[-1], command_check(ctx)
    handle = info["handle"]
    if newer_format(ctx.engine, handle):
        return newer_wait(ctx, handle)
    state = runner.poll(handle)
    if state == "unknown":
        return None             # the engine died before the process was started: nothing runs under this handle
    if state != "finished":
        if runner.age(handle) > repository_value(ctx, "checks.rerun_timeout"):
            runner.kill(handle)
        return Pending(f"command {handle} is running")
    found = runner.result(handle)
    if found.get("timeout") and runner.stop(handle, force=True) != "gone":
        return Pending(f"command {handle} is being killed")
    if found.get("lost"):
        return lost_run(ctx, step, handle, found["lost"], runner.stop)
    ran = found.get("exit") is not None and not found.get("timeout")
    output = runner.output(handle) if ran else found.get("tail") or ""
    reported = checks.outcomes(output, repository_value(ctx, "checks.outcome_from")) if ran else {}
    after = ctx.git.clean(info["folder"], [STATUS_EXCLUSION]) if Path(info["folder"]).is_dir() else []
    tests = {test: reported_outcome(test, reported) for test in info["tests"]}
    lines = ctx.loaded.value("daemon.output_tail_lines")
    data = {"plan_step": info["plan_step"], "plan": info["plan"], "commit": info["commit"], "tests": tests,
            "tail": "\n".join(output.splitlines()[-lines:]),
            **({"cleaned": {**({"before": info["cleaned"]} if info.get("cleaned") else {}), **({"after": after} if after else {})}}
               if after or info.get("cleaned") else {}),
            **({} if ran else {"reason": "the command was killed"})}
    if (why := unbound(ctx, info["folder"], info["commit"])) is not None:
        return Done("changed", {**data, "reason": why}, info.get("head"))
    passed = all(outcome == checks.PASSED for outcome in tests.values())
    return Done("passed" if passed else "failed", data, info.get("head"))


def prove_tests_run(ctx, step):
    """The test of each task in the list `args.field` of the last verdict of the role `args.from` is written into the worktree of the
    reference and run there with the repository's `rerun` command: it has to fail on the target. A task with no test, or with a path
    that can hold no new one, is a problem of its own and the others are still run. The files are removed when the run has ended."""
    role = ctx.args.get("from")
    if not role:
        return Aborted("prove tests: the node's args name no role in `from`")
    _, items = role_findings(ctx, role, ctx.args.get("field", "findings"))
    if not items:
        return Done("ok")
    command = ctx.loaded.value(f"repositories.{ctx.engine.repository}.rerun")
    if not command:
        return Done("not run", {"reason": "no rerun command"})
    folder = workspace(ctx)
    ctx.git.clean(folder, [STATUS_EXCLUSION])        # on the target: what is not in the commit is not there
    tests, problems = proposed_tests(folder, items, repository_value(ctx, "findings.tests"))
    if not tests:
        return Done("unproven", {"problems": problems})
    if stop := command_wait(ctx, step, folder):
        return stop
    handle = uuid.uuid4().hex
    ctx.journal.append({"started": step, "handle": handle, "runs": "command", "tests": list(tests), "problems": problems, "folder": folder,
                        "head": ctx.facts.head, "branch": ctx.branch, "source": "engine", **isolation_mark(ctx), **marks(ctx, step)})   # known before a file or the process exists
    for path, text in tests.items():
        file = Path(folder) / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8", newline="")
    command_check(ctx).start(handle, folder, command.replace("{tests}", " ".join(shlex.quote(path) for path in tests)), **isolated(ctx))
    return Pending(f"command {handle}", started=True)


def proposed_tests(folder, items, tests_folder):
    """`({path: text}, problems)` of the tasks `items`: the tests that can be written into the worktree `folder`, and one line for each other."""
    tests, problems = {}, []
    home = Path(folder).resolve() / tests_folder
    for number, item in enumerate(items, 1):
        test = item.get("test") if isinstance(item, dict) else None
        path, text = (test.get("path"), test.get("text")) if isinstance(test, dict) else (None, None)
        if not all(isinstance(value, str) and value.strip() for value in (path, text)):
            problems.append(f"{finding_task(item, number, ())[0]}: {bug_tests.NO_TEST}")
            continue
        file = Path(folder) / path
        why = bug_tests.refusal(path, tests_folder)
        if why is None and not file.resolve().is_relative_to(home):      # a link of the repository leads elsewhere
            why = bug_tests.outside(tests_folder)
        if why is None and (any(parent.exists() and not parent.is_dir() for parent in file.parents)
                            or any(path.startswith(f"{other}/") or other.startswith(f"{path}/") for other in tests)):
            why = bug_tests.IN_A_FILE
        if why is None and (path in tests or file.exists() or file.is_symlink()):
            why = bug_tests.EXISTS
        if why:
            problems.append(f"{path}: {why}")
        else:
            tests[path] = text if text.endswith("\n") else text + "\n"
    return tests, problems


def remove_tests(folder, paths):
    """The test files `prove tests` wrote, and the folders it made for them, are gone."""
    root = Path(folder)
    for path in paths:
        file = root / path
        file.unlink(missing_ok=True)
        for parent in file.parents:
            if parent == root or not parent.is_dir() or any(parent.iterdir()):
                break
            parent.rmdir()


def prove_tests_recover(ctx, step, started):
    """The run a started entry names: going (killed after `checks.rerun_timeout`) or ended: `ok` when every test of every file failed."""
    begun = [e for e in started if e.get("handle")]
    if not begun:
        return None
    if stopping_of(ctx.entries):
        return Pending("stopping")          # the owner stopped the round: no result is recorded for a run being stopped
    info, runner = begun[-1], command_check(ctx)
    handle = info["handle"]
    if newer_format(ctx.engine, handle):
        return newer_wait(ctx, handle)
    state = runner.poll(handle)
    if state == "unknown":                  # the engine died before the process was started: nothing runs under this handle
        remove_tests(info["folder"], info["tests"])
        return None
    if state != "finished":
        if runner.age(handle) > repository_value(ctx, "checks.rerun_timeout"):
            runner.kill(handle)
        return Pending(f"command {handle} is running")
    found = runner.result(handle)
    if found.get("timeout") and runner.stop(handle, force=True) != "gone":
        return Pending(f"command {handle} is being killed")
    if found.get("lost"):
        loss = lost_run(ctx, step, handle, found["lost"], runner.stop)
        if isinstance(loss, Aborted):
            remove_tests(info["folder"], info["tests"])
        return loss
    ran = found.get("exit") is not None and not found.get("timeout")
    output = runner.output(handle) if ran else ""
    remove_tests(info["folder"], info["tests"])
    pattern = repository_value(ctx, "checks.outcome_from")
    problems = info["problems"] + [f"{path}: {why}" for path in info["tests"] if (why := bug_tests.unshown(path, checks.outcomes(output, pattern), output))]
    if not problems:
        return Done("ok", head=info.get("head"))
    lines = ctx.loaded.value("daemon.output_tail_lines")
    return Done("unproven", {"problems": problems, "tail": "\n".join((output or found.get("tail") or "").splitlines()[-lines:]),
                             **({} if ran else {"reason": "the command was killed"})}, info.get("head"))


def pr_body(ctx):
    """The PR's body from the settings' template and the journal of the current head."""
    value = lambda key: ctx.loaded.repository_value(ctx.engine.repository, key)
    number = subject_id(ctx.subject)
    closing = "" if ctx.facts.in_epic_branch or not number.isdigit() else ctx.tracker.closing_reference(int(number))       # what makes the tracker close the task on merge: not into an epic branch
    folder = ctx.works.folder(ctx.engine, ctx.facts) if ctx.works.folder else ctx.facts.folder
    change = PER["change"](ctx.facts, ctx.round) if "change" in ctx.flow.per_facts() else None
    return pr_body_text.render(value("pr_body"), ctx.entries, ctx.facts.head, ctx.subject, closing, value("pr_body_check_lines"), folder, str(Path.home()), ctx.flow, change)


def host_open_pr(ctx, step):
    body = pr_body(ctx)
    pr = ctx.host.open_pr(ctx.branch, ctx.facts.base, ctx.subject.title, body)
    ctx.journal.append({PR_BODY: pr_body_text.digest(body), "head": pr.head, "source": "engine"})
    return Done("ok", head=pr.head)


def merged_pr(number, pull):
    """`data` of a merge entry: the PR's number and URL (the report reads them)."""
    return {"pr": number, "pr_url": pull.url if pull is not None else None}


def sync_pr_body(ctx):
    """A PR that is open gets its body written again when the text changed (a new head, checks, a review): once per text."""
    if ctx.facts.pr is None or ctx.facts.head is None or ctx.facts.closed \
            or flow_module.tagged(ctx.flow, ctx.entries, "delivers", "ok"):
        return None
    body = pr_body(ctx)
    known = [e[PR_BODY] for e in ctx.entries if PR_BODY in e]
    if known and known[-1] == pr_body_text.digest(body):
        return None
    try:
        ctx.host.edit_pr(ctx.facts.pr, body)
    except guard.Forbidden as error:
        return refuse(ctx, "update PR body", error)
    ctx.journal.append({PR_BODY: pr_body_text.digest(body), "head": ctx.facts.head, "source": "engine"})
    return None


MERGE_SHAPE = {"merge": lambda pull: 1, "squash": lambda pull: 1, "rebase": lambda pull: pull.commits}      # the merge method -> how many first parents back from the merge commit the old target head is


def repository_value(ctx, key):
    return ctx.loaded.repository_value(ctx.engine.repository, key)


def host_merge(ctx, step):
    """The PR is merged into its base only over an up-to-date head (`require_up_to_date`: the target's head must be in the PR's head, else `behind`),
    by the code host's merge (`merge_via = host`; the target is checked after it) or by a merge commit the engine pushes over the exact target head (`push`)."""
    if ctx.facts.pr is None:
        return Aborted("there is no PR to merge")
    with epic_delivery(ctx) as stopped:
        return stopped if stopped is not None else host_merge_now(ctx, step)


def merge_target(ctx, action):
    """The branch the action `action` merges into: `merge` the PR's base, `merge locally` the branch wanted, else the target."""
    return ctx.facts.base if action == "merge" else ctx.facts.wanted or ctx.facts.target


def host_merge_now(ctx, step):
    with merge_lock(ctx.engine, merge_target(ctx, "merge")):        # one merge into a target at a time: the next reads the target the last one left
        return off_under_lock(ctx, ctx.facts.head) or note_merged(ctx, merge_one(ctx, step))


def unheld(ctx, head):
    """`(head,)` when the local repository lacks the commit, else nothing: a commit that is not pushed cannot be asked of the code host."""
    return () if ctx.git.holds(head) else (head,)


def run_rules(ctx, step):
    """the head changes the files of `rules.paths` only by taking the target tag out of the tags of the examples of its task (or of a task it is
    a part of; for an epic, of its members), and leaves none of its own examples off (`own_numbers`). The test the task's text gave when its
    round began is in the head as it was written, and may be added to the rules; a repository with no `rules.paths` holds the head to that too.
    `ok`, or `changed` with the problems. A read of the tracker that fails holds the step."""
    paths = repository_value(ctx, "rules.paths")
    given = given_test(ctx)
    head = ctx.facts.head
    if not (paths or given) or not head:
        return Done("ok", head=head)
    base_from, fetch = ctx.source()
    branch = merge_target(ctx, ctx.args["merge"])
    target = targets.ref_of(repository_value(ctx, "remote"), branch, base_from)
    if fetch:
        ctx.git.fetch(branch, *unheld(ctx, head))
    try:
        numbers, own = (numbers_of_rules(ctx), own_numbers(ctx)) if paths else ([], [])
    except Unreadable as why:        # a tracker read failed: the rules action waits for the tracker
        return Pending(str(why), wait={"waiting_for": "tracker_read"})
    fork = ctx.git.fork_point(target, head)
    changed = [path for path in ctx.git.changed_paths(target, head, renames=False) if rules_module.under(path, paths)]
    found = []
    if given and "problem" in given:
        found.append(given["problem"])
    elif given:
        path = given["path"]
        found, settled = bug_tests.held(given, ctx.git.text_at(fork, path), ctx.git.text_at(head, path))
        if settled:
            changed = [other for other in changed if other != path]
    found += rules_module.problems(rules_module.own_tags(repository_value(ctx, "rules.task_tag"), numbers), repository_value(ctx, "rules.target_tag"),
                                   {path: ctx.git.text_at(fork, path) for path in changed}, {path: ctx.git.text_at(head, path) for path in changed})
    if paths:
        found += examples_off(ctx, head, own)
    return Done("changed", {"problems": found}, head=head) if found else Done("ok", head=head)


def given_test(ctx):
    """The test the round's journal holds (`keep_given_test`), or None."""
    return next((e["given_test"] for e in reversed(ctx.entries[last_ended(ctx.entries) + 1:]) if "given_test" in e), None)


def examples_off(ctx, head, own):
    """One problem for each example of the numbers `own` that the features under `rules.paths` at `head` leave off."""
    paths = repository_value(ctx, "rules.paths")
    features = [path for path in ctx.git.paths_at(head) if path.endswith(".feature") and rules_module.under(path, paths)]
    return rules_module.still_off(rules_module.own_tags(repository_value(ctx, "rules.task_tag"), own), repository_value(ctx, "rules.target_tag"),
                                  {path: ctx.git.text_at(head, path) for path in features})


def off_under_lock(ctx, head):
    """Asked again under the lock of a merge, since another part may have been merged after the `rules` step: `still off` with the problems, a
    `Pending` for a tracker that cannot be read, None to merge. Only for a task whose workflow checked its rules."""
    if ctx.works is not WORKS_ON["task"] or not repository_value(ctx, "rules.paths") or not flow_module.tagged(ctx.flow, ctx.entries, "rules_check", "ok"):
        return None
    try:
        found = examples_off(ctx, head, own_numbers(ctx))
    except Unreadable as why:
        return Pending(str(why), wait={"waiting_for": "tracker_read"})
    return Done("still off", {"problems": found}, head=head) if found else None


WORK_MERGED = "work_merged"
MERGE_MADE = ("ok", "unchecked", "checkout not updated")       # the results of a merge after which the target holds the work


def note_merged(ctx, outcome):
    """Journals `{work_merged: head}` while the lock of the merge is still held: the step's entry is written after it, and the task is closed later still
    (a part delivered into an epic's branch stays open), so `part_merged` of the next part to merge reads this."""
    if ctx.works is WORKS_ON["task"] and repository_value(ctx, "rules.paths") and isinstance(outcome, Done) and outcome.result in MERGE_MADE:
        ctx.journal.append({WORK_MERGED: outcome.head, "source": "engine"})
    return outcome


def part_merged(ctx, number):
    """The journal of the task `number` holds a merge of its work (`note_merged`, or the delivering step a recovery settled) and no round began after it."""
    journal = Journal(ctx.engine.repository, replace(ctx.ref, id=str(number)).name(), ctx.engine.state)
    if journal.unreadable():        # not known to be merged
        return False
    entries = journal.read()
    merged = max((i for i, e in enumerate(entries) if WORK_MERGED in e or epics.delivering(ctx.flow, e)), default=None)
    if merged is None:
        return False
    later = entries[merged + 1:]
    ended = last_ended(later)
    return ended < 0 or not begun(later[ended + 1:], ctx.flow.on_end())


class Unreadable(Exception):
    """A read of the tracker that the `rules` step needs failed: the step waits."""


def parents_of(ctx, number):
    try:
        return trackers_module.parents(ctx.tracker, number)
    except TrackerError as error:
        raise Unreadable(f"the parent of #{number} is not readable: {error}") from error


def own_numbers(ctx):
    """The numbers none of whose examples may stay off at the head: a task's own, and those of each task it is the last open part of (every other
    part of that one is closed or its work is merged; so on up the parents); for an epic, those of its members. The parts are read fresh."""
    if ctx.works is not WORKS_ON["epic"]:
        found = [int(ctx.ref.id)]
        with context.at_most(0):
            for parent in parents_of(ctx, found[0]):
                try:
                    parts = ctx.tracker.epic_members(str(parent))
                except TrackerError as error:
                    raise Unreadable(f"the parts of #{parent} are not readable: {error}") from error
                if any(part.state != "closed" and part.number != found[-1] and not part_merged(ctx, part.number) for part in parts):
                    break
                found.append(parent)
        return found
    try:
        return [int(n) for n in ctx.tracker.epic_tasks(ctx.ref.id)]
    except TrackerError as error:
        raise Unreadable(f"the tasks of epic {ctx.ref.id} are not readable: {error}") from error


def numbers_of_rules(ctx):
    """The numbers whose tags the head may turn on: a task's own and its parents'; an epic's own (when its id is a number), those of its members, and their parents'."""
    if ctx.works is not WORKS_ON["epic"]:
        return [int(ctx.ref.id), *parents_of(ctx, int(ctx.ref.id))]
    try:
        members = [int(n) for n in ctx.tracker.epic_tasks(ctx.ref.id)]
    except TrackerError as error:
        raise Unreadable(f"the tasks of epic {ctx.ref.id} are not readable: {error}") from error
    found = [int(ctx.ref.id)] if str(ctx.ref.id).isdigit() else []
    for number in members:
        found += [number, *parents_of(ctx, number)]
    return found


def merge_one(ctx, step):
    pull = ctx.host.pr_for_branch(ctx.branch)           # read before the merge: its URL goes into the journal
    target, head = merge_target(ctx, "merge"), ctx.facts.head
    fetch = ctx.source()[1]
    if repository_value(ctx, "merge_via") == "push":
        return host_push_merge(ctx, step, pull, target, head, fetch)
    with context.at_most(TARGET_AGE):
        old = ctx.host.branch_head(target)
    if repository_value(ctx, "require_up_to_date") and old and not ctx.git.contains(old, head, fetch):
        return Done("behind", {"target": target, "old": old}, head=head)
    ctx.journal.append({"started": step, "via": "host", "old": old, "target": target, "head": head, "branch": ctx.branch, "source": "engine", **marks_token(ctx)})
    try:
        ctx.host.merge(ctx.facts.pr, ctx.facts.head)
    except StaleHead as error:                          # the head moved: the owner's yes no longer counts
        return Aborted(str(error))
    return host_merged(ctx, ctx.facts.pr, pull, old, target, head)


def host_merged(ctx, number, pull, old, target, head):
    """`ok` when the merge commit is exactly `old` plus the PR (walking the shape of the merge method back from it lands on `old`), else `unchecked`:
    the target moved or was rewound meanwhile, or the host does not say what it made. The history is read from the host, not fetched."""
    merged = ctx.host.pr(number)
    data = {**merged_pr(number, pull), "target": target, "merged": merged.merge_commit or None}
    if old is None:
        return Done("ok", data, head=head)
    count = MERGE_SHAPE[repository_value(ctx, "merge_method")](merged)
    found = ctx.host.first_parents(merged.merge_commit, count) if merged.merge_commit and count > 0 else []
    if len(found) == count and count > 0 and found[-1] == old:
        return Done("ok", data, head=head)
    return Done("unchecked", {**data, "old": old, "found": found, "reason": f"the target was {old} when the merge began; the merge commit does not sit on it"}, head=head)


def host_push_merge(ctx, step, pull, target, head, fetch):
    """`merge_via = push`: the merge commit of exactly the target head just read and the approved head, pushed over that head (a lease on it: a target that
    moved anywhere, even to an ancestor of the merge commit, rejects the push). The PR is read right before and after the push."""
    if fetch:
        ctx.git.fetch(target, *unheld(ctx, head))
    base = ctx.git.branch_head(target, "remote")
    if base is None:
        return Aborted(f"the remote has no branch {target}")
    if repository_value(ctx, "require_up_to_date") and not ctx.git.contains(base, head, False):
        return Done("behind", {"target": target, "old": base}, head=head)
    new = ctx.git.build_merge(base, head, merge_text(ctx))
    if new is None:      # as in `merge_under_lock`: the conflict is met at `merge base`
        return Done("behind", {"target": target, "old": base}, head=head)
    now = ctx.host.pr(ctx.facts.pr)
    if now.state != "open":
        return Done("closed", head=now.head)
    if now.head != head or now.base != target:
        return Done("changed", {"approved": head, "head": now.head, "base": now.base}, head=head)
    attempt = uuid.uuid4().hex
    ctx.journal.append({"started": step, "via": "push", "attempt": attempt, "base": base, "new": new, "approved": head, "target": target, "branch": ctx.branch, "source": "engine", **marks_token(ctx)})
    try:
        ctx.git.push_merge(target, base, new)
    except (gate.WriteHeld, gate.WriteRefused):
        # The gate held or refused the push before it was made: nothing left the engine. The start is marked not sent — and stays
        # unfinished, with no `step`, `started` or `aborted` key, so recovery still sees it — and the exception is re-raised: the step
        # waits, and an earlier start of the same merge that may have been sent is still settled by itself.
        ctx.journal.append({"not_sent": attempt, "source": "engine", **marks_token(ctx)})
        raise
    except RemoteMoved as error:
        return Done("behind", {"target": target, "old": base, "reason": str(error)}, head=head)
    except PushRefused as error:
        return Done("refused", {"target": target, "reason": f"{error}: set repositories.{ctx.engine.repository}.merge_via = \"host\", or let this engine push to {target}"}, head=head)
    return pushed_merge(ctx, ctx.facts.pr, pull, target, new, head)


def pushed_merge(ctx, number, pull, target, new, approved):
    """The PR read back after the push: merged with the approved head -> `ok`; open still, or another head (it advanced during the push) -> `unchecked`."""
    now = ctx.host.pr(number)
    data = {**merged_pr(number, pull), "target": target, "merged": new}
    if now.state == "merged" and now.head == approved:
        return Done("ok", data, head=approved)
    return Done("unchecked", {**data, "approved": approved, "head": now.head, "state": now.state,
                              "reason": f"{new} was pushed to {target}, but the PR is {now.state} at {now.head} and the approved head is {approved}"}, head=approved)


def host_close_replaced_pr(ctx, step):
    """The open PR of every branch a fresh round replaces (not the round's own) is closed with the comment `restart_note`; in any other round
    nothing is done. `closed_pr` is the first PR closed; `closed_prs` lists all of them when more than one was closed."""
    note = repository_value(ctx, "restart_note").format(number=subject_id(ctx.subject), branch=ctx.branch)
    closed = []
    for old in branches.replaced_of(ctx.flow, ctx.entries):
        if old == ctx.branch:
            continue
        pull = ctx.host.pr_for_branch(old)
        if pull is not None and pull.state == "open" and ctx.host.close_pr(pull.number, note):
            closed.append(pull.number)
    if not closed:
        return Done("none")
    return Done("ok", {"closed_pr": closed[0], **({"closed_prs": closed} if len(closed) > 1 else {})})


def host_retarget(ctx, step):
    ctx.host.retarget(ctx.facts.pr, ctx.facts.wanted)
    return Done("ok", head=ctx.facts.head)


def generation(ctx, field):
    """`(index, result entry, snapshot)` of the round's last role result whose `data` carries `field` (`replies`): the index of the entry in
    the journal names the generation; the snapshot is the one its role's started entry recorded. None when no role result carries it."""
    roles, start = ctx.loaded.names("roles"), last_ended(ctx.entries) + 1
    renamed = entries_module.renames(ctx.entries)
    for index in range(len(ctx.entries) - 1, start - 1, -1):
        entry = ctx.entries[index]
        if entries_module.role_of(entry, roles, renamed) in roles and field in (entry.get("data") or {}):
            started = next((e for e in reversed(ctx.entries[:index]) if e.get("started") == entry["step"]), {})
            return index, entry, started.get("snapshot") or {}
    return None


def target_head(ctx, step):
    """The head a write of `step` is bound to: the one its listed ask approved, else the head the round's last `push: ok` published
    (`pr comments`) or its checkout read (`pr review`)."""
    answer = bound_yes(ctx, step)
    if answer is not None:
        return answer.get("head")
    made = next(iter(reversed(flow_module.tagged(ctx.flow, ctx.round, "head_made", "ok"))), None)
    return made.get("head") if made else None


def refused_write(ctx, step):
    """The PR is read right before a write: closed or merged -> `closed`, a head other than the round's target -> `stale`; else None (write)."""
    pull = ctx.host.pr(ctx.facts.pr)
    if pull.state != "open":
        return Done("closed", head=pull.head)
    target = target_head(ctx, step)
    if target is not None and pull.head != target:
        return Done("stale", {"target": target, "head": pull.head}, head=pull.head)
    return None


def pushed_commit(ctx):
    """The commit the round published (the last `push: ok`), else the worktree's HEAD."""
    pushed = next(iter(reversed(flow_module.tagged(ctx.flow, ctx.round, "publishes", "ok"))), None)
    return ((pushed.get("data") or {}).get("commit") if pushed else None) or ctx.facts.commit or ""


def marker_of(ctx, step, index=None, number=0):
    """The line every review and reply ends with: how an uncertain earlier write is found again (a review: the round counts the `ended` entries)."""
    if index is None:
        index = rounds_closed(ctx.entries)
    return f"<!-- vataga {ctx.ref.text()} {step} {index} {number} -->"


def host_reply(ctx, step):
    """One reply per thread of the generation (the last role result with `replies`), each recorded right after it is posted: a retry of the
    same generation skips the threads already `replied`, and the marker in the text finds one posted but not recorded."""
    found = generation(ctx, ctx.flow.consumes(step))
    if found is None:
        return Aborted("no role result of this round carries replies")
    index, result, snapshot = found
    template = ctx.loaded.repository_value(ctx.engine.repository, "reply_template")
    commit = pushed_commit(ctx)[:7]
    for thread_id, text in result["data"]["replies"].items():
        if any(e.get("gen") == index and e.get("replied") == thread_id for e in ctx.entries):
            continue
        if (refused := refused_write(ctx, step)) is not None:
            return refused
        marker = marker_of(ctx, step, index, thread_id)
        body = template.format(text=text, commit=commit) + "\n\n" + marker
        with context.item(thread_id):
            comment = ctx.host.reply(ctx.facts.pr, thread_id, body, marker)
        ctx.journal.append({"replied": thread_id, "gen": index, "comment": comment, "head": ctx.facts.head, "source": "engine"})
    return Done("ok", {"gen": index, "handled": snapshot}, head=ctx.host.pr(ctx.facts.pr).head)


def host_resolve(ctx, step):
    """Resolve the threads of the generation that were replied to; a thread already resolved is left (the port says so)."""
    found = generation(ctx, ctx.flow.consumes(step))
    if found is None:
        return Aborted("no role result of this round carries replies")
    index, result, snapshot = found
    for thread_id in result["data"]["replies"]:
        if (refused := refused_write(ctx, step)) is not None:
            return refused
        ctx.host.resolve(ctx.facts.pr, thread_id)
        ctx.journal.append({"resolved": thread_id, "gen": index, "head": ctx.facts.head, "source": "engine"})
    return Done("ok", {"gen": index}, head=ctx.host.pr(ctx.facts.pr).head)


def consumed(ctx, field):
    """`field` of `data` of the round's last role entry that has it, else None."""
    roles, renamed = ctx.loaded.names("roles"), entries_module.renames(ctx.entries)
    return next(((e.get("data") or {})[field] for e in reversed(ctx.round) if entries_module.role_of(e, roles, renamed) in roles
                 and (e.get("data") or {}).get(field)), None)


def host_post_review(ctx, step):
    """The drafted review, posted for the head of the round only: the PR is read right before, a closed one or another head posts nothing."""
    pull = ctx.host.pr(ctx.facts.pr)
    if pull.state != "open":
        return Done("closed", head=ctx.facts.head)
    if pull.head != target_head(ctx, step):
        return Done("stale", {"head": pull.head}, head=ctx.facts.head)
    try:
        review = ctx.host.post_review(ctx.facts.pr, pull.head, consumed(ctx, ctx.flow.consumes(step)), marker_of(ctx, step))
    except ValueError as error:         # the draft is not a valid review: nothing was called
        return Aborted(str(error))
    return Done("ok", {"review": review}, head=pull.head)



def open_pr_recover(ctx, step, started):
    """An `open PR` found started: the PR is there, or the step runs again."""
    if ctx.facts.pr is not None:
        return Done("ok", head=ctx.facts.head, note=f"found PR #{ctx.facts.pr}")
    return None


def post_review_recover(ctx, step, started):
    """A `post review` found started: the review carrying its marker is the one posted, or the step runs again."""
    marker = marker_of(ctx, step)
    mine = next((r for r in ctx.host.reviews_by(ctx.facts.pr, ctx.host.me()) if marker in r["body"]), None)
    return Done("ok", {"review": str(mine["id"])}, head=mine["commit"], note="found the review") if mine else None


def merge_recover(ctx, step, started):
    """A `merge` found started: one that pushed (`via push`) is settled by the remote target (`new`: it landed, read the PR back; `base`: not pushed,
    run again; else unchecked); one by the host's button by the PR: merged -> checked against the target read before it. A start the gate held or
    refused before the push (`not_sent` names its attempt) was never sent: it is skipped, while an earlier start that may have been sent is still
    settled by its own base and new; with none left the PR check runs, and the step runs again."""
    not_sent = {entry["not_sent"] for entry in ctx.entries if "not_sent" in entry}
    info = next((e for e in reversed(started) if e.get("via") and "target" in e and e.get("attempt") not in not_sent), None)
    pr = ctx.host.pr_for_branch(ctx.branch)
    if info and info["via"] == "push":
        if ctx.source()[1]:
            ctx.git.fetch(info["target"])
        now = ctx.git.branch_head(info["target"], "remote")
        if now == info["base"]:
            return None
        if now != info["new"]:
            return Done("unchecked", {"target": info["target"], "old": info["base"], "now": now, "reason": f"the target is neither {info['base']} nor {info['new']}"},
                        head=info["approved"])
        return pushed_merge(ctx, pr.number if pr else ctx.facts.pr, pr, info["target"], info["new"], info["approved"])
    if pr is not None and pr.state == "merged":
        if info:
            return host_merged(ctx, pr.number, pr, info["old"], info["target"], info["head"])
        return Done("ok", merged_pr(pr.number, pr), head=pr.head, note=f"PR #{pr.number} is merged")
    return None


# ---- the owner

def approved_commit(flow, engine, facts, step):
    """The commit a question of `step` records and its answer counts for: the local commit of the task, or for a step that approves the target
    (`approves = "target"`) the local head of the target."""
    name = step.removesuffix(APPROVAL)
    pushes_target = name != step and isinstance(flow, SchemeFlow) and (found := action_of(flow, name)) is not None and found[0] == "push target"
    if pushes_target or flow.approves(step) == "target":
        return engine.git.branch_head(facts.wanted or facts.target, "local")
    return facts.commit


def question(ctx, step, options, source="engine", **more):
    """Record a question for the owner once: not again while its token has taken no step since the same one."""
    facts = ctx.facts if ctx.begun() or not ctx.branch else replace(ctx.facts, commit=ctx.git.commit(ctx.branch))     # the question begins the round: later reads see its commit
    entry = {"asked": step, "options": options, "head": ctx.facts.head, "commit": approved_commit(ctx.flow, ctx.engine, facts, step), **marks_token(ctx), **approved_payload(ctx, step), **more}
    if per := asked_per(ctx):
        entry["per"] = per
    own = [e for e in ctx.entries if entries_module.closing_token(e) == getattr(ctx, "token", "")]
    asked = [i for i, e in enumerate(own) if "asked" in e]
    if asked:
        last = own[asked[-1]]
        if {key: last.get(key) for key in entry} == entry and not any("step" in e for e in own[asked[-1] + 1:]):
            return
    ctx.journal.append({**entry, "source": source})


def asked_per(ctx):
    """`{fact: value}` of the workflow's `per` facts except `head`, as a question asked now is answered for."""
    return {fact: PER[fact](ctx.facts, ctx.round) for fact in ctx.flow.per_facts() if fact != "head" and PER[fact].applies(ctx.facts)}


def shown(ctx, step, reason=""):
    """What the owner is shown with the question of `step`, under its text: the reasons of an ask node's `why_from`, then `reason` (why the
    answering role left it to the owner) or else the draft it approves (its event, body and number of comments), the parts of a split or the
    replies to the threads."""
    said = ctx.flow.why_of(step, ctx.facts) if isinstance(ctx.flow, SchemeFlow) else []
    under = reason or preview(ctx, ctx.flow.consumes(step)).get("shows")
    text = "\n\n".join(part for part in ("\n".join(f"- {one}" for one in said), under) if part)
    return {"shows": text} if text else {}


def preview(ctx, field):
    """`{"shows": text}` of the result field `field` as it would be published, `{}` when there is none."""
    if field == "replies":
        found = generation(ctx, field)
        return {"shows": "\n".join(f"- {thread}: {text}" for thread, text in found[1]["data"][field].items())} if found else {}
    draft = consumed(ctx, field) if field else None
    if isinstance(draft, list):       # the parts of a card cut in several: one line each
        return {"shows": "\n".join(f"- {t['title']}" + (f" — {t['result']}" if t.get("result") else "") if isinstance(t, dict) else f"- {t}" for t in draft)}
    if not isinstance(draft, dict):
        return {}
    count = len(draft.get("comments") or ())
    return {"shows": f"{draft.get('event')}: {draft.get('body')} ({count} comment{'' if count == 1 else 's'})"}


def ask_run(ctx, step, reason=""):
    """The question of an ask node: a scheme's records the node's options (a list), text and recommended option. `reason` is why the
    answering role left it to the owner: the owner is shown it."""
    node = ctx.flow.scheme.nodes.get(step) if isinstance(ctx.flow, SchemeFlow) else None
    more = {"text": node.text, "recommended": node.recommended} if node else {}
    if node and step in scheme_check.failure_asks(ctx.flow.scheme):
        more["holds"] = True      # the question holds the task until it is answered, also once the interrupt no longer holds
    if node and node.why_from:      # recorded also when empty: a question whose reasons are gone is asked again without them
        more["why_said"] = list(ctx.flow.why_of(step, ctx.facts))
    question(ctx, step, list(node.options) if node else {}, **{**more, **shown(ctx, step, reason)})
    return Pending("waiting for the owner")


def owner_answered(ctx, asker, started):
    """Whether the owner has answered the question of `asker` since the answering role was started for it."""
    at = next((i for i, e in enumerate(ctx.entries) if e == started), len(ctx.entries))
    return any(e.get("source") == "owner" and e.get("step") == asker for e in ctx.entries[at + 1:])


# ---- roles

PROMPT = """{brief}

You are run by the vataga engine, not by a board: where the instructions above speak of boards, cards or
metadata, the task and the answer below are what count.

{about}{step}
{inputs}{rules}{no_progress}{not_committed}{forbidden}
Your folder is {folder}, on the branch {branch}; the base is {base_ref}. {work}
{history}{languages}{skills}{live_check}{qa}
{finish}"""
MERGE = ("The worktree holds an unfinished merge of {merged} with conflicts: resolve it. Edit the conflicting files so the "
         "task's change and {whose} both stay, `git add` them and commit the merge (`git commit --no-edit`); do not "
         "abort the merge. ")
MERGED_BASE = {"merged": "the base", "whose": "the base's"}
MERGED_PUSHED = {"merged": "the commits somebody else pushed to the branch", "whose": "theirs"}      # `push` took them in
RESOLVES = ("Change nothing. The task's own change is reviewed already: you review only the resolution of a merge conflict, shown below. Answer whether a change "
            "of either side was lost (`no_go` names it) and whether whatever else is in the difference is right. Do not commit, add, reset or check anything out.")
RESOLUTION = """
## The resolution of a merge conflict

The target was merged into the task's branch with conflicts: the task's head was {of}, the target is {base_commit}, the resolved head is {commit}.

Git's messages of that merge:

```
{messages}
```

`git diff {tree} {commit}`, from the merge git makes by itself (conflict markers included) to what was committed:

```diff
{diff}
```
"""
DIFF_SHOWN = 60000      # characters of the difference a prompt holds; the reviewer reads a longer one by the command
DETACHED = "(none: a detached checkout of the PR's head)"
WORKS = "Commit your work in the folder; do not push it and do not touch the tracker."
READS = ("Change nothing: the change is the commits of the branch against the base (git diff {base_ref}...HEAD). "
         "You may run commands that change no Git state (a test, the check command); do not commit, add, reset or check anything out.")


def marks_engine(ctx):
    """`{"engine": <commit>}` of the serving process, on an entry that may be a failure (the fact `failed_on`); nothing when it has no commit."""
    commit = getattr(getattr(ctx, "engine", None), "commit", "")
    return {"engine": commit} if commit else {}


def marks_token(ctx):
    """`{"token": ...}` when the step is for a branch's token; nothing for the main token."""
    token = getattr(ctx, "token", "")
    return {"token": token} if token else {}


def marks(ctx, step):
    """What the entries of a scheme's step say besides its node: the `role` of a role node, the `via` of an excursion, and for the answering role of an ask the `per` values
    its answer counts for (`record_answer`)."""
    token = marks_token(ctx)
    if not isinstance(ctx.flow, SchemeFlow):
        return token
    role = ctx.flow.role_of_node(step)
    per = asked_per(ctx) if ctx.answers and ctx.flow.node_kind(ctx.answers) == "ask" else {}
    return {**({"role": role} if role else {}), **({"via": ctx.via} if ctx.via else {}),
            **({"answers": ctx.answers} if ctx.answers else {}), **({"uncounted": True} if ctx.uncounted else {}),
            **({"per": per} if per else {}), **token}


def is_engine_entry(entry):
    return entry.get("source") == "engine" or entry.get("origin") == 1


def history(ctx, role):
    """What the prompt of `role` tells of its round: the owner's answers of the round, then what was recorded since
    the role last handed over its work. The entries of earlier rounds are not told."""
    start = last_ended(ctx.entries) + 1
    renamed = entries_module.renames(ctx.entries)
    resolve_role = lambda entry: entries_module.role_of(entry, [role], renamed)
    told = questions.history_of(list(enumerate(ctx.entries))[start:], role, ctx.loaded, ctx.engine.repository, resolve_role)
    out = ""
    for heading, lines in (("Decisions of the owner in this round:", told.owner_answers), ("Recorded since you last handed over:", told.since_hand_over)):
        out += heading + "\n" + "\n".join(lines) + "\n" if lines else ""
    kept = [line for entry in ctx.entries[start:] if (line := kept_line(entry))]       # the files the engine kept in the round: the role is told of its own too
    return out + ("Kept by the engine in this round:\n" + "\n".join(kept) + "\n" if kept else "")


def kept_line(entry):
    """The line of the history for a `kept` entry, None for one that kept nothing."""
    parts = []
    if entry.get("commit"):
        parts.append(f"changes its run left were committed by the engine as {entry['commit']}")
    if entry.get("left"):
        parts.append(f"new files it left are not in the branch: {', '.join(entry['left'])}; git show {entry['ref']}:<path> reads one")
    return f"- {entry['kept']}: " + "; ".join(parts) if "kept" in entry and parts else None


def role_skills(loaded, role):
    return loaded.value(f"roles.{role}.skills", [])


class LiveCheckError(Exception):
    """A `live_check` setting cannot be handed to a role: the message names its key (never a value)."""


def live_check_roles(ctx):
    return ctx.loaded.repository_value(ctx.engine.repository, "live_check.roles") or []


def live_check_text(ctx, role, folder=None):
    """The instructions file of the live check as `{live_check}` of the prompt of `role` (empty for a role not in `live_check.roles`).
    The file is in the settings repository or the machine folder; one anywhere else is refused."""
    loaded = ctx.loaded
    name = loaded.repository_value(ctx.engine.repository, "live_check.instructions")
    if role not in live_check_roles(ctx):
        return ""
    result = stands_of_round(ctx, role)
    extra = surfaces.text(ctx, chosen_surfaces(ctx, result), result.get("stands", []), result.get("unavailable", []), folder) if result else ""
    extra = stand_actions.mask(ctx, role)(extra) if extra else extra
    if not name:
        return extra
    return "\nHow to make the live check:\n" + read_live_instructions(ctx, name, "live_check.instructions") + "\n" + extra


def read_live_instructions(ctx, name, key, folder=None):
    loaded = ctx.loaded
    if name.startswith("worktree:"):
        try:
            root = Path(folder).resolve() if folder is not None else None
        except (OSError, RuntimeError):
            raise LiveCheckError(f"{key}: cannot read {name}") from None
        relative = Path(name[len("worktree:"):])
        if root is None or relative.is_absolute() or ".." in relative.parts:
            raise LiveCheckError(f"{key}: invalid worktree path")
        try:
            file = (root / relative).resolve()
        except (OSError, RuntimeError):
            raise LiveCheckError(f"{key}: cannot read {name}") from None
        if not file.is_relative_to(root):
            raise LiveCheckError(f"{key}: {name} is outside the worktree")
        try:
            return file.read_text().rstrip("\n")
        except (OSError, UnicodeDecodeError):
            raise LiveCheckError(f"{key}: cannot read {name}") from None
    try:
        roots = [Path(root).resolve() for root in (loaded.repo, loaded.files[settings.MACHINE].parent) if root is not None]
    except (OSError, RuntimeError):
        raise LiveCheckError(f"{key}: cannot read {name}") from None
    own = Path(name).expanduser()
    candidates = [own] if own.is_absolute() else [root / name for root in roots]
    for file in candidates:
        try:
            file = file.resolve()
        except (OSError, RuntimeError):
            raise LiveCheckError(f"{key}: cannot read {name}") from None
        if file.is_file() and any(file.is_relative_to(root) for root in roots):
            try:
                return file.read_text().rstrip("\n")
            except (OSError, UnicodeDecodeError):
                break
        if file.is_file():
            raise LiveCheckError(f"{key}: {name} is outside the settings repository and the machine folder")
    raise LiveCheckError(f"{key}: cannot read {name}")


def live_check_env(ctx, role):
    """The variables of `live_check.env` for `role`, read from their files now: one trailing newline stripped, another newline or an
    unreadable file is a `LiveCheckError` naming the key."""
    if role not in live_check_roles(ctx):
        return {}
    table = {**ctx.loaded.table("repository_defaults.live_check.env"), **ctx.loaded.table(f"repositories.{ctx.engine.repository}.live_check.env")}
    chosen = chosen_surfaces(ctx, stands_of_round(ctx, role))
    conflicts = surfaces.env_conflicts(chosen, table)
    if conflicts:
        raise LiveCheckError("conflicting live-check variables: " + ", ".join(conflicts))
    return {**read_live_env(table, "live_check.env"), **surfaces.env(ctx, chosen)}


def read_live_env(table, prefix):
    found = {}
    for name, reference in table.items():
        path = reference[len("{file:"):-1]
        key = f"{prefix}.{name}"
        try:
            text = Path(path).expanduser().read_text()
        except (OSError, UnicodeDecodeError) as error:
            raise LiveCheckError(f"{key}: cannot read {path}: {error.__class__.__name__}") from None
        text = text.removesuffix("\n")
        if "\n" in text:
            raise LiveCheckError(f"{key}: the value in {path} has more than one line")
        found[name] = text
    return found


def role_check(ctx, role):
    """The registry entry of the result check `roles.<role>.check` names, or None."""
    name = ctx.loaded.value(f"roles.{role}.check")
    return checks.CHECKS[name] if name else None


def check_selection(ctx, role, folder):
    """What the check of `role` reads to start it (the items it checks); None for a role with no check."""
    check = role_check(ctx, role)
    from . import walk
    if check is walk and role in live_check_roles(ctx):
        result = stands_of_round(ctx, role) or {}
        recorded = result.get("check")
        if recorded is not None:
            return walk.scenarios.Selection([walk.scenarios.Scenario(
                row["name"], row["source"], [walk.recorded_step(step) for step in row["steps"]])
                for row in recorded["scenarios"]])
    return check.select(ctx, role, folder) if check else None


def check_text(ctx, role, selection):
    """The `{qa}` part of the prompt of `role` (empty without a `selection`)."""
    if selection is None:
        return ""
    entry = pr_body_text.last(ctx.flow, ctx.entries, "pr_checks", ctx.facts.head) if ctx.facts.head else {}
    return role_check(ctx, role).prompt(ctx, selection, entry, ctx.loaded.value(f"roles.{role}.tail_lines"))


def _rules_number(ctx, role: str) -> int | None:
    """The task the rules part of `role` is about: a task's own for a worker or a reviewer, and the task of a pull
    request for a fixer or a reviewer. An answering role is told by its `answers`, not by a name: the task of a task
    reference or of a pull request's task. None when the reference is no such task (a pull request of no task, an epic...)."""
    from . import works_on
    answering = bool(ctx.answers)
    if ctx.works is works_on.WORKS_ON["task"]:
        if role in ("worker", "reviewer") or answering:
            return int(ctx.ref.id)
        return None
    if ctx.works is works_on.WORKS_ON["pr"] and (role in ("fixer", "reviewer") or answering):
        return works_on.task_of_branch(ctx.engine, ctx.branch)
    return None


def rules_part(ctx, role: str) -> str:
    """The `{rules}` part of the prompt of `role`: what the role may and may not change in the repository's rules.

    The worker, the fixer and the reviewer are told the paths and every tag the task may turn on (its own and its parents'); the reviewer also
    that a loosened step definition is a `must`. The answering role, when it answers a question of a task, is told that a change of the rules is
    never an answer. Empty when the repository has no rules, when the reference is a pull request of no task, or for any other role. A parent the
    tracker cannot read raises `inputs.InputUnavailable`, which the engine turns into `Pending`: the role is not started on that poll."""
    paths = ctx.loaded.repository_value(ctx.engine.repository, "rules.paths")
    if not paths:
        return ""
    listed = ", ".join(paths)
    if role in ("worker", "fixer", "reviewer") or ctx.answers:
        number = _rules_number(ctx, role)
        if number is None:
            return ""
        if ctx.answers:
            return (f"\nThe rules of this repository are {listed}. Changing them is never an answer: a question that needs it is the owner's (escalate).")
        try:
            parents = trackers_module.parents(ctx.tracker, number)
        except TrackerError as error:
            raise inputs.TrackerUnavailable(f"the parent of #{number} is not readable: {error}") from error
        tags = " or ".join(sorted(rules_module.own_tags(ctx.loaded.repository_value(ctx.engine.repository, "rules.task_tag"),
                                                         [number, *parents])))
        target = ctx.loaded.repository_value(ctx.engine.repository, "rules.target_tag")
        if role == "reviewer":
            return (f"\nThe rules of this repository are {listed}. A change there other than taking {target} out of the tags of the examples "
                    f"tagged {tags} is a `must`, and the verdict is `no_go`. So is a step definition that examples already use, loosened so that "
                    f"it accepts more than it did: a task adds steps, it does not widen the ones others rely on.")
        kind = ctx.loaded.repository_value(ctx.engine.repository, "rules.question_kind")
        return (f"\nThe rules of this repository are {listed}. The examples tagged {tags} are the acceptance of this task: make them pass and "
                f"take {target} out of their tags. Change nothing else there. When an example is wrong, ask, with `\"kind\": \"{kind}\"` in the "
                f"data of your question. The engine sends back a head that changes anything else there.")
    return ""


def given_part(ctx, role: str) -> str:
    """What the prompt of `role` says, after `{rules}`, of the test the task's text gave when its round began (`run_rules` holds the head
    to it): the worker and the fixer add the file as it is, the reviewer judges whether it shows the cause. Empty with no such test, for a
    run that answers a question and for any other role."""
    given = given_test(ctx)
    if not given or ctx.answers or role not in ("worker", "fixer", "reviewer"):
        return ""
    ask = f"ask, with `\"kind\": \"{repository_value(ctx, 'rules.question_kind')}\"` in the data of your question"
    if "problem" in given:
        return "" if role == "reviewer" else f"\nNo head of this task passes: {given['problem']}. Do not guess the test: {ask}."
    path = given["path"]
    if role == "reviewer":
        return (f"\nThe test `{path}` is given by the text of the task, and the engine holds the head to it as written: do not ask to change "
                f"it. Adding `{path}` exactly as the task gives it is allowed, also under the rules, and is not a `must`. Judge whether it "
                f"shows the cause of the bug.")
    return (f"\nThe text of the task gives the test `{path}` in its section `## Test`. Add that file as it is: the engine sends back a head "
            f"that leaves it out or changes it, and the rules allow adding it. When the test is wrong, {ask}.")


def last_result(ctx, role):
    """The latest result entry of a run of `role` on the reference, or None."""
    roles, renames = ctx.loaded.names("roles"), entries_module.renames(ctx.entries)
    return next((e for e in reversed(ctx.entries) if "result" in e and entries_module.is_role_source(e) and entries_module.role_of(e, roles, renames) == role), None)


def demoted(ctx, role):
    """The models the choice for `role` leaves for last: the one whose run was the previous run of `role` when that ended
    as no progress. () otherwise; it is picked again only when no other model of the role is open."""
    last = last_result(ctx, role)
    if last is None or last["result"] != questions.NO_PROGRESS or not last.get("model"):
        return ()
    return (last["model"],)


def no_progress_part(ctx, role):
    """The `{no_progress}` part of the prompt: empty, or what the previous run of `role` on the reference ended as when
    that was no progress, which facts held, and that unfinished work is done in the run, not asked about."""
    last = last_result(ctx, role)
    if last is None or last["result"] != questions.NO_PROGRESS:
        return ""
    facts = "; ".join(last["data"]["facts"])
    return (f"\nYour previous run ended {questions.NO_PROGRESS}: {facts}. Finish the work in this run; "
            f"ask only for a decision you cannot make, with two options or more.\n")


NOT_COMMITTED, LISTED = "not committed", 40       # the engine's result for a `done` that left files in no commit; the files a prompt names


def not_committed_part(ctx, role):
    """The `{not_committed}` part of the prompt: empty, or the files the previous run of `role` left in no commit (`LISTED` at most,
    then how many more) and what it said."""
    last = last_result(ctx, role)
    if last is None or last["result"] != NOT_COMMITTED:
        return ""
    data = last.get("data") if isinstance(last.get("data"), dict) else {}
    paths = [str(path) for path in data.get("paths") or ()]
    said = data.get("said") if isinstance(data.get("said"), dict) else {}
    named = ", ".join(paths[:LISTED]) + (f" and {len(paths) - LISTED} more" if len(paths) > LISTED else "")
    summary = f" It said: {said['summary']}" if said.get("summary") else ""
    return (f"\nYour previous run said done, but these files are in no commit: {named}.{summary} The files are in the folder. "
            f"Commit what is work (`git add`, `git commit`); remove or ignore the rest. Before you say done, `git status --short` lists nothing.\n")


FORBIDDEN_WORD = failures.FORBIDDEN_WORD        # the engine's result for a run whose answer or commit messages hold a forbidden word


def words_held(ctx, step, info, answer, writes):
    """The places of the forbidden words in what the run `info` of `step` hands over: its `answer` and, for a role that writes code
    (`writes`), the messages of the commits a push would publish. [] outside a public repository, for a run of an excursion (a conflict
    has no way back: the check of the push finds it) and in a scheme with no edge for it. OSError: the deny list cannot be read."""
    reruns = getattr(ctx.flow, "reruns", None)
    if (not ctx.loaded.value(f"repositories.{ctx.engine.repository}.public", False) or info.get("via")
            or reruns is None or not reruns(step, FORBIDDEN_WORD)):
        return []
    messages = []
    if writes and ctx.branch and Path(info["folder"]).is_dir():
        messages = ctx.git.outgoing(info["folder"], info.get("remote"))[1:]       # the first is the branch's name, which no role can mend
    return guard.held(answer, messages, guard.listed())


def words_part(ctx, role):
    """The part of the prompt of a role whose last result was given back for a forbidden word, else empty."""
    last = last_result(ctx, role)
    if last is None or last["result"] != FORBIDDEN_WORD:
        return ""
    provider = (getattr(ctx, "model", None) or "").partition(":")[0]
    terms = guard.listed() if guard.tells(ctx.loaded, ctx.engine.repository, provider) else []
    return guard.given_back(last["data"]["places"], terms)


def merging_pushed(ctx):
    """Whether the open merge is of commits somebody else pushed to the branch (`push` aborted at it), not of the base (`merge base` did)."""
    stopped = next((e["aborted"] for e in reversed(ctx.journal.read()) if isinstance(e.get("aborted"), str)), None)
    return stopped == "push"


def resolution_part(ctx, step):
    """What the review of a resolution is told: each resolution in the head its own earlier `go` did not cover."""
    made = {resolution_name(found): found for found in resolutions(ctx.round).values()}
    names = PER["resolution"](ctx.facts, ctx.round).split()
    passed = {name for e in ctx.round if (e.get("step"), e.get("result")) == (step, "go") for name in (e.get("per") or {}).get("resolution", "").split()}
    parts = []
    for name in [n for n in names if n not in passed] or names:
        found = made[name]
        tree, messages, diff = ctx.git.resolution(found["of"], found["base_commit"], found["commit"])
        if len(diff) > DIFF_SHOWN:
            diff = diff[:DIFF_SHOWN] + f"\n[cut: run `git diff {tree} {found['commit']}` for the whole difference]"
        parts.append(RESOLUTION.format(**found, tree=tree, messages=messages, diff=diff))
    return "".join(parts)


def role_prompt(ctx, role, folder, selection=None, given=None, resolved=""):
    loaded = ctx.loaded
    remote = loaded.repository_value(ctx.engine.repository, "remote")
    words = {"remote": remote, "base": ctx.facts.base, "base_ref": targets.ref_of(remote, ctx.facts.base, ctx.source()[0])}
    writes = loaded.value(f"roles.{role}.writes_code")
    merge = MERGE.format(**(MERGED_PUSHED if merging_pushed(ctx) else MERGED_BASE)) if ctx.facts.conflict else ""
    work = ((merge + WORKS) if writes else RESOLVES if resolved else READS).format(**words)
    rules = rules_part(ctx, role) + given_part(ctx, role)
    facts, part = ctx.facts, resolved
    if given:           # the run holds the step, not the task: the card without its plan, and the one step
        plan, progress = given
        facts = replace(facts, task=replace(facts.task, body=without_plan(plan_steps.parser_of(loaded, ctx.engine.repository), facts.task.body)))
        part = resolved + "\n" + plan_steps.prompt_part(plan, progress.next, progress.done, ctx.round, repository_value(ctx, "rules.target_tag"))
    return PROMPT.format(brief=probe.brief_text(role, loaded), about=ctx.works.describe(ctx.engine, facts), step=part, inputs=inputs.blocks(ctx, role),
                         folder=folder, branch=ctx.branch or DETACHED, work=work, history=history(ctx, role),
                         finish=answer_schema.text(answer_schema.of(loaded, role, answer_check.asked(ctx)))
                         + agents.finish_text(loaded.value(f"roles.{role}.verdicts", ["done"])),
                         languages=languages.prompt_line(loaded, ctx.engine.repository),
                         skills=skills.connect(loaded).prompt(role_skills(loaded, role)), live_check=live_check_text(ctx, role, folder),
                         qa=check_text(ctx, role, selection), rules=rules, forbidden=guard.told_words(loaded, ctx.engine.repository, (getattr(ctx, "model", None) or "").partition(":")[0]), no_progress=no_progress_part(ctx, role), not_committed=not_committed_part(ctx, role) + words_part(ctx, role),
                         **words)


def stands_of_round(ctx, role=None, result=None):
    """The latest matching stand result of the current round, or None."""
    for entry in reversed(getattr(ctx, "round", ())):
        if "result" not in entry or "role" in entry or (result is not None and entry['result'] != result):
            continue
        action = action_of(getattr(ctx, "flow", None), entry.get("step"))
        if action and action[0] == "stands up" and (role is None or action[1].get("role") == role):
            data = entry.get("data")
            return data if isinstance(data, dict) else {}
    return None


def protect_stand_role(ctx, role):
    result = stands_of_round(ctx, role)
    return (result is not None and not (result.get("surfaces") == [] and "check" not in result)
            and bool(surfaces.configured(ctx.loaded, ctx.engine.repository)))


def chosen_surfaces(ctx, result):
    if result is None:
        return []
    configured = surfaces.configured(ctx.loaded, ctx.engine.repository)
    chosen = []
    for identifier in result.get("surfaces", []):
        matches = [surface for surface in configured if surface.name == identifier]
        if len(matches) != 1:
            raise LiveCheckError("cannot identify a selected surface")
        chosen.append(matches[0])
    return chosen


def surfaces_of_round(ctx):
    result = stands_of_round(ctx)
    return result.get("surfaces", []) if result else []


def task_facts(ctx, role, step=None):
    """The `choice_facts.TaskFacts` the choice of `role` reads: those of the task `ctx` is about, and only when a model rule for the role
    reads a task fact. None when the subject is no task (an epic, a pull request, none) or no rule reads one. `step` is the node a run is
    about to start at: it says which step of the task's plan a worker run is given, and so its size."""
    if not isinstance(getattr(ctx, "subject", None), ports.Task) or not model_rules.reads_task(ctx.loaded, role):
        return None
    size = ""
    if role == plan_steps.ROLE:
        given = planned_step(ctx, step, role)[1]
        size = plan_steps.size_of_run(ctx.loaded, ctx.ref.repository, ctx.subject.labels, given[1].next if given else None)
    return choice_facts.TaskFacts(ctx.ref.repository, tuple(ctx.subject.labels), tuple(ctx.entries), size)


def task_keyword(ctx, role, step=None):
    """`{"task": ...}` for `choose` when choosing for a task whose facts a rule reads, else nothing."""
    task = task_facts(ctx, role, step)
    return {"task": task} if task is not None else {}


def either(first, second):
    """The `lacks` closure that holds when either does (the first reason wins); None when both are None."""
    if first is None or second is None:
        return first or second
    return lambda model: first(model) or second(model)


def seconds(moment):
    """`moment` (a datetime, or seconds already) as seconds since the epoch."""
    return moment.timestamp() if hasattr(moment, "timestamp") else float(moment)


KEYED_LOCAL_REASON = "a keyed local model cannot be reached inside the isolation boundary"


def capability_lacks(ctx, role=None, models=None, writes=None):
    """`lacks(model)`: `<adapter> is not usable: <reason>` when its `describe` fails, `<adapter> cannot reach a model by address` for a model
    on an endpoint provider (`agents.endpoint_of`) when its client cannot, `a keyed local model cannot be reached inside the isolation
    boundary` (C8) for one with a `key_file` when the run must be isolated, `<adapter>
    cannot run hook <name> on <event>` for the first hook of the repository on an event its client lacks, `<adapter> runs tools outside the
    isolation boundary` when the run must be isolated and the client cannot be, and for Hermes the gate's lacks (`hermes_gate_lack`).
    None itself when the role's list has no model, so `choose` is given nothing to ask. `describe` is read inside the closure.
    A chat turn asks for its one model (`models`) and says whether it `writes`."""
    role = role or ctx.role
    loaded = ctx.loaded

    if not (models if models is not None else loaded.value(f"roles.{role}.models", [])):
        return None
    repository = ctx.engine.repository
    hooks = agent_hooks.entries(loaded, repository) if repository else {}

    def lacks(model):
        name = agents.adapter_name(loaded, model.partition(":")[0])
        from . import describe
        found = describe.of(loaded, name, agents.client_of(loaded, model), seconds(ctx.engine.now()))
        if isinstance(found, str):
            return f"{name} is not usable: {found}"
        capabilities = found["capabilities"]
        provider = model.partition(":")[0]
        if agents.endpoint_of(loaded, provider):
            if not capabilities.get("endpoint", False):
                return f"{name} cannot reach a model by address"
            if isolated(ctx) and loaded.value(f"providers.{provider}.key_file"):
                return KEYED_LOCAL_REASON
        if getattr(ctx, "tools", ()) and not capabilities.get("mcp", False):
            return f"no tool {ctx.tools[0]}"
        events = capabilities.get("events", [])
        if lack := next((f"{name} cannot run hook {entry.name} on {entry.event}" for entry in hooks.values() if entry.event not in events), None):
            return lack
        if not capabilities.get("isolates", True) and isolated(ctx):
            return f"{name} runs tools outside the isolation boundary"
        if name == "hermes" and (hooks or (loaded.value(f"roles.{role}.writes_code", False) if writes is None else writes)):
            return hermes_gate_lack(loaded, model, found)
        return None
    return lacks


def hermes_gate_lack(loaded, model, found):
    """Why the Hermes gateway cannot gate a run of `model` (its command gate lives in the vataga plugin), or None: the plugin is not
    enabled in the profile at the protocol number the adapter speaks, or `agents.hook_wait` is not under the profile's hook timeout."""
    from ..agents import hermes
    profile = agents.client_of(loaded, model).get("profile", "")
    if found.get("plugin") != hermes.PLUGIN:
        return f"the vataga plugin is not enabled in Hermes profile {profile}: run vataga engine setup --host hermes"
    timeout, wait = found.get("hook_timeout"), loaded.value("agents.hook_wait", 20)
    if timeout is not None and wait >= timeout:
        return (f"agents.hook_wait = {wait} is not under plugins.hook_callback_timeout = {timeout} of Hermes profile {profile}: "
                "set agents.hook_wait lower or raise the profile's timeout")
    return None


def role_ready(ctx, step):
    role = ctx.flow.role_of_node(step)
    if isolated(ctx) and (stop := boundary_wait(ctx, workspace(ctx))):      # before a model is chosen
        return stop
    try:
        selected = [surface.name for surface in chosen_surfaces(ctx, stands_of_round(ctx, role))]
    except LiveCheckError as error:
        return Pending(str(error))
    ctx.tools = tools.needed(ctx.loaded, role, selected, ctx.engine.repository)
    ctx.role = role
    now = ctx.engine.now()
    state = Path(ctx.engine.state) if ctx.engine.state is not None else state_root()
    ctx.lacks = either(tools.lacking(ctx.loaded, ctx.tools, now, state) if ctx.tools else None, capability_lacks(ctx, role))
    refused = step_holds(ctx, step)
    if refused:
        ctx.lacks = either(ctx.lacks, lambda model: f"too large: {step_refusal(refused, model)}" if step_refusal(refused, model) else None)
        every = providers.plan(role, ctx.loaded, now, state, None, task_facts(ctx, role, step)).models
        if every and all(step_refusal(refused, model) for model in every):
            return Done("failed", {"reason": f"the request is too large for every model of {role}", "failure": next(iter(refused.values()))})
    pick = ctx.engine.choose(role, ctx.loaded, now, **({"lacks": ctx.lacks} if ctx.lacks else {}), **task_keyword(ctx, role, step), demote=demoted(ctx, role))
    if isinstance(pick, providers.Wait):
        return model_wait(ctx, role, step, pick)
    ctx.model, ctx.rules, ctx.commits = pick.model, pick.rules, pick.commits
    return need_unmet(ctx, step) or skills_missing(ctx, step)


def resumes(ctx, step):
    """`(session, prompt)` when the run about to start goes on in the session of the one that was interrupted: the last
    run of the step since its result ended for a kind with `run_failures.<kind>.resume`, not at the stage `resume`, named a session, and the model
    now chosen runs through the adapter of the model it ran on. None: it starts afresh."""
    token, last = getattr(ctx, "token", ""), None
    entries = [e for e in getattr(ctx, "entries", ()) if entries_module.token_of(e) == token]
    for entry in reversed(entries):
        if entry.get("step") == step and "result" in entry:
            return None
        if entry.get("aborted") == step and entry.get("cause"):
            last = entry
            break
    kind = last.get("cause") if last else None
    if last is None or kind not in settings.FAILURE_KINDS or last.get("stage") or not last.get("session") or not ctx.loaded.value(f"run_failures.{kind}.resume"):
        return None
    began = next((e for e in entries if e.get("started") == step and e.get("handle") == last.get("handle")), None)
    if not began or not began.get("model"):
        return None
    adapter = lambda model: agents.adapter_name(ctx.loaded, model.partition(":")[0])
    if adapter(began["model"]) != adapter(ctx.model):
        return None
    words = lambda model: guard.tells(ctx.loaded, getattr(getattr(ctx, "engine", None), "repository", None), model.partition(":")[0])
    if words(began["model"]) != words(ctx.model):       # the session holds the forbidden words, or lacks them
        return None
    detail = last.get("reason") or kind
    prompt = ctx.loaded.value("run_failures.continue_prompt").format(kind=kind, detail=detail)
    kept = [line for e in entries if e.get("handle") == last["handle"] and (line := kept_line(e))]     # the session does not know what the engine moved since
    return last["session"], "\n".join([prompt, *(["Kept by the engine since:", *kept] if kept else [])])


def step_refusal(refused, model):
    """The failure kind `refused` (from `step_holds`) holds on `model`, by its own key or its provider's as `holds.held` does; else None."""
    return refused.get(model) or refused.get(model.partition(":")[0])


def step_holds(ctx, step):
    """`{key: failure kind}` (a model or a provider) of the models a run of `step` was refused on since its last result, for a kind that holds only the step
    (`run_failures.<kind>.lasts = "step"`): its further starts do not use them."""
    found, token = {}, getattr(ctx, "token", "")
    for entry in reversed(getattr(ctx, "entries", ())):
        if entries_module.token_of(entry) != token:
            continue
        if entry.get("step") == step and "result" in entry:
            break
        kind = entry.get("cause")
        if entry.get("aborted") == step and entry.get("held") and kind in settings.FAILURE_KINDS and ctx.loaded.value(f"run_failures.{kind}.lasts") == "step":
            found.setdefault(entry["held"], kind)
    return found


def model_wait(ctx, role, step, pick, hide=lambda value: value):
    """The wait of a role with no model: `waiting_for` a pool or the settings, and one notice for the inbox; `hide` masks the texts."""
    until = f"; reopens {providers.when(pick.until)}" if pick.until else ""
    reason = "no model is open: " + "; ".join(pick.reasons) + until
    floor = ctx.loaded.value(f"roles.{role}.tier_min") or ctx.loaded.value("tiers")[-1]
    if pick.cause == "settings":
        rules = ", ".join(pick.rules)
        notice(ctx, hide(f"{role} waits for a settings change: the model rules {rules} leave no model of tier {floor} or higher"))
        return Pending(hide(reason), wait={"waiting_for": "settings", "rules": list(pick.rules)}, retry=False)
    if pick.adds:       # a rule whose condition does not hold now may add a model high enough
        pools, why = [], f"no model of tier {floor} or higher until a model rule adds one ({', '.join(pick.adds)})"
    elif pick.rules:    # the rules emptied the list: no pool is closed
        pools, why = [], f"the model rules {', '.join(pick.rules)} leave no model for now"
    else:
        pools = list(dict.fromkeys(line.partition(":")[0] for line in pick.reasons))
        why = f"no model of tier {floor} or higher is open ({', '.join(pools)})"
    if not (pools and all(": held: " in line for line in pick.reasons)):      # the problem of a held provider says it for every task
        notice(ctx, hide(f"{role} waits for a pool: {why}"))
    held_models = [line.partition(": held: ")[0] for line in pick.reasons if ": held: " in line]      # the daemon's problem of a held provider
    return Pending(hide(reason), wait={"waiting_for": "pool", "tier_min": floor, "pools": pools,
                                       **({"held_models": held_models} if held_models else {})})


def waits_for_need(ctx, name, reason):
    """The step waits for the need `name`: its task joins the need's problem, nothing is counted, and the daemon wakes it when the
    check passes."""
    state, now = ctx.engine.state, ctx.engine.now()
    down = next((found for found in problem_store.open_problems(state) if found.key == f"need:{name}"), None)
    reason = down.reason if down else reason        # the daemon's says what the command that mends said
    problem_store.wait(state, f"need:{name}", "machine", name, reason, ctx.ref.text(), now.astimezone(timezone.utc), 0)
    return Pending(f"{problem_store.LACKS}{name}: {reason}", wait={"waiting_for": "machine", "need": name}, retry=False)


def need_unmet(ctx, step, agent=True):
    """The step waits for a need of its run that is known to be unmet or is being mended (ADR 0025; `need_cases.blocking`).
    `agent`: whether an agent runs the step; a command has no role and no agent."""
    state = ctx.engine.state
    down = {found.name: found.reason for found in problem_store.open_problems(state) if found.kind == need_cases.KIND}
    mending = machine_check.held(state)
    if not down and not mending:
        return None
    role = ctx.flow.role_of_node(step) if agent else ""
    env = {"repository": ctx.engine.repository, "workflow": ctx.ref.workflow, "role": role,
           "agent": agents.adapter_name(ctx.loaded, ctx.model.partition(":")[0]) if agent else ""}
    found = need_cases.blocking(machine_check.needs(ctx.loaded), down, mending, lambda need: machine_check.applies(need, env),
                                bool(agent and role_skills(ctx.loaded, role)), ctx.engine.repository, machine_check.only(state))
    if found is None:
        return None
    name, why = found
    if why is not None:
        return waits_for_need(ctx, name, why)
    return Pending(f"{problem_store.LACKS}{name}: it is being mended", wait={"waiting_for": "machine", "need": name})


def command_wait(ctx, step, folder):
    """The wait of a command before it starts in `folder`: for the boundary it must run in, or for a need of its run."""
    return boundary_wait(ctx, folder) or need_unmet(ctx, step, agent=False)


def asks_owner(stop):
    """Whether the question of an answering role that waits with `stop` goes to the owner too. A wait for a need of the machine does
    not: the need is one problem of the machine, and the role answers when it is met."""
    return stop.wait.get("waiting_for") != "machine"


def skills_missing(ctx, step):
    """The role's skills that the agent adapter of its model has not installed: nothing starts, and the task waits for the need."""
    role = ctx.flow.role_of_node(step)
    port, names = skills.connect(ctx.loaded), role_skills(ctx.loaded, role)
    adapter = agents.adapter_name(ctx.loaded, ctx.model.partition(":")[0])
    words = agents.client_of(ctx.loaded, ctx.model)
    missing, failed = port.check(adapter, names, words)
    if not missing:
        return None
    how = port.install(adapter)
    reason = (f"{role} needs skills the {adapter} agent has not installed: {', '.join(missing)}." if not failed else
              f"{role} needs skills ({', '.join(missing)}) but the {adapter} agent's skill listing failed: {failed}") + (f" Install: {how}" if how else "")
    env = {"repository": ctx.engine.repository, "workflow": ctx.ref.workflow, "role": role, "agent": adapter}
    name = next((need.name for need in machine_check.needs(ctx.loaded)
                 if need.check == "skills" and machine_check.applies(need, env)), None)
    if name is None:        # no need checks or mends this run's skills: the step is tried again until they are there
        notice(ctx, f"{reason} No need of `machine.needs` with `check = \"skills\"` is for this run.")
        return Pending(reason, wait={"waiting_for": "settings"})
    return waits_for_need(ctx, name, reason)


def replying(ctx):
    """Whether the workflow lists a step that posts what a role answers per thread (`consumes` replies)."""
    return ctx.flow.replies()


def snapshot_of(ctx, role):
    """`{thread id: {comment id: updated}}` of the comments needing work that the prompt of `role` shows: taken by a role that writes code
    in a workflow that replies (a reviewer reads the change and answers no thread, so it takes none)."""
    if not ctx.facts.needs_work or not replying(ctx) or not ctx.loaded.value(f"roles.{role}.writes_code"):
        return {}
    found = {}
    for thread_id, comment_id, updated in ctx.facts.needs_work:
        found.setdefault(thread_id, {})[comment_id] = updated
    return found


def check_steps(flow):
    """The nodes of `flow` that run the action `checks`: their results and runs are the checks of the reference."""
    if not isinstance(flow, SchemeFlow):
        return set()
    return {node.id for node in flow.scheme.nodes.values() if node.kind == "action" and (node.do or node.id) == "checks"}


def revision_seen(ctx, data):
    """The revision a role saw its files at: the commit its run ended on (a role that writes code), else the commit of the reference's worktree,
    else the target; None when none is known."""
    if isinstance(data, dict) and data.get("commit"):
        return data["commit"]
    try:
        if ctx.branch and (commit := ctx.git.commit(ctx.branch)):
            return commit
    except (subprocess.CalledProcessError, OSError, ValueError):
        pass
    return targets.ref_of(repository_value(ctx, "remote"), ctx.facts.target, ctx.source()[0]) if ctx.facts.target else None


def enter_noticed(ctx, data):
    """`(new, not_entered, restated)` of the items `data["noticed"]` of any role's result holds (`{location, seen, why}`): each is entered once as a finding;
    a retry finds its journal there. An item that restates a test that failed in the checks of the role's own reference is not entered."""
    if not isinstance(data, dict) or not data.get("noticed"):
        return [], [], []
    steps = check_steps(ctx.flow)
    failed = findings_module.failed_tests(ctx.entries, lambda handle: command_check(ctx).output(handle), repository_value(ctx, "checks.failures_from"), steps) if steps else []
    return findings_module.enter_all(ctx.engine, data["noticed"], task=ctx.task.number if ctx.task is not None else ctx.facts.origin,
                                     seen_at=revision_seen(ctx, data), failed=failed, workflow=ctx.flow.name)


def record_not_looked_into(ctx, role, refused):
    """Journal 0 records the findings nothing looks into, retrying while its lock is busy."""
    from . import inbox         # the inbox imports this module
    while True:
        try:
            findings_module.record_not_entered(ctx.engine, refused, role, ctx.ref.text())
            return
        except inbox.AnswerError:
            continue


def enter_remainder(ctx, role, data):
    """The `remainder` text of a role's result (work left over, outside the task) is entered once as a reference of the workflow that works on remainders;
    with none enabled, or the entry refused, the journal holds one note and the answer goes on."""
    text = data.get("remainder") if isinstance(data, dict) else None
    if not (isinstance(text, str) and text.strip()):
        return
    if ctx.task is None:
        ctx.journal.append({"note": f"a remainder of {role} was not entered: the run has no task", "source": "engine"})
        return
    number = ctx.task.number
    try:
        epic, read = ctx.tracker.epic_of(number), True
    except (guard.Forbidden, gate.WriteHeld, gate.WriteRefused):
        raise
    except Exception:       # the record is entered anyway: `add tasks` reads the epic then
        epic, read = None, False
    try:
        remainders.enter(ctx.engine, remainders.Remainder("\n".join(line.strip() for line in text.strip().splitlines()), number, epic, read))
    except ValueError as error:
        ctx.journal.append({"note": f"a remainder of {role} was not entered: {error}", "source": "engine"})


def filed_subject(ctx):
    """The task `ctx` is about as the parser of its repository reads it."""
    return plan_steps.filed_of(ctx.loaded, ctx.engine.repository, ctx.subject.body, ctx.subject.labels)


def planned_step(ctx, step, role):
    """`(problems, given)`: `given` is `(plan, progress)` when the run of `role` about to start at `step` is given the next step of its task's plan,
    else None: it is the worker's own visit (no excursion, no answer) of a node whose workflow routes the result `step`, on a task whose plan has a
    step not done. `problems` says why a plan could not be read."""
    reruns = getattr(ctx.flow, "reruns", None) if step is not None else None
    if role != plan_steps.ROLE or reruns is None or ctx.via or ctx.answers or not isinstance(ctx.subject, ports.Task) or not ctx.branch \
            or not reruns(step, plan_steps.STEP):
        return (), None
    plan, problems, progress = plan_steps.of(ctx.git, filed_subject(ctx), ctx.git.commit(ctx.branch), ctx.entries)
    return problems, (plan, progress) if plan is not None and progress.next is not None else None


def step_of_run(ctx, step, role):
    """`planned_step`'s `(plan, progress)` or None; a plan the engine cannot read is noted once per body."""
    problems, given = planned_step(ctx, step, role)
    if problems:
        body = hashlib.sha256((ctx.subject.body or "").encode()).hexdigest()[:12]
        if not any(entry.get("unread_plan") == body for entry in ctx.entries):
            ctx.journal.append({"note": f"the plan was not read: {'; '.join(problems)}", "unread_plan": body, "source": "engine"})
    return given


def role_run(ctx, step):
    role = ctx.flow.role_of_node(step)
    folder = workspace(ctx)
    remote = remote_head(ctx) if ctx.branch else None
    handle = uuid.uuid4().hex
    snapshot = snapshot_of(ctx, role)
    try:
        env = live_check_env(ctx, role)
        selection = check_selection(ctx, role, folder)
        if selection is not None and (errors := role_check(ctx, role).refusal(ctx, selection)):       # nothing is started
            return Done(role_check(ctx, role).NONE, {"errors": errors}, ctx.facts.head)
        given = step_of_run(ctx, step, role)
        resolved = resolution_part(ctx, step) if "resolution" in ctx.flow.per_of(step) else ""
        prompt = role_prompt(ctx, role, folder, selection, given, resolved)
        if protect_stand_role(ctx, role):
            prompt = stand_actions.mask(ctx, role)(prompt)
    except inputs.TrackerUnavailable as error:
        return Pending(str(error), wait={"waiting_for": "tracker_read"})
    except (inputs.InputUnavailable, guard.Forbidden) as error:      # Forbidden: the words the role must be told cannot be read
        return Pending(str(error))
    except (LiveCheckError, includes.IncludeError) as error:        # nothing is started: the role would run without a part of what it needs
        return Done("failed", {"reason": str(error), "failure": CLIENT})
    if stop := values_wait(ctx, env):
        return stop
    bound = {fact: recorded_value(fact, ctx.facts, ctx.round) for fact in ctx.flow.per_of(step)      # what its result counts for,
             if fact != "head" and not PER[fact].at_end and PER[fact].applies(ctx.facts)}             # however long it runs
    root = ctx.engine.state if ctx.engine.state is not None else state_root()
    provider = ctx.model.partition(":")[0]
    managed = runtimes.managed(ctx.loaded, provider)
    if not managed:
        ctx.endpoint = external_endpoint(ctx, provider)
    if managed:
        with model_choice.locked(root):       # the place is taken where the runs are counted; the model is started outside this lock
            if not runtimes.reserve(ctx.loaded, root, provider, handle, model_use.running(root, provider)):
                return chosen_again(ctx, "model choice changed while preparing; chosen again")
    try:
        if managed and (stop := start_model(ctx, root, provider)):
            return stop
        with model_choice.locked(root):       # the choice and the start it counts are one step: another start waits for this one's entry
            pick = ctx.engine.choose(role, ctx.loaded, ctx.engine.now(), **({"lacks": ctx.lacks} if ctx.lacks else {}),
                                     **({"starting_of": handle} if managed else {}), **task_keyword(ctx, role, step),
                                     demote=demoted(ctx, role))
            if not isinstance(pick, providers.Pick) or pick.model != ctx.model:
                return chosen_again(ctx, "model choice changed while preparing; chosen again")
            ctx.rules, ctx.commits = pick.rules, pick.commits
            entry = {"started": step, "handle": handle, "runs": "agent", "model": ctx.model, "folder": folder, "remote": remote,
                                "effort": ctx.loaded.value(f"roles.{role}.effort"),
                                "tier": providers.tier_of(ctx.loaded, ctx.model),
                                **({"rules": list(ctx.rules)} if ctx.rules else {}),
                                "head": ctx.facts.head, "branch": ctx.branch, "source": "engine", **isolation_mark(ctx),
                                **({"commit": ctx.git.commit(ctx.branch)} if ctx.branch else {}),
                                **untouched_start(ctx, role, folder),
                                **marks(ctx, step),
                                **({"merging": True} if ctx.facts.conflict and ctx.loaded.value(f"roles.{role}.writes_code") and not merging_pushed(ctx) else {}),
                                **({"plan_step": given[1].next.number, "steps": len(given[0].steps), "plan": given[0].key} if given else {}),
                                **({"snapshot": snapshot} if snapshot else {}),
                                **({"check": (stands_of_round(ctx, role) or {}).get("check") if role_check(ctx, role) is checks.CHECKS["walk"] and role in live_check_roles(ctx) and (stands_of_round(ctx, role) or {}).get("check") is not None else role_check(ctx, role).record(selection, lambda text: settings_view.redact_all(text, list(env.values())))} if selection is not None else {}),
                                **({"per": bound} if bound else {}),
                                **({"hooks": ctx.agent.hooks_of(ctx.model)} if hasattr(ctx.agent, "hooks_of") else {})}        # known before the agent exists
            if protect_stand_role(ctx, role):
                hide = stand_actions.mask(ctx, role)
                identifiers = [identifier for thread, comments in snapshot.items() for identifier in (thread, *comments)]
                identity = {key: value for key, value in entry.items() if key != 'source'}
                if hide(identity) != identity or any(hide(identifier) != identifier for identifier in identifiers):
                    return Pending(hide('Sensitive configuration collision'))
                entry = stand_actions.mask_record(hide, entry)
            ctx.journal.append(entry)
            model_rules.commit_holds(root, role, ctx.commits, ctx.engine.now())
        try:
            endpoint = Endpoint(ctx.endpoint["url"], agents.key_file_of(ctx.loaded, provider)) if ctx.endpoint else None
            again = resumes(ctx, step)
            spec = agents.spec_of(ctx.loaded, ctx.engine.repository, role, ctx.model, folder, again[1] if again else prompt, entry["effort"], ctx.tools,
                                  resume=again[0] if again else None, question=answer_check.asked(ctx), endpoint=endpoint)
            ctx.agent.start(spec, handle=handle, **({"env": env} if env else {}), **isolated(ctx))
        except AgentError as error:
            return Done("failed", {"reason": str(error), "failure": CLIENT})
        return Pending(f"agent {handle} on {ctx.model}", started=True)
    finally:
        if managed:
            runtimes.release_slot(root, provider, handle)


def chosen_again(ctx, note):
    """The wait of a start to be chosen again: nothing outside ends it, so it is due `daemon.poll_interval` from now, however rarely the
    repository is polled."""
    return Pending(note, retry_at=seconds(ctx.engine.now()) + ctx.loaded.value("daemon.poll_interval"))


def start_model(ctx, root, provider):
    """Bring up the model server of a managed `provider` (outside every lock but the runtime's own): None when it is ready (`ctx.endpoint` set),
    else the `Pending` of a failed start, which also closes the provider for `retry_after` (its verdict reads the `attempt`). A start that
    did work is a `runtime` entry of the journal."""
    now = ctx.engine.now()
    was_ready = runtimes.read(root, provider)["state"] == "ready"
    found = runtimes.of(ctx.loaded, provider).ensure(ctx.loaded, provider, root, now + timedelta(seconds=ctx.loaded.provider_value(provider, "start_timeout")))
    if isinstance(found, runtimes.Failed):
        failure = {"at": now.isoformat(), "result": "failed", "reason": found.reason, "seconds": found.seconds}
        runtimes.update(root, provider, lambda state: {**state, "attempt": failure})
        ctx.journal.append({"runtime": "start", "provider": provider, "result": "failed", "reason": found.reason, "seconds": found.seconds, "source": "engine"})
        return chosen_again(ctx, "model start failed; chosen again")
    if not was_ready:
        ctx.journal.append({"runtime": "start", "provider": provider, "result": "ready", "seconds": found.seconds, "source": "engine"})
    ctx.endpoint = {"url": found.url, "model": found.model}
    return None


def external_endpoint(ctx, provider):
    """`ctx.endpoint` of an `external` provider with `endpoint = true`: its own `url` and the model's name (None for any other provider)."""
    if not agents.endpoint_of(ctx.loaded, provider):
        return None
    return {"url": ctx.loaded.value(f"providers.{provider}.url", ""), "model": ctx.model.partition(":")[2]}


def answered(data, snapshot):
    """`data` with the `replies` of threads outside the role's snapshot (and the ones that are no text) dropped, listed in `dropped`."""
    replies = data["replies"]
    kept = {thread_id: text for thread_id, text in replies.items() if thread_id in snapshot and isinstance(text, str)}
    dropped = [thread_id for thread_id in replies if thread_id not in kept]
    return {**data, "replies": kept, **({"dropped": dropped} if dropped else {})}


WITHHELD_REASON = "the live-check values changed before the result was read; the output is withheld"


def scrub_folder(ctx, handle, values):
    """Whether the agent folder of `handle` is scrubbed of the live-check `values` (a dict of name -> value, None when they cannot be
    read: the files are deleted); an agent without `scrub` has nothing to do."""
    scrub = getattr(ctx.agent, "scrub", None)
    return True if scrub is None else bool(scrub(handle, hidden=list(values.values()) if values else None))


def untouched_start(ctx, role, folder):
    """What a role that writes no code finds in its worktree (journalled with its start): the local head and the paths git lists
    outside `.vataga/`, which the role is not blamed for."""
    if ctx.loaded.value(f"roles.{role}.writes_code") or not Path(folder).is_dir():
        return {}
    return {"local": ctx.git.commit(ctx.branch), "dirty": ctx.git.status_outside(folder, STATUS_EXCLUSION)}


def untouched(ctx, info):
    """What a role that writes no code left in its worktree: `({"head", "paths"}, cleaned)`. The untracked, not ignored files it did not find
    are removed first (`cleaned`, journalled); then the head moved, or git lists tracked paths outside `.vataga/` that the role did not find
    (`{}` when it left the worktree as it got it; the folder gone: nothing to check)."""
    folder, found = info["folder"], info.get("dirty", [])
    present = Path(folder).is_dir()
    cleaned = ctx.git.clean(folder, [STATUS_EXCLUSION, *found]) if present else []
    now = ctx.git.commit(ctx.branch)
    paths = [p for p in ctx.git.status_outside(folder, STATUS_EXCLUSION) if p not in found] if present else []
    return ({"head": now, "paths": paths} if now != info["local"] or paths else {}), cleaned


def answering_role(ctx):
    """The role that answers a task's questions before the owner (`questions.answered_by`), None when the owner does."""
    name = ctx.loaded.repository_value(ctx.engine.repository, "questions.answered_by")
    return name if name != vocabulary.OWNER else None


CLIENT = "client"        # the failure kind of a run the engine itself ended `failed`


def engine_state(ctx):
    return Path(ctx.engine.state) if ctx.engine.state is not None else state_root()


def failure_kind(failure):
    """The kind a run's failure names: one the settings know, else `client`."""
    kind = failure.get("kind") if isinstance(failure, dict) else None
    return kind if kind in settings.FAILURE_KINDS and kind != "lost" else CLIENT


def run_again(ctx, step, info, found, data):
    """A run that ended `failed` for a cause the settings say outside the model (`run_failures.<kind>.again`): it is no result. The hold its kind
    asks for is written, and the step is recorded `aborted` with the cause, to run again. None for any other failed run."""
    failure = found.get("failure") if isinstance(found.get("failure"), dict) else {}
    kind = failure_kind(failure)
    if failure.get("stage") == "resume":        # the client would not resume the session: nothing is held, the step starts afresh
        return Aborted(str(failure.get("detail") or kind), cause=kind, handle=info["handle"], stage="resume")
    if not ctx.loaded.value(f"run_failures.{kind}.again"):
        return None
    model = info.get("model") or ""
    began = info.get("at")
    made = holds_module.hold(engine_state(ctx), ctx.loaded, model, {**failure, "kind": kind}, info["handle"], ctx.engine.now(),
                      started=datetime.fromisoformat(began) if began else None)
    key = made.key if made else holds_module.key_of(ctx.loaded, kind, failure.get("scope"), model)
    reason = failure.get("detail") or (data.get("reason") if isinstance(data, dict) else None) or kind
    session = found.get("session")
    return Aborted(str(reason), cause=kind, handle=info["handle"], held=key, until=made.until.isoformat() if made and made.until else None,
                   session=session if isinstance(session, str) and session else None)


def role_recover(ctx, step, started):
    begun = [e for e in started if e.get("handle")]
    if not begun:
        return Aborted("role preparation did not launch", spends=False)
    if stopping_of(ctx.entries):
        return Pending("stopping")          # the owner stopped the round: no result is recorded for an agent being stopped
    info, role = begun[-1], ctx.flow.role_of_node(step)
    if newer_format(ctx.engine, info["handle"]):
        return newer_wait(ctx, info["handle"])
    if releasing_of(ctx.entries, step, entries_module.token_of(info)) is not None:
        return Pending("releasing")         # the owner paused its provider: the daemon ends the run; no result is recorded for it
    state = ctx.agent.poll(info["handle"])
    orphaned = None
    if state not in (UNKNOWN, FINISHED):
        leftover = getattr(ctx.agent, "leftover", None)      # a capture run stays `running` while something of it is left
        orphaned = leftover(info["handle"]) if leftover is not None else None
        if not orphaned:
            return Pending(f"agent {info['handle']} is running")
    if not orphaned and info.get("answers") and owner_answered(ctx, info["answers"], info):
        lost = getattr(ctx.agent, "lost", None)
        why = lost(info["handle"]) if state == FINISHED and lost is not None else None
        if why and isinstance(found := lost_run(ctx, step, info["handle"], why, ctx.agent.stop), Pending):
            return found                    # what is left of it is stopped first
        if why and info.get("folder"):      # the work it left is settled once nothing of it runs
            try:
                values = live_check_env(ctx, role)
            except LiveCheckError:
                values = None
            if not scrub_folder(ctx, info["handle"], values):
                return Pending(f"agent {info['handle']} is being scrubbed")
            settle_lost(ctx, step, role, info)
        return Aborted("stale: the owner answered the question first")
    if state == UNKNOWN:
        return None             # the engine died before the agent was started: nothing runs under this handle
    try:
        values = live_check_env(ctx, role)        # read again on every read of the result, also after a restart
    except LiveCheckError:
        values = None
    lost = getattr(ctx.agent, "lost", None)
    why = orphaned or (lost(info["handle"]) if lost is not None else None)
    if why:     # before the scrub, which waits for every process of the run to end
        found = lost_run(ctx, step, info["handle"], why, ctx.agent.stop)
        if isinstance(found, Aborted):
            if not scrub_folder(ctx, info["handle"], values):
                return Pending(f"agent {info['handle']} is being scrubbed")
            settle_lost(ctx, step, role, info)
        return found
    home = getattr(ctx.agent, "home", None)
    if values is None or (home is not None and not processes.hidden_unchanged(home(info["handle"]), values)):
        if not scrub_folder(ctx, info["handle"], None):
            return Pending(f"agent {info['handle']} is being scrubbed")
        return Done("failed", {"reason": WITHHELD_REASON, "failure": CLIENT}, info.get("head"), entries_module.source_of(role, answering_role(ctx)), None, None, info.get("model"))     # nothing of the output is read
    if values and not scrub_folder(ctx, info["handle"], values):        # the files of the run are redacted before the result is read
        return Pending(f"agent {info['handle']} is being scrubbed")
    try:
        found = ctx.agent.result(info["handle"], hidden=list(values.values())) if values else ctx.agent.result(info["handle"])
    except AgentError as error:
        return Done("failed", {"reason": str(error), "failure": CLIENT}, info.get("head"), entries_module.source_of(role, answering_role(ctx)), None, None, info.get("model"))
    if values and not scrub_folder(ctx, info["handle"], values):        # the raw files and result.json: the result is journalled after
        return Pending(f"agent {info['handle']} is being scrubbed")
    verdict, data, head = found["verdict"], found["data"], info.get("head")
    if verdict != FAILED and verdict != "split" and verdict not in ctx.loaded.value(f"roles.{role}.verdicts", ["done"]):        # `split` is no verdict of the role: a worker may answer it
        verdict, data = FAILED, {"reason": f"the verdict {verdict!r} is not one of the verdicts of {role}"}
        found = {**found, "failure": {"kind": CLIENT}}
    if verdict == FAILED and (again := run_again(ctx, step, info, found, data)):
        return again
    try:        # before anything of the answer is recorded, entered as a finding or written
        places = [] if verdict == FAILED else words_held(ctx, step, info, found["data"], ctx.loaded.value(f"roles.{role}.writes_code"))
    except OSError as error:        # the answer is kept and read again
        return Pending(f"the deny list cannot be read ({error.__class__.__name__}), so the answer is not recorded")
    moved, uncommitted = {}, False
    if verdict != FAILED and handed_over(ctx, role, verdict):
        if held := stop_leftover(ctx, step, info["handle"]):
            return held
        taken = take_work(ctx, step, role, info, data)
        if taken is not None:
            verdict, data = taken
            uncommitted = verdict == NOT_COMMITTED
    if isinstance(data, dict):
        data = {key: value for key, value in data.items() if key != "resolution"}      # the engine's own: what a role writes does not count
    if ctx.loaded.value(f"roles.{role}.writes_code"):       # nothing is pushed: the step `push` publishes what the role committed
        data = {**(data if isinstance(data, dict) else {}), **changed(ctx, info["folder"], info.get("remote"))}
        if merging := open_resolution(ctx):
            data.update(resolution_of(ctx, merging["commit"], data["commit"]))
    elif "local" in info:
        moved, cleaned = untouched(ctx, info)
        if moved:
            verdict, data = "changed", moved
        if cleaned and isinstance(data, dict):
            data = {**data, "cleaned": cleaned}
    if places and moved:        # the change is found once, so it is the result; it holds nothing the role said
        data = moved
    elif places:      # the answer is not recorded, only where its words are
        given = {"places": places, **({"commit": data["commit"]} if "commit" in data else {})}
        if "plan_step" in info:
            given["committed"] = data.get("commit") != info.get("commit") or committed_before(ctx, step)
        if info.get("model"):
            holds_module.cleared(engine_state(ctx), info["model"])
        return Done(FORBIDDEN_WORD, given, head, entries_module.source_of(role, answering_role(ctx)), found.get("session"), found.get("usage"), info.get("model"))
    if "plan_step" in info and verdict == "done":       # the run was given one step: its `done` is the engine's `step`
        if data.get("commit") == info.get("commit") and not committed_before(ctx, step):      # run again for its words only: no new commit
            verdict, data = FAILED, {**data, "reason": "the step made no commit"}
        else:
            verdict, data = plan_steps.STEP, {**data, "plan_step": info["plan_step"], "steps": info["steps"], "plan": info["plan"]}
    if isinstance(info.get("snapshot"), dict) and isinstance(data, dict) and isinstance(data.get("replies"), dict):
        data = answered(data, info["snapshot"])
    if verdict == FAILED:
        data = {**(data if isinstance(data, dict) else {}), "failure": failure_kind(found.get("failure"))}
    elif info.get("model"):
        holds_module.cleared(engine_state(ctx), info["model"])        # a valid result ends the row of holds in a row on its model and provider
    answer = data["said"] if uncommitted else data      # what the role gave: a refusal by the check replaces `data`, and what the role noticed or left over is still entered
    if facts := no_progress_facts(ctx, role, verdict, found["data"], info, data):
        verdict, data = questions.NO_PROGRESS, {"facts": list(facts), "question": found["data"]}
    check = role_check(ctx, role) if "check" in info else None      # a role whose check setting was removed since the start is unchecked
    if check and not moved and not uncommitted and verdict != FAILED and (wrong := check.problems(verdict, data, info["check"])):
        verdict, data = check.INVALID, {"problems": wrong}
    if verdict != FAILED:
        _, refused, restated = enter_noticed(ctx, answer)
        for one in refused:
            ctx.journal.append({"note": f"a finding of {role} was not entered: {one.because}", "source": "engine"})
        if refused:
            record_not_looked_into(ctx, role, refused)
        for _, test in restated:
            ctx.journal.append({"note": f"a finding of {role} was not entered: it restates the failed test {test} of the checks of this task", "source": "engine"})
        enter_remainder(ctx, role, answer)
    return Done(verdict, data, head, entries_module.source_of(role, answering_role(ctx)), found.get("session"), found.get("usage"), info.get("model"))


def committed_before(ctx, step):
    """Whether a run of the planned `step` that was given back for a forbidden word had committed, with nothing since but runs that handed
    over no work."""
    for entry in reversed(ctx.entries):
        if entry.get("step") != step or "result" not in entry:
            continue
        if entry["result"] == FORBIDDEN_WORD and (entry.get("data") or {}).get("committed"):
            return True
        if entry["result"] not in (FORBIDDEN_WORD, NOT_COMMITTED, FAILED):
            return False
    return False


def handed_over(ctx, role, verdict):
    """Whether a run of `role` with `verdict` hands its work over: a role that writes code, a verdict of its `passes`."""
    return bool(ctx.loaded.value(f"roles.{role}.writes_code")) and ctx.branch is not None and verdict in ctx.loaded.value(f"roles.{role}.passes", [])


def stop_leftover(ctx, step, handle):
    """What the run `handle` left running is stopped before its files are looked at: SIGTERM, at the next pass SIGKILL. `Pending`
    while it is being stopped; what cannot be stopped or told apart does not hold the task."""
    stop = getattr(ctx.agent, "stop", None)
    if stop is None:
        return None
    waited = [e for e in ctx.entries if e.get("waiting") == step and e.get("leftover") == handle]
    if stop(handle, bool(waited)) != "signalled":
        return None
    if waited:
        return Pending(f"run {handle} is done: what is left of it is being killed", wait={"leftover": handle, "forced": True}) if not any(e.get("forced") for e in waited) else None
    return Pending(f"run {handle} is done: what is left of it is being stopped", wait={"leftover": handle})


def came_again(ctx, step):
    """Whether a run of `step` ended `not committed` since the last `done` of the role was taken."""
    for entry in reversed(ctx.entries):
        if entry.get("step") != step or "result" not in entry or entry.get("source") == "owner":
            continue
        if entry["result"] == NOT_COMMITTED:
            return True
        if entry["result"] in (plan_steps.STEP, *ctx.loaded.value(f"roles.{ctx.flow.role_of_node(step)}.passes", [])):
            return False
    return False


def take_work(ctx, step, role, info, said):
    """The files a `done` left in no commit. None when there are none. `(NOT_COMMITTED, data)` for the first time, when the scheme has an edge for it,
    the run is no excursion (`via`: a conflict has no way back); else the engine keeps the work itself: `(FAILED, data)` when it cannot, None when it did."""
    folder = info["folder"]
    if not Path(folder).is_dir():
        return None
    paths = ctx.git.status_outside(folder, STATUS_EXCLUSION)
    if not paths and not ctx.git.conflict(ctx.branch):
        return None
    reruns = getattr(ctx.flow, "reruns", None)
    if reruns is not None and reruns(step, NOT_COMMITTED) and not info.get("via") and not came_again(ctx, step):
        return NOT_COMMITTED, {"paths": paths, "said": said}
    reason = keep_left(ctx, step, folder, info["handle"])
    return (FAILED, {"reason": f"the engine could not commit what the run left: {reason}"}) if reason else None


def keep_left(ctx, step, folder, handle):
    """What the run `handle` of `step` left in `folder` kept by the engine: the changes committed on the branch, the new files
    in a local ref, the entry `kept` journalled, and only then those files removed from the folder, so that a daemon that dies in between loses nothing. The reason when it
    could not (journalled too, and the files stay), else None. Nothing is journalled for a run that left nothing."""
    message = ctx.loaded.repository_value(ctx.engine.repository, "kept_message").format(step=step, handle=handle)
    try:
        kept = ctx.git.keep_work(folder, ctx.branch, message, f"refs/vataga/left/{handle}")
    except KeepFailed as error:
        ctx.journal.append({"kept": step, "handle": handle, "failed": error.why, "source": "engine", **marks_token(ctx)})
        return error.why
    if kept is None:
        reason = f"the worktree is not on the branch {ctx.branch}: what the run left is in no commit"
        ctx.journal.append({"kept": step, "handle": handle, "failed": reason, "source": "engine", **marks_token(ctx)})
        return reason
    if kept.commit or kept.left:
        ctx.journal.append({"kept": step, "handle": handle, **({"commit": kept.commit, "paths": kept.paths} if kept.commit else {}),
                            **({"left": list(kept.left), "ref": kept.ref} if kept.left else {}), "source": "engine", **marks_token(ctx)})
    for path in kept.left:      # only now, so that a daemon that dies in between loses nothing
        remove_file(folder, path)
    return None


def settle_lost(ctx, step, role, info):
    """The work a lost run of `step` left, once nothing of it runs any more: a role that writes code has it kept on the task's branch; any other role has what it
    changed discarded, so that it cannot stop `merge base` later, and the journal names how many paths. A git failure of either is journalled and the step goes on over
    the worktree as it is. Nothing for a worktree that is gone."""
    folder = info.get("folder")
    if not folder or not Path(folder).is_dir():
        return
    try:
        if ctx.loaded.value(f"roles.{role}.writes_code"):
            if ctx.branch is not None:
                keep_left(ctx, step, folder, info["handle"])
        elif discarded := ctx.git.discard(folder, info.get("dirty", [])):
            ctx.journal.append({"kept": step, "handle": info["handle"], "discarded": discarded, "source": "engine", **marks_token(ctx)})
    except subprocess.CalledProcessError as error:      # such as an index.lock the lost run left
        ctx.journal.append({"kept": step, "handle": info["handle"], "failed": f"git failed: {(error.stderr or str(error)).strip().split(chr(10) * 2)[0]}",
                            "source": "engine", **marks_token(ctx)})


def remove_file(folder, path):
    """The file `path` of `folder` removed, and the directories it leaves empty (up to `folder`)."""
    root = Path(folder)
    (root / path).unlink(missing_ok=True)
    for parent in Path(path).parents:
        if str(parent) == "." or any((root / parent).iterdir()):
            break
        (root / parent).rmdir()


def no_progress_facts(ctx, role, verdict, asked, info, data):
    """The facts that make the question of a run of `role` no progress, () when it is a question or the run is none to judge:
    a role outside `questions.no_progress_roles`, a verdict that asks nothing, a start that recorded no `commit`."""
    repository = ctx.engine.repository
    if (role not in ctx.loaded.repository_value(repository, "questions.no_progress_roles") or verdict not in ctx.loaded.value(f"roles.{role}.asks", [])
            or "commit" not in info):
        return ()
    progress = questions.Progress(data.get("commit") != info["commit"], tuple(ctx.loaded.repository_value(repository, "questions.continue_ids")))
    return questions.no_progress(asked, progress)


SETUP, STATUS_EXCLUSION = "setup", ".vataga"      # setup step name and worktree status exclusion


def setup_run(ctx, step):
    """The repository's `setup` command, run in the worktree as a process of its own (journalled by its handle before it starts, as the `check` command)."""
    command = repository_value(ctx, "setup")
    folder = workspace(ctx)
    if stop := command_wait(ctx, step, folder):
        return stop
    handle = uuid.uuid4().hex
    ctx.journal.append({"started": step, "handle": handle, "runs": "command", "folder": folder, "head": ctx.facts.head, "branch": ctx.branch,
                        "digest": setup_digest(command), "source": "engine", **isolation_mark(ctx), **marks(ctx, step)})
    command_check(ctx).start(handle, folder, command, **isolated(ctx))
    return Pending(f"command {handle}", started=True)


def setup_recover(ctx, step, started):
    """The run a started entry names: going (waited for; killed after `daemon.setup_timeout`) or ended: exit 0 writes the marker and is `ok`, else `failed` with the tail of its output."""
    begun = [e for e in started if e.get("handle")]
    if not begun:
        return None
    if stopping_of(ctx.entries):
        return Pending("stopping")          # the owner stopped the round: no result is recorded for a run being stopped
    info, runner = begun[-1], command_check(ctx)
    if newer_format(ctx.engine, info["handle"]):
        return newer_wait(ctx, info["handle"])
    state = runner.poll(info["handle"])
    if state == "unknown":
        return None             # the engine died before the process was started: nothing runs under this handle
    timeout = ctx.loaded.value("daemon.setup_timeout")
    if state != "finished":
        if runner.age(info["handle"]) > timeout:
            runner.kill(info["handle"])
        return Pending(f"command {info['handle']} is running")
    found = runner.result(info["handle"])
    if found.get("timeout") and runner.kill(info["handle"]) != "gone":
        return Pending(f"command {info['handle']} is being killed")      # no result while a process of its group runs
    if found.get("lost"):
        return lost_run(ctx, step, info["handle"], found["lost"], runner.stop)
    if found["exit"] == 0:
        marker = adapter_agent.setup_marker_of(state_root(), info["folder"])
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(info.get("digest") or setup_digest(repository_value(ctx, "setup")))
        return Done("ok", head=info.get("head"))
    lines = ctx.loaded.value("daemon.output_tail_lines")
    data = {"tail": "\n".join(found["tail"].splitlines()[-lines:])}
    if found.get("timeout"):
        data["reason"] = f"timeout: the command ran longer than daemon.setup_timeout ({timeout} s) and was killed"
    return Done("failed", data, info.get("head"))


def command_node_of(ctx, step):
    """The `command` node of the scheme that `step` names."""
    found = ctx.flow.scheme.nodes.get(step) if isinstance(ctx.flow, SchemeFlow) else None
    if found is None or found.kind != "command":
        raise ValueError(f"engine: {step!r} is no command node")
    return found


def command_step_run(ctx, step):
    from . import command_node          # it imports this module
    return command_node.run(ctx, command_node_of(ctx, step))


def command_step_recover(ctx, step, started):
    from . import command_node
    return command_node.recover(ctx, command_node_of(ctx, step), started)


def action_run(ctx, step):
    """The node's action: the `run` of its `ACTIONS` entry (`ctx.do`), which reads `ctx.args`."""
    return ACTIONS[ctx.do].run(ctx, step)


def action_recover(ctx, step, started):
    recover = ACTIONS[ctx.do].recover
    return recover(ctx, step, started) if recover else None


KINDS = {
    "command": Kind(command_step_run, command_step_recover),
    "role": Kind(role_run, role_recover, role_ready),
    "action": Kind(action_run, action_recover),
    "ask": Kind(ask_run),
}


@dataclass(frozen=True)
class Action:
    kind: str                   # what it acts on: tracker | git | codehost | command
    run: object                 # (ctx, node) -> Done | Pending | Aborted; reads ctx.args
    recover: object = None      # (ctx, node, started) -> Done | Pending | None
    needs_host: tuple = ()      # the `CodeHost` methods it calls: a workflow listing it cannot be enabled for a host that lacks one
    approved_by: str = ""       # the ask node that approves this write when the workflow lists it (a node's `requires` names another)
    consumes: str = ""          # the result field this action uses from the round's last role entry that has it
    results: frozenset = frozenset()
    gated: bool = False         # the write runs only on the owner's yes or its standing one, whether or not the workflow lists an ask
    standing: str = ""          # the setting that is a standing yes ("" none)
    payload: object = None      # (ctx) -> str: what the write would publish, which the owner's yes is bound to
    refuses_moved: bool = False     # the action itself writes nothing for a yes of another commit
    on_head: bool = False       # the write lands on the PR's head, which its payload does not carry: a `<step>: approval` yes is for one head


def action(kind, run, *results, **more):
    """An entry of `ACTIONS`; `results` are the literals of every `Done` the function (and its helpers) can return."""
    return Action(kind, run, results=frozenset(results), **more)


_MERGE_BEHIND = ("behind", "changed")       # `epic_delivery` stops a delivering step with `changed`
from . import stand_actions

STAND_ACTIONS = ("stands up", "stands down")
ACTIONS = {      # the actions a node's `do` names
    "stands up": action("command", stand_actions.up_run, "ok", "none", "no scenario", "no tool", "failed", recover=stand_actions.up_recover),
    "stands down": action("command", stand_actions.down_run, "ok", "failed", recover=stand_actions.down_recover),
    "set status": action("tracker", run_set_status, "ok"),
    "close task": action("tracker", run_close, "ok"),
    "split task": action("tracker", run_split, "ok", approved_by="worker: split", consumes="tasks", gated=True,
                         standing="cards.confirm", payload=split_payload),
    SETUP: action("command", setup_run, "ok", "failed", recover=setup_recover),
    "members": action("tracker", run_members, "ok", "partial"),
    "add tasks": action("tracker", run_add_tasks, "ok", "partial", "none"),
    "comment": action("tracker", run_comment, "ok"),
    "comment on task": action("tracker", run_comment_task, "ok", "no task"),
    "close finding": action("tracker", run_close_finding, "ok"),
    "branch": action("git", git_branch, "ok", "no target"),
    "pr branch": action("git", git_pr_branch, "ok", "no target"),
    "checkout target": action("git", git_checkout_target, "ok", "no target"),
    REVIEW_CHECKOUT: action("git", git_review_checkout, "ok"),
    "merge base": action("git", git_merge_base, "ok"),
    "push": action("git", git_push, "ok", "changed", "moved", "refused", "content refused", "rewritten", "dropped", "not shown", standing=APPROVALS + "push", approved_by="owner yes on push", payload=commit_payload, refuses_moved=True),
    "push target": action("git", git_push_target, "ok", "changed", "diverged", "moved", "refused", standing=APPROVALS + "push target", approved_by="owner yes on push target",
                          gated=True, payload=target_payload, refuses_moved=True),
    "merge locally": action("git", git_merge_locally, "ok", *_MERGE_BEHIND, "still off", "checkout not updated", recover=git_recover,
                            approved_by="owner yes on merge", gated=True, standing="merge_without_owner", payload=head_payload),
    "epic branch": action("git", git_epic_branch, "ok", "no target"),
    "cleanup": action("git", git_cleanup, "ok", KEPT),
    "rules": action("git", run_rules, "ok", "changed"),
    "step tests": action("command", step_tests_run, "none", "changed", "passed", "failed", recover=step_tests_recover),
    "prove tests": action("command", prove_tests_run, "ok", "unproven", "not run", recover=prove_tests_recover),
    "checks": action("codehost", host_checks, "none", "changed", "passed", "failed", "base moved", recover=command_recover, needs_host=("checks",)),
    "open PR": action("codehost", host_open_pr, "ok", recover=open_pr_recover, needs_host=("open_pr",)),
    "merge": action("codehost", host_merge, "ok", "unchecked", "closed", "refused", *_MERGE_BEHIND, "still off", recover=merge_recover, needs_host=("merge",),
                    approved_by="owner yes on merge", gated=True, standing="merge_without_owner", payload=head_payload),
    "retarget": action("codehost", host_retarget, "ok"),
    "close replaced PR": action("codehost", host_close_replaced_pr, "ok", "none", needs_host=("close_pr",)),
    "post review": action("codehost", host_post_review, "ok", "closed", "stale", recover=post_review_recover, needs_host=("post_review",),
                          standing=APPROVALS + "post review", approved_by="owner yes on review", consumes="draft", payload=draft_payload, on_head=True),
    "reply in threads": action("codehost", host_reply, "ok", "closed", "stale", needs_host=("reply",), standing=APPROVALS + "reply in threads", approved_by="owner yes on reply", consumes="replies",
                               gated=True, payload=replies_payload, on_head=True),
    "resolve threads": action("codehost", host_resolve, "ok", "closed", "stale", needs_host=("resolve",), standing=APPROVALS + "resolve threads", approved_by="owner yes on resolve",
                              consumes="replies", gated=True, payload=replies_payload, on_head=True),
}


def kind_of(ctx, step):
    kind = ctx.flow.node_kind(step)
    if kind is None:
        raise ValueError(f"engine: no step kind for {step!r}")
    return kind


# ---- one step

@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def unfinished(entries):
    """`{(node, token): its started entries}` of the starts begun and neither finished nor aborted, in the order they began (`""` is the main
    token). An entry of the node and the token pops it. The stop of the owner (`{action: stop, aborted: [node, ...]}`) aborts every start of
    each node it lists, whatever its token."""
    begun = {}
    for first, last, _kind in outcomes.pairs(entries):
        if last is None:
            begun.setdefault((entries[first]["started"], entries_module.token_of(entries[first])), []).append(entries[first])
    return begun


def runs_of(entries, step, handle):
    """What the `started` entry of `handle` launched: `agent` or `command` (an entry from before `runs` is an agent unless it is `checks`)."""
    for entry in reversed(entries):
        if entry.get("started") == step and entry.get("handle") == handle:
            return entry.get("runs") or ("command" if step == "checks" else "agent")
    return "command" if step == "checks" else "agent"


STOPPERS = {"agent": lambda engine, handle, force: engine.agent.stop(handle, force),
            "command": lambda engine, handle, force: command_runner(engine).stop(handle, force)}


def open_releases(entries):
    """`[{step, token, handle, model, at}]` of the runs a `releasing` entry lists whose `released` has not followed and whose start is still
    unfinished, in the order listed (C9)."""
    going = {(step, token, entry.get("handle")) for (step, token), started in unfinished(entries).items() for entry in started}
    found = []
    for entry in entries:
        for item in entry["releasing"] if isinstance(entry.get("releasing"), list) else ():
            key = (item.get("step"), item.get("token", ""))
            if (*key, item.get("handle")) in going:
                found.append({**item, "model": entry.get("model"), "at": entry.get("at")})
    return found


def releasing_of(entries, step, token):
    """The open `releasing` item of the run of `step` and `token` (see `open_releases`), else None."""
    return next((item for item in open_releases(entries) if (item["step"], item.get("token", "")) == (step, token)), None)


def release_runs(engine, provider):
    """Write `releasing` for every agent run going on `provider` over this state's journals (C9), one entry per journal and model; the daemon
    ends each run as a Stop does and writes `released`. The references of the journals written, in order."""
    from .inbox import step_lock, AnswerError         # the inbox imports this module
    found = []
    busy = []
    for repository, name in Journal.all(engine.state):
        journal = Journal(repository, name, engine.state)
        while True:
            try:
                with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
                    if journal.unreadable():
                        break
                    entries = journal.read()
                    if stopping_of(entries):
                        break
                    live = entries[last_ended(entries) + 1:]
                    open_ = {(item["step"], item.get("token", ""), item["handle"]) for item in open_releases(live)}
                    by_model = {}
                    for (step, token), started in unfinished(live).items():
                        for info in started:
                            if info.get("handle") and runs_of(live, step, info["handle"]) == "agent" and str(info.get("model", "")).startswith(f"{provider}:") and (step, token, info["handle"]) not in open_:
                                by_model.setdefault(info["model"], []).append({"step": step, "token": token, "handle": info["handle"]})
                    for model, items in by_model.items():
                        journal.append({"releasing": items, "model": model, "reason": "paused by the owner", "source": "owner"})
                    if by_model:
                        found.append(f"{repository}#{name}")
            except AnswerError:
                busy.append(f"{repository}#{name}")
            break
    if busy:
        raise AnswerError(f"Busy journals: {', '.join(busy)}")
    return found


def running_handles(entries):
    """`[{step, handle}]` of every process started and not finished in `entries`: what a `stopping` entry lists."""
    return [{"step": step, "handle": handles[-1]} for (step, _token), started in unfinished(entries).items()
            if (handles := [e["handle"] for e in started if e.get("handle")])]


def stop_handles(engine, entries, stopping, force):
    """`Stopped` of each handle the `stopping` entry lists, by the stopper its `started` entry names."""
    return [STOPPERS[runs_of(entries, item["step"], item["handle"])](engine, item["handle"], force) for item in stopping["stopping"]]


def scrub_stopped(engine, entries, stopping):
    """Whether the agent folders of the handles a stop lists are scrubbed (the live-check values read as the step's role would have them);
    the output of a command node's run is scrubbed here too."""
    from . import command_node          # it imports this module
    scrub = getattr(engine.agent, "scrub", None)
    pinned = pin.pin_of(entries)
    flow = SchemeFlow(pin.pinned_scheme(pinned.get("name", ""), pinned), settings.SettingsLive(engine.loaded, engine.repository), True) if pinned else engine.workflow
    found = True
    for item in stopping["stopping"]:
        if runs_of(entries, item["step"], item["handle"]) != "agent":
            state = getattr(command_runner(engine), "state", None)
            if state is not None:
                command_node.scrub_stopped(engine.loaded, state / item["handle"])
            continue
        if scrub is None:
            continue
        renamed = entries_module.renames(entries)
        role = next((entries_module.role_of(e, (), renamed) for e in reversed(entries) if e.get("handle") == item["handle"] and "role" in e),
                    renamed.get(item["step"], item["step"]))
        try:
            values = live_check_env(types.SimpleNamespace(loaded=engine.loaded, engine=engine, flow=flow, round=entries[last_ended(entries) + 1:]), role)
        except LiveCheckError:
            values = None
        found = bool(scrub(item["handle"], hidden=list(values.values()) if values else None)) and found
    return found


def redacted(ctx, role, data):
    """`data` of a step with the live-check values of its role masked: the adapter did it already, this is the journal's own check."""
    if not isinstance(data, dict):
        return data
    try:
        values = [text for text in live_check_env(ctx, role).values() if text]
    except LiveCheckError:
        return data
    return settings_view.redact_all(data, values) if values else data


def stand_action(ctx):
    """Whether the node run now is a stand action whose records pass the stands' mask (`stand_actions.mask`)."""
    return bool(ctx.do in STAND_ACTIONS and ctx.args["role"] in live_check_roles(ctx)
                and surfaces.configured(ctx.loaded, ctx.engine.repository))


def record(ctx, step, done):
    masked = stand_action(ctx)
    head = done.head if done.head is not None else ctx.fresh_head()
    entry = {"step": step, "result": done.result, "head": head, "source": done.source}
    if done.commit is not None:
        entry["commit"] = done.commit
    journal = ctx.journal.read()
    begun = unfinished(journal).get((step, getattr(ctx, "token", "")), ())
    if not begun and isinstance(ctx.flow, SchemeFlow) and ctx.flow.role_of_node(step):
        begun = [marks(ctx, step)]      # a role that ended before its launch has no start: the result says what the start would have
    last = next((e for e in reversed(begun) if "target" not in e), {})      # a merge's own entries (with `target`) say `via` of another thing
    entry.update({key: last[key] for key in ("role", "via", "answers") if key in last})
    if any(e.get("uncounted") for e in begun):      # a kind's own start entry (a command's process) need not repeat the mark of the step's
        entry["uncounted"] = True
    if "role" in entry:         # started before a migration renamed the role
        entry["role"] = entries_module.role_of(entry, (), entries_module.renames(journal))
    if token := getattr(ctx, "token", ""):
        entry["token"] = token
    bound = {fact: value for started in begun for fact, value in started.get("per", {}).items()}
    if per := {**ctx.per(head), **bound}:        # what a role was started with, read from the journal: it survives a restart
        entry["per"] = per
    if done.data:
        entry["data"] = done.data if masked else redacted(ctx, entry.get("role", step), done.data)
    if done.session:
        entry["session"] = done.session
    if done.usage:
        entry["usage"] = done.usage
    if done.model:
        entry["model"] = done.model
    if done.result == FAILED:
        entry.update(marks_engine(ctx))
    if masked:
        entry = stand_actions.mask_record(stand_actions.mask(ctx, ctx.args["role"]), entry)
    if last.get("runs") == "agent" and (provider := str(last.get("model", "")).partition(":")[0]) and runtimes.managed(ctx.loaded, provider):
        try:        # before the append: once the entry closes the run, the idle clock already counts from now
            runtimes.touch(ctx.engine.state if ctx.engine.state is not None else state_root(), provider)
        except OSError:
            pass        # a clock not written only unloads the model a little early; the result must still be journaled
    ctx.journal.append(entry)
    record_answer(ctx, entry, last)
    return Outcome(Step(step), done.result, done.note)


def record_answer(ctx, entry, started):
    """The answering role's `answer` to an ask, naming one of its options, is the ask's own result, with the role's name as its source. It
    counts for the head and the `per` values the role was `started` at."""
    asker = entry.get("answers")
    node = ctx.flow.scheme.nodes.get(asker) if asker and isinstance(ctx.flow, SchemeFlow) else None
    data = entry.get("data")
    option = data.get("option") if isinstance(data, dict) else None
    if node is None or node.kind != "ask" or entry["result"] not in ctx.loaded.value(f"roles.{entry.get('role')}.answers", []) or option not in node.options:
        return
    ctx.journal.append({"step": asker, "result": option, "head": started.get("head", entry["head"]), "source": entry["role"],
                        **{key: started[key] for key in ("per",) if key in started},
                        **({"token": entry["token"]} if "token" in entry else {})})


def settle(ctx, step, found):
    """The outcome of a step's `Done`, `Pending` or `Aborted`, journalled."""
    if isinstance(found, Done):
        if stand_action(ctx):
            hide = stand_actions.mask(ctx, ctx.args["role"])
            try:
                stand_actions.validate_words(ctx, step, hide)
            except LiveCheckError as error:
                return Outcome(Wait(hide("configuration")), None, hide(str(error)))
        return record(ctx, step, found)
    if isinstance(found, Aborted):
        loss = {"lost": found.lost} if found.lost else {}
        ctx.journal.append({"aborted": step, **({"cause": found.cause} if found.cause else {}), **loss,
                            **({"handle": found.handle} if found.handle else {}), **({"held": found.held, "until": found.until} if found.held else {}),
                            **({"session": found.session} if found.session else {}), **({"stage": found.stage} if found.stage else {}),
                            "reason": found.reason, "source": "engine", **({} if found.spends else {"spends": False}),
                            **({"conflict": True} if found.conflict else {}), **marks_engine(ctx), **marks_token(ctx)})
        return Outcome(Step(step), None, found.reason)
    if found.started:
        return Outcome(Step(step), "started", found.note)
    journal_waiting(ctx, step, found.note, found.wait)
    return Outcome(Wait(step), None, found.note, retry=found.retry, retry_at=found.retry_at)


def active_wait(entries, step, token):
    """The index of the wait of `(step, token)` in force, None when there is none: the current round is read backwards to the first wait
    or progress of that pair. A handleless start is no progress; the owner's stop ends every wait."""
    for index in range(len(entries) - 1, last_ended(entries), -1):
        item = entries[index]
        if item.get("action") == "stop" or "stopping" in item:
            return None
        if entries_module.token_of(item) != token:
            continue
        if item.get("waiting") == step:
            return index
        if item.get("step") == step or item.get("aborted") == step or (item.get("started") == step and item.get("handle")):
            return None
    return None


def waits_in_force(entries, what):
    """`[(index, entry)]` of the waits for `what` (`waiting_for`) in force, of every step and branch."""
    pairs = {(entry["waiting"], entries_module.token_of(entry)) for entry in entries if "waiting" in entry}
    found = sorted(index for step, token in pairs if (index := active_wait(entries, step, token)) is not None)
    return [(index, entries[index]) for index in found if entries[index].get("waiting_for") == what]


def tracker_waits(entries):
    """The waits for the tracker in force: each begins a period of its own."""
    return waits_in_force(entries, "tracker_read")


def reason_waits(entries):
    """`{token: (index, entry)}` of the waits that say why they hold (`keep_reason_waits`) and that the journal does not show as left."""
    found = {}
    for index, item in enumerate(entries):
        if item.get("action") == "stop" or "stopping" in item or "ended" in item:
            found.clear()
        elif "reasons" in item:
            found[entries_module.token_of(item)] = (index, item)
        elif item.get("gone") or "step" in item or "asked" in item or "aborted" in item or ("started" in item and item.get("handle")):
            found.pop(entries_module.token_of(item), None)
    return found


def keep_reason_waits(ctx, decisions):
    """The waiting entry of each branch that stands at a wait with reasons, once per change of them, and the end of one a branch has left."""
    if not isinstance(ctx.flow, SchemeFlow):
        return
    standing = reason_waits(ctx.journal.read())
    wanted = {}
    for decision in decisions:
        if isinstance(decision, Wait) and (said := ctx.flow.reasons_of(decision.step, ctx.facts)) is not None:
            text, reasons, notice_too = said
            wanted[decision.token] = {"waiting": decision.step, "reason": text, "reasons": reasons, **({"inbox": True} if notice_too else {}),
                                      "source": "engine", **({"token": decision.token} if decision.token else {})}
    for token, (_, entry) in standing.items():
        if token not in wanted:
            ctx.journal.append({"waiting": entry["waiting"], "gone": True, "source": "engine", **({"token": token} if token else {})})
    for token, entry in wanted.items():
        last = standing.get(token)
        if last is None or any(last[1].get(key) != entry.get(key) for key in ("waiting", "reason", "reasons", "inbox")):
            ctx.journal.append(entry)


def journal_waiting(ctx, step, note, wait={}):
    """A step held back with a `note` (a wait for a model, a busy lock) is journalled once per change of the note."""
    hide = stand_actions.mask(ctx, ctx.args["role"]) if stand_action(ctx) else lambda value: value
    entry = stand_actions.mask_record(hide, {"waiting": step, **wait, "reason": note, "source": "engine", **marks_token(ctx)})
    entries = ctx.journal.read()
    found = active_wait(entries, step, getattr(ctx, "token", ""))
    last = None if found is None else entries[found]
    if note and (last is None or any(last.get(key) != entry[key] for key in ("reason", *wait))):
        ctx.journal.append(entry)


def refuse(ctx, step, error):
    """A write was refused for a forbidden word (guard.py): nothing was written; the step is recorded aborted and the owner asked."""
    ctx.journal.append({"aborted": step, "reason": str(error), "source": "engine", **marks_engine(ctx), **marks_token(ctx)})
    ctx.journal.append({"asked": f"{step}: {guard.ASK}", "options": {}, "head": ctx.facts.head, "reason": str(error),
                        "source": guard.SOURCE, **marks_token(ctx)})
    return Outcome(Step(step), None, str(error))


def action_of(flow, node):
    """`(do, args)` when `node` is run by the registry `ACTIONS`: an action node of a scheme, or its `on_end` (no node: no args); else None."""
    if not isinstance(flow, SchemeFlow):
        return None
    found = flow.scheme.nodes.get(node)
    if found is None:
        return (node, {}) if node == flow.on_end() and node in ACTIONS else None
    return (found.do or found.id, found.args) if found.kind == "action" else None


def executor(ctx, node):
    """The `Kind` that runs and recovers `node`, None when there is no such node; `ctx.do` and `ctx.args` are set for it."""
    ctx.do, ctx.args = node, {}
    if found := action_of(ctx.flow, node):
        ctx.do, ctx.args = found
        return KINDS["action"]
    kind = ctx.flow.node_kind(node)
    return KINDS[kind] if kind else None


def only_waited(entries, start):
    """Whether `start` is the journal's last start again, with only waits and notices after it. Such a retry is not journalled: a new start
    would hide the open notice of the wait (`inbox.open_notice`), which `note_once` does not write twice."""
    last = next((e for e in reversed(entries) if not {"waiting", "notice", "pushed"} & e.keys()), {})
    return {key: value for key, value in last.items() if key != "at"} == start


WAITING_STARTS = ("stands up", "rules", "checks", "push", "step tests", "prove tests")      # actions that may wait on a read and are tried again: a retry of the same start is not journalled again


def run_step(ctx, step):
    kind = executor(ctx, step)
    if kind is None:
        raise ValueError(f"engine: no step kind for {step!r}")
    if kind.ready and (stop := kind.ready(ctx, step)):
        if isinstance(stop, Done):          # the step ends without a start: every model refused the request
            return settle(ctx, step, stop)
        journal_waiting(ctx, step, stop.note, stop.wait)
        if ctx.answers and asks_owner(stop):         # the answering role cannot start: the owner is asked too, whoever answers first
            if ctx.flow.node_kind(ctx.answers) == "ask":
                ask_run(ctx, ctx.answers)
            else:
                question(ctx, ctx.answers, {}, **shown(ctx, ctx.answers))
        return Outcome(Wait(step), None, stop.note, retry=stop.retry)
    try:
        return perform_step(ctx, step, kind)
    except RateLimited as busy:     # a request was refused: the wait is journalled as any other, and the step is tried again when the source takes requests
        journal_waiting(ctx, step, busy_text(busy.source, busy.until))
        raise
    except Exception as error:      # a role has no start yet while it is prepared: the error itself says what raised it
        error.failed_step = (step, getattr(ctx, "token", ""))
        raise


def perform_step(ctx, step, kind):
    masked = stand_action(ctx)
    role = ctx.flow.role_of_node(step) if kind is KINDS['role'] else None
    role_hide = stand_actions.mask(ctx, role) if role and protect_stand_role(ctx, role) else None
    hide = stand_actions.mask(ctx, ctx.args["role"]) if masked else lambda value: value
    try:
        if masked:
            stand_actions.validate_words(ctx, step, hide)
        entry = {"started": step, "head": ctx.facts.head, "branch": ctx.branch, "source": "engine", **marks(ctx, step)}
        if role_hide:
            identity = {key: value for key, value in entry.items() if key != 'source'}
            if role_hide(identity) != identity:
                return Outcome(Wait(role_hide('configuration')), None, role_hide('Sensitive configuration collision'))
            entry = stand_actions.mask_record(role_hide, entry)
        entry = stand_actions.mask_record(hide, entry)
        # the outer role step must not record a start before preparation. The detailed
        # start that role_run writes after preparing the prompt is the role's only start; a role
        # whose preparation waits leaves no start behind, so a failed read cannot loop on it.
        if kind is not KINDS['role'] and not (ctx.do in WAITING_STARTS and only_waited(ctx.journal.read(), entry)):
            ctx.journal.append(entry)
        found = kind.run(ctx, step)
    except LiveCheckError as error:
        if not masked:
            raise
        return Outcome(Wait(hide("configuration")), None, hide(str(error)))
    except guard.Forbidden as error:
        return refuse(ctx, step, error)
    return settle(ctx, step, found)


@dataclass(frozen=True)
class Recovery:
    settled: Outcome | None = None      # the outcome of the first unfinished start the facts settled (recorded), else None
    pending: Pending | None = None      # an agent that still runs was noted and skipped
    running: tuple = ()                 # the `(node, token)` of those, oldest first (`pending` is the first's); None is run again


def recover(ctx):
    """Look at every `(node, token)` found started and not finished. A `Pending` (its agent still runs) is noted and skipped; the first start
    the facts settle (`Done`, `Aborted`) is recorded and returned in `settled`."""
    if stopping_of(ctx.entries):
        return Recovery(Outcome(Wait("stopping"), None, "the owner stopped the task: its processes are being stopped"))
    pending, running = None, []
    for (node, token), started in unfinished(ctx.entries).items():
        ctx.token = token
        kind = executor(ctx, node)
        try:
            found = kind.recover(ctx, node, started) if kind and kind.recover else None
        except guard.Forbidden as error:
            return Recovery(refuse(ctx, node, error), pending, tuple(running))
        except processes.LeftoverUnknown as error:
            error.start = (node, token)         # the daemon charges it to this step, not to the last one begun
            raise
        except LiveCheckError as error:
            if ctx.do not in STAND_ACTIONS:
                raise
            hide = stand_actions.mask(ctx, ctx.args["role"])
            found = Pending(hide(str(error)))
            return Recovery(None, found, tuple([*running, (hide("configuration"), token)]))
        if isinstance(found, Pending):
            journal_waiting(ctx, node, found.note, found.wait)
            pending = pending or found
            running.append((node, token))
        elif found is not None:
            return Recovery(settle(ctx, node, found), pending, tuple(running))
    ctx.token = ""
    return Recovery(None, pending, tuple(running))


def read(engine, ref, entries=None):
    """The facts of reference `ref` now, read as the registry entry its workflow works on says (`entries`: its journal, when it has been read)."""
    works = works_on_of(engine, ref)
    facts = replace(works.facts(engine, ref, entries or []), engine_commit=engine.commit, now=engine.now().isoformat())
    flow = workflow_of(engine, ref)
    used = flow.reads("no_setup")
    if used and setup_command(engine):
        facts = replace(facts, no_setup=False, setup_mark=setup_mark(engine, works, facts))
    if engine.noted is not None:
        engine.noted(engine, ref, facts)
    return facts


def error_place(error):
    """`<type>:<module>.<function>` of where the engine met `error`: its innermost frame outside the adapters (else every failed git command
    would be one place), else its innermost one; "" when no frame is the engine's."""
    root = str(Path(__file__).resolve().parents[1])
    frames = [(Path(f.f_code.co_filename), f.f_code.co_name) for f, _ in traceback.walk_tb(error.__traceback__)
              if f.f_code.co_filename.startswith(root)]
    own = [frame for frame in frames if "adapters" not in frame[0].parts] or frames
    return f"{type(error).__name__}:{own[-1][0].stem}.{own[-1][1]}" if own else ""


def raised_at(engine, error):
    """`file:line` (from the root of the code) of the innermost line of the engine that raised `error`, the files of `repairs.helpers` passed
    over; None when no other line of it is in the traceback."""
    root = Path(__file__).resolve().parents[2]
    package = str(root / "vataga")
    frames = [(Path(f.f_code.co_filename).relative_to(root).as_posix(), line) for f, line in traceback.walk_tb(error.__traceback__)
              if f.f_code.co_filename.startswith(package)]
    return repairs.raised_at(frames, engine.loaded.value("repairs.helpers", []))


def place_fields(engine, error):
    """What an `error` entry says of where `error` was raised: its `place` (`error_place`) and `raised_at`."""
    return {**({"place": place} if (place := error_place(error)) else {}), **({"raised_at": line} if (line := raised_at(engine, error)) else {})}


def counts_unread(error):
    """Whether a read of the facts that raised `error` is a failure of the task (`failures.counts_unread`)."""
    from . import machine_check      # it imports modules that import this one
    found = service_error(error)
    return failures.counts_unread(found and found.reason, getattr(error, "rate_limited_until", None), machine_check.token_cause(error))


def first_entry(ref):
    """The entry the journal of `ref` begins with: the workflow that began it."""
    return {"workflow": ref.workflow, "source": "engine"}


def record_unread(engine, ref, journal, error):
    """The entry of a read of the facts that failed; none in a replica, whose machine writes its own."""
    if isinstance(journal, ReadOnly):
        return
    journal.first = journal.first or first_entry(ref)      # the read may fail before anything began the journal
    journal.append({"error": failures.FACTS, "reason": repr(error), "source": "engine", **({"engine": engine.commit} if engine.commit else {}),
                    **place_fields(engine, error)})


def read_counted(engine, ref, journal, entries, cached=False):
    """`read`, with what the count of failed reads needs in the journal: a failure of the read is recorded, and so is the first read that
    works after one. `cached`: the step reads more after the facts, from a cache; its caller records that once the step is past its reads.
    The error of a failed read is raised."""
    try:
        facts = read(engine, ref, entries)
    except (gate.WriteHeld, gate.WriteRefused):
        raise
    except Exception as error:
        if counts_unread(error):
            record_unread(engine, ref, journal, error)
        raise
    if not cached:
        record_read(journal, entries)
    return facts


def record_read(journal, entries):
    """The entry of the first read that works after failed ones (`entries`: the journal before it): it ends their count."""
    if failures.unread(entries) and not isinstance(journal, ReadOnly):
        journal.append({"read": failures.FACTS, "source": "engine"})


def retries_of(engine, ref, entries):
    """Whether a `failed` result of a step of `ref` is a failure: its node is tagged `retries` in the scheme of the round of `entries`."""
    flow = round_flow(engine, ref, entries)
    return lambda step: "retries" in flow.tags(step)


def round_flow(engine, ref, entries):
    """The `Flow` of the round of `entries`: on its pin, as the facts of the conditions read it; no question is written here."""
    flow = workflow_of(engine, ref)
    found = pin.pin_of(entries)
    if engine.workflow is None and isinstance(flow, SchemeFlow) and found is not None and pin.refusal(found) is None:
        flow = SchemeFlow(pin.pinned_scheme(ref.workflow, found), flow.live, True)
    return flow


def waits_out_failures(engine, ref, entries):
    """Whether the scheme of the round says what a failing step leads to: the daemon and the core then ask no `gave up`."""
    flow = round_flow(engine, ref, entries)
    return isinstance(flow, SchemeFlow) and interpret.waits_out_failures(flow.scheme)


def step_waited_for(engine, ref, entries):
    """The step whose wait for repair still stands in `entries`, else None."""
    found = failures.waiting(entries, retries_of(engine, ref, entries))
    return found["repair"] if found else None


def a_run_goes_on(engine, entries):
    """Whether a process started for the reference still runs."""
    return any((command_runner(engine) if runs_of(entries, item["step"], item["handle"]) == "command" else engine.agent)
               .poll(item["handle"]) == RUNNING for item in running_handles(entries))


def journal_alone(engine):
    """The facts an interrupt decided from the journal alone reads."""
    return Facts(None, None, "", None, "", False, engine_commit=engine.commit, now=engine.now().isoformat())


def held_node(engine, entries, flow):
    """The wait the journal alone holds the task at (`interpret.held_by_journal`), else None: the facts of the task are not read."""
    return interpret.held_by_journal(flow.scheme, journal_alone(engine), entries, flow.live)


def ask_unread(engine, journal, entries, flow):
    """The `Outcome` of a task asked about while its facts cannot be read, where the failure interrupt leads to an ask; else None. The question
    is written from the journal alone and no answering role is started with it. Once a read failed after it, it is the owner's and nothing is
    read until they answer."""
    if not failures.unread(entries):
        return None
    standing = interpret.standing_question(flow.scheme, entries)
    if standing is not None:
        if not standing[1]:
            return None
        name = standing[0]["asked"]
    else:
        name = interpret.asked_by_journal(flow.scheme, journal_alone(engine), entries, flow.live)
        if name is None or a_run_goes_on(engine, entries):
            return None
        node = flow.scheme.nodes[name]
        journal.append({"asked": name, "options": list(node.options), "text": node.text, "recommended": node.recommended, "holds": True,
                        "source": "engine"})
    return Outcome(Ask(name, dict.fromkeys(flow.scheme.nodes[name].options, "")), None, "waiting for the owner", tokens=0, retry=False,
                   own_failure=True)


def held_for_repair(engine, journal, entries, flow):
    """The `Outcome` of a task an interrupt holds because of its failures, decided before the facts of the task are read and before a
    started step is recovered; None when nothing holds it or a run of it still goes on. The branch is given back, as at any holding wait."""
    now = engine.now()
    node = held_node(engine, entries, flow)
    if node is None or a_run_goes_on(engine, entries):
        return None
    record_repair(engine, journal, entries, flow)
    taken = next((e for e in reversed(entries) if e.get("run") in (TAKEN, RELEASED)), None)
    if taken and taken["run"] == TAKEN:
        journal.append({"branch": taken["branch"], "run": RELEASED, "source": "engine"})
    due = now.timestamp() + node.recheck if node.recheck else None
    return Outcome(Wait(node.id), None, "a step keeps failing: the task is tried again later", retry_at=due, own_failure=True)


def record_repair(engine, journal, entries, flow):
    """The one entry `repair` of a task that comes to wait for repair: its step, the cause and the key it shares with others."""
    retries = lambda step: "retries" in flow.tags(step)
    found = failures.last(entries, retries)
    if found is None or failures.waiting(entries, retries) is not None:
        return
    entry, step, cause = found
    journal.append({"repair": step, "cause": cause, "key": failures.key(entry, step, cause), **({"engine": engine.commit} if engine.commit else {}),
                    **({"raised_at": entry["raised_at"]} if cause == failures.ERROR and entry.get("raised_at") else {}), "source": "engine"})


def setup_command(engine):
    return engine.loaded.repository_value(engine.repository, "setup") or ""


def setup_digest(command):
    return hashlib.sha256(command.encode()).hexdigest()


def setup_folder(engine, works, facts):
    """The worktree `setup` runs in, else None while there is none: a reference with a `folder` setting has the one its branch is checked out in."""
    if not works.folder:
        return facts.folder
    branch = works.branch(engine, facts)
    return engine.git.worktree_of(branch) if branch else None


def setup_mark(engine, works, facts):
    """The sha256 of the current `setup` command when the worktree's marker holds exactly that, else "" (no marker, or another command's)."""
    folder = setup_folder(engine, works, facts)
    if folder is None:
        return ""
    marker = adapter_agent.setup_marker_of(state_root(), folder)
    try:
        held = marker.read_text()
    except OSError:
        return ""
    return held if held == setup_digest(setup_command(engine)) else ""


def wait_for_chat(engine, ref):
    """A role is about to start: the owner's messages admitted before it are sent first (with the session the last role recorded).
    The handle of a turn a newer release started when the role must not start (that turn is still open), else None."""
    from . import chat          # chat imports inbox, which imports this module
    if chat.pending(engine, ref):
        chat.flush(engine, ref)
    return next(iter(chat.newer_turns(engine, ref)), None)


# ---- who uses a branch (C9)

def run_entry(entries, branch):
    """The latest `{branch, run}` entry of `entries` for `branch`, else None."""
    return next((e for e in reversed(entries) if e.get("branch") == branch and "run" in e), None)


def holds(entries, branch):
    """Whether the journal `entries` runs on `branch` now: its latest run entry is `taken`, or a step started on it is not finished."""
    latest = run_entry(entries, branch)
    return bool(latest and latest["run"] == TAKEN) or any(
        e.get("branch") == branch for started in unfinished(entries).values() for e in started)


def journals_of(engine):
    """`[(Ref, entries)]` of every reference of the engine's repository that has a journal that can be read (`Journal.unreadable`)."""
    found = []
    for repository, name in Journal.all(engine.state):
        if repository != engine.repository or Journal(repository, name, engine.state).unreadable():
            continue
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:      # a journal of no workflow of the settings
            continue
        if runs_something(engine, ref):
            found.append((ref, Journal(repository, name, engine.state).read()))
    return found


def branch_users(engine, branch):
    """The references of the repository running on `branch` now: from the first step of a round until it ends, except while the
    reference waits on an ask or a fact of its workflow's `waits` (it journals `{branch, run: released}` then)."""
    return [ref for ref, entries in journals_of(engine) if holds(entries, branch)]


def worktree_keepers(engine, branch):
    """The references whose round on `branch` has begun and not ended: they keep its worktree, waiting included."""
    return [ref for ref, entries in journals_of(engine)
            if begun(live := entries[last_ended(entries) + 1:], workflow_of(engine, ref).on_end()) and any(e.get("branch") == branch for e in live)]


@contextmanager
def branch_lock(engine, branch):
    """A mutex over taking `branch` (a file lock, no state): `<state>/locks/<repository>/<branch>.lock`, "/" as "%2F"."""
    root = engine.state if engine.state is not None else state_root()
    path = Path(root) / "locks" / engine.repository / (branch.replace("/", "%2F") + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def merge_lock(engine, target):
    """A mutex over merging into `target`: the read of its head, the up-to-date check, the merge and the check of its result are one span."""
    return branch_lock(engine, f"merge:{target}")


def take_branch(ctx):
    """Take the branch for the step about to start: an `Outcome` waiting on whoever else runs on it, else None with `{branch, run: taken}` journalled."""
    if not ctx.branch:
        return None
    with branch_lock(ctx.engine, ctx.branch):
        others = [ref for ref in branch_users(ctx.engine, ctx.branch) if ref != ctx.ref]
        if others:
            return Outcome(Wait(f"branch busy: {others[0].text()}"), None, f"{ctx.branch} is used by {', '.join(r.text() for r in others)}")
        if not holds(ctx.journal.read(), ctx.branch):
            ctx.journal.append({"branch": ctx.branch, "run": TAKEN, "source": "engine"})
    return None


def release_branch(ctx):
    """Give the branch back (the round waits on the owner or on a fact, or has ended): `{branch, run: released}`, once."""
    latest = run_entry(ctx.journal.read(), ctx.branch) if ctx.branch else None
    if latest and latest["run"] == TAKEN:
        ctx.journal.append({"branch": ctx.branch, "run": RELEASED, "source": "engine"})


def journal_target(engine, ref, journal, entries):
    """The entries of a reference whose workflow has `needs_epic_branch` false, with its `{target}` journalled once at its first step: resolved as a task's is
    (the `base` setting), then kept, so that a newer release branch never moves it. Unresolvable: left to the steps."""
    loaded = engine.loaded
    if not works_on_of(engine, ref).branchless_target or loaded.workflow_value(ref.repository, ref.workflow, "needs_epic_branch", True) \
            or epics.recorded_target(entries) is not None:
        return entries
    try:
        target = targets.of_settings(loaded, engine.repository, ref.workflow, engine.git, engine.host)
    except targets.NoTarget:
        return entries
    journal.append({"target": target, "source": "engine"})
    return journal.read()


def step(engine, ref):
    """One step of reference `ref`; returns an `Outcome`. Behind a cache (`engine.intake`) a step that needs a fact the cache lacks or holds stale
    waits for the source to read it, wherever the read was made."""
    cached = engine.intake is not None
    if cached:
        engine = engine.intake.wrap(engine, ref)
    try:
        return step_of(engine, ref, cached)
    except NeedsFacts as needs:
        return Outcome(Wait(f"{WAITS_FOR_FACTS}: {needs.source}"), None, "", tokens=0, retry=False)
    except RateLimited as busy:     # not a failure: the task is ready again when the source takes requests
        return Outcome(Wait(busy_text(busy.source, busy.until)), None, "", tokens=0, retry=False, retry_at=busy.until)


def step_of(engine, ref, cached):
    journal = Journal(engine.repository, ref.name(), engine.state, first=first_entry(ref))
    with locked(journal.path.with_suffix(".lock")) as free:
        if not free:
            return Outcome(Wait("busy"), None, "another step of this reference is running", tokens=0)     # 0: not counted
        entries = journal.read()
        workflow = flow_of(engine, ref, entries, journal)
        if isinstance(workflow, Outcome):
            return workflow
        if isinstance(workflow, SchemeFlow):        # the pin goes in before the first entry of a round
            journal = PinnedJournal(journal, lambda: workflow.scheme)
        if engine.workflow is None and entries and (why := refs.idle(engine.loaded, engine.repository, ref, entries)):
            return Outcome(Wait(why), None, "nothing is started or stepped on it")
        if isinstance(workflow, SchemeFlow) and (held := held_for_repair(engine, journal, entries, workflow) or ask_unread(engine, journal, entries, workflow)) is not None:
            return held
        entries = journal_target(engine, ref, journal, entries)
        try:
            facts = read_counted(engine, ref, journal, entries, cached)
        except (gate.WriteHeld, gate.WriteRefused):
            raise
        except Exception as error:
            if not counts_unread(error):
                raise
            if isinstance(workflow, SchemeFlow):
                entries = journal.read()
                held = held_for_repair(engine, journal, entries, workflow) or ask_unread(engine, journal, entries, workflow)
                if held is not None:
                    return held
            due = engine.now().timestamp() + engine.loaded.value("daemon.poll_interval")
            return Outcome(Wait("facts cannot be read"), None, f"the facts cannot be read: {error!r}", tokens=0, retry_at=due, own_failure=True)
        read_before, entries = entries, journal.read()
        ctx = Ctx(engine, ref, journal, entries, facts, workflow)
        waits_for_a_read = False
        try:
            return advance(ctx)
        except (NeedsFacts, RateLimited):
            waits_for_a_read = True     # what failed may be what the step still waits for: the count goes on
            raise
        except gate.WriteHeld as error:
            said = f"write held: {error.reason}"
            return Outcome(Wait(said), None, said)      # the note: the daemon retries the step at the next poll, until the open write settles
        except gate.WriteRefused as error:
            said = f"write refused: {error.reason}"
            if not any(e.get("note") == said for e in journal.read()):
                journal.append({"note": said, "source": "engine"})
            moved = error.reason.startswith(ledger.MOVED)     # retried like a held write; another refusal stands
            return Outcome(Wait(said), None, said if moved else "")
        finally:
            if cached and not waits_for_a_read:
                record_read(journal, read_before)


def write_step(node, token, entries):
    """The name of this execution of `node` in the ids of its writes (T11): its visit is the number of results it has on `token`."""
    visit = sum(1 for e in entries if e.get("step") == node and "result" in e and entries_module.token_of(e) == token)
    return f"{node}:{token}:{visit}"


def writing(ctx, step):
    """The write context of `step` of the reference of `ctx`."""
    reference = ctx.ref.text()
    return context.using(reference, context.generation_of(reference), step)


def legacy_homes(engine):
    """The state folders of the runs this machine's engine launches, by kind (what `legacy.sweep` looks a handle up in)."""
    agent = getattr(engine.agent, "state", None) or processes.STATE      # an agent built without a folder runs in the default one
    command = getattr(command_runner(engine), "state", None) or processes.STATE
    return {"agent": agent, "command": command}


def sweep_legacy(engine, ref, entries):
    """Register the unprotected runs of `ref` that hold their repository's writes, and settle those whose processes are gone."""
    return legacy.sweep(engine, ref.text(), entries, legacy_homes(engine))


def settle_legacy(engine):
    """Settle the registered unprotected runs of the repository whose processes are gone (no journal is read)."""
    legacy.settle_open(engine, legacy_homes(engine))


def advance(ctx):
    """The step itself, under the reference's lock: the runs started without isolation are registered before and after it."""
    try:
        sweep_legacy(ctx.engine, ctx.ref, ctx.entries)
    except (OSError, ValueError, ledger.LedgerError):       # an unregistered run is asked again the next time; it must not block the step
        pass
    try:
        return advance_step(ctx)
    finally:
        try:
            sweep_legacy(ctx.engine, ctx.ref, ctx.journal.read())      # a run this step started
        except (OSError, ValueError, ledger.LedgerError):       # the step's own result or error stands; the next tick sweeps again
            pass


def advance_step(ctx):
    """The step itself, under the reference's lock: recover what was started, else decide and do one thing."""
    engine, ref, journal, entries, facts, workflow = ctx.engine, ctx.ref, ctx.journal, ctx.entries, ctx.facts, ctx.flow
    found = recover(ctx)
    if found.settled is not None:       # counted after the record: the caller goes on with the other branches
        after = journal.read()
        if (stopped := stop_at_end(ctx, after, workflow.decisions(read(engine, ref, after), after))) is not None:
            return stopped      # the recorded result led a branch to an end while another branch's agent runs
        return replace(found.settled, tokens=len(workflow.active_tokens(facts, after)))
    busy_tokens = {token for _node, token in found.running}      # a token with a running agent is one branch: it goes on when the agent ends
    if "" in busy_tokens:       # no fork: nothing is decided, written or ended under the live agent
        return Outcome(Wait(found.running[0][0]), None, found.pending.note)
    if ctx.works.before:
        with writing(ctx, f"before::{uuid.uuid4().hex}"):        # no node, so no visit to count: every attempt names its write on its own, but one whose outcome is unknown holds the next
            refused = ctx.works.before(ctx)
        if refused is not None:
            return refused
    decisions = workflow.decisions(facts, entries)
    keep_reason_waits(ctx, decisions)
    tokens = len(workflow.active_tokens(facts, entries))
    launchable = [d for d in decisions if isinstance(d, Step) and d.token not in busy_tokens]
    if engine.hold:
        begun_before = unfinished(entries)
        launchable = [d for d in launchable if (d.name, d.token) in begun_before]
    held = None
    while launchable:           # a write the owner has not approved is not started: its question is recorded instead
        ctx.token = launchable[0].token
        if (waits := held_write(ctx, launchable[0].name)) is None:
            break
        held = held or waits
        launchable = launchable[1:]
    for ask in decisions:       # a question of one branch is recorded while another branch launches
        if isinstance(ask, Ask) and launchable:
            ctx.token = ask.token
            idle(ctx, ask, record_only=True)
    ctx.token = ""
    if launchable:
        decision = launchable[0]
        if kind_of(ctx, decision.name) == "role" and (turn := wait_for_chat(engine, ref)) is not None:
            waits = newer_turn_wait(turn)
            return Outcome(Wait(turn), None, waits.note, tokens=tokens)     # before the branch is taken: a wait writes nothing
        if (busy := take_branch(ctx)) is not None:
            return replace(busy, tokens=tokens)
        ctx.via, ctx.token, ctx.answers, ctx.uncounted = decision.via, decision.token, decision.answers, decision.uncounted
        ask_first(ctx, decision.answers)
        keep_given_test(ctx)
        with writing(ctx, write_step(decision.name, decision.token, entries)):
            done = run_step(ctx, decision.name)
        return replace(done, more=len(launchable) > 1, tokens=tokens)
    for decision in decisions:
        if isinstance(decision, End):
            return stop_at_end(ctx, entries, decisions) or ended(ctx, decision)
    outcomes = []
    for decision in decisions:
        if isinstance(decision, (Ask, Wait)):
            ctx.token = decision.token
            outcomes.append(idle(ctx, decision))
    ctx.token = ""
    if held is not None:        # after the other branches' waits: one that passed by itself is the step's progress
        release_branch(ctx)
        return replace(next((o for o in outcomes if o.result is not None), held), tokens=tokens)
    if found.pending is not None:
        return Outcome(Wait(found.running[0][0]), None, found.pending.note, tokens=tokens)
    if outcomes:
        return replace(outcomes[0], tokens=tokens)
    if engine.hold and isinstance(decisions[0], Step):      # a wait with a note: tried again at a later poll
        return Outcome(Wait(decisions[0].name), None, "nothing new starts now", tokens=tokens)
    return Outcome(decisions[0], tokens=tokens)


def keep_given_test(ctx):
    """Before the first step of a task's round, the test its text gives is journalled as `{given_test}`: the round keeps that one,
    whatever the text says later. An answer of the owner is no step of the round: one may come before the first."""
    if ctx.works is not WORKS_ON["task"]:
        return
    entries = ctx.journal.read()
    if any("given_test" in e or e.get("source") != "owner" and (e.get("step") or e.get("started")) not in (None, ctx.flow.on_end())
           for e in entries[last_ended(entries) + 1:]):
        return
    if (found := bug_tests.given(ctx.subject.body)) is None:
        return
    ctx.journal.append({"given_test": found, "source": "engine"})
    ctx.entries = ctx.journal.read()
    ctx.round = ctx.flow.round_of(ctx.facts, ctx.entries)[0]


def ask_first(ctx, asker):
    """The question of an ask a failure leads to is written before the answering role is started for it: a role that gives no answer
    leaves it to the owner, and the failure it holds for is no longer the last one then."""
    if not asker or not isinstance(ctx.flow, SchemeFlow) or asker not in scheme_check.failure_asks(ctx.flow.scheme):
        return
    standing = interpret.standing_question(ctx.flow.scheme, ctx.journal.read())
    if standing is None or standing[0]["asked"] != asker:
        ask_run(ctx, asker)
        ctx.entries = ctx.journal.read()


def stop_at_end(ctx, entries, decisions):
    """An `end` reached in a branch while another branch's agent runs: the same `stopping` entry as the owner's Stop writes (the daemon then
    signals the processes and writes the stop); the `Outcome` of the wait for it, else None."""
    end = next((d for d in decisions if isinstance(d, End)), None)
    if end is None or not (handles := running_handles(entries[last_ended(entries) + 1:])):
        return None
    ctx.journal.append({"stopping": handles, "source": "engine", "reason": end.reason})
    return Outcome(Wait("stopping"), None, f"{end.reason}: the processes of the other branches are being stopped", tokens=1)


def idle(ctx, decision, record_only=False):
    """A decision that launches nothing: the question of an ask is recorded (`record_only`: nothing else), an ask the settings answer is passed, a wait on a
    fact notices and releases the branch; the `Outcome` of it."""
    workflow, facts = ctx.flow, ctx.facts
    if record_only:
        if workflow.node_kind(decision.step) == "ask" and isinstance(workflow, SchemeFlow):
            ask_run(ctx, decision.step, decision.reason)
        else:
            question(ctx, decision.step, decision.options, **shown(ctx, decision.step), **({"shows": decision.reason} if decision.reason else {}))
        return None
    if isinstance(decision, Wait) and ask_stands(ctx.engine.loaded, ctx.engine.repository, workflow, decision.step):
        return pass_owner_yes(ctx, decision.step)
    if isinstance(decision, Wait) and isinstance(workflow, SchemeFlow) and (said := workflow.reasons_of(decision.step, facts)) is not None:
        release_branch(ctx)     # the wait is journalled with its reasons (`keep_reason_waits`): no `notice` entry
        return Outcome(decision, None, said[0])
    if isinstance(decision, Wait) and workflow.waits_on_fact(decision) and not workflow.waiting(decision):      # a holding gate has its row's note instead
        notice(ctx, decision.step)
        release_branch(ctx)
        return Outcome(decision)
    options = decision.options if isinstance(decision, Ask) else {}
    reason = decision.reason if isinstance(decision, Ask) else ""
    if isinstance(workflow, SchemeFlow) and workflow.node_kind(decision.step) == "ask":
        ask_run(ctx, decision.step, reason)
    elif isinstance(decision, Ask) or workflow.node_kind(decision.step) == "ask":
        question(ctx, decision.step, options, **{**shown(ctx, decision.step), **({"shows": reason} if reason else {})})
    if isinstance(decision, Ask) or workflow.node_kind(decision.step) == "ask" or workflow.waiting(decision):
        release_branch(ctx)
    note = "options: " + ", ".join(options) if options else (facts.wait_note if workflow.waiting(decision) else "")
    return Outcome(decision, None, note)


def pass_owner_yes(ctx, step):
    """The setting that answers the ask of `step` (`ask_stands`): the review and the checks are done on this head, so the owner's yes is
    recorded by the setting, for this head only (`per.head` asks for it again on a new one)."""
    return record(ctx, step, Done("yes", head=ctx.facts.head, source="setting", commit=ctx.facts.commit))


def ended(ctx, decision):
    """The reference's round has ended: the engine's own work on it is cleaned up, once per round (nothing to clean when it never worked on it).
    A workflow with `again_when` records what the round worked on (`again`), for the next round to compare."""
    if not ctx.entries:
        return Outcome(decision)
    last = last_ended(ctx.entries)
    on_end = ctx.flow.on_end()
    if ctx.flow.again_when():
        worked = begun(ctx.entries[last + 1:], on_end or None)
    else:
        worked = not any("ended" in e for e in ctx.entries[restart_cut(ctx.entries):])      # the report reads it: once per task (and per restart)
    if worked:
        ctx.journal.append({"ended": decision.reason, "again": again_value(ctx), "source": "engine"})
    release_branch(ctx)
    entries = ctx.journal.read()
    if not on_end or any(e.get("step") == on_end and e.get("result") in ("ok", KEPT) for e in entries[last_ended(entries) + 1:]):
        return Outcome(decision)
    keepers = [ref for ref in worktree_keepers(ctx.engine, ctx.branch) if ref != ctx.ref] if ctx.branch else []
    if keepers:                 # another reference's round still works in this worktree: its cleanup, the last, removes it
        kept = record(ctx, on_end, Done(KEPT, {"kept_for": [r.text() for r in keepers]}))
        return Outcome(decision, kept.result, kept.note)
    with writing(ctx, write_step(on_end, ctx.token, entries)):
        done = run_step(ctx, on_end)
    return Outcome(decision, done.result, done.note)


def again_value(ctx):
    """What the round worked on: the `again_when` fact as recorded on the entry of its last step listed under it, else its value now."""
    fact = ctx.flow.again_when()
    if not fact:
        return None
    first = ctx.flow.per_first(fact)
    entry = next((e for e in reversed(ctx.round) if e.get("step") == (first or None)), None)
    return entry_value(entry, fact) if entry else PER[fact](ctx.facts, ctx.round)


def render(outcome):
    decision, tail = outcome.decision, f" ({outcome.note})" if outcome.note else ""
    if isinstance(decision, Step):
        return f"step {decision.name}: {outcome.result or 'not done'}{tail}"
    if isinstance(decision, Wait):
        return f"wait {decision.step}{tail}"
    if isinstance(decision, Ask):
        return f"ask {decision.step}{tail}"
    return f"end: {decision.reason}"


def writer_for(loaded, repository, state):
    """Who admits the writes of this machine's engine of `repository` (T1): a runner asks its hub, at the generations of its own
    leases; Solo, and a hub that is the writer, use the local ledger; another hub asks the writer."""
    from . import fleet
    from .fleet import hub, remote_writer, writers
    kind = fleet.kind(loaded)
    if kind == "runner":
        link = remote_writer.Link(loaded, state)
        context.fallback_generation_source(link.generation)
        return remote_writer.HubWriter(link)
    if kind == "hub":
        name = settings.machine_name(loaded)
        root = state if state is not None else state_root()
        writer = writers.writer_of(root, loaded, repository, name)
        if writer != name:
            return hub.RelayWriter(root, writer, loaded)
    return gate.LocalWriter(state)


def connect(loaded, repository):
    """The engine of `repository` on its real adapters, all built from the settings."""
    from . import trackers
    from .adapters import git
    from . import agents
    settings.require_handed_over(loaded, repository)
    tracker, host = trackers.connect(loaded, repository)
    engine = Engine(loaded, repository, tracker, host, git.connect(loaded, repository, host), agents.connect(loaded, repository=repository))
    gate.protect(engine, writer_for(loaded, repository, engine.state))     # every outside write; the forbidden-words guard is outside it
    return guard.protect(engine) if loaded.value(f"repositories.{repository}.public", False) else engine
