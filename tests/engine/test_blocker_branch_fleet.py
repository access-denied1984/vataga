"""A blocker that works on another machine, over one world: the hub reads its branch from the replica of the holder's journal, a runner from the title."""
from vataga.engine import run
from vataga.engine.refs import Ref
from tests.product.steps import branch_steps as steps
from tests.product.steps.workflow_steps import REFERENCE, journal, serve
from tests.product.world import REPOSITORY


def machines(tmp_path):
    """Alpha has taken task 1 to its open PR; task 1 is renamed in the tracker after that; the hub holds alpha's journal, beta nothing."""
    first = serve(tmp_path / "first")
    alpha = serve(tmp_path / "alpha", titles={1: steps.OLD_TITLE}, world=first.world, name="alpha")
    steps.work_until_pull_request(alpha, 1)
    named = steps.branch_step(None, 1, alpha)["name"]
    alpha.world.titles[1] = "A title that says something else entirely"
    beta = serve(tmp_path / "beta", world=alpha.world, name="beta")
    hub = serve(tmp_path / "hub", world=alpha.world, name="hub", hub=True)
    steps.replicate(alpha, hub, "alpha", REFERENCE)
    return alpha, beta, hub, named


def start_of_task_2(ctx):
    """Step task 2 on the machine of `ctx`: the folders of its worktrees, and what the journal of the step says."""
    ref = Ref(REPOSITORY, "task", "2", "")
    for _ in range(10):
        run.step(ctx.engine, ref)
    return [folder for folder in ctx.world.worktrees if str(folder).startswith(str(ctx.folder))], journal(ctx, 2).read()


def test_the_hub_stacks_on_the_branch_alpha_journalled(tmp_path):
    alpha, beta, hub, named = machines(tmp_path)
    folders, _ = start_of_task_2(hub)
    assert len(folders) == 1 and hub.world.prepared[-1] == (2, named)


def test_a_runner_with_no_journal_of_the_blocker_waits_when_the_name_its_title_gives_has_no_pull_request(tmp_path):
    alpha, beta, hub, named = machines(tmp_path)
    assert "feat/sp-1/a-title-that-says-something-else-entirely" not in beta.world.prs
    folders, entries = start_of_task_2(beta)
    assert folders == [] and not [e for e in entries if e.get("step") == "branch"]
    assert (2, named) not in beta.world.prepared
