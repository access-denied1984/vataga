"""The owner's inbox: `engine inbox`, `engine answer <reference> [option] [text] [--words T]`, `engine chat <reference>`.

No second store: an entry is an `asked` entry of a reference's journal (written by run.py) with no step or start of its token recorded after
it; the branches of a fork each have their own, named by its qid.
It shows the task, the question (`asked`: a step, or `<step>: round limit`), the options, the PR and the last output of a
role, read from the journal and the facts.

The options are the keys of the recorded `options` (an ask of the settings' `on`, e.g. `reviewer: round limit`); a question
with none (`owner yes on merge`, a result nothing routes) takes the options of its ask node. An answer is one journal entry the interpreter's replay already understands, then one
`step` runs at once; a task's workflow goes on from there. `chat` opens the session of the task's last role.
"""
import fcntl
import json
import re
import shlex
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from ..questions import application as questions
from ..questions.application import Option, Question
from . import agents, api_json, epics, findings, holds, pin, providers, refs, run, settings
from . import entries as entries_module
from .per import PER
from .rounds import begun, last_ended, stopped_round
from .vocabulary import HELD, OWNER_ACTIONS, REPIN, RESTART, RETRY, STOP
from .journal import NOTICES, Journal, ReadOnly, state_root
from .store import NOT_READ
from .fleet import replica, roots
from .writes import held as held_writes, ledger
from . import problems as problem_store
from .agent import FAILED
from .scheme_flow import SchemeFlow


SEEN = "seen"           # the answer to a notice that lists no options of its own
PROBLEM = "problem"         # the qid of a problem: `problem:<key>@<since>`
RELEASE = "release"         # of the problem of a held provider: its holds are let go


def answer_problem(daemon, qid, option, text=None):
    """`ANSWERERS["problem"]`: `seen` puts the row of the problem in the inbox away until it is a new problem; `release`, of a held
    provider, lets go every hold of its account (`daemon.loaded`)."""
    key, _, since = qid.partition(":")[2].rpartition("@")
    since = datetime.fromisoformat(since)
    if option == SEEN:
        problem_store.seen(daemon.state, key, since, datetime.now(timezone.utc))
    else:
        _release(daemon, key, since, option)
    daemon.inbox_changed = True


def _release(daemon, key, since, option):
    problem = next((one for one in problem_store.open_problems(daemon.state) if (one.key, one.since) == (key, since)), None)
    if problem is None:
        raise AnswerError("already answered")
    loaded = daemon.loaded if option == RELEASE else None
    if loaded is None or problem.kind == problem_store.SETTINGS or problem.name not in loaded.provider_names():
        offered = _problem_item(daemon.state, problem).options
        raise BadOption(f"{option!r} is not an option of the question (options: {', '.join(offered)})", offered)
    account = providers.account_of(loaded, problem.name)
    released = [holds.release(daemon.state, held) for held, provider in holds.providers_held(daemon.state).items()
                if providers.account_of(loaded, provider) == account]
    if not any(released):
        raise AnswerError("already answered")


ANSWERERS = {PROBLEM: answer_problem}      # qid prefix before ":" -> `(daemon, qid, option, text)`: a question no journal holds


class AnswerError(Exception):
    """The owner's answer or chat cannot be done; the message says why."""


class BadOption(AnswerError):
    """The answer is not one of the question's options; `options` are the ones it has."""

    def __init__(self, message, options):
        super().__init__(message)
        self.options = options


class UnknownOption(BadOption):
    """The id the owner gave is no option of the question nor of the engine; `options` are both lists, the role's first."""


@dataclass(frozen=True)
class Custom:
    """An option of an ask that is no question: a button that answers with the engine action `action` and `text` as the owner's own answer."""
    key: str                # "c:<n>", the n-th option of the ask
    label: str
    detail: str
    recommended: bool
    action: str
    text: str


@dataclass(frozen=True)
class Item:
    reference: str              # Ref.text()
    id: str                     # the reference's id; "0" for a notice of the daemon
    title: str
    step: str                   # what is asked: a step, or "<step>: round limit"
    options: list
    pr: str | None
    output: str                 # the last output of a role of the task
    head: str | None
    workflow: str = ""          # the reference's workflow ("" for a notice of the daemon)
    number: int | None = None   # the id as a number for a workflow with no prefix (a task), else None
    author: str = ""            # a mention: who wrote it
    text: str = ""              # a mention: what it says
    url: str = ""               # a mention: where to read it
    question: Question | None = None    # a role's structured question, when its data holds a valid one
    recommended: str | None = None      # the option (a role's option id, or a key of the settings' ask) to show first
    kind: str = "question"              # "question", "merge" (a step of kind `ask` that delivers) or "notice" (a daemon's entry of journal 0)
    reason: str | None = None           # why a role's ask is no question
    custom: tuple = ()                  # the `Custom` options of such an ask
    branch: str = ""                    # the token of the fork's branch that asks; "" for the main token
    qid: str = ""                       # the question's id; "" for a row that asks nothing
    machine: str = ""                   # the machine whose replica holds the journal; "" for this one
    answer_text: bool = False           # a free text alone answers it (a notice of a held write: the evidence of a recheck)


def question_of(loaded, data, asker=""):
    """The `Question` that a role's `ask_owner` data holds (C3), or None when it holds no valid one: the rule of the context `questions`."""
    return questions.question_of(asker, data, loaded)


def _role_ask(loaded, entries, asked):
    """The role's entry behind the open ask `asked` (`{asked: <step>}` with no options of the settings): the latest entry of the step
    before the ask in the round, written by a role with a result nothing passes. None when there is none, or an entry of the step came
    after the ask."""
    if asked is None or asked.get("options"):
        return None
    step = asked["asked"]
    at = next((i for i in range(len(entries) - 1, -1, -1) if entries[i] is asked or entries[i] == asked), None)
    if at is None or any(e.get("step") == step for e in entries[at + 1:]):
        return None
    start = last_ended(entries) + 1
    entry = next((e for e in reversed(entries[start:at]) if e.get("step") == step), None)
    if entry is None or not entries_module.is_role_source(entry) or entry.get("result") in (FAILED, *loaded.value(f"roles.{entries_module.role_of(entry, loaded.names('roles'), entries_module.renames(entries))}.passes", [])):
        return None
    return entry


