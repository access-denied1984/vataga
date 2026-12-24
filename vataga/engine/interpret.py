"""The interpreter of a scheme: the next decision from the scheme, the facts, the journal and the live settings alone.

`decide` replays the round onto the scheme, finds the position of the token (the start node, the node after the last visit, or the
first visit a `per` fact made stale), and follows the edges from there to the first node that needs something: a step to run,
a wait that holds, a question for the owner or the end. Nothing is stored: the same inputs give the same decisions.

A *question* is a result the scheme routes nowhere (`@owner` after a result that is not `failed`), an `ask` node without `passes`
and an `asked` entry of the daemon or the guard: it stays whatever the facts do. A *gate* is an `ask` with `passes` or an `@owner`
after a `failed` result: it is stale with the `per` facts of its node like any visit.

An *interrupt* is a scheme-level rule by phase: `first` before any stop or question, `before` after a question and before the chain,
`after` the chain unless it ended at a holding wait (a `wait` that is not `interruptible` and whose `until` is false), a question
or the end. A step of a node tagged `releases` is taken as it is: no `before` or `after` interrupt and no stale `per` comes before it. The first true one by `(order, id)` wins; with `return` it is a `Step(to, via=<its via, else its id>)`, an excursion counted under that name, else `to` is entered as a node.
A *return edge* leads to a node on the path; when the node it counts (`limit_of`, else its `from`; when that has no limit, is no ask and no `limit_of` is set, the node it returns to) has used its `max_visits`
(a role node's `rounds` by default), the chain takes that node's `on_limit` instead. A return edge with `counts = false`
skips this limit check.
"""
from dataclasses import replace

from ..dispatch.application import failures
from ..questions import application as questions
from . import cel, journal_facts  # noqa: F401  (registers the journal facts)
from .agent import FAILED
from .decisions import Ask, End, Step, Wait
from .entries import closing_token, token_of
from .fact_registry import fact
from .per import PER, entry_value
from .replay import Live, replay, role_of  # noqa: F401  (Live is re-exported)
from .rounds import NOTHING, begun, last_ended, restart_cut, stopping_of
from .scheme_check import FAILURE_COUNTS, RUNS, _names, answers_questions, failure_asks, is_route
from .vocabulary import HELD

OWNER = "@owner"
# what a condition may read and still be decided without reading the facts of the task: the failures of the journal, and the engine's commit
JOURNAL_ALONE = FAILURE_COUNTS | {"failure_cause", "failure_age", "failed_on", "words_in_row", "engine_commit"}


class Env:
    """The scope of a condition (`cel.Env`): live facts from the facts, journal facts from the replay; `result` and `data` are the
    latest entry of `node` (the `from` node of the edge), `passed()` without an argument is `node`, `waiting` the chain's holding state."""

    def __init__(self, facts, replay_=None, node="", waiting=False):
        self.facts, self.replay, self.node, self.waiting = facts, replay_, node, waiting

    def _latest(self):
        return (self.replay.latest(self.node) if self.replay and self.node else None) or {}

    def name(self, parts):
        head = parts[0]
        if head == "result" and len(parts) == 1:
            return self._latest().get("result") or ""
        if head == "data":
            return ((self._latest().get("data") or {}).get(parts[1])) if len(parts) == 2 else None
        if head == "waiting" and len(parts) == 1:
            return self.waiting
        found = fact(head)
        if found is None or len(parts) != 1:
            return None
        if found.kind == "live":
            return None if found.args else found.read(self.facts)
        return self.call(head, ())

    def call(self, name, args):
        found = fact(name)
        if found is not None and found.kind == "live" and found.args:
            return found.read(self.facts, *args) if len(args) == len(found.args) else None
        if found is None or found.kind != "journal" or self.replay is None:
            return None
        if name == "waiting":
            return self.waiting
        if name == "passed" and not args:
            args = (self.node,)
        try:
            return found.read(self.replay, *args, facts=self.facts) if found.with_facts else found.read(self.replay, *args)
        except (KeyError, TypeError):
            return None


def _true(text, env):
    return cel.evaluate(cel.parse(text), env) is True


