"""`pr_open` and the optional `set status`: the rules the review status stands on."""
from types import SimpleNamespace

from vataga.engine import ports, run
from vataga.engine.ports import Pr


class Host:
    def __init__(self, pr): self.pr = pr
    def pr_for_branch(self, branch): return self.pr
    def branch_head(self, branch): return None
    def default_branch(self): return "main"
    def checks(self, head): return "none"


class Tracker:
    def task(self, number): return ports.Task(number, "t", "open", "queue", "u", "b")


def facts_of(pr):
    return ports.read_facts(Tracker(), Host(pr), 1, "b", host_checks=False)


def test_pr_open_is_true_only_for_an_open_pr():
    assert [facts_of(Pr(5, state, "h", "main", "b")).pr_open for state in ("open", "merged", "closed")] == [True, False, False]
    assert facts_of(None).pr_open is False and facts_of(Pr(5, "merged", "h", "main", "b")).pr == 5


def status_ctx(statuses, **args):
    asked = []
    works = SimpleNamespace(set_status=lambda engine, facts, event: asked.append(event))
    return SimpleNamespace(args={"status": "review", **args}, tracker=SimpleNamespace(statuses=statuses), works=works, engine=None, facts=None), asked


def test_an_optional_status_the_repository_does_not_map_is_skipped():
    ctx, asked = status_ctx({"taken": "x"}, optional=True)
    done = run.run_set_status(ctx, None)
    assert (done.result, done.data, asked) == ("ok", {"skipped": "review"}, [])


def test_an_optional_status_the_repository_maps_is_set_and_a_plain_one_is_always_asked():
    ctx, asked = status_ctx({"review": "in-review"}, optional=True)
    run.run_set_status(ctx, None)
    plain, asked_plain = status_ctx({})
    run.run_set_status(plain, None)
    assert asked == ["review"] and asked_plain == ["review"]
