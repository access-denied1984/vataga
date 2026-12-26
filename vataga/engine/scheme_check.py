"""The scheme check (spec §9): the graph part (ends, reachability, defaults, cycles, limits) and the semantic part
(expressions, registries, branch rules). Pure."""
import importlib
from dataclasses import dataclass

from ..questions import application as questions
from . import answer_check, cel, question_check
from . import journal_facts  # noqa: F401  (registers the journal facts)
from .fact_registry import FACTS
from .agent import FAILED
from .replay import ROLE_SETTING, role_of
from .plan_steps import STEP
from .vocabulary import APPROVALS, OWNER as NO_ROLE

OWNER = "@owner"
RUNS = ("role", "action", "command")      # the node kinds that run a step
VIRTUAL = ("xor", "wait", "fork", "join")      # the node kinds the token passes or holds at without a step
ANSWERING = "{setting:questions.answered_by}"      # the `role` of the node that answers questions before the owner
APPROVAL, DECISION = "approval", "decision"        # the authority of an ask
# the facts that say how often a step failed: an interrupt that reads one says what a failure does
FAILURE_COUNTS = frozenset({"failures_in_row", "aborts_in_row"})
# what a condition may read and still be decided without reading the facts of the task: the failures of the journal, and the engine's commit
JOURNAL_ALONE = FAILURE_COUNTS | {"failure_cause", "failure_age", "failed_on", "words_in_row", "engine_commit"}


@dataclass(frozen=True)
class Problem:
    level: str      # "error" | "warning"
    path: str       # like `workflows.task.edges.reviewer: no_go`
    key: str
    message: str


def _walk(expr):
    yield expr
    for value in vars(expr).values():
        for item in (value if isinstance(value, tuple) else (value,)):
            if hasattr(item, "__dataclass_fields__"):
                yield from _walk(item)


def _names(text):
    """(calls, names) of a condition: the called functions and the first parts of the names it reads."""
    calls, names = set(), set()
    for e in _walk(cel.parse(text)):
        if isinstance(e, cel.Call):
            calls.add(e.name)
        elif isinstance(e, cel.Name):
            names.add(e.parts[0])
    return calls, names


MOVED = "result == 'base moved'"      # the `when` of an edge that only follows a real move of the base or the head


MERGED = ("result == 'behind'", "result == 'changed'", "result == 'still off'")      # the `when` of an edge back from a merge: it saw the target move, or another part of the task merged
MERGES = ("merge", "merge locally")
TAKEN_IN = "result == 'moved'"        # the `when` of the edge of a `push` that takes in back to itself: each turn needs a new push of somebody else


def _moves(scheme, e):
    """Whether the edge `e` only follows a real move of what its step read: `base moved`, `behind`, `changed` or `still off` of a merge, or `moved` of a `push` that takes in."""
    node = scheme.nodes.get(e.from_)
    action = node is not None and node.kind == "action"
    return (e.when == MOVED or (e.when in MERGED and action and (node.do or node.id) in MERGES)
            or (e.when == TAKEN_IN and action and (node.do or node.id) == "push" and bool(node.args.get("take_in"))))


def _counted(text, ask):
    """Whether the condition `text` holds only while `visits(ask)` is below a number: that comparison, alone or a side of `&&`."""
    def below(e):
        if isinstance(e, cel.And):
            return below(e.left) or below(e.right)
        return (isinstance(e, cel.Cmp) and e.op == "<" and isinstance(e.left, cel.Call) and e.left.name == "visits"
                and [a.value for a in e.left.args if isinstance(a, cel.Lit)] == [ask] and isinstance(e.right, cel.Lit))
    found = _parsed(text)
    return found is not None and below(found)


def _answered_a_counted_number_of_times(scheme, ask):
    """the answering role gets the ask `ask`, by edges that each count its visits, so past them every turn needs an answer
    of the owner: a cycle through it is no unbounded loop. An ask with no edge to that role is not taken for one."""
    routes = [e for e in scheme.edges if e.from_ == ask and is_route(scheme, e)]
    return scheme.nodes[ask].kind == "ask" and bool(routes) and all(_counted(e.when, ask) for e in routes)


def _successors(scheme, loops=True):
    """`{node: targets}`; without `loops` the edges that bound themselves are left out, so a cycle through them needs no limited node: those that follow
    a move (`_moves`: each return needs a move of what the step read) and those of an ask the answering role gets a counted number of times."""
    out = {id: [] for id in scheme.nodes}
    for e in scheme.edges:
        if e.from_ in out and (loops or not (_moves(scheme, e) or _answered_a_counted_number_of_times(scheme, e.from_))):
            out[e.from_].append(e.to)
    return out


def _reach(roots, out):
    seen, stack = set(), [r for r in roots if r in out]
    while stack:
        id = stack.pop()
        if id in seen:
            continue
        seen.add(id)
        stack.extend(t for t in out[id] if t in out)
    return seen


def _cycle(nodes, out):
    """One cycle of the graph restricted to `nodes` as a list of ids, or None. Iterative three-colour DFS."""
    state, parent = {}, {}
    for root in sorted(nodes):
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(sorted(t for t in out[root] if t in nodes)))]
        while stack:
            id, it = stack[-1]
            for t in it:
                if state.get(t) == 1:
                    cycle, cur = [t], id
                    while cur != t:
                        cycle.append(cur)
                        cur = parent[cur]
                    return cycle[::-1]
                if t not in state:
                    state[t], parent[t] = 1, id
                    stack.append((t, iter(sorted(u for u in out[t] if u in nodes))))
                    break
            else:
                state[id] = 2
                stack.pop()
    return None


