"""Every method of `ports.Tracker`, `ports.CodeHost` and `ports.Git` is either no outside write (`READS`) or an operation
with conflict scopes (`WRITES`).

Scope tokens: `issue:<n>`, `epic:<id>`, `new-issues`, `pr:<n>`, `branch:<name>`, `merges`, `repo` (everything). An
operation's id names the intended action (repository, reference, generation, step, ordinal, method), its `digest` the
arguments (without the text of a write known by its place, `context.by_place`). `detail` holds only what a verifier reads: never a body, a title or a token.
"""
import hashlib
import json
from dataclasses import dataclass
from typing import Callable, Literal, Protocol

from . import context

REPOSITORY = "repo"     # the scope that overlaps every other


@dataclass(frozen=True)
class Op:
    id: str
    repository: str
    port: Literal["tracker", "host", "git", "run"]
    method: str
    scopes: tuple[str, ...]
    generation: tuple[int, str, int]
    digest: str
    detail: dict


class Resolve(Protocol):
    """What the scopes of a write need to read first. Reads only; each may raise."""
    def branch_of(self, folder: str) -> str: ...
    def head_of(self, folder: str) -> str: ...
    def commit_of(self, ref: str) -> str: ...                   # the commit `ref` names in the main checkout
    def pr_branches(self, pr: int) -> tuple[str, str]: ...      # (head branch, base branch)
    def closes(self, pr: int) -> list[int]: ...                 # the issues the PR's body closes by the tracker's `closing_reference` words
    def last_event(self, number: int) -> str | None: ...        # the id of the issue's last event; None when the tracker has no event read


@dataclass(frozen=True)
class Spec:
    scopes: Callable[[dict, Resolve], tuple[str, ...]]
    detail: Callable[[dict, Resolve], dict]     # for a method with `body`, its args also hold `marker`: the operation's own
    body: str | None = None                     # the argument that carries text the marker goes into (`tasks`: every `tasks[].body`)


READS: dict[str, frozenset[str]] = {
    "tracker": frozenset(("task", "queue", "blockers", "blocking", "closing_reference", "epic", "epic_tasks", "epic_members",
                          "epic_of", "parent_of", "mentions", "mention", "open_labelled", "find_marked")),
    "host": frozenset(("pr_for_branch", "checks", "branch_head", "default_branch", "me", "pr", "open_prs", "threads",
                       "reviews_by", "first_parents", "supports")),
    # git: these may write on this machine (worktrees, local branches, a local merge), never on the remote
    "git": frozenset(("folder", "exists", "prepare", "branches", "branch_head", "local_head", "worktree_of", "worktree", "checkout_detached",
                      "sync_branch", "take_in", "commit", "status_outside", "clean", "keep_work", "discard", "base_ahead", "commits_ahead", "unpushed", "merge_base", "clean_merge", "remove", "conflict", "outgoing",
                      "main_checkout", "integration_lock", "checkout_busy", "prepare_merge", "apply_merge", "recover_merge",
                      "checkout_state", "contains", "changed_paths", "paths_at", "text_at", "fork_point", "changed_lines", "fetch", "build_merge", "merge_outgoing", "holds", "tracked", "checkout_commit",
                      "resolution")),
}


def _issue(args, resolve):
    return (f"issue:{args['number']}",)


def _epic(args, resolve):
    """An epic is an issue too (`set_epic_status` and `close_epic` are `set_status` and `close` of it): both scopes."""
    return (f"epic:{args['id']}", f"issue:{args['id']}")


def _pr(args, resolve):
    return (f"pr:{args['pr']}",)


def _branch(argument):
    return lambda args, resolve: (f"branch:{args[argument]}",)


def _merge(args, resolve):
    head, base = resolve.pr_branches(args["pr"])
    return (f"pr:{args['pr']}", f"branch:{head}", f"branch:{base}", "merges",
            *(f"issue:{number}" for number in resolve.closes(args["pr"])))


def _take(*names):
    """A detail of the arguments `names` as they are."""
    return lambda args, resolve: {name: args[name] for name in names}


def _sent(branch, sha):
    """A push's detail: the branch and the commit, from the arguments of these names."""
    return lambda args, resolve: {"branch": args[branch], "sha": args[sha]}


def _made(args, resolve):
    """`ensure_branch` takes a ref as `start`: the detail holds the commit it names, which is what is pushed. When that cannot
    be read, the ref stays: no branch head equals it, so no read proves the write, and its scope stays the one branch."""
    try:
        sha = resolve.commit_of(args["start"])
    except _Unproven:
        sha = args["start"]
    return {"branch": args["name"], "sha": sha}


def _split(args, resolve):
    """`parts`: for each task the index of its issue among those the call makes: tasks of one title are one issue."""
    titles = [task.get("title") for task in args["tasks"]]
    distinct = list(dict.fromkeys(titles))
    return {"number": args["number"], "marker": args["marker"], "parts": [distinct.index(title) for title in titles]}


