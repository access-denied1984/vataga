"""Journals of the shipped `task` and `task local` in the order of ADR 0018: the target is taken in after the review and the rules, before the checks.
The facts of `cases.facts` have no fork, so the change of a head `h` is `..h`; reviews and pushes count for it."""
from tests.engine.cases import e


def change(head):
    return f"..{head}"


def counts(head, *kinds):
    return {"per": {kind: (change(head) if kind == "change" else None) for kind in kinds}}


def worked(head="h1"):
    """The worker's commit and its push."""
    return [e("worker", "done", head), e("push", "ok", head, **counts(head, "change", "own_commit"))]


def reviewed(head="h1", result="go"):
    return e("reviewer", result, head, **counts(head, "change"))


EARLY = [e("take task", "ok"), e("branch", "ok"), *worked()]
REVIEWED = EARLY + [reviewed()]
TAKEN = REVIEWED + [e("rules", "ok", "h1"), e("merge base", "ok", "h1"), e("push base", "ok", "h1")]
CHECKED = TAKEN + [e("checks", "passed", "h1")]
LOCAL = [e("take task", "ok"), e("branch", "ok"), e("worker", "done", "h1"), reviewed(), e("rules", "ok", "h1"), e("merge base", "ok", "h1"),
         e("checks", "passed", "h1")]