def check_graph(scheme, live):
    top = f"workflows.{scheme.name}"
    nodes, problems = scheme.nodes, []

    def err(path, key, message, level="error"):
        problems.append(Problem(level, path, key, message))

    if scheme.start not in nodes:
        err(top, "start", f"start names no node: {scheme.start}")
    for e in sorted(scheme.edges, key=lambda e: e.id):
        path = f"{top}.edges.{e.id}"
        if e.from_ not in nodes:
            err(path, "from", f"names no node: {e.from_}")
        if e.to not in nodes and e.to != OWNER:
            err(path, "to", f"names no node: {e.to}")
        if e.when and e.from_ in nodes and nodes[e.from_].kind == "fork":
            err(path, "when", f"an edge of the fork {e.from_} carries no when")
        # the mark goes from the edge to the step it leads to: neither a passed node nor a node without a step carries it
        if not e.counts and e.from_ in nodes and nodes[e.from_].kind in VIRTUAL:
            err(path, "counts", f"an edge of the {nodes[e.from_].kind} node {e.from_} cannot be uncounted")
        elif not e.counts and (e.to == OWNER or e.to in nodes and nodes[e.to].kind not in RUNS):
            err(path, "counts", f"an uncounted edge leads to a node that runs a step, {e.to} is none")

    for id in sorted(nodes):
        node, path = nodes[id], f"{top}.nodes.{id}"
        mine = [e for e in scheme.edges if e.from_ == id]
        if any(e.when for e in mine):
            defaults = [e for e in mine if not e.when]
            # a node with results needs a default only for a result no guard takes (`_untaken`, which knows the results)
            if len(defaults) > 1 or not defaults and node.kind not in (*RUNS, "ask"):
                err(path, "edges", f"{id} has {len(defaults)} edges without when, it needs exactly one (the default)")
        if node.on_limit:
            target = nodes.get(node.on_limit)
            if target is None:
                err(path, "on_limit", f"names no node: {node.on_limit}")
            elif target.kind != "ask":
                err(path, "on_limit", f"on_limit {node.on_limit} is a {target.kind} node, it must be an ask")
        elif not answers_questions(node):      # past the limit of an answering node the owner gets the asker's question
            rounds = node.kind == "role" and not _unresolved(node, live) and live.rounds(role_of(node, live)) is not None
            if node.max_visits is not None or rounds:
                err(path, "on_limit", f"{id} has a limit and no on_limit: nothing says who is asked past it")

    out = _successors(scheme)
    roots = [scheme.start] + [i.to for i in scheme.interrupts] + [i.after_abort for i in scheme.interrupts]
    for node in nodes.values():
        roots += [node.on_limit, *node.resets]
    reached = _reach(roots, out)
    for id in sorted(set(nodes) - reached):
        err(f"{top}.nodes.{id}", "id", f"{id} is not reachable from start, an interrupt, an on_limit or resets")

    # a node leaves through its edges and through its on_limit; the owner and an end are terminals
    leaving = {id: out[id] + ([nodes[id].on_limit] if nodes[id].on_limit else []) for id in nodes}
    back = {id: [] for id in nodes}
    for id, targets in leaving.items():
        for t in targets:
            if t in back:
                back[t].append(id)
    finish = [id for id, n in nodes.items() if n.kind == "end" or OWNER in leaving[id]]
    ok, stack = set(), list(finish)
    while stack:
        id = stack.pop()
        if id not in ok:
            ok.add(id)
            stack.extend(back[id])
    for id in sorted(set(nodes) - ok):
        err(f"{top}.nodes.{id}", "id", f"{id} reaches no end")

    def limited(node):
        if answers_questions(node):
            # the owner answers: the node is a wait for the owner, no role runs it again; else a role at its rounds gives the question it was
            # given to the owner (`interpret`: a spent limit of an answering node has no `on_limit`)
            return _unresolved(node, live) or role_of(node, live) == NO_ROLE or live.rounds(role_of(node, live)) is not None
        has_limit = node.max_visits is not None or (node.role and (_unresolved(node, live) or live.rounds(role_of(node, live)) is not None))
        return bool(has_limit and node.on_limit and node.on_limit in nodes and nodes[node.on_limit].kind == "ask")

    free = {id for id, n in nodes.items() if not limited(n)}
    cycle = _cycle(free, _successors(scheme, loops=False))
    if cycle:
        err(top, "edges", "cycle without a limited node: " + " -> ".join(cycle + cycle[:1]))

    for i in scheme.interrupts:
        if not i.return_:
            continue
        path = f"{top}.interrupts.{i.id}"
        calls, names = _names(i.when)
        target = nodes.get(i.to)
        if "fired" not in calls and not (target and names & set(target.resets)):
            err(path, "when", "an interrupt that returns is bounded by neither fired(...) nor a fact its target changes",
                "warning")
    return problems