def asked_question(loaded, entries, asked):
    """The structured question behind the open ask `asked` (see `_role_ask`), or None."""
    entry = _role_ask(loaded, entries, asked)
    return None if entry is None else question_of(loaded, entry.get("data"), asked["asked"])


def unreadable_of(loaded, entries, asked, options):
    """`(reason, custom)` of a role's ask that is no question: why, and a `Custom` button per option it names, when the question's
    `options` have the setting `inbox.custom_option_action`. `(None, ())` for a question, and for an ask no role wrote."""
    entry = _role_ask(loaded, entries, asked)
    if entry is None:
        return None, ()
    problems = questions.check_question(entry.get("data"), loaded)
    if not problems:
        return None, ()
    reason = "; ".join(problems)
    action, longest = loaded.value("inbox.custom_option_action"), loaded.value("inbox.label_max")
    custom = []
    for number, one in enumerate(questions.raw_options(entry.get("data")) or [] if action in options else []):
        ident, label, detail = ("" if one.get(key) is None else str(one[key]).strip() for key in ("id", "label", "detail"))
        if not (shown := label or ident):
            continue
        text = f"{ident}: {label}" if ident and label and ident != label else shown
        shown = shown if len(shown) <= longest else shown[:longest - 1] + "…"
        custom.append(Custom(f"c:{number}", shown, detail, one["recommended"] is True, action, text))
    return reason, tuple(custom)


def workflow_of(engine, ref):
    return run.workflow_of(engine, ref)


def _stops(entry):
    """Whether `entry` is the owner's stop, already while it is `stopping` processes: it closes every question."""
    return entry.get("action") == STOP or "stopping" in entry


def open_ask(entries):
    """The last `asked` entry that no step, start or stop has followed, else None."""
    for index in range(len(entries) - 1, -1, -1):
        if "write" in entries[index] or "stand" in entries[index]:     # a held write's and a stand's notice stand on their own
            continue
        if _stops(entries[index]) or (("step" in entries[index] or "started" in entries[index]) and not entries_module.keeps_question(entries[index])):
            return None
        if "asked" in entries[index]:
            return entries[index]
    return None


def open_ask_of(entries, token="", kind=None):
    """The open ask of one token in a journal of notices (journal 0), else None: what `open_ask` is for the daemon's own notice, with the
    notices of other tokens (a wait for the tracker's, `rules-wait:...`) beside it, neither hiding nor closing the other. A held write's and a stand's notice
    stand on their own, as for `open_ask`. The journals of references keep `open_ask`.
    With `kind`, when `token` has none: the open ask without a token whose `asked` starts with `kind` (an earlier release asked it)."""
    own = [entry for entry in entries if "write" not in entry and "stand" not in entry]
    opened = [entry for _, entry in _open(own)]
    found = next((entry for entry in opened if entries_module.token_of(entry) == token), None)
    if found is None and kind is not None and token:
        found = next((entry for entry in opened if not entries_module.token_of(entry) and entry["asked"].startswith(kind)), None)
    return found


def open_ask_index(entries, token):
    """The index in `entries` of the open ask of `token` in a journal of notices (see `open_ask_of`), else None."""
    at = [index for index, entry in enumerate(entries) if "write" not in entry and "stand" not in entry]
    return next((at[index] for index, entry in _open([entries[index] for index in at]) if entries_module.token_of(entry) == token), None)


def closing_step(ask, source, result, **more):
    """The step that closes `ask` (a notice of journal 0): it carries the token of the ask, none for an ask without one."""
    step = {"step": source, "result": result, **more, "source": source}
    if entries_module.token_of(ask):
        step["token"] = ask["token"]
    return step


def _open(entries):
    """`[(index, entry)]` of the open questions, oldest first: per token the last `asked` entry that no step or start of that token has
    followed. The owner's stop, already while it is `stopping` processes, closes every one; the end of a round closes those of the branches."""
    found = {}
    for index, entry in enumerate(entries):
        if _stops(entry):
            found.clear()
        elif "ended" in entry:
            found = {token: one for token, one in found.items() if not token}
        elif ("step" in entry or "started" in entry) and not entries_module.keeps_question(entry):
            found.pop(entries_module.closing_token(entry), None)
        elif "asked" in entry:
            found[entries_module.token_of(entry)] = (index, entry)
    return sorted(found.values(), key=lambda one: one[0])


def open_asks(entries):
    """Every open question's `asked` entry, oldest first (see `_open`)."""
    return [entry for _, entry in _open(entries)]


def qids_of(ref, entries):
    """`<ref>@<k>` of every open question, `k` the absolute index of its `asked` entry among `entries`."""
    return [f"{ref}@{index}" for index, _ in _open(entries)]


def sole_qid(ref, entries):
    """The qid an answer by reference means, None when nothing is asked; `AnswerError` when several questions are open."""
    found = qids_of(ref, entries)
    if len(found) > 1:
        raise AnswerError(f"several questions are open: {', '.join(found)}")
    return found[0] if found else None


def open_notice(entries):
    """The last `notice` entry (a step waiting on a fact, e.g. a busy checkout) that no step or start has followed, else None. It asks nothing: it
    holds no step, and the next step entry hides it."""
    for entry in reversed(entries):
        if "step" in entry or "started" in entry:
            return None
        if "notice" in entry:
            return entry
        if "asked" in entry:
            return None
    return None


def facts_of(engine, ref, entries, read):
    """`(facts, PR)` of `ref`: read from the host, or with `read(reference)` (its stored `store.Entry`, None when it has none) from what
    the daemon read last: `(None, None)` when that is nothing yet. A closed task has no PR asked for."""
    if read is None:
        facts = run.read(engine, ref, entries)
        return facts, None if facts.closed else run.pr_of(engine, ref, run.works_on_of(engine, ref).branch(engine, facts))
    entry = read(ref.text())
    return (entry.facts, entry.pr) if entry is not None else (None, None)


