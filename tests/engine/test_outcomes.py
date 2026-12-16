"""Run outcomes: the pairing of starts with ends and the judging of producer runs, on journal lines as the engine writes them."""
import json

from vataga import shipped
from vataga.engine import model_use, outcomes, run, settings
from vataga.engine.journal import Journal

MODEL = "laptop:qwen"


def start(step="worker", token=None, at="2026-12-04T10:00:00+00:00", **extra):
    entry = {"started": step, "handle": f"h-{step}", "runs": "agent", "model": MODEL, "head": "h0", "role": step, "at": at, **extra}
    return {**entry, **({"token": token} if token else {})}


def end(step="worker", result="done", head="h0", at="2026-12-04T10:10:00+00:00", **extra):
    return {"step": step, "result": result, "head": head, "at": at, **extra}



def test_pairs_by_kind_of_end():
    owner_stop = {"action": "stop", "aborted": ["worker"], "reason": "stopped by the owner", "source": "owner"}
    orphan = {"action": "stop", "aborted": ["worker"], "reason": "orphans", "source": "engine"}
    entries = [start(), end(), start(), owner_stop, start(), orphan, start(), {"aborted": "worker", "reason": "stale", "source": "engine"}, start()]
    assert outcomes.pairs(entries) == [(0, 1, "result"), (2, 3, "stopped"), (4, 5, "aborted"), (6, 7, "aborted"), (8, None, "going")]


def test_failed_start_keeps_start_model():
    entries = [start(), {"step": "worker", "result": "failed", "head": "h1"}]
    assert outcomes.pairs(entries) == [(0, 1, "result")]


def test_pairing_by_step_and_token():
    entries = [start(token="a"), start(token="b"), end(token="a"), start(token="c")]
    assert outcomes.pairs(entries) == [(0, 2, "result"), (1, None, "going"), (3, None, "going")]


def test_unfinished_unchanged():
    entries = [start(token="a"), start(token="b"), end(token="a"), start("checks")]
    assert list(run.unfinished(entries)) == [("worker", "b"), ("checks", "")]
    assert [e["started"] for e in run.unfinished([start(), start(), end()]).get(("worker", ""), [])] == []
    assert len(run.unfinished([start(), start()])[("worker", "")]) == 2


def test_running_of_unchanged(tmp_path):
    journal = Journal("one", "1", tmp_path)
    journal.path.parent.mkdir(parents=True, exist_ok=True)
    lines = [start(), {"started": "worker", "head": "h1", "at": "2026-12-04T10:05:00+00:00"}]
    journal.path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    assert model_use.running_of(tmp_path, ["laptop"]) == {"laptop": 0}


class Loaded:
    def __init__(self, **values):
        self.values = values

    def value(self, key, default=None):
        return self.values.get(key, default)


LOADED = Loaded(**{"report.models.producers": ["worker", "fixer"], "report.review_steps": ["reviewer", "pr reviewer"],
                   "roles.reviewer.passes": ["go"], "roles.reviewer.rejects": ["no_go"]})


def judged(*later, data=None):
    entries = [start(), end(head="h1", data=data or {"commit": "c1"}), *later]
    return outcomes.runs(entries, LOADED, "one#1")[0]


def review(result, head="c1"):
    return {"step": "reviewer", "result": result, "head": head}


def test_judged_accepted_go():
    found = judged(review("go"))
    assert (found.judged, found.end, found.result, found.model, found.role) == ("accepted", "result", "done", MODEL, "worker")


def test_judged_rejected_no_go():
    assert judged(review("no_go")).judged == "rejected"


def test_reviewer_failed_skipped():
    assert judged(review("failed"), review("go")).judged == "accepted"
    assert judged(review("failed")).judged is None


def test_escalate_skipped():
    assert judged(review("escalate"), review("no_go")).judged == "rejected"


def test_moved_branch_none():
    assert judged(review("go", head="merged")).judged is None


def test_head_is_used_without_a_commit():
    entries = [start(), end(head="h1"), review("go", head="h1")]
    assert outcomes.runs(entries, LOADED, "one#1")[0].judged == "accepted"


def test_non_producer_and_unfinished_are_not_judged():
    assert outcomes.runs([start("qa"), end("qa", head="c1"), review("go")], LOADED, "r")[0].judged is None
    assert outcomes.runs([start(), review("go")], LOADED, "r")[0].end == "going"


def test_stopped_and_bare_start():
    stop = {"action": "stop", "aborted": ["worker"], "source": "owner"}
    found = outcomes.runs([{"started": "worker", "head": "h"}, start(), stop], LOADED, "r", "laptop")
    assert [(r.end, r.machine, r.result) for r in found] == [("stopped", "laptop", None)]


def test_pairs_released_end():
    from vataga.engine import outcomes
    entries = [{"started": "worker", "handle": "h1"}, {"started": "worker", "handle": "h2", "token": "fork/a"},
               {"released": "worker", "token": "", "handle": "h1"}]
    assert outcomes.pairs(entries) == [(0, 2, "released"), (1, None, "going")]