COMMAND_RESULTS = ("ok", "failed", "timeout")
ENGINE_ROLE_RESULTS = (FAILED,)      # the results the engine gives a role run beside its verdicts
NO_PROGRESS = questions.NO_PROGRESS     # the engine's result for a run of a role of `questions.no_progress_roles` that asked with no work and no decision
FORBIDDEN_WORD = "forbidden word"
NOT_COMMITTED = "not committed"      # the engine's result for a `done` of a role that writes code that left files in no commit
CHANGED = "changed"                  # the engine's result for a run of a role that writes no code and left the worktree changed (a moved head, new paths)
COMMAND_WORDS = ("folder", "branch", "head", "ref")      # the `{word}`s of a command's `run`, beside `{file:PATH}` and `{env:NAME}`


def _actions():
    from .run import ACTIONS      # run imports settings, which imports this module's callers
    return ACTIONS


def _conditions(scheme):
    """Every condition of the scheme as (path, key, text, the edge's `from` node or None)."""
    top = f"workflows.{scheme.name}"
    found = [(top, "starts_when", scheme.starts_when, None)]
    for e in scheme.edges:
        found.append((f"{top}.edges.{e.id}", "when", e.when, e.from_))
    for i in scheme.interrupts:
        found.append((f"{top}.interrupts.{i.id}", "when", i.when, None))
    for id, n in scheme.nodes.items():
        found += [(f"{top}.nodes.{id}", key, getattr(n, key), None) for key in ("until", "done_when")]
    return [c for c in found if c[2]]


def _parsed(text):
    try:
        return cel.parse(text)
    except cel.CelError:
        return None


def _do(node):
    return node.do or node.id


def engine_results(live, role):
    """The results the engine may give a run of `role` beside its verdicts: `failed`, `no progress` for a role of `questions.no_progress_roles`,
    `not committed` for a role that writes code, and `changed` for a role that writes no code and leaves the worktree changed (the engine overrides a run's verdict to `changed` only then)."""
    roles = live.setting("questions.no_progress_roles")
    results = ENGINE_ROLE_RESULTS + ((NO_PROGRESS,) if isinstance(roles, (list, tuple)) and role in roles else ())
    return results + (NOT_COMMITTED,) if live.writes_code(role) else results + (CHANGED,)


def _step_results(scheme, node):
    """The engine's results a role node has only when an edge of it names them: `step`, of a run that was given one step of a plan, and
    `forbidden word`, of a run whose answer is given back. A scheme with no edge for the latter records the answer."""
    named = _named_results(scheme, node)
    return tuple(result for result in (STEP, FORBIDDEN_WORD) if result in named)


def _check_words(live, role):
    return getattr(live, "check_words", lambda role: ())(role)


def _node_words(live, node, role):
    """The results the check of `role` gives beside its verdicts, and for an answering node those of the answer check whatever the role's check."""
    words = _check_words(live, role)
    return words + tuple(w for w in (answer_check.NONE, answer_check.INVALID) if w not in words) if answers_questions(node) else words


def _domain(scheme, live, node):
    """The results an edge guard may name for the node it leaves, empty when the node has no closed domain."""
    if node is None:
        return ()
    if node.kind == "role":
        role = role_of(node, live)
        verdicts = tuple(live.verdicts(role) or ())
        return verdicts + engine_results(live, role) + _step_results(scheme, node) + _node_words(live, node, role) if verdicts else ()      # no verdicts: no closed domain (the owner answers, or the role is per repository)
    if node.kind == "action":
        found = _actions().get(_do(node))
        return tuple(sorted(found.results)) if found else ()
    if node.kind == "command":
        return COMMAND_RESULTS
    if node.kind == "ask":
        return tuple(node.options)
    return ()


class _Scope:
    """The scope of one condition for `cel.check`: the registry's facts, the journal facts with their argument kinds, and in an edge
    guard `result` (typed by the domain of the node the edge leaves) and `data.<k>`."""

    def __init__(self, scheme, live, edge_from=None):
        self.scheme, self.live, self.edge_from = scheme, live, edge_from
        self.in_edge = edge_from is not None
        self.domain = _domain(scheme, live, scheme.nodes.get(edge_from)) if self.in_edge else ()

    def name(self, parts):
        head = parts[0]
        if self.in_edge and head == "result" and len(parts) == 1:
            return cel.Sig("string", enum=self.domain)
        if self.in_edge and head == "data" and len(parts) == 2:
            return cel.Sig("any")
        found = FACTS.get(head)
        if found is None or len(parts) != 1:
            return None
        if found.kind == "live":
            return None if found.args else cel.Sig(found.type, found.nullable, found.enum)      # a live fact with args is only called
        if not found.args or (head == "passed" and self.in_edge):
            return cel.Sig(found.type)
        return None

    def call(self, name, args):
        found = FACTS.get(name)
        if found is None or (found.kind != "journal" and not (found.kind == "live" and found.args)):
            return None
        if name == "passed" and not args and self.in_edge:
            return cel.Sig("bool")
        if len(args) != len(found.args):
            raise cel.CelError(f"{name} takes {len(found.args)} argument(s), got {len(args)}", getattr(args[0], "at", 0) if args else 0)
        for kind, arg in zip(found.args, args):
            if not (isinstance(arg, cel.Lit) and isinstance(arg.value, str)):
                raise cel.CelError(f"{name}: a {kind} argument is a string literal", arg.at)
            self.argument(name, kind, arg)
        if name == "setting" and isinstance(self.live.setting(args[0].value), bool):
            return cel.Sig("bool")      # the value is read as it is: a boolean setting is no string
        if name == "setting" and isinstance(self.live.setting(args[0].value), (list, tuple)):
            return cel.Sig("list<string>")      # a list setting is one: `data('node', 'key') in setting('...')`
        # a call cannot be guarded by `!= null`, so its result is checked as the plain type
        return cel.Sig(found.type, enum=found.enum)

    def argument(self, name, kind, arg):
        value = arg.value
        if kind == "node" and value not in self.scheme.nodes:
            raise cel.CelError(f"{name}: {value!r} names no node", arg.at)
        if kind == "interrupt" and value not in {i.id for i in self.scheme.interrupts}:
            raise cel.CelError(f"{name}: {value!r} names no interrupt", arg.at)
        if kind == "setting":
            from . import settings_view
            if not self.live.setting_known(value):
                raise cel.CelError(f"{name}: {value!r} is not a known setting", arg.at)
            if settings_view.secret(value, None):
                raise cel.CelError(f"{name}: {value!r} is a secret and no condition reads it", arg.at)