def condition(scheme, text, facts, journal, live):
    """Whether the condition `text` of `scheme` that no edge holds (a node's `done_when`) is true now, on the round of `journal`."""
    entries, _ = current_round(scheme, facts, journal)
    return _true(text, Env(facts, replay(scheme, entries, live)))


def current_round(scheme, facts, journal):
    """`(the entries of the round now, the End when no round is to start)`: after an `ended` a scheme with `again_when` starts a new
    round only when that fact is not the value the last round worked on; `starts_when` gates the start of a round only."""
    journal = [x for x in journal if isinstance(x, dict)]      # a torn entry is no entry
    journal = journal[restart_cut(journal):]      # the owner's restart of a stopped task: the rounds before it are history
    last = last_ended(journal)
    ended = journal[last] if last >= 0 and scheme.again_when else None
    entries = journal[last + 1:] if ended else journal
    if begun(entries, scheme.on_end or None):
        return entries, None
    if ended and ended.get("again") == PER[scheme.again_when](facts, entries):
        return entries, End(ended["ended"])
    if scheme.starts_when and not _true(scheme.starts_when, Env(facts)):
        return entries, End(ended["ended"] if ended else NOTHING)
    return entries, None


def active_tokens(scheme, facts, journal, live=None):
    """The tokens that have a decision now: `""` is the main token, a branch is `"<fork id>/<edge id>"`; derived, never stored."""
    if not any(n.kind == "fork" for n in scheme.nodes.values()):
        return [""]
    return list(dict.fromkeys(getattr(d, "token", "") for d in decide(scheme, facts, journal, live)))


def _held(journal, token=""):
    """The question of the daemon or the guard (an `asked` entry) of `token` that no step or start has followed since, else None."""
    for entry in reversed(journal):
        if not isinstance(entry, dict):
            continue
        if ("step" in entry or "started" in entry) and closing_token(entry) == token:
            return None
        if "asked" in entry and token_of(entry) == token:
            return Ask(entry["asked"], dict(entry.get("options") or {}), token) if entry.get("source") in HELD else None
    return None


def standing_question(scheme, entries):
    """`(asked entry, left to the owner)` of the standing question of an ask a failure leads to, else None."""
    if not (asks := failure_asks(scheme)):
        return None
    return failures.standing_question(entries, asks, {id for id, node in scheme.nodes.items() if answers_questions(node)})


