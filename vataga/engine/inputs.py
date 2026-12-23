"""The input blocks a role is told at its start (`roles.<r>.inputs`): a registry of named blocks, each read from the tracker when the role starts."""
import json
import re
from dataclasses import dataclass
from typing import Callable

from ..questions import application as questions
from .fact_registry import Cost
from ..ports.tracker import TrackerError


class InputUnavailable(Exception):
    """A read a block needs failed: the role is not started, the step is tried again."""


class TrackerUnavailable(InputUnavailable):
    """A tracker read needed for a prompt failed."""


@dataclass(frozen=True)
class Input:
    name: str
    text: Callable           # (ctx) -> the block; raises InputUnavailable(reason) when a read fails; None: the block is not about this reference
    cost: Cost               # calls per role start


def origin_number(ctx):
    """The task the reference is about: its own, else the one it came from."""
    return ctx.facts.task.number if ctx.facts.task else ctx.facts.origin


def open_cards(ctx):
    from . import remainders    # late: remainders -> refs -> settings, which imports this registry
    number = origin_number(ctx)
    try:
        epic = ctx.tracker.epic_of(number) if number is not None else None
        members = ctx.tracker.epic_members(epic) if epic else []
    except TrackerError as error:
        raise TrackerUnavailable(str(error)) from None
    if not epic:
        return "(the task is in no epic)"
    lines = [f"#{task.number} {task.title} ({task.status})" for task in members if task.state == "open"]
    own = getattr(ctx.facts, "remainder", "")      # the remainder the role works on is no other pending work
    for one in remainders.pending(ctx.engine, {task.number for task in members} | {number}):
        if not own or remainders.normal(one.text) != remainders.normal(own):
            lines.append(f"(pending remainder of #{one.task}) {remainders.normal(one.text)}")
    return "\n".join(lines) if lines else "(the epic has no open cards)"


# ---- the facts a role is given about a finding (the reference is a finding when its facts hold its text): none of them is a condition

def finding_of(ctx):
    """The finding the reference is about; None when it is no finding (a block that is about one then says nothing)."""
    from . import findings
    text = getattr(ctx.facts, "finding", "")
    return findings.parse(text) if text else None


def origin_epic_of(ctx):
    """`(origin task, its epic or None)`; the epic the facts recorded, else the tracker's. InputUnavailable when the tracker cannot say."""
    number = ctx.facts.origin
    try:
        recorded = getattr(ctx.facts, "origin_epic", None)
        return number, (recorded or (ctx.tracker.epic_of(number) if number is not None else None))
    except TrackerError as error:
        raise TrackerUnavailable(str(error)) from None


def finding_overlap(ctx):
    """Whether the lines of the finding are among those the branch of the origin task's epic changes."""
    found = finding_of(ctx)
    if found is None:
        return None
    number, epic = origin_epic_of(ctx)
    if number is None:
        return "(the finding has no origin task: it was entered by the command, a file or a label)"
    if not epic:
        return f"(the origin task #{number} is in no epic)"
    from . import epics, targets
    chosen = epics.pair(ctx.engine, epic)
    if chosen is None:
        return f"(the epic {epic} has no branch yet)"
    target, branch = chosen
    remote, (base_from, _) = ctx.loaded.repository_value(ctx.engine.repository, "remote"), ctx.source()
    path, _, lines = found.location.rpartition(":")
    first, _, last = lines.partition("-")
    first, last = int(first), int(last or first)
    try:
        changed = ctx.git.changed_lines(targets.ref_of(remote, target, base_from), targets.ref_of(remote, branch, base_from), path)
    except Exception as error:      # a ref that is not there: the answer would be a guess
        raise InputUnavailable(f"the changes of {branch} cannot be read: {error}") from None
    if not changed:
        return f"no: the branch {branch} of epic {epic} does not change {path}"
    touching = sorted({(a, b) for a, b in changed if a <= last and first <= b})
    ranges = ", ".join(f"{a}-{b}" for a, b in sorted(set(changed)))
    if touching:
        return f"yes: the branch {branch} of epic {epic} changes lines {ranges} of {path}; the finding is at {found.location}"
    return f"no: the branch {branch} of epic {epic} changes lines {ranges} of {path}, not the finding's {first}-{last}"


SIMILAR = 5      # the open tasks the block lists at most
WORD = re.compile(r"[a-z][a-z0-9_]{4,}")