def _tags():
    try:
        return importlib.import_module(f"{__package__}.tags").TAGS
    except (ImportError, AttributeError):
        return None


def _named(expr):
    """(called function names, first parts of names) of a parsed condition."""
    calls, names = set(), set()
    for e in _walk(expr):
        if isinstance(e, cel.Call):
            calls.add(e.name)
        elif isinstance(e, cel.Name):
            names.add(e.parts[0])
    return calls, names


def _used(scheme):
    """[(path, key, fact)] for every registered fact a condition names."""
    found = []
    for path, key, text, _ in _conditions(scheme):
        expr = _parsed(text)
        if expr is not None:
            found += [(path, key, FACTS[n]) for n in sorted(set().union(*_named(expr))) if n in FACTS]
    return found


def facts_used(scheme):
    """The registered facts the conditions name; kept on the scheme (it does not change): a list builds a flow for each row."""
    found = scheme.__dict__.get("_facts_used")
    if found is None:
        found = {fact.name: fact for _, _, fact in _used(scheme)}
        named = [n.why_from for n in scheme.nodes.values() if n.kind in ("wait", "ask")]
        named += [n.args.get("why_from") for n in scheme.nodes.values() if n.kind == "action" and _do(n) == "comment"]
        found.update({name: FACTS[name] for name in named if isinstance(name, str) and name in FACTS})
        object.__setattr__(scheme, "_facts_used", found)
    return found


def _host_methods(scheme):
    """[(path, key, method)]: the host methods of the action nodes and of the live facts the conditions name."""
    top = f"workflows.{scheme.name}"
    found = []
    for id in sorted(scheme.nodes):
        node = scheme.nodes[id]
        action = _actions().get(_do(node)) if node.kind == "action" else None
        found += [(f"{top}.nodes.{id}", "do", m) for m in (action.needs_host if action else ())]
    for path, key, fact in _used(scheme):
        if fact.kind == "live":
            found += [(path, key, p[len("host."):]) for p in fact.ports if p.startswith("host.")]
    return found


def needs_host(scheme):
    return tuple(sorted({m for _, _, m in _host_methods(scheme)}))


def _possible(expr, result, passes=None):
    """Possible truth values with result fixed to `result`; other inputs are unknown. With `passes`, the results that pass the node, `passed()` is known too."""
    if isinstance(expr, cel.Not):
        return {not value for value in _possible(expr.expr, result, passes)}
    if isinstance(expr, (cel.And, cel.Or)):
        left, right = _possible(expr.left, result, passes), _possible(expr.right, result, passes)
        if isinstance(expr, cel.And):
            return {a and b for a in left for b in right}
        return {a or b for a in left for b in right}
    if isinstance(expr, cel.Lit) and isinstance(expr.value, bool):
        return {expr.value}
    if passes is not None and isinstance(expr, cel.Call) and expr.name == "passed" and not expr.args:
        return {result in passes}
    if isinstance(expr, cel.Cmp):
        def value(part):
            if isinstance(part, cel.Name) and part.parts == ("result",):
                return result
            if isinstance(part, cel.Lit):
                return part.value
            if isinstance(part, cel.ListLit) and all(isinstance(item, cel.Lit) for item in part.items):
                return [item.value for item in part.items]
            raise ValueError
        try:
            a, b = value(expr.left), value(expr.right)
            if expr.op == "in":
                return {isinstance(a, str) and isinstance(b, (list, tuple)) and a in b}
            return {cel._compare(expr.op, a, b)}
        except ValueError:
            pass
    return {True, False}


def _never_given(scheme, node, result):
    """Whether no code gives `node` the result: a question check never returns its word, and a `setup` that an interrupt enters is run again by it
    before any edge is read, so its `failed` is followed nowhere."""
    if node.kind == "role" and result == question_check.NONE:
        return True
    return node.kind == "action" and _do(node) == "setup" and result == FAILED and any(i.to == node.id for i in scheme.interrupts)