class _Chain:
    """The decision from a position, with whether it is a question."""

    def __init__(self, scheme, facts, r):
        self.scheme, self.facts, self.r = scheme, facts, r
        self.question = False
        self.holding = False
        self.forked = ""        # the fork the token arrived at
        self.joined = ""        # the join the token arrived at
        self.source = ""

    def enter(self, node):
        """The token arrives at `node`: run it, hold, ask, end, or pass through a virtual node."""
        for _ in range(len(self.scheme.nodes) + 1):
            spec = self.scheme.nodes[node]
            if spec.kind in RUNS:
                return Step(node)
            if spec.kind == "ask":
                if spec.passes is not None:
                    return Wait(node)
                return self._asked(node)
            if spec.kind == "end":
                return End(spec.reason or self._reason(node))
            if spec.kind == "wait" and not _true(spec.until or "false", Env(self.facts, self.r, self.source)):
                self.holding = not spec.interruptible
                return Wait(node)
            if spec.kind in ("wait", "xor"):
                edge = self.choose(node)
                target = self.route(edge) if edge else OWNER
                if target == OWNER:
                    return self._owner(node)
                self.source, node = node, target
                continue
            if spec.kind == "fork":
                self.forked = node
            elif spec.kind == "join":
                self.joined = node
            return Wait(node)
        return Ask(node, {})

    def _reason(self, node):
        last = self.r.path[-1] if self.r.path else None
        return f"{last.node}: {last.entry.get('result')}" if last else node

    def _answering(self, id):
        spec = self.scheme.nodes.get(id)
        return spec is not None and answers_questions(spec)

    def _answers(self, node):
        """The verdicts of the role `node` runs that answer a question (`roles.<r>.answers`)."""
        live = self.r.live
        return getattr(live, "answers", lambda role: ("answer",))(role_of(self.scheme.nodes[node], live))

    def _asked(self, node):
        """The token arrives at the ask `node`: the answering role runs for it while the ask's edge to that role holds and the role has
        visits left, else the owner is asked; once the role has run for it and left it open, the owner is."""
        latest = self.r.path[-1].entry if self.r.path else {}
        if latest.get("answers") == node:
            return self._owners_question(node, latest)
        standing = standing_question(self.scheme, self.r.entries)
        if standing and standing[0]["asked"] == node and standing[1]:
            self.question = True
            return Ask(node, dict.fromkeys(self.scheme.nodes[node].options, ""))
        env = Env(self.facts, self.r, node)
        for edge in self.scheme.edges_from(node):
            if is_route(self.scheme, edge) and _true(edge.when, env):
                limit = self.limit(edge.to)
                if limit is None or self._used(edge.to) < limit:
                    return Step(edge.to, answers=node, uncounted=not edge.counts)
        self.question = True
        return Ask(node, dict.fromkeys(self.scheme.nodes[node].options, ""))

    def _owners_question(self, asker, entry):
        """The question of `asker` that the answering role (its `entry`) did not answer: the owner's, with the same options."""
        self.question = True
        return Ask(asker, dict.fromkeys(self.scheme.nodes[asker].options, ""), reason=questions.owner_note(entry))

    def choose(self, node):
        """The first edge from `node` whose condition holds, else its default edge, else None. The edge of an ask to the answering role
        says who is asked, not where an answer leads: it is no edge to leave by."""
        env = Env(self.facts, self.r, node)
        ask = self.scheme.nodes[node].kind == "ask"
        return next((e for e in self.scheme.edges_from(node) if not (ask and is_route(self.scheme, e)) and (not e.when or _true(e.when, env))), None)

    def is_return(self, edge):
        return edge.return_ or edge.to in self.r.path_nodes()

    def limit(self, node):
        """The visits `node` may have: its `max_visits`, for a role node else its role's `rounds`; None is no limit."""
        spec = self.scheme.nodes.get(node)
        if spec is None:
            return None
        if spec.max_visits is not None:
            return spec.max_visits
        return self.r.live.rounds(role_of(spec, self.r.live)) if spec.kind == "role" else None

    def _used(self, node):
        """The visits of `node` that count against its limit. For an answering role they are the runs of the question it answers now that gave
        no answer (a result outside its `answers`: failed, changed, invalid, a retry): the runs since its last answer or escalation, not the answers of the round (ADR 0003)."""
        if not self._answering(node) or self.scheme.nodes[node].kind != "role":
            return self.r.visits(node)
        spent = 0
        runs = self.r.history(node)      # not the path: a walk back cuts from it the runs and the asker's result
        asker = runs[-1].get("answers") if runs else None
        if asker in self.scheme.nodes:
            runs = self.r.history_since(node, asker)      # a new question of the asker starts the count again
        answers = self._answers(node)
        for entry in reversed(runs):
            if entry.get("result") in answers:
                break
            spent += not entry.get("uncounted")
        return spent

    def route(self, edge):
        """Where `edge` leads: the `on_limit` of the node it counts when it is a return edge and that node has used its visits (no `on_limit`: the owner)."""
        if self.is_return(edge) and edge.counts:
            counted = edge.limit_of or edge.from_
            limit = self.limit(counted)
            if limit is None and not edge.limit_of and self.scheme.nodes[edge.from_].kind in ("action", "command") and self.scheme.nodes[edge.to].kind == "role":
                counted = edge.to       # an edge of an old pin leaves an action (checks) that has no limit: the role it returns to bounds it by its `rounds`
                limit = self.limit(counted)
            if limit is not None and self._used(counted) >= limit:
                return self.scheme.nodes[counted].on_limit or OWNER
        return edge.to

    def _owner(self, node):
        entry = self.r.latest(node) or {}
        self.question = entry.get("result") != FAILED
        return Ask(node, {})

    def leave(self, node):
        """The token leaves `node` by its first true edge."""
        edge = self.choose(node)
        target = self.route(edge) if edge else OWNER
        entry = (self.r.latest(node) or {}) if self._answering(node) else {}
        asker = entry.get("answers")
        if asker in self.scheme.nodes and target == node:
            return Step(node, answers=asker, uncounted=not edge.counts)        # the answering role retries the same question; a spent limit routes elsewhere and the owner gets the question below
        if asker in self.scheme.nodes and (target == OWNER or not (self.scheme.nodes[asker].kind == "role" and entry.get("result") in self._answers(node))):
            return self._owners_question(asker, entry)      # an ask's answer is recorded as the ask's own result: none was
        if target == OWNER:
            return self._owner(node)
        self.source = node
        ahead = self.enter(target)
        if isinstance(ahead, Step) and ahead.name == edge.to and is_route(self.scheme, edge):
            return replace(ahead, answers=node, uncounted=not edge.counts)
        if isinstance(ahead, Step) and ahead.name == edge.to and not edge.counts:
            return replace(ahead, uncounted=True)
        return ahead


