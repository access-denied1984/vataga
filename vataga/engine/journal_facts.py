"""The journal facts a condition may read (spec §6): derived from the replay of the round alone, registered with `kind = "journal"`."""
from datetime import datetime

from ..dispatch.application import failures
from . import rounds, vocabulary
from .per import PER, entry_value, new_work
from .agent import FAILED
from .fact_registry import Fact, PerKind, fact, register
from .replay import role_of

CLEANED = ("ok", "kept")


def _result(r, node):
    entry = r.latest(node)
    return (entry or {}).get("result") or ""


def _data(r, node, key):
    entry = r.latest(node)
    return ((entry or {}).get("data") or {}).get(key)


def _tier_min(r, node):
    return r.live.tier_min(role_of(r.scheme.nodes[node], r.live))


def _model_tier(r, node):
    """The tier of the model of the latest run started at `node`; "" without one."""
    return next((e.get("tier", "") for e in reversed(r.entries) if isinstance(e, dict) and e.get("started") == node), "")


def _after_abort(r, node):
    return any(v.node == node and v.after_abort for v in r.path)


def _repeats(r, node, key):
    last = r.history(node)[-2:]
    values = [(e.get("data") or {}).get(key) for e in last]
    return len(values) == 2 and bool(values[0]) and values[0] == values[1]


def _tagged(r, tag):
    return [n for n in r.path_nodes() if tag in r.scheme.nodes[n].tags]


def _reached(r, tag):
    return any(_result(r, n) != FAILED for n in _tagged(r, tag))


def _cleaned(r):
    return any(r.node_of(e) == r.scheme.on_end and e.get("result") in CLEANED for e in r.entries if isinstance(e, dict)) if r.scheme.on_end else False


def _stale(r, node, facts):
    """Whether the latest entry of `node` (also one the path has cut back since) recorded a `per` value that is another now."""
    entry = (r.history(node) or [None])[-1]
    if entry is None:
        return False
    entries = [e for e in r.entries if isinstance(e, dict)]
    for name in r.scheme.nodes[node].per:
        found = fact(name)
        if found is not None and found.per is not None and entry_value(entry, name) != found.per.now(facts, entries):
            return True
    return False


def _stands(r, node, facts):
    """Whether the latest entry of `node` (also one the path was cut back past) is a pass that no `per` value has changed under: an answer that holds for the work as it is now."""
    entry = (r.history(node) or [None])[-1]
    if entry is None:
        return False
    spec = r.scheme.nodes[node]
    passes = spec.passes if spec.passes is not None else r.live.passes(role_of(spec, r.live))
    return entry.get("result") in passes and not _stale(r, node, facts)


def _unseen(r, facts):
    """Whether a comment needs work that the snapshot of the round's last run of a role does not hold (an excursion's run included)."""
    return bool(new_work(facts.needs_work, [e for e in r.entries if isinstance(e, dict)]))


def _came_from(r, node, previous):
    """Whether the latest visit of `node` on the path follows a visit of `previous` (the node that sent the token to `node`)."""
    nodes = [visit.node for visit in r.path]
    return node in nodes and nodes.index(node) > 0 and nodes[nodes.index(node) - 1] == previous


def _limit_reached(r, node):
    """Whether `node` has used the visits it may have (its `max_visits`, for a role node else its role's `rounds`): the check a return edge makes."""
    spec = r.scheme.nodes[node]
    limit = spec.max_visits if spec.max_visits is not None else r.live.rounds(role_of(spec, r.live)) if spec.kind == "role" else None
    return limit is not None and r.visits(node) >= limit


def _role_answers(r, node):
    """Whether the question of `node` (of its latest result; of an ask node, the ask itself) goes to the role `questions.answered_by`
    names: it names one (not `owner`), an ask is a decision, and the question is not marked with a kind of `questions.always_owner`. The
    kind of an ask is that of the latest result on the path, the one that led to it."""
    if r.live.setting("questions.answered_by") == vocabulary.OWNER:
        return False
    if r.scheme.nodes[node].kind == "ask":
        from .scheme_check import APPROVAL, authority      # scheme_check imports this module
        if authority(r.scheme, node, getattr(r.live, "authorities", dict)()) == APPROVAL:
            return False
        node = r.path[-1].node if r.path else ""
    kind = _data(r, node, "kind") if node else None
    return not (isinstance(kind, str) and kind in (r.live.setting("questions.always_owner") or ()))