def _untaken(scheme, live, node, path, err):
    """Every result of a step or an ask has an edge that takes it whatever else holds: its default edge, or a guard that is true for that result."""
    if node.kind not in (*RUNS, "ask") or node.kind == "role" and _unresolved(node, live):      # checked for each repository
        return
    if answers_questions(node) and role_of(node, live) == NO_ROLE:
        return      # the owner answers: no role runs this node
    # the edge of an ask to the answering role says who is asked, not where an answer leads
    mine = [e for e in scheme.edges if e.from_ == node.id and not (node.kind == "ask" and is_route(scheme, e))]
    if any(not e.when for e in mine):
        return
    key = "options" if node.kind == "ask" else "edges"
    domain = _domain(scheme, live, node)
    if not domain:
        err(path, key, f"{node.id} has no edge without when, and its results are not known")
        return
    passes = node.passes if node.passes is not None else live.passes(role_of(node, live))
    guards = [g for g in (_parsed(e.when) for e in mine) if g is not None]
    for result in domain:
        if not _never_given(scheme, node, result) and not any(_possible(g, result, passes) == {True} for g in guards):
            err(path, key, f"no edge takes the result {result!r} of {node.id}")


def _stands_for(edge, ask):
    """Whether the guard of `edge` calls `stands(<ask>)`: the edge goes on only on an answer of `ask` that holds, so it passes the ask by its answer."""
    expr = _parsed(edge.when) if edge.when else None
    return expr is not None and any(isinstance(e, cel.Call) and e.name == "stands" and any(isinstance(a, cel.Lit) and a.value == ask for a in e.args)
                                    for e in _walk(expr))


def _needs_call(expr, name, args):
    """Whether `expr` can hold only while `<name>(<args>)` holds: the call itself, either side of `&&`, both sides of `||`."""
    if isinstance(expr, cel.And):
        return _needs_call(expr.left, name, args) or _needs_call(expr.right, name, args)
    if isinstance(expr, cel.Or):
        return _needs_call(expr.left, name, args) and _needs_call(expr.right, name, args)
    return isinstance(expr, cel.Call) and expr.name == name and [a.value for a in expr.args if isinstance(a, cel.Lit)] == list(args)


def _goes_back(scheme, edge, guard):
    """Whether `edge` only returns the answering role's answer to the node that asked: it opens no path that node does not have itself."""
    return answers_questions(scheme.nodes[edge.from_]) and _needs_call(guard, "came_from", (edge.from_, edge.to))


def _dominated(scheme, ask, target):
    """Whether every path from start to `target` passes `ask`: without the ask the target is unreachable. An edge guarded by `stands(<ask>)` passes it."""
    out = {id: [] for id in scheme.nodes}
    for e in scheme.edges:
        if e.from_ in out and e.from_ != ask and not _stands_for(e, ask):
            out[e.from_].append(e.to)
    return target not in _reach([scheme.start], out)


def _published_unreviewed(scheme, live, err):
    """Nothing a role wrote is published before its review. No path leads from a role that writes code to a node tagged `publishes` without
    passing a node tagged `pr_review`, where the workflow has one; an edge whose guard needs `stands(<that node>)` to hold passes it. An answer of
    the answering role goes back to whoever asked."""
    nodes = scheme.nodes
    reviews = {id for id, node in nodes.items() if "pr_review" in node.tags}
    if not reviews:
        return
    out = {id: [node.on_limit] if node.on_limit else [] for id, node in nodes.items()}
    for e in scheme.edges:
        guard = _parsed(e.when) if e.when else None
        if e.from_ in out and not any(_needs_call(guard, "stands", (review,)) for review in reviews) and not _goes_back(scheme, e, guard):
            out[e.from_].append(e.to)
    out.update({id: [] for id in reviews})
    writers = [id for id, node in nodes.items() if node.kind == "role" and not _unresolved(node, live) and live.writes_code(role_of(node, live))]
    for id in sorted(_reach([target for writer in writers for target in out[writer]], out)):
        if "publishes" in nodes[id].tags:
            err(f"workflows.{scheme.name}.nodes.{id}", "tags",
                f"{id} publishes and a role that writes code reaches it without passing the review ({', '.join(sorted(reviews))})")


def answers_questions(node):
    """Whether `node` runs the role that answers questions before the owner."""
    return node.kind == "role" and node.role == ANSWERING


def failure_asks(scheme):
    """The ask nodes a `first` interrupt that reads how often a step failed leads to. Their question holds the task until it is answered,
    `retry` of one puts the task back where it was, and it needs no edge to the answering role."""
    return frozenset(one.to for one in scheme.interrupts if one.phase == "first" and one.to in scheme.nodes
                     and scheme.nodes[one.to].kind == "ask" and set().union(*_names(one.when)) & FAILURE_COUNTS)


def is_route(scheme, edge):
    """Whether `edge` sends a question to the answering role: it leads to an answering node and its condition asks `role_answers`."""
    expr = _parsed(edge.when) if edge.when and edge.to in scheme.nodes and answers_questions(scheme.nodes[edge.to]) else None
    return expr is not None and "role_answers" in _named(expr)[0]


def _approvals(scheme):
    """The ask nodes the actions of the scheme name as what approves their write."""
    actions = _actions()
    return {node.requires or (actions[_do(node)].approved_by if _do(node) in actions else "")
            for node in scheme.nodes.values() if node.kind == "action"}