def notice_item(engine, ref, entries, read=None):
    """The inbox row of a notice: what the reference waits for, no options; None when its task is closed."""
    notice = open_notice(entries)
    if notice is None:
        return None
    if read is None:
        facts = run.read(engine, ref, entries)
    else:
        entry = read(ref.text())
        facts = entry.facts if entry is not None else None
        if facts is None:
            return Item(ref.text(), ref.id, f"{ref.name()} ({NOT_READ})", notice["notice"], [], None, "", notice.get("head"), ref.workflow,
                        api_json.number_of(engine.loaded, ref))
    if facts.closed:
        return None
    return Item(ref.text(), ref.id, facts.title, notice["notice"], [], None, "", notice.get("head"), ref.workflow, api_json.number_of(engine.loaded, ref))


def held(asked):
    """Whether `asked` (an entry, or None) is a question of the daemon or the guard: nothing is stepped until it is answered."""
    return asked is not None and asked.get("source") in HELD


def qid_of(ref, entries):
    """The qid of the latest open question, None when nothing is asked."""
    return next(reversed(qids_of(ref, entries)), None)


def node_of(workflow, asked):
    """The step an owner's action on the question `asked` is written for: a scheme's node by its whole id (`replay.retry_target` finds what
    a limit ask retries), also under a daemon's or guard's `<node>: <why>`."""
    name = asked["asked"]
    about = name.rpartition(": ")[0]
    return about if workflow.node_kind(name) is None and workflow.node_kind(about) is not None else name


def asking_flow(engine, ref, entries):
    """The flow a question was asked by: a scheme's, the round's pinned one (a pin this engine cannot serve: the current one)."""
    workflow = workflow_of(engine, ref)
    if not isinstance(workflow, SchemeFlow):
        return workflow
    pinned = run.flow_of(engine, ref, entries)
    return workflow if isinstance(pinned, run.Outcome) else pinned


def own_options(workflow, asked):
    """What the question itself offers: the recorded ask's options, else the ask node's own."""
    return workflow.own_options(asked["asked"], asked)


def actions_of(engine, workflow, asked, entries=None):
    """The settings' `inbox.actions` that apply to this question (a retry needs a step of the workflow), then `repin` when the journal's
    `entries` are given, the workflow is a scheme's and the settings now hold another structure than the round's pin."""
    wanted = [a for a in engine.loaded.value("inbox.actions", []) if a in OWNER_ACTIONS]
    found = [a for a in wanted if a != RETRY or workflow.retryable(node_of(workflow, asked))]
    if entries is not None and workflow.repinnable() and pin.stale(pin.pin_of(entries), workflow.scheme):
        found.append(REPIN)
    return found


def task_actions(engine, ref, entries):
    """`(differs, actions)` of the task's page: whether the settings hold another structure than the pin, and the owner's actions (asking
    or not: `repin` whenever the pin differs; `retry` only under a question, where its node is known)."""
    workflow = workflow_of(engine, ref)
    differs = bool(workflow.repinnable() and pin.stale(pin.pin_of(entries), workflow.scheme))
    asks = open_asks(entries)
    if asks:
        return differs, actions_of(engine, workflow, asks[0], entries)
    found = [a for a in engine.loaded.value("inbox.actions", []) if a in OWNER_ACTIONS and a != RETRY]
    return differs, found + [REPIN] * differs + [RESTART] * restartable(engine, ref, entries)


def options_of(engine, ref, asked, entries=None):
    """The options of `asked`; `entries` (the journal's, read here when None) decide whether `repin` is offered."""
    workflow = workflow_of(engine, ref)
    entries = journal_of(engine, ref).read() if entries is None else entries
    return list(dict.fromkeys(own_options(workflow, asked) + actions_of(engine, workflow, asked, entries)))


def last_output(engine, entries):
    """What the owner is shown with a question: the output of the last role that answered (a role that carries `replies` before one that
    does not: the reviewer after it must not hide what is about to be posted), then the latest result of each code host step of the round
    (whether the checks ran, what was posted)."""
    roles = engine.loaded.names("roles")
    renamed = entries_module.renames(entries)
    outputs = [e for e in entries[last_ended(entries) + 1:] if "step" in e and entries_module.role_of(e, roles, renamed) in roles]
    chosen = next((e for e in reversed(outputs) if "replies" in (e.get("data") or {})), outputs[-1] if outputs else None)
    lines = []
    if chosen:
        data = f" {json.dumps(chosen['data'], ensure_ascii=False)}" if chosen.get("data") else ""
        lines.append(f"{chosen['step']}: {chosen['result']}{data}")
    if chosen and "replies" in (chosen.get("data") or {}):
        latest, flow = {}, epics.flow_of(engine)
        for entry in entries[last_ended(entries) + 1:]:
            if "step" in entry and flow.action_kind(entry["step"]) == "codehost":
                latest[entry["step"]] = entry
        lines += [f"{step}: {entry['result']}" for step, entry in latest.items()]
    return "\n".join(lines)


def task_number(ref):
    """The tracker's number of a reference to a task: the id of its workflow's references is the number."""
    return int(ref.id)


def journal_of(engine, ref):
    return Journal(ref.repository, ref.name(), engine.state)


def recommended_of(workflow, asked, question):
    """What the owner is pointed to: the option a role's question recommends, else the `recommended` of the settings' ask."""
    if question is not None:
        return next((o.id for o in question.options if o.recommended), None)
    if isinstance(asked.get("options"), list):          # a scheme's ask node recorded it
        return asked.get("recommended") or None
    return None


def kind_of(workflow, asked):
    """`merge` for an ask node that delivers (one the settings may pass by `auto_yes`), else `question`."""
    node = node_of(workflow, asked)
    return "merge" if workflow.node_kind(node) == "ask" and workflow.auto_yes(node) else "question"


