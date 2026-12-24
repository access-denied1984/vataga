"""Steps of the example of `product/queue/service-down.feature` about a push GitHub refuses for what a commit holds. The world is the real git of
`target_taken_in_steps.py`; a hook of `origin` answers as GitHub's secret protection does."""
import json
from pathlib import Path

from pytest_bdd import given, then

from vataga.engine import application
from tests.product.real_git import commit, git
from tests.product.steps.problem_steps import rows
from tests.product.steps.target_taken_in_steps import ALONE, real, reference

SECRET = "SECRET-TOKEN"
ANSWER = "Push cannot contain secrets"
HOOK = f"""#!/bin/sh
while read old new ref; do
    for c in $(git rev-list "$new" --not --all); do
        if git show "$c" | grep -q {SECRET}; then
            echo "error: GH013: Repository rule violations found for $ref." >&2
            echo "- {ANSWER}" >&2
            exit 1
        fi
    done
done
"""


@given("GitHub refuses the push of task 1 for what a file holds")
def _refuses_content(scene):
    real(scene, ALONE)
    hook = Path(scene.repository.origin) / "hooks" / "pre-receive"
    hook.write_text(HOOK)
    hook.chmod(0o755)

    def work(folder, run):
        if run == 0:
            commit(folder, "task-1.txt", f"{SECRET}\n")
            scene.held = git(folder, "rev-parse", "--short", "HEAD")
        else:       # the commit was never pushed: it is written anew, as the worker is told
            git(folder, "reset", "-q", "--soft", "origin/main")
            Path(folder, "task-1.txt").write_text("no secret\n")
            git(folder, "add", "task-1.txt")
            git(folder, "commit", "-qm", "task 1")
    scene.ctx.engine.agent.acts[("worker", 1)] = [work]


@then("the queue shows no row for GitHub")
def _no_row(scene):
    if hasattr(scene, "refused_merges"):         # the merge the code host does not allow, on the world of `problem_steps`
        assert rows(scene) == []
    else:
        assert "GitHub" not in json.dumps(application.show_queue(scene.ctx))


@then("the worker of task 1 is run again and told the answer of GitHub")
def _told_the_answer(scene):
    prompts = [text for role, subject, text in scene.ctx.engine.agent.prompts if (role, subject) == ("worker", 1)]
    assert len(prompts) == 2, prompts
    assert ANSWER in prompts[1] and scene.held in prompts[1], prompts[1]
    assert git(scene.repository.origin, "show", "main:task-1.txt") == "no secret", "the task of " + reference(1) + " did not end"