def authority(scheme, ask_id, declared=None):
    """`approval` for an ask an action's `requires` or `approved_by` names, else what `declared` (`questions.authorities`) says, else
    `decision`: who may answer it."""
    return APPROVAL if ask_id in _approvals(scheme) else (declared or {}).get(ask_id, DECISION)


def _authorities(scheme, live, err):
    """Every decision ask of a workflow that sends questions to an answering role has a `role_answers` edge to it; an approval has none."""
    top = f"workflows.{scheme.name}"
    declared = getattr(live, "authorities", dict)()
    routes = [e for e in scheme.edges if is_route(scheme, e)]
    approvals, unrouted = _approvals(scheme), failure_asks(scheme)
    for id in sorted(id for id, node in scheme.nodes.items() if node.kind == "ask"):
        if id in approvals and declared.get(id) == DECISION:
            err(f"{top}.nodes.{id}", "kind", f"questions.authorities says {id!r} is a decision, but it is an approval: a gated action names it")
        mine = [e for e in routes if e.from_ == id]
        for e in mine if id in approvals else ():
            err(f"{top}.edges.{e.id}", "to", f"{id} is an approval: no role answers it")
        if authority(scheme, id, declared) == DECISION and routes and not mine and id not in unrouted:
            err(f"{top}.nodes.{id}", "kind", f"the decision ask {id} has no role_answers edge to the answering role")


def _routes(scheme, live, err):
    """Only a question reaches the answering role: an edge into an answering node, other than its own back to itself, is a route. A route
    reads `visits`, which bounds how often the role is asked, and a
    route from a role node can only hold for a result that is one of the questions of its role (`roles.<r>.asks`)."""
    top = f"workflows.{scheme.name}"
    nodes = scheme.nodes
    for e in sorted(scheme.edges, key=lambda e: e.id):
        target, source = nodes.get(e.to), nodes.get(e.from_)
        if target is None or source is None or e.from_ == e.to or not answers_questions(target):
            continue
        path = f"{top}.edges.{e.id}"
        if not is_route(scheme, e):
            err(path, "to", f"only a route reaches {e.to}: an edge whose condition asks role_answers")
            continue
        if "visits" not in _named(_parsed(e.when))[0]:
            err(path, "when", f"{e.id} hands {e.from_} to the answering role and reads no visits: nothing bounds how often it is asked")
        if source.kind != "role" or _unresolved(source, live) or not hasattr(live, "asks"):
            continue
        asks, expr = live.asks(role_of(source, live)), _parsed(e.when)
        other = [r for r in _domain(scheme, live, source) if r not in asks and True in _possible(expr, r)]
        if other:
            err(path, "when", f"{e.id} sends {e.from_} a result that is no question: {', '.join(other)}")


def _branches(scheme, live, err):
    top = f"workflows.{scheme.name}"
    nodes, actions = scheme.nodes, _actions()
    out = _successors(scheme)
    for id in sorted(nodes):
        node = nodes[id]
        if node.kind == "join" and getattr(nodes.get(node.join_of), "kind", "") != "fork":
            err(f"{top}.nodes.{id}", "join_of", f"{id} joins {node.join_of!r}, which is no fork")
    member = {}
    for fid in sorted(nodes):
        if nodes[fid].kind != "fork":
            continue
        path = f"{top}.nodes.{fid}"
        joins = [id for id in sorted(nodes) if nodes[id].kind == "join" and nodes[id].join_of == fid]
        if len(joins) != 1:
            err(path, "join", f"the fork {fid} needs exactly one join, found {len(joins)}")
            continue
        j = joins[0]
        branches = []
        for e in sorted((e for e in scheme.edges if e.from_ == fid), key=lambda e: e.id):
            if e.to == j or e.to not in nodes:
                continue
            seen, stack = set(), [e.to]
            while stack:
                n = stack.pop()
                if n in seen or n == j or n not in nodes:
                    continue
                seen.add(n)
                stack.extend(out[n])
            branches.append((e.to, seen))
        for entry, b in branches:
            into = {n: [x for x in scheme.edges if x.to == n] for n in b}
            for n, edges in into.items():
                for x in edges:
                    if x.from_ not in b and not (x.from_ == fid and n == entry):
                        err(f"{top}.edges.{x.id}", "to", f"an edge enters the branch of {fid} at {n} from outside it")
            reaches, stack = set(), [n for n in b if j in out[n]]
            while stack:
                n = stack.pop()
                if n not in reaches:
                    reaches.add(n)
                    stack.extend(x.from_ for x in scheme.edges if x.to == n and x.from_ in b)
            for x in sorted(scheme.edges, key=lambda x: x.id):
                if x.from_ in b and (x.to == OWNER or (x.to in b and x.to not in reaches)):
                    err(f"{top}.edges.{x.id}", "to", f"an edge leaves the branch of {fid} to {x.to} instead of its join {j}")
            exits = [x for x in scheme.edges if x.from_ in b and x.to == j]
            if len(exits) != 1:
                err(path, "edges", f"the branch of {fid} through {entry} has {len(exits)} exits to {j}, it needs one")
            for n in b:
                member.setdefault(n, set()).add(fid + "/" + entry)
        writers = []
        for n in sorted({n for _, b in branches for n in b}):
            node = nodes[n]
            action = actions.get(_do(node)) if node.kind == "action" else None
            if (node.kind == "role" and live.writes_code(role_of(node, live))) or (action and action.kind == "git"):
                writers.append(n)
        if len(writers) > 1:
            err(path, "writes", f"more than one node of the fork {fid} writes the worktree: {', '.join(writers)}")
    for n in sorted(member):
        if len(member[n]) > 1:
            err(f"{top}.nodes.{n}", "id", f"{n} belongs to more than one branch")