def items_of(engine, ref, entries, read=None):
    """The entries of the open questions of `ref`, oldest first; with `read` (see `facts_of`) nothing is read from the tracker or the code host."""
    found = _open(entries)
    if not found:
        return []
    idle = refs.idle(engine.loaded, engine.repository, ref, entries)       # not stepped: nothing is read from the code host for it
    facts, pr = (None, None) if idle else facts_of(engine, ref, entries, read)
    if facts is not None and facts.closed:
        return []
    title = ref.name() if idle else f"{ref.name()} ({NOT_READ})" if facts is None else facts.title
    mention = (facts.mention.author, facts.mention.body, facts.mention.url) if facts is not None and facts.mention else ()
    items = []
    for index, asked in found:
        token, options = entries_module.token_of(asked), options_of(engine, ref, asked, entries)
        own = [e for e in entries if entries_module.closing_token(e) in ("", token)] if token else entries     # a branch does not show another's
        question = asked_question(engine.loaded, entries, asked)
        reason, custom = unreadable_of(engine.loaded, entries, asked, options)
        items.append(Item(ref.text(), ref.id, title, asked["asked"], options, pr.url if pr else None,
                          asked.get("shows") or last_output(engine, own), asked.get("head"), ref.workflow,
                          api_json.number_of(engine.loaded, ref), *mention, question=question,
                          recommended=recommended_of(workflow_of(engine, ref), asked, question), kind=kind_of(workflow_of(engine, ref), asked), reason=reason,
                          custom=custom, branch=token, qid=f"{ref.text()}@{index}"))
    return items


def item_of_api(row):
    """The `Item` of a row of the daemon's `GET /api/inbox` (`api_json.item`), as `items_of` builds it from a journal."""
    asked = row.get("question")
    question = Question("", asked["text"], tuple(Option(o["id"], o["label"], o.get("detail") or "", bool(o.get("recommended"))) for o in asked["options"]),
                        done=tuple(asked.get("done") or ()), not_done=tuple(asked.get("not_done") or ())) if asked else None
    return Item(row["ref"], row["id"], row["title"], row["step"], row["options"], row["pr"], row["output"] or "", row["head"], row["workflow"],
                row["number"], question=question, recommended=row.get("recommended"), kind=row.get("kind", "question"), reason=row.get("reason"),
                branch=row.get("branch") or "", qid=row["qid"], machine=row.get("machine", ""), answer_text=bool(row.get("answer_text")))


def resolve_answer(item, option, words):
    """The `apply_answer` args of the owner's `option` (an id of the role's question, or an option of the engine) and `words` (their own
    text) to `item`. `UnknownOption` when the id is none of them, or a question gets neither an id nor words."""
    if item.question is None:       # an ask that is no question: `apply_answer` holds the option to its own list
        return {"option": option, "text": words}
    ids = [o.id for o in item.question.options]
    if option in ids:
        return {"choice": option, "text": words}
    if option is not None and option in item.options:
        return {"option": option, "text": words}
    if option is None and words:
        return {"choice": None, "text": words}
    everything = ids + [o for o in item.options if o not in ids]

    def quoted(names):
        return ', '.join(f'"{n}"' for n in names) or 'none'
    wrong = f"{option!r} is not an option" if option is not None else "an answer needs an option or words"
    raise UnknownOption(f"{wrong} of the question (options of the role: {quoted(ids)}; options of the engine: {quoted(item.options)})",
                        everything)


def find(engine, ref, read=None):
    """The inbox entry of the latest question of reference `ref`, or None when nothing is asked of the owner."""
    return next(reversed(items_of(engine, ref, journal_of(engine, ref).read(), read)), None)


def _notice_options(asked):
    if "write" in asked:
        return [held_writes.RECHECK, SEEN]
    options = asked.get("options")
    return list(options) if isinstance(options, list) and options else [SEEN]


def _notice_output(repository, entries, index, asked, notice_lines):
    """What a notice of journal 0 says: the held write's own text, the list of the findings not looked into since it opened, else its reason."""
    if "write" in asked:
        return held_writes.output(entries, asked)
    if asked.get("token") == findings.NOT_LOOKED_INTO:
        return findings.notice_text([e for e in entries[index + 1:] if isinstance(e.get("not_looked_into"), dict)], repository, notice_lines)
    return asked.get("reason", "")


def _daemon_notices(repository, entries, notice_lines):
    """The rows of the open notices of journal 0 (`entries`): they belong to no reference, so nothing is looked up. `notice_lines`: the findings
    the notice of findings not looked into lists."""
    reference = f"{repository}#{NOTICES}"
    return [Item(reference, NOTICES, "daemon", asked["asked"], _notice_options(asked), None,
                 _notice_output(repository, entries, index, asked, notice_lines), None, kind="notice",
                 qid=f"{reference}@{index}", answer_text="write" in asked) for index, asked in _open(entries)]


def notice_lines_of(engine_of, repository, loaded):
    """The cut of the notice of findings for `repository`: the settings of its engine when the daemon serves it, else `loaded`, else the shipped value."""
    engine = engine_of(repository)
    source = engine.loaded if engine is not None else loaded
    return source.repository_value(repository, "findings.notice_lines") if source is not None else findings.SHIPPED_NOTICE_LINES


def _replica_items(state, engine_of, read, loaded=None):
    """The open questions and notices of the replicas: of every journal 0, and of each reference `roots.selected` reads from a replica.
    The journals are only read, and no host is asked: the facts are those `read` holds."""
    replicas = replica.roots(state)[1:]
    if not replicas:
        return []
    read = read or (lambda reference: None)
    found = [(machine, Journal.all(root, notices=True), root) for machine, root in replicas]
    items = [replace(row, machine=machine, qid=f"{row.qid}~{machine}")
             for machine, journals, root in found for repository, name in journals
             if name == NOTICES and open_asks(entries := ReadOnly(repository, name, root).listed())
             for row in _daemon_notices(repository, entries, notice_lines_of(engine_of, repository, loaded))]
    held = {}       # reference -> its journals, one per machine that holds one
    for one in roots.physical(state):
        held.setdefault(one.reference, []).append(one)
    leases = None
    for reference, journals in sorted(held.items()):
        if (engine := engine_of(journals[0].repository)) is None:
            continue
        if leases is None:
            from ..dispatch.adapters import hub as leasing       # which reads the engine
            leases = leasing.holders(state, engine.loaded)
        source = roots.listed_from(state, reference, journals, leases.get(reference), settings.machine_name(engine.loaded))
        if not source.machine or roots.journal_of(source).unreadable():
            continue
        try:
            ref = refs.of_name(engine.loaded, source.repository, source.name)
        except ValueError:      # a journal no workflow of the settings names: nothing to ask
            continue
        entries = roots.journal_of(source).listed()
        if open_asks(entries):
            rows = items_of(engine, ref, entries, read) if run.runs_something(engine, ref) else []
        else:
            rows = [row] if (row := notice_item(engine, ref, entries, read)) else []
        items += [replace(row, machine=source.machine, qid=f"{row.qid}~{source.machine}" if row.qid else "") for row in rows]
    return items


