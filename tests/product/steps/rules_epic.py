"""The epic side of the steps of `rules-guard.feature`: an epic whose members are delivered into its branch, over the fake world."""
from vataga.engine import epics
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from tests.product.world import REPOSITORY


def prepare(scene, plan, ctx):
    """The tracker's view of the epic: its tasks, and the epic of each."""
    if plan.epic is None:
        return
    world, epic = ctx.world, plan.epic
    for number in epic.tasks:
        world.states[number], world.blockers[number] = "open", []
        world.epic_ids[number] = epic.id
        if not plan.apart:
            world.parents[number] = int(epic.id)
    world.members[epic.id if plan.apart else int(epic.id)] = list(epic.tasks)
    world.states[int(epic.id) if epic.id.isdigit() else 0] = "open"


def deliver_members(ctx, plan):
    """The members are in the epic's branch: each one's journal holds the delivery into it (what `epics.members_in` reads)."""
    epic, engine = plan.epic, ctx.engine
    target, branch = epics.pair(engine, epic.id)
    for number in epic.tasks:
        Journal(REPOSITORY, str(number), ctx.folder / "state").append(
            {"step": "merge locally" if "local" in epic.workflow else "merge", "result": "ok", "head": f"head-{number}", "data": {"target": branch, "merged": f"commit-{number}"}, "source": "engine"})
    plan.epic.delivered = True


def fix_by_hand(scene, plan, ctx):
    """The head of the epic's branch is another one, which holds no change of the rules."""
    world = ctx.world
    branch = epics.pair(ctx.engine, plan.epic.id)[1]
    world.rules_at["head-by-hand"] = world.rules_base
    world.remote[branch] = "head-by-hand"
    pull = world.prs[branch]
    world.prs[branch] = Pr(pull.number, pull.state, "head-by-hand", pull.base, branch, pull.url)