def _command_words(node, path, err):
    from .settings_view import REFERENCE      # settings_view imports settings, which imports this module's callers
    if not node.run:
        err(path, "run", f"the command {node.id} has nothing to run")
    for name in (m[1] for word in node.run for m in REFERENCE.finditer(word)):
        kind, _, argument = name.partition(":")
        if kind == "env" and argument not in node.env:
            err(path, "run", f"the command {node.id}: {{{name}}} names a variable its env does not list")
        elif not argument and name not in COMMAND_WORDS:
            err(path, "run", f"the command {node.id}: unknown word {{{name}}}")


def _unresolved(node, live):
    """Whether the role of the node is a setting's value and the check is of no repository: the role is known only per repository."""
    return bool(ROLE_SETTING.fullmatch(node.role)) and hasattr(live, "repository") and not live.repository


def _named_results(scheme, node):
    """The results the routes of a node need its role to return: its `passes` and every `result == '<x>'` a guard of its edges names."""
    found = set(node.passes or ())
    for e in scheme.edges:
        expr = _parsed(e.when) if e.from_ == node.id and e.when else None
        for sub in _walk(expr) if expr is not None else ():
            if isinstance(sub, cel.Cmp) and isinstance(sub.left, cel.Name) and sub.left.parts == ("result",):
                if sub.op == "==" and isinstance(sub.right, cel.Lit) and isinstance(sub.right.value, str):
                    found.add(sub.right.value)
                elif sub.op == "in" and isinstance(sub.right, cel.ListLit):
                    found |= {i.value for i in sub.right.items if isinstance(i, cel.Lit) and isinstance(i.value, str)}
    return sorted(found)


def _check_failed_edge(scheme, live, node, path, err):
    """A role node that no edge routes the result `failed` from is a warning; the node the owner answers in place of a role never runs."""
    if _unresolved(node, live):
        return
    if answers_questions(node) and role_of(node, live) == NO_ROLE:
        return
    guards = [_parsed(e.when) for e in scheme.edges if e.from_ == node.id and e.when]
    if not any(g is not None and True in _possible(g, FAILED) for g in guards):
        err(path, "edges", f"the role node {node.id} has no edge on result == {FAILED!r}: a run that leaves no result follows only the default edge, if there is one", "warning")


def _check_role(scheme, live, node, path, err):
    _check_failed_edge(scheme, live, node, path, err)
    if _unresolved(node, live):
        return
    role = role_of(node, live)
    if role == NO_ROLE and ROLE_SETTING.fullmatch(node.role):
        return      # the setting says the owner answers: no role runs this node
    verdicts = live.verdicts(role) if role else ()
    if not ROLE_SETTING.fullmatch(node.role):
        if not verdicts:
            err(path, "role", f"role {node.role!r} has no verdicts")
        return
    key = ROLE_SETTING.fullmatch(node.role)[1]
    if not verdicts:
        err(path, "role", f"the setting {key} names {role!r}, a role with no verdicts")
        return
    missing = [v for v in _named_results(scheme, node) if v not in verdicts and v not in engine_results(live, role) + _step_results(scheme, node) + _node_words(live, node, role)]
    if missing:
        err(path, "role", f"the setting {key} names the role {role!r}, which lacks the verdicts the routes of {node.id} need: {', '.join(missing)}")


def _failures(scheme, err):
    """A scheme that runs steps says what a failing one leads to: an interrupt reads `failures_in_row`. Such an interrupt of the phase `first`
    is decided from the journal alone, so it reads no other fact of the task."""
    top = f"workflows.{scheme.name}"
    reading = [(i, set().union(*_named(expr))) for i in scheme.interrupts if (expr := _parsed(i.when)) is not None]
    reading = [(i, read) for i, read in reading if "failures_in_row" in read]
    if not reading and any(node.kind in RUNS for node in scheme.nodes.values()):
        err(top, "interrupts", f"{scheme.name} runs steps and no interrupt reads failures_in_row: nothing says what a failing step leads to")
    for i, read in reading:
        other = sorted(read - JOURNAL_ALONE)
        if i.phase == "first" and other:
            err(f"{top}.interrupts.{i.id}", "when",
                f"{i.id} is decided from the journal alone and reads beside failures_in_row what the journal does not tell: {', '.join(other)}")