def answerer_of(qid):
    """The function that answers `qid` when it is a question no journal holds (`ANSWERERS`), else None."""
    prefix, colon, _ = qid.partition(":")
    return ANSWERERS.get(prefix) if colon else None


def problem_qid(problem):
    return f"{PROBLEM}:{problem.key}@{problem.since.isoformat()}"


def problem_items(state, place):
    """The problems shown in `place`, each one row for all the repositories and tasks that wait for it."""
    return [_problem_item(state, problem) for problem in problem_store.visible(state, place)]


def _problem_item(state, problem):
    since = f"since {problem.since.astimezone():%H:%M}"
    if problem.kind == problem_store.SETTINGS:      # of one repository, which its row names; no task waits
        repository, step, output = problem.name.partition(" on ")[0], "settings do not load", f"{problem.reason} ({since})"
    else:
        repository = problem.tasks[0].rpartition("#")[0] if problem.tasks else ""
        waits = "1 task waits" if len(problem.tasks) == 1 else f"{len(problem.tasks)} tasks wait"
        step = f"{problem.name}: {waits if problem.tasks or problem.kind != 'machine' else 'the machine lacks it'}"
        output = "\n".join([f"{problem.reason} ({since})", *problem.tasks])
    held = problem.kind != problem_store.SETTINGS and problem.name in holds.providers_held(state).values()
    options = [RELEASE, SEEN] if held else [SEEN]
    return Item(f"{repository}#{NOTICES}", NOTICES, problem.name, step, options, None, output, None, kind="notice", qid=problem_qid(problem))


def listing(state, engine_of, read=None, loaded=None):
    """Every entry of the journals under `state`, then those of the replicas (`_replica_items`); `engine_of(repository)` is the repository's
    engine (None: skip it). `read(reference)` is the stored `Entry` of a reference: the facts and the PR are taken from it and the host is
    not asked."""
    state = state if state is not None else state_root()
    items = []
    for repository, name in Journal.all(state, notices=True):
        journal = Journal(repository, name, state)
        if name != NOTICES and journal.unreadable():        # nothing of the task is asked: what it asked is not known
            continue
        entries = journal.listed()
        asks = open_asks(entries)
        if name != NOTICES and (engine := engine_of(repository)) is not None:
            try:
                idle = refs.idle(engine.loaded, repository, (found := refs.of_name(engine.loaded, repository, name)), entries)
            except ValueError:
                idle = None
            if idle and run.runs_something(engine, found) and begun(live := entries[last_ended(entries) + 1:], run.workflow_of(engine, found).on_end()) and not any(e.get("action") == STOP for e in live):
                items.append(Item(found.text(), found.id, found.name(), idle, [], None, "", None, found.workflow,
                                  api_json.number_of(engine.loaded, found)))     # shown once; the open question below stays answerable
        if not asks and name != NOTICES and open_notice(entries):
            if (engine := engine_of(repository)) is not None:
                try:
                    ref = refs.of_name(engine.loaded, repository, name)
                except ValueError:
                    continue
                if item := notice_item(engine, ref, entries, read):
                    items.append(item)
            continue
        if not asks:
            continue
        if name == NOTICES:     # the daemon's own notices (they belong to no reference): nothing to look up
            items += _daemon_notices(repository, entries, notice_lines_of(engine_of, repository, loaded))
            continue
        engine = engine_of(repository)
        if engine is None:
            continue
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:      # a journal no workflow of the settings names: nothing to ask
            continue
        if run.runs_something(engine, ref):
            items += items_of(engine, ref, entries, read)
    return items + problem_items(state, "inbox") + _replica_items(state, engine_of, read, loaded)


def _option_lines(item):
    """The question of a role and the two lists of what answers it: the role's options (the recommended one marked), the engine's."""
    role = [o.id + (" (recommended)" if o.recommended else "") for o in item.question.options]
    return [f"  asks: {item.question.text}", f"  options of the role: {', '.join(role) or 'none'}", f"  options of the engine: {', '.join(item.options) or 'none'}"]


def render(items):
    lines = []
    asked = Counter(item.reference for item in items if item.qid and not item.machine)
    for item in items:
        # journal 0 has no page of its own: with several notices the command takes the id
        target = item.qid if answerer_of(item.qid) is answer_problem or item.id == NOTICES and asked[item.reference] > 1 else item.reference
        lines += [f"{item.reference}  {item.title}", *([f"  branch: {item.branch}"] if item.branch else []), f"  asked: {item.step}", *(_option_lines(item) if item.question else [f"  options: {', '.join(item.options) or 'none'}"]),
                  *([f"  not a question: {item.reason}"] if item.reason else []),
                  f"  pr: {item.pr or 'none'}", f"  last output: {item.output or 'none'}",
                  *([f"  from: {item.author}", f"  text: {item.text}", f"  url: {item.url}"] if item.text else []),
                  f"  {f'question: {item.qid} (' if item.qid else ''}on {item.machine}: it cannot be answered from here{')' if item.qid else ''}" if item.machine else
                  f"  question: {item.qid} (several are open: answer it by this id, in the inbox page or the bot)"
                  if item.qid and item.id != NOTICES and asked[item.reference] > 1 else f"  answer: vataga engine answer {target} <option> [text]"]
    return lines


@contextmanager
def step_lock(journal, wait):
    """The task's step lock (the file `run.step` holds), taken blocking for at most `wait` seconds; `AnswerError("busy")` after that."""
    path = journal.path.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    with path.open("w") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise AnswerError("busy") from None
                time.sleep(0.02)
        yield