def _stale(scheme, facts, r, entries, settled):
    """The index of the first settled visit with a `per` fact whose recorded value is not its value now."""
    for i, visit in enumerate(r.path):
        if i >= settled:
            break
        for name in scheme.nodes[visit.node].per:
            found = fact(name)
            if found is not None and found.per is not None and entry_value(visit.entry, name) != found.per.now(facts, entries):
                return i
    return None


def _interrupt(scheme, facts, r, phase, waiting=False):
    """The decision of the first true interrupt of `phase` by `(order, id)`, else None."""
    env = Env(facts, r, "", waiting)
    for one in sorted(scheme.interrupts, key=lambda i: (i.order, i.id)):
        if one.phase == phase and _true(one.when, env):
            if one.return_ and scheme.nodes[one.to].kind in RUNS:
                return Step(one.to, via=one.via or one.id)
            return _Chain(scheme, facts, r).enter(one.to)
    return None


def _read_by(text):
    calls, names = _names(text)
    return calls | names


def waits_out_failures(scheme):
    """Whether an interrupt of the scheme reads how often a step failed: the scheme says what a failure does, so the engine asks nobody."""
    return any(_read_by(one.when) & FAILURE_COUNTS for one in scheme.interrupts)


def held_by_journal(scheme, facts, journal, live):
    """The wait a `first` interrupt holds the task at (`_interrupted_by_journal`), else None."""
    node, env = _interrupted_by_journal(scheme, facts, journal, live)
    return node if node and node.kind == "wait" and not _true(node.until or "false", env) else None


def asked_by_journal(scheme, facts, journal, live):
    """The ask a failure leads to when a `first` interrupt that holds now (`_interrupted_by_journal`) leads there, else None."""
    node, _env = _interrupted_by_journal(scheme, facts, journal, live)
    return node.id if node and node.id in failure_asks(scheme) else None


def _interrupted_by_journal(scheme, facts, journal, live):
    """`(the node the first `first` interrupt that holds leads to, the scope it was decided in)`, decided from the journal and the facts'
    `engine_commit` and `now` alone; `(None, None)` when none holds, or when an interrupt before it needs the facts of the task. The owner's
    Stop and an ended round's own end come first."""
    journal = [x for x in journal if isinstance(x, dict)]
    if stopping_of(journal):
        return None, None
    journal = journal[restart_cut(journal):]
    entries = journal[last_ended(journal) + 1:] if scheme.again_when else journal
    r = replay(scheme, entries, live)
    if r.ended:
        return None, None
    env = Env(facts, r)
    for one in sorted(scheme.interrupts, key=lambda i: (i.order, i.id)):
        if one.phase != "first":
            continue
        if not _read_by(one.when) <= JOURNAL_ALONE:
            return None, None
        if _true(one.when, env):
            return scheme.nodes[one.to], env
    return None, None


def _after(scheme, facts, r, chain, decision):
    """The `after` interrupts act on a step or a wait the chain ended at, not on a question, the end or a holding wait."""
    if chain.question or chain.holding or isinstance(decision, End):
        return decision
    return _interrupt(scheme, facts, r, "after", chain.holding) or decision