def check_semantic(scheme, live, host_supports=None):
    top = f"workflows.{scheme.name}"
    nodes, problems = scheme.nodes, []

    def err(path, key, message, level="error"):
        problems.append(Problem(level, path, key, message))

    for path, key, text, edge_from in _conditions(scheme):
        expr = _parsed(text)
        if expr is None:
            continue        # parse already refused it at load
        try:
            cel.check(expr, _Scope(scheme, live, edge_from))
        except cel.CelError as error:
            err(path, key, error.message)

    known_tags = _tags()
    actions = _actions()
    for id in sorted(nodes):
        node, path = nodes[id], f"{top}.nodes.{id}"
        if node.kind == "role":
            _check_role(scheme, live, node, path, err)
        if node.kind == "action" and _do(node) not in actions:
            err(path, "do", f"no action {_do(node)!r}")
        if node.kind == "command" and node.repeat != "safe" and not node.done_when:
            err(path, "repeat", f"the command {id} needs repeat = \"safe\" or a done_when")
        if node.kind == "command":
            _command_words(node, path, err)
        _untaken(scheme, live, node, path, err)
        if node.kind in ("wait", "ask") and node.why_from:
            found = FACTS.get(node.why_from)
            if found is None or found.kind != "live" or found.args or found.type not in ("string", "list<string>"):
                err(path, "why_from", f"{node.why_from!r} is no fact of a text or a list of texts")
        if node.kind == "action" and _do(node) == "comment" and "why_from" in node.args:
            name = node.args["why_from"]
            found = FACTS.get(name) if isinstance(name, str) else None
            if found is None or found.kind != "live" or found.args or found.type != "list<string>":
                err(path, "args.why_from", f"{name!r} is no fact of a list of texts")
        if node.on_limit in nodes and nodes[node.on_limit].kind == "ask":
            ask = nodes[node.on_limit]
            ends = any(e.from_ == ask.id and nodes.get(e.to) is not None and nodes[e.to].kind == "end" for e in scheme.edges)
            if "stop" not in ask.options and not ends:
                err(path, "on_limit", f"the ask {ask.id} lists no stop and has no edge to an end")
        if node.requires and (node.kind != "action" or getattr(nodes.get(node.requires), "kind", "") != "ask"):
            err(path, "requires", "only an action node has requires, and it names an ask node")
        elif node.kind == "action" and _do(node) in actions:
            found = actions[_do(node)]      # a merge or a split with a standing yes may be reached without its ask: the write itself asks then
            ask = node.requires or ("" if found.standing and not found.standing.startswith(APPROVALS) else found.approved_by)
            if ask in nodes and not _dominated(scheme, ask, id):
                err(path, "requires" if node.requires else "approved_by", f"{id} is reachable from start without passing the ask {ask!r} that approves it")
        for fact in node.per:
            found = FACTS.get(fact)
            if found is None or found.per is None:
                err(path, "per", f"{fact!r} is no fact with a per kind")
        if known_tags is not None:
            for tag in sorted(node.tags):
                if tag not in known_tags:
                    err(path, "tags", f"unknown tag {tag!r}", "warning")
    if scheme.again_when and (FACTS.get(scheme.again_when) is None or FACTS[scheme.again_when].per is None):
        err(top, "again_when", f"{scheme.again_when!r} is no fact with a per kind")

    seen, queue = {scheme.start}, [scheme.start]
    while queue:
        id = queue.pop(0)
        if id not in nodes:
            continue
        if "threads" in nodes[id].per:
            if nodes[id].kind != "role":
                err(f"{top}.nodes.{id}", "per", f"{id} is the first node under per threads and takes the snapshot, it must be a role")
            break
        for e in scheme.edges_from(id):
            if e.to not in seen:
                seen.add(e.to)
                queue.append(e.to)

    _branches(scheme, live, err)
    _authorities(scheme, live, err)
    _routes(scheme, live, err)
    _published_unreviewed(scheme, live, err)
    _failures(scheme, err)

    if host_supports is not None:
        for path, key, method in _host_methods(scheme):
            if method not in host_supports:
                err(path, key, f"{path.rsplit('.', 1)[-1]} needs the host method {method}, which this host does not support")
    return problems


MERGES = ("merge", "merge locally")      # the actions that deliver a head into its target


def check_rules(scheme, live):
    """For a repository with `rules.paths`: a warning for every `merge` or `merge locally` node reachable without passing a `rules` node that
    guards it (`per = ["head"]` and `args.merge` the `do` of the merge node). The walk starts at `start` and at the `to` and `after_abort` of each
    interrupt and follows the edges and `on_limit`."""
    if not live.setting("rules.paths"):
        return []
    nodes, top = scheme.nodes, f"workflows.{scheme.name}"
    out = _successors(scheme)
    roots = [scheme.start] + [i.to for i in scheme.interrupts] + [i.after_abort for i in scheme.interrupts]
    found = []
    for id in sorted(nodes):
        merge = nodes[id]
        if merge.kind != "action" or _do(merge) not in MERGES:
            continue
        guards = {i for i, n in nodes.items() if n.kind == "action" and _do(n) == "rules" and "head" in n.per and n.args.get("merge") == _do(merge)}
        seen, stack = set(), [r for r in roots if r in nodes]
        while stack:
            at = stack.pop()
            if at in seen or at in guards:
                continue
            seen.add(at)
            stack.extend(t for t in [*out[at], nodes[at].on_limit] if t in nodes)
        if id in seen:
            found.append(Problem("warning", f"{top}.nodes.{id}", "do", f"{scheme.name}: {id} merges without the rules check"))
    return found


def check(scheme, live, host_supports=None):
    return check_graph(scheme, live) + check_semantic(scheme, live, host_supports) + check_rules(scheme, live)