def stale_fact(engine, ref, asked, entries):
    """The first fact (`head`, `commit`, or a `per` fact of the workflow that answers go stale on) whose value now is not the one the question recorded,
    else None. A question that recorded no `commit` is of an older engine: nothing is compared."""
    if "commit" not in asked:
        return None
    facts, workflow = run.read(engine, ref, entries), asking_flow(engine, ref, entries)
    now = {"head": facts.head, "commit": run.approved_commit(workflow, engine, facts, asked["asked"])}
    now.update({fact: PER[fact](facts, workflow.round_of(facts, entries)[0]) for fact in (asked.get("per") or {})
                if fact not in now and fact in workflow.per_facts() and PER[fact].answers_stale})    # `commit` of `per` is not the approved one
    return next((fact for fact, value in now.items()
                 if (asked.get(fact) if fact in ("head", "commit") else asked["per"][fact]) != value), None)


def split_machine(qid):
    """`(machine, local qid)` of a question id: `<local qid>~<machine>` is the question of a replica, `machine` is "" for a local one.
    ValueError when what follows `~` is no machine name."""
    reference, at, tail = qid.rpartition("@")
    index, tilde, machine = tail.partition("~")
    if tilde and not re.fullmatch(settings.NAME_PATTERN, machine):
        raise ValueError(f"{qid!r} names no machine")
    return machine, f"{reference}{at}{index}"


def refuse_remote(qid):
    """`AnswerError` when `qid` is the question of another machine: it cannot be answered from here."""
    try:
        machine, _ = split_machine(qid)
    except ValueError:          # no question at all: the reader of the qid says so
        return
    if machine:
        raise AnswerError(f"the question is on {machine}")


def is_open(state, qid):
    """Whether `qid` is an open question in the journal that holds it: this machine's, or the replica of its machine."""
    if answerer_of(qid):
        return qid in {problem_qid(problem) for problem in problem_store.visible(state, "inbox") + problem_store.visible(state, "telegram")}
    try:
        machine, local = split_machine(qid)
    except ValueError:
        return False
    reference = local.rpartition("@")[0]
    repository, _, name = reference.rpartition("#")
    root = replica.root_of(state if state is not None else state_root(), machine) if machine else state
    return local in qids_of(reference, Journal(repository, name, root).read())


def under_question(engine, qid, write):
    """The one path of an answer: under the task's step lock, `write(ref, entries, asked)` runs only when `qid` is still an open question and
    its facts are still the ones it recorded, then the daemon is woken. `AnswerError("already answered")` when `qid` is not open."""
    from . import daemon        # the daemon imports this module
    refuse_remote(qid)
    reference, _, _ = qid.rpartition("@")
    try:
        ref = refs.parse(engine.loaded, reference)
    except ValueError:
        raise AnswerError(f"{qid!r} is not a question of {engine.repository}") from None
    if ref.repository != engine.repository:
        raise AnswerError(f"{qid!r} is not a question of {engine.repository}")
    journal = journal_of(engine, ref)
    with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        asked = dict(zip(qids_of(ref.text(), entries), open_asks(entries))).get(qid)
        if asked is None:
            raise AnswerError("already answered")
        if (changed := stale_fact(engine, ref, asked, entries)) is not None:
            raise AnswerError(f"stale: {changed} changed")
        write(ref, entries, asked)
    daemon.wake(engine.state, ref.text(), engine.loaded)


def parse_qid(qid):
    """`(repository, name, index)` of `<repository>#<name>@<index>`; `name` is the journal's (`0`: the repository's notices, which no reference
    names, so `refs.parse` is not used). ValueError when `qid` has not that form."""
    reference, at, index = qid.rpartition("@")
    repository, hash_, name = reference.rpartition("#")
    if not (at and hash_ and repository and name and index.isdigit()):
        raise ValueError(f"{qid!r} is not a question: <repository>#<name>@<index>")
    return repository, name, int(index)


def see_notice(engine, qid, option, text=None):
    """Answer a notice of journal 0 with one of its options (`seen` unless it lists others): that closes it. A notice of a held write also takes `recheck`, or a text alone, the text being
    the evidence: `{"settled": bool}` then, else `{}`. `AnswerError("already answered")` when `qid` is not open."""
    repository, _, _ = parse_qid(qid)
    if repository != engine.repository:
        raise AnswerError(f"{qid!r} is not a question of {engine.repository}")
    journal = Journal(repository, NOTICES, engine.state)
    with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        reference = f"{repository}#{NOTICES}"
        asked = dict(zip(qids_of(reference, entries), open_asks(entries))).get(qid)
        if asked is None:
            raise AnswerError("already answered")
        options = _notice_options(asked)
        if option is None and text and held_writes.RECHECK in options:
            option = held_writes.RECHECK
        if option not in options:
            raise BadOption(f"{option!r} is not an option of the notice (options: {', '.join(options)})", options)
        if option == held_writes.RECHECK:
            try:
                return {"settled": held_writes.recheck(engine, journal, asked, text)}
            except ledger.LedgerError:
                raise AnswerError("ledger unreadable") from None
        if "write" in asked:
            held_writes.seen(journal, asked)
        else:
            own = {key: asked[key] for key in ("token", "stand") if key in asked}       # closes this notice, no other
            journal.append({"step": asked["asked"], "result": option, "source": "owner", **own})
    return {}


def notice_since(state, qid):
    """When the notice `qid` of a journal 0, this machine's or a replica's, was opened: its `since` (the engine's clock), else the time
    of its entry; None when `qid` is no open notice."""
    machine, local = split_machine(qid)
    repository, name, _ = parse_qid(local)
    state = state if state is not None else state_root()
    entries = Journal(repository, name, replica.root_of(state, machine) if machine else state).read()
    asked = dict(zip(qids_of(f"{repository}#{name}", entries), open_asks(entries))).get(local)
    return None if asked is None else datetime.fromisoformat(asked.get("since") or asked["at"])