def _event(subject, name):
    """The argument `name`, and the last event of the issue `subject` names as it was before the call. When that cannot be read it
    is None: no read proves the write, and its scopes, which need no read, stay as they are."""
    def detail(args, resolve):
        try:
            before = resolve.last_event(args[subject])
        except _Unproven:
            before = None
        return {name: args[name], "before_event": before}
    return detail


def _thread(args, resolve):
    return {"pr": args["pr"], "thread": args["thread_id"]}


WRITES: dict[tuple[str, str], Spec] = {
    ("tracker", "set_status"): Spec(_issue, _event("number", "number")),
    ("tracker", "close"): Spec(_issue, _event("number", "number")),
    ("tracker", "set_epic_status"): Spec(_epic, _take("id")),
    ("tracker", "close_epic"): Spec(_epic, _take("id")),
    ("tracker", "comment"): Spec(_issue, _take("number", "marker"), "text"),
    ("tracker", "add_blocker"): Spec(lambda args, resolve: (f"issue:{args['number']}", f"issue:{args['blocker']}"),
                                     _event("number", "number")),
    ("tracker", "attach"): Spec(lambda args, resolve: (f"issue:{args['parent']}", f"issue:{args['child']}"),
                                _event("child", "child")),
    ("tracker", "split"): Spec(lambda args, resolve: (f"issue:{args['number']}", "new-issues"), _split, "tasks"),
    ("tracker", "create_task"): Spec(lambda args, resolve: ("new-issues",), _take("marker"), "body"),
    ("host", "open_pr"): Spec(_branch("branch"), _take("branch", "marker"), "body"),
    ("host", "edit_pr"): Spec(_pr, _take("pr", "marker"), "body"),
    ("host", "close_pr"): Spec(_pr, _take("pr")),
    ("host", "retarget"): Spec(lambda args, resolve: (f"pr:{args['pr']}", f"branch:{resolve.pr_branches(args['pr'])[1]}",
                                                      f"branch:{args['base']}"), _take("pr")),
    ("host", "post_review"): Spec(_pr, _take("pr", "marker")),                  # `marker`: the port's own argument
    ("host", "reply"): Spec(_pr, lambda args, resolve: {**_thread(args, resolve), "marker": args["marker"]}),   # the same
    ("host", "resolve"): Spec(_pr, _thread),
    ("host", "merge"): Spec(_merge, _take("pr", "head")),
    ("git", "push"): Spec(lambda args, resolve: (f"branch:{resolve.branch_of(args['folder'])}",),
                          lambda args, resolve: {"branch": resolve.branch_of(args["folder"]), "sha": resolve.head_of(args["folder"])}),
    ("git", "push_branch"): Spec(_branch("name"), _sent("name", "source")),
    ("git", "ensure_branch"): Spec(_branch("name"), _made),
    ("git", "push_merge"): Spec(lambda args, resolve: (f"branch:{args['target']}", "merges"), _sent("target", "new")),
}


class _Unproven(Exception):
    """A read of `Resolve` failed: what the write touches is not known."""


class _Reads:
    """`resolve`, with a failed call told apart from a fault of the table or of the arguments."""

    def __init__(self, resolve):
        self._resolve = resolve

    def __getattr__(self, name):
        read = getattr(self._resolve, name)

        def guarded(*args):
            try:
                return read(*args)
            except Exception as error:
                raise _Unproven(name) from error
        return guarded


def _sha256(value, **options) -> str:
    return hashlib.sha256(json.dumps(value, **options).encode()).hexdigest()


def op_of(repository: str, reference: str | None, step: str, ordinal: int, port: str, method: str, args: dict,
          generation: tuple[int, str, int], resolve: Resolve) -> Op | None:
    """The operation of the call `port.method(**args)`, `args` by the port's parameter names; None when it writes nothing
    outside the machine. KeyError for a method the table does not know. When a read fails, independence from other writes
    is unproven: the scope is the whole repository and the detail is empty."""
    if method in READS[port] or (port, method) == ("git", "ensure_branch") and not args["publish"]:
        return None
    spec = WRITES[(port, method)]
    id = _sha256([repository, reference, list(generation), step, ordinal, port, method])[:32]
    given = args if spec.body is None else {**args, "marker": f"vataga-op:{id}"}
    reads = _Reads(resolve)
    try:
        scopes = tuple(dict.fromkeys(spec.scopes(given, reads)))
        detail = spec.detail(given, reads)
    except _Unproven:
        scopes, detail = (REPOSITORY,), {}
    if context.placed():        # the text of such a write is no part of what it is
        args = {name: value for name, value in args.items() if name != spec.body}
    return Op(id, repository, port, method, scopes, tuple(generation), _sha256(args, sort_keys=True, default=str), detail)


def overlaps(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Whether writes of the scope sets `a` and `b` may touch the same thing."""
    return REPOSITORY in a or REPOSITORY in b or not set(a).isdisjoint(b)