def _retries(r):
    return lambda node: node in r.scheme.nodes and "retries" in r.scheme.nodes[node].tags


def _in_row(r, causes):
    """The failures with one of `causes` of the step that failed last; 0 once something else came after its failure."""
    found = failures.last(r.entries, _retries(r))
    return failures.in_row(r.entries, found[1], causes, _retries(r)) if found else 0


def _failure_cause(r):
    found = failures.last(r.entries, _retries(r))
    return found[2] if found else ""


def _failure_age(r, facts):
    found = failures.last(r.entries, _retries(r))
    at = found[0].get("at") if found else None
    return max(0, int((datetime.fromisoformat(facts.now) - datetime.fromisoformat(at)).total_seconds())) if at and facts.now else 0


def _failed_on(r):
    found = failures.last(r.entries, _retries(r))
    return found[0].get("engine", "") if found else ""


def _journal(name, type, read, args=(), **fields):
    register(Fact(name=name, type=type, args=args, kind="journal", read=read, **fields))


_journal("result", "string", _result, ("node",))
_journal("stale", "bool", _stale, ("node",), with_facts=True)      # the node's latest visit counted for a `per` value that changed since
_journal("stands", "bool", _stands, ("node",), with_facts=True)      # the node's latest visit passed and counts for the `per` values now, though the path was cut back past it
_journal("resolution", "string", lambda r, facts: PER["resolution"](facts, [e for e in r.entries if isinstance(e, dict)]), with_facts=True,
         per=PerKind(now=PER["resolution"], recorded=PER["resolution"].recorded_value))      # the resolutions of a conflict the head is made of
_journal("unseen", "bool", _unseen, with_facts=True)      # a comment needing work that no run of a role in this round was shown
_journal("passed", "bool", lambda r, node: r.passed(node), ("node",))      # `passed()` without an argument: the interpreter binds the edge's `from` node
_journal("after_abort", "bool", _after_abort, ("node",))      # the node's visit on the path followed an `aborted` of it
_journal("aborted", "bool", lambda r, node: r.aborted_open(node), ("node",))      # the node was `aborted` and no result has followed
_journal("tier_min", "string", _tier_min, ("node",))      # the floor of the node's role, "" without one
_journal("model_tier", "string", _model_tier, ("node",))
_journal("visits", "int", lambda r, node: r.visits(node), ("node",))
_journal("fired", "int", lambda r, id: r.fired(id), ("interrupt",))
_journal("data", "string", _data, ("node", "string"), nullable=True)
_journal("repeats", "bool", _repeats, ("node", "string"))
_journal("visited", "bool", lambda r, tag: bool(_tagged(r, tag)), ("tag",))
_journal("reached", "bool", _reached, ("tag",))
_journal("passed_any", "bool", lambda r, tag: any(r.passed(n) for n in _tagged(r, tag)), ("tag",))
_journal("begun", "bool", lambda r: rounds.begun([e for e in r.entries if isinstance(e, dict)], r.scheme.on_end or None))
_journal("cleaned", "bool", _cleaned)
_journal("came_from", "bool", _came_from, ("node", "node"))      # the visit before the latest visit of the first node is a visit of the second
_journal("limit_reached", "bool", _limit_reached, ("node",))      # the node has used its visits: the return edge to it would take its `on_limit`
_journal("role_answers", "bool", _role_answers, ("node",))      # the question of the node's latest result is the answering role's (`questions.answered_by`, `questions.always_owner`)
_journal("setting", "string", lambda r, key: r.live.setting(key), ("setting",), nullable=True)
_journal("failures_in_row", "int", lambda r: _in_row(r, failures.ALL_BUT_LOST))      # raised, refused or `failed` of a `retries` node
_journal("aborts_in_row", "int", lambda r: _in_row(r, (failures.LOST,)))      # the same for runs that ended `lost`
_journal("failure_cause", "string", _failure_cause)      # `error`, `refused` or the failure kind; "" with no failure
_journal("failure_age", "int", _failure_age, with_facts=True)      # seconds since that failure
_journal("failed_on", "string", _failed_on)      # the engine's commit it happened on; "" when not recorded
_journal("words_in_row", "int", lambda r, node: failures.words_in_row(r.entries, node), ("node",))
_journal("waiting", "bool", None)      # bound by the interpreter (task 13)