def _branch(scheme, facts, r, journal, fork, edge):
    """`(the decision of the token of `edge`, whether it arrived at its join)`; the decision is None for a token waiting at the join."""
    token = f"{fork}/{edge.id}"
    view = r.view(token)
    chain = _Chain(scheme, facts, view)
    last = view.path[-1] if view.path else None
    if held := _held(journal, token):
        return held, False
    if last is not None and last.entry.get("token") == token:
        decision = chain.leave(last.node)
    else:
        chain.source = fork
        decision = chain.enter(edge.to)
    if chain.joined:
        return None, True
    return (decision if isinstance(decision, End) else replace(decision, token=token)), False


def _tokens(scheme, facts, r, journal, chain):
    """The decisions of the tokens of the fork the main chain arrived at: one per active branch; when every branch is at the join,
    the main chain continues from the join's edges."""
    fork = chain.forked
    out, arrived = [], 0
    branches = scheme.edges_from(fork)
    for edge in branches:
        decision, at_join = _branch(scheme, facts, r, journal, fork, edge)
        if isinstance(decision, End):
            return [decision]
        arrived += at_join
        if decision is not None:
            out.append(decision)
    join = next((id for id in sorted(scheme.nodes) if scheme.nodes[id].kind == "join" and scheme.nodes[id].join_of == fork), fork)
    if branches and arrived == len(branches):
        chain.forked = ""
        ahead = chain.leave(join)
        if chain.forked:
            return _tokens(scheme, facts, r, journal, chain)
        return [ahead] if chain.question else [_after(scheme, facts, r, chain, ahead)]
    return out or [Wait(join)]


def _finish(scheme, facts, r, journal, chain, decision):
    return _tokens(scheme, facts, r, journal, chain) if chain.forked else [_after(scheme, facts, r, chain, decision)]


def decide(scheme, facts, journal, live):
    journal = [x for x in journal if isinstance(x, dict)]
    if stopping_of(journal):
        return [Wait("stopping")]       # the owner's Stop is open: no step starts
    entries, stopped = current_round(scheme, facts, journal)
    r = replay(scheme, entries, live)
    if first := _interrupt(scheme, facts, r, "first"):
        return [first]
    if stopped:
        return [stopped]
    if r.ended:
        return [End(r.ended)]
    if asked := _held(journal):
        return [asked]
    chain = _Chain(scheme, facts, r)
    if standing := standing_question(scheme, entries):      # it holds the task, however old the failure is
        name, left = standing[0]["asked"], standing[1]
        if not left and r.path and r.path[-1].entry.get("answers") == name:
            return [chain.leave(r.path[-1].node)]
        return [chain._asked(name)]
    if not r.path:
        ahead = chain.enter(scheme.start)
        ended = False
    else:
        last = r.path[-1]
        ahead = chain.leave(last.node)
        ended = isinstance(ahead, End)
    if chain.question:
        return [ahead]      # a question stays whatever the facts do
    if isinstance(ahead, Step) and "releases" in scheme.nodes[ahead.name].tags:
        return [ahead]      # what the run holds is given back first; the facts are read again after its result
    if before := _interrupt(scheme, facts, r, "before"):
        return [before]
    if not r.path:
        return _finish(scheme, facts, r, journal, chain, ahead)
    if ended:
        return [ahead]      # the end of a round ignores `per`
    edge = chain.choose(last.node)
    settled = len(r.path)
    if edge is not None and chain.is_return(edge):      # the return re-runs the visits after its target: only those before it can be stale
        settled = max((i for i, visit in enumerate(r.path) if visit.node == edge.to), default=settled - 1)
    cut = _stale(scheme, facts, r, entries, settled)
    if cut is None:
        return _finish(scheme, facts, r, journal, chain, ahead)
    node = r.path[cut].node
    del r.path[cut:]
    chain = _Chain(scheme, facts, r)
    return _finish(scheme, facts, r, journal, chain, chain.enter(node))
