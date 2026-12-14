"""The reads that settle an open operation (T7): each proves that the request cannot change anything any more, by a service
guarantee named here. A read that does not find the effect proves nothing: the operation stays open, it is never `failed`.

`VERIFY[(port, method)](engine, op, evidence)` answers `(proven, result)`, `result` as the method itself returns it; `evidence` is
the owner's: the id of the object the request made, read and held to the same proof. A method with no entry stays open.

The guarantees:
- a merged PR cannot be merged again (GitHub answers a second merge request with the first merge's commit and writes nothing);
- a branch whose head is the pushed commit ignores a late push of it; once the head moved on (vataga only moves a branch
  forward) a plain push is not a fast-forward and a lease push finds its expected head gone;
- a body holding the request's own marker shows the one execution of that request. In an issue or a PR body it is the operation's
  id, which is never sent twice (T10). A review and a reply carry the engine's marker of the step (`run.marker_of`), and the
  adapter posts nothing when a comment of mine holds it already;
- a split creates each issue and then attaches it, so it is over only when every part is there and attached: its last write is
  the attaching of the last part.
"""
from dataclasses import asdict

from . import ledger

UNPROVEN = (False, None)


def _merged(engine, op, evidence):
    return (True, True) if engine.host.pr(op.detail["pr"]).state == "merged" else UNPROVEN


def _pushed(engine, op, evidence):
    return (True, True) if engine.host.branch_head(op.detail["branch"]) == op.detail["sha"] else UNPROVEN


def _review(engine, op, evidence):
    for review in engine.host.reviews_by(op.detail["pr"], engine.host.me()):
        if evidence in (None, str(review["id"])) and op.detail["marker"] in review["body"]:
            return True, str(review["id"])
    return UNPROVEN


def _reply(engine, op, evidence):
    """My comment with the marker in the operation's thread; with evidence, my comment of that id in any thread of the PR."""
    me = engine.host.me()
    for thread in engine.host.threads(op.detail["pr"]):
        for comment in thread.comments:
            wanted = thread.id == op.detail["thread"] if evidence is None else comment.id == evidence
            if wanted and comment.author == me and op.detail["marker"] in comment.body:
                return True, comment.id
    return UNPROVEN


def _opened(engine, op, evidence):
    pr = engine.host.pr_for_branch(op.detail["branch"]) if evidence is None else engine.host.pr(int(evidence))
    if pr is None or pr.branch != op.detail["branch"] or op.detail["marker"] not in (pr.body or ""):
        return UNPROVEN
    return True, asdict(pr)


def _edited(engine, op, evidence):
    if evidence not in (None, str(op.detail["pr"])):
        return UNPROVEN
    return (True, True) if op.detail["marker"] in (engine.host.pr(op.detail["pr"]).body or "") else UNPROVEN


def _marked_issue(engine, op, number):
    return op.detail["marker"] in engine.tracker.task(number).body


def _created(engine, op, evidence):
    if evidence is not None:
        return (True, int(evidence)) if _marked_issue(engine, op, int(evidence)) else UNPROVEN
    found = engine.tracker.find_marked(op.detail["marker"])
    return (True, min(found)) if found else UNPROVEN


def _linked(engine, number):
    """The sub-tasks of `number` that are attached to it. A tracker whose attaching takes more than `epic_tasks` shows has its
    own read, `linked_parts` (Forgejo: the parent line, then the dependency edge)."""
    read = getattr(engine.tracker, "linked_parts", None)
    return engine.tracker.epic_tasks(str(number)) if read is None else read(number)


def _split(engine, op, evidence):
    """Every part has to be there and attached: a split is one operation of several writes, and a `done` one is never sent again.
    The numbers go in the order of creation; `detail.parts` holds for each task which of them is its own."""
    if evidence is not None and not _marked_issue(engine, op, int(evidence)):
        return UNPROVEN
    marked = set(engine.tracker.find_marked(op.detail["marker"])) | ({int(evidence)} if evidence is not None else set())
    made = sorted(marked & set(_linked(engine, op.detail["number"])))
    parts = op.detail["parts"]
    return (True, [made[part] for part in parts]) if len(made) >= len(set(parts)) else UNPROVEN


VERIFY = {
    ("host", "merge"): _merged,
    ("git", "push"): _pushed,
    ("git", "push_branch"): _pushed,
    ("git", "ensure_branch"): _pushed,
    ("git", "push_merge"): _pushed,
    ("host", "post_review"): _review,
    ("host", "reply"): _reply,
    ("host", "open_pr"): _opened,
    ("host", "edit_pr"): _edited,
    ("tracker", "create_task"): _created,
    ("tracker", "split"): _split,
}


def verifiable(op) -> bool:
    """Whether a read can ever prove `op`: its method has one, and the reads of its admission left something to look for."""
    return (op.port, op.method) in VERIFY and bool(op.detail)


def recheck(engine, state, repository, ids: list[str] | None = None, evidence: str | None = None,
            log=lambda text: None) -> dict[str, bool]:
    """Settle `done` the open operations of `repository` (those of `ids`) that a read proves; `{id: settled}` of each looked at.
    A read that fails is logged and closes nothing."""
    found = {}
    for open_op in ledger.open_ops(state, repository):
        op = open_op.op
        if ids is not None and op.id not in ids:
            continue
        found[op.id] = False
        if not verifiable(op):
            continue
        try:
            proven, result = VERIFY[(op.port, op.method)](engine, op, evidence)
        except Exception as error:      # one read that fails must not keep the others open
            log(f"engine: {repository}: {op.method} {op.id} could not be checked: {error}")
            continue
        if proven:
            found[op.id] = ledger.settle(state, repository, op.id, "done", result, by="verify")
    return found