def close_told(state, qid, wait):
    """Close the notice `qid` of this machine's journal 0: the owner was told of it. A replica's is its machine's to close."""
    machine, local = split_machine(qid)
    if machine:
        return
    repository, name, _ = parse_qid(local)
    journal = Journal(repository, name, state)
    with step_lock(journal, wait):
        entries = journal.read()
        asked = dict(zip(qids_of(f"{repository}#{name}", entries), open_asks(entries))).get(local)
        if asked is not None:
            journal.append(closing_step(asked, "daemon", "sent"))


def answer_qid(engine, qid, option, text=None):
    """The one path of an answer (API, bot, CLI): recorded only when `qid` is still an open question (see `under_question`)."""
    refuse_remote(qid)
    try:
        name = parse_qid(qid)[1]
    except ValueError:
        raise AnswerError(f"{qid!r} is not a question of {engine.repository}") from None
    if name == NOTICES:
        return see_notice(engine, qid, option, text)
    if option == REPIN:         # the owner's action on the whole task, under its own lock
        from . import repin
        return repin.repin(engine, refs.parse(engine.loaded, qid.rpartition("@")[0]))
    under_question(engine, qid, lambda ref, entries, asked: record(engine, ref, option, text, asked))


def write_choice(engine, ref, entries, asked, option_id, text):
    """Write the owner's choice on the role's question `asked` into the journal of `ref` as a retry of the role's step with the choice
    as data (`option_id` None: the text alone)."""
    question = asked_question(engine.loaded, entries, asked)
    if question is None:
        raise AnswerError(f"{asked['asked']!r} holds no question with options")
    chosen = next((o for o in question.options if o.id == option_id), None) if option_id is not None else None
    if option_id is not None and chosen is None:
        ids = [o.id for o in question.options]
        raise BadOption(f"{option_id!r} is not an option of the question (options: {', '.join(ids)})", ids)
    if chosen is None and not text:
        raise AnswerError("an answer needs an option or a text")
    data = {**({"option": chosen.id, "label": chosen.label} if chosen else {}), **({"text": text} if text else {})}
    step = node_of(asking_flow(engine, ref, entries), asked)
    journal_of(engine, ref).append({"step": step, "result": RETRY, "action": RETRY, "head": asked.get("head"), "source": "owner", "data": data,
                                    **_of(asked)})


def record_choice(engine, qid, option_id, text):
    """The answer to a role's structured question (the `answer_qid` path): the option `option_id`, or the owner's own `text`, goes to the
    role as a retry of its step with the choice as data. `BadOption` when `option_id` is none of the question's options."""
    def write(ref, entries, asked):
        write_choice(engine, ref, entries, asked, option_id, text)
    under_question(engine, qid, write)


def record_custom(engine, qid, key):
    """The answer by the `Custom` button `key` (the `answer_qid` path): its action with its text. `BadOption` when the ask has no such button."""
    def write(ref, entries, asked):
        _, custom = unreadable_of(engine.loaded, entries, asked, options_of(engine, ref, asked))
        chosen = next((c for c in custom if c.key == key), None)
        if chosen is None:
            keys = [c.key for c in custom]
            raise BadOption(f"{key!r} is not an option of the question (options: {', '.join(keys) or 'none'})", keys)
        record(engine, ref, chosen.action, chosen.text, asked)
    under_question(engine, qid, write)


def apply_answer(engine, qid, args):
    """The answer `args` to `qid`: `{custom}` a `Custom` button, `{choice, text}` a role's question, else `{option, text}`. What
    the answer has to say: `{"settled": bool}` after the recheck of a held write, else `{}`."""
    if "custom" in args:
        record_custom(engine, qid, args["custom"])
    elif "choice" in args:
        record_choice(engine, qid, args["choice"], args.get("text"))
    else:
        found = answer_qid(engine, qid, args["option"], args.get("text"))
        if parse_qid(qid)[1] == NOTICES:
            return found
    return {}


def stop_task(engine, ref):
    """The owner's Stop of a running task (C5), under the step lock: one `stopping` entry listing every unfinished process handle,
    durable before anything is signalled (the daemon then signals and finishes it); with no process the terminal stop at once.
    `AnswerError` when the round has ended, or a stop is already recorded."""
    from . import chat, daemon        # both import this module
    journal = journal_of(engine, ref)
    with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        live = entries[last_ended(entries) + 1:]
        if not run.runs_something(engine, ref):
            raise AnswerError("the workflow of the task has no nodes: nothing runs")
        if not begun(live, workflow_of(engine, ref).on_end()):
            raise AnswerError("the task has no running round")
        if run.stopping_of(entries) or any(e.get("action") == STOP for e in live):
            raise AnswerError("already stopping")
        if handles := run.running_handles(live):
            journal.append({"stopping": handles, "source": "owner"})
        else:
            journal.append({"action": STOP, "aborted": [], "reason": "stopped by the owner", "source": "owner"})
    chat.stop_turns(engine, ref)        # a chat turn is in no journal entry: the stop asks its client to interrupt, the daemon goes on until it is gone
    daemon.wake(engine.state, ref.text(), engine.loaded, "stop")


def restartable(engine, ref, entries):
    """Whether the owner may start the task again: its last round ended by their stop (the stop entry is written; a `stopping` still
    signalling processes is not yet an end), and no round has begun since."""
    return run.runs_something(engine, ref) and stopped_round(entries, workflow_of(engine, ref).on_end())


def restart_task(engine, ref, keep_branch=False):
    """The owner's restart of a stopped task, under the step lock: the entry `{"restart": true, "source": "owner"}` closes the round the stop ended,
    and the next decision starts a new one from the first node, on a fresh branch unless `keep_branch`; the old rounds stay in the journal. `AnswerError` unless the last round ended by the stop."""
    from . import daemon        # the daemon imports this module
    journal = journal_of(engine, ref)
    with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        if not restartable(engine, ref, entries):
            raise AnswerError("the task is not stopped: only a round that ended by the owner's stop can be started again")
        journal.append({"restart": True, "source": "owner", **({"keep_branch": True} if keep_branch else {})})
    daemon.wake(engine.state, ref.text(), engine.loaded)