def similar_tasks(ctx):
    """The open tasks of the queue whose text names the finding's file or shares at least three of the longer words of what was seen and why."""
    found = finding_of(ctx)
    if found is None:
        return None
    path = found.location.rpartition(":")[0]
    words = set(WORD.findall(f"{found.seen} {found.why}".lower()))
    try:
        rows = [entry.task for entry in ctx.tracker.queue() if entry.kind == "task" and entry.task.state == "open"]
    except TrackerError as error:
        raise TrackerUnavailable(str(error)) from None
    scored = []
    for task in rows:
        text = f"{task.title} {task.body}".lower()
        shared = len(words & set(WORD.findall(text)))
        if path.lower() in text or shared >= 3:
            scored.append((-shared, task.number, task))
    lines = [f"#{task.number} {task.title} ({task.status})" for _, _, task in sorted(scored, key=lambda row: row[:2])[:SIMILAR]]
    return "\n".join(lines) if lines else "(no open task in the queue looks the same)"


def epic_labels(ctx):
    """The labels of the origin task's epic: a refactoring epic takes no behaviour fix."""
    if finding_of(ctx) is None:
        return None
    number, epic = origin_epic_of(ctx)
    if number is None:
        return "(the finding has no origin task)"
    if not epic:
        return f"(the origin task #{number} is in no epic)"
    try:
        labels = ctx.tracker.epic(epic).labels
    except TrackerError as error:
        raise TrackerUnavailable(str(error)) from None
    return f"epic {epic}: " + (", ".join(labels) if labels else "(no labels)")


def question(ctx):
    """The question the role is run to answer: the asker's text and options; None for a role run for none."""
    from . import inbox      # inbox -> run -> this module
    asker = getattr(ctx, "answers", "")
    if not asker:
        return None
    node = ctx.flow.scheme.nodes[asker]
    if node.kind == "ask":
        return "\n".join([f"{asker}: {node.text}" if node.text else asker, *(f"- {option}" for option in node.options)])
    data = next((e.get("data") for e in reversed(ctx.round) if e.get("step") == asker and "result" in e), None)
    found = inbox.question_of(ctx.loaded, data, asker)
    if found is None:
        return f"{asker}: {json.dumps(data, ensure_ascii=False)}"
    lines = [f"{asker}: {found.text}", *(f"- {o.id}: {o.label}" + (f" ({o.detail})" if o.detail else "") for o in found.options)]
    if found.kind and found.kind in (ctx.loaded.value("repository_defaults.questions.claims", []) or ()):
        lines.append(f'The asker claims the kind "{found.kind}": a claim of fact, not yet checked. Run the failing command again in the task\'s worktree '
                     "(change no Git state). Escalate it only with evidence: the command, its exit code and the tail of its output.")
    return "\n".join(lines)


def claim(ctx):
    """What the answering role is told when the asker marked its question with a kind that is a claim; empty for any other question."""
    from . import inbox      # inbox -> run -> this module
    asker = getattr(ctx, "answers", "")
    if not asker or ctx.flow.scheme.nodes[asker].kind == "ask":
        return None
    data = next((e.get("data") for e in reversed(ctx.round) if e.get("step") == asker and "result" in e), None)
    found = inbox.question_of(ctx.loaded, data, asker)
    if found is None or not questions.is_claim(found.kind, ctx.loaded.repository_value(ctx.engine.repository, "questions.claims") or []):
        return None
    return (f'the asker marked this question "{found.kind}": a claim, not a fact; check it by running the failing command again, '
            "and escalate it only with evidence")


INPUTS = {"question": Input("question", question, Cost(0, "per_decision")),
          "claim": Input("claim", claim, Cost(0, "per_decision")),
          "open_cards": Input("open_cards", open_cards, Cost(2, "per_decision")),
          "finding_overlap": Input("finding_overlap", finding_overlap, Cost(2, "per_decision")),      # epic_of, one git diff
          "similar_tasks": Input("similar_tasks", similar_tasks, Cost(1, "per_decision")),            # the queue
          "epic_labels": Input("epic_labels", epic_labels, Cost(2, "per_decision"))}                  # epic_of, epic


def blocks(ctx, role):
    """The blocks of `roles.<role>.inputs` in list order, each `## <name>` and its text."""
    found = []
    for name in ctx.loaded.value(f"roles.{role}.inputs", []):
        try:
            text = INPUTS[name].text(ctx)
        except InputUnavailable as error:
            raise type(error)(f"input {name}: {error}") from None
        if text is not None:        # None: the block is about something the reference is not
            found.append(f"## {name}\n{text}\n")
    return "".join(found)