def answer_task(engine, ref, option, text=None):
    """The owner's answer to a task nothing is asked of, under its step lock: `retry` for one that waits for repair. The entry
    `{retry: <step>}` is no result: it ends the count of failures and leaves the path of the round as it was, so the step is tried
    at the next decision. `AnswerError` for anything else."""
    from . import daemon        # the daemon imports this module
    journal = journal_of(engine, ref)
    with step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        step = None if option != RETRY or open_asks(entries) else run.step_waited_for(engine, ref, entries)
        if step is None:
            raise AnswerError(f"nothing is asked of the owner on {ref.text()}")
        journal.append({RETRY: step, "source": "owner", **({"data": {"text": text}} if text else {})})
    daemon.wake(engine.state, ref.text(), engine.loaded)


def _of(asked):
    """What an owner's retry of a branch's question says: whose it answers (it has no token: it acts on the task)."""
    token = entries_module.token_of(asked)
    return {"of": token} if token else {}


def record(engine, ref, option, text=None, asked=None):
    """Write the owner's answer to the question `asked` (None: the latest open one) into the journal of `ref` (the daemon, when one runs,
    moves the workflow on)."""
    journal = journal_of(engine, ref)
    asked = asked or next(reversed(open_asks(journal.read())), None)
    if asked is None:
        raise AnswerError(f"nothing is asked of the owner on {ref.text()}")
    options = options_of(engine, ref, asked)
    if option not in options:
        question = asked_question(engine.loaded, journal.read(), asked)
        if question is not None and any(o.id == option for o in question.options):      # an option the role offered
            return write_choice(engine, ref, journal.read(), asked, option, text)
        shown = [o.id for o in question.options] + options if question is not None else options
        raise BadOption(f"{option!r} is not an option of {asked['asked']!r} (options: {', '.join(shown) or 'none'})", shown)
    data = {"text": text} if text else None
    entries = journal.read()
    if option == STOP and option not in own_options(workflow_of(engine, ref), asked) \
            and (handles := run.running_handles(entries[last_ended(entries) + 1:])):     # another branch's agent: stopped before the round ends
        journal.append({"stopping": handles, "source": "owner", **({"data": data} if data else {})})
        return
    if option not in own_options(workflow_of(engine, ref), asked):       # an action of the settings
        step = node_of(asking_flow(engine, ref, journal.read()), asked)
        entry = {"step": step, "result": option, "action": option, "head": asked.get("head"), "source": "owner",
                 **(_of(asked) if option == RETRY else {})}
    elif isinstance(asked["options"], dict) and asked["options"]:      # an ask of the settings: `<step>: <result>`, or a bare event
        step, _, result = asked["asked"].partition(": ")
        entry = {"step": step, "answer": option, "head": asked.get("head"), "source": "owner"}
        if result:
            entry["result"] = result
    else:                                                   # the step's (or the ask node's) own result is the answer
        entry = {"step": asked["asked"], "result": option, "head": asked.get("head"), "source": "owner"}
    if "action" not in entry and (token := entries_module.token_of(asked)):      # the answer is the branch's own result
        entry["token"] = token
    if asked.get("commit") is not None:                      # the answer counts for that local commit only
        entry["commit"] = asked["commit"]
    if asked.get("per"):                                     # and for the values of the workflow's `per` facts it was asked at
        entry["per"] = asked["per"]
    if asked.get("payload"):                                 # and for exactly what the write would publish
        entry["payload"] = asked["payload"]
    if data:
        entry["data"] = data
    journal.append(entry)


class NoSession(AnswerError):
    """No role of the task has recorded an agent session (yet)."""


def holds_session(entry, roles, renamed):
    """Whether the journal entry is a role's result that recorded an agent session."""
    return entries_module.role_of(entry, roles, renamed) in roles and bool(entry.get("session"))


def begun_of(entries, index):
    """The `started` entry, with its model, of the role whose result is `entries[index]`; `{}` when none is recorded."""
    return next((e for e in reversed(entries[:index]) if e.get("started") == entries[index]["step"] and e.get("model")), {})


def chat_target(engine, ref, entry: int | None = None):
    """`(model, session, folder)` of reference `ref`: the session of the role result at journal index `entry` (None: the last
    one), the model that role ran with and where it ran (`folder` None when unknown)."""
    entries = journal_of(engine, ref).read()
    roles, renamed = engine.loaded.names("roles"), entries_module.renames(entries)
    if entry is None:
        index = next((i for i in range(len(entries) - 1, -1, -1) if holds_session(entries[i], roles, renamed)), None)
        if index is None:
            raise NoSession(f"no agent session is recorded for {ref.text()}")
    elif 0 <= entry < len(entries) and holds_session(entries[entry], roles, renamed):
        index = entry
    else:
        raise AnswerError(f"no agent session is recorded at entry {entry}")
    begun = begun_of(entries, index)
    model = begun.get("model", "")
    if not model:
        raise AnswerError(f"the model of {entries[index]['step']} is not recorded: no provider to open its session with")
    return model, entries[index]["session"], begun.get("folder")


def sessions(engine, entries):
    """`[(index, role, session, open)]` of the role sessions in `entries` that can be opened (their model is recorded); `open`
    is the adapter's `chat` command as one shell line, without the adapter's environment."""
    roles, renamed = engine.loaded.names("roles"), entries_module.renames(entries)
    found = []
    for index, entry in enumerate(entries):
        if holds_session(entry, roles, renamed) and (model := begun_of(entries, index).get("model")):
            command = shlex.join(agents.chat_argv(engine.loaded, model, entry["session"]))
            found.append((index, entries_module.role_of(entry, roles, renamed), entry["session"], command))
    return found


def chat_command(engine, ref):
    """`(argv, env, folder)` that opens the agent session of `ref`: its last role's, as the chosen adapter's `chat` says;
    `env` is what the adapter adds to the environment, `folder` where the role ran (None when unknown)."""
    model, session, folder = chat_target(engine, ref)
    return agents.chat_argv(engine.loaded, model, session), agents.agent_env(engine.loaded, model), folder


def chat_argv(engine, ref):
    """The command that opens the agent session of `ref`."""
    return chat_command(engine, ref)[0]
