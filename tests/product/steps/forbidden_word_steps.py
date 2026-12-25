"""Steps of `product/task-workflow/forbidden-word.feature`: what the roles of a public repository are told, and what of their answers goes back to them.
`scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from tests.product.steps.role_failed_steps import FINDINGS, step_until
from tests.product.steps.workflow_steps import REFERENCE, journal, serve, settings_of, step_until_it_waits
from tests.product.world import REPOSITORY, RERUN, bug, bug_tests_fail
from vataga.engine import findings
from vataga.engine.journal import Journal


@given(parsers.parse('a public repository and a list with the word "{word}"'))
def _public(scene, monkeypatch, word):
    listed = scene.tmp.parent / "deny_terms.txt"
    listed.write_text(f"{word}\n")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(listed))
    scene.ctx = serve(scene.tmp, extra="public = true\n")


@given("the settings keep the words from the provider of the worker")
def _left_out(scene):
    providers = {model.partition(":")[0] for model in scene.ctx.loaded.value("roles.worker.models")}
    settings_of(scene.ctx, "".join(f"[providers.{name}]\ndeny_terms = false\n" for name in sorted(providers)))


@when("the worker of task 1 is started")      # "the reviewer of task 1 is started" is a step of `answer_schema_steps`, for both features
def _worker_started(scene):
    step_until(scene, REFERENCE, lambda: bool(scene.ctx.engine.agent.prompts))


def told(scene):
    """The prompt of the run started last: the one the `When` stepped the task to."""
    return scene.ctx.engine.agent.prompts[-1][2]


@then(parsers.parse('it is told not to write "{word}"'))
def _told(scene, word):
    assert f"- {word}" in told(scene).splitlines() and "never write" in told(scene)


@then(parsers.parse('it is not told the word "{word}"'))
def _not_told(scene, word):
    assert word not in told(scene)


# ---- what holds a word goes back to its role (the roles of a finding: `orchestrator` places it, `triage` reproduces it)

def investigate(outcome):
    return ("investigate", {"outcome": outcome, "reason": "it is real", "task": 1})


def confirmed(cause="run.py resets the counter", *titles):
    return ("confirmed", {"cause": cause, "reproduction": "run it", "reason": "it loops",
                          "tasks": [{"title": title, "body": "the cause", "test": bug(number)} for number, title in enumerate(titles or ["stop the loop"])]})


def a_finding(scene, outcome, triage):
    """A finding of task 1 whose orchestrator places it as `outcome` and whose triage answers `triage`, one item per run."""
    ctx = scene.ctx
    file, table = ctx.folder / "engine.toml", f"[repositories.{REPOSITORY}]\n"
    file.write_text(file.read_text().replace(table, table + RERUN))
    settings_of(ctx, FINDINGS + '[repository_defaults.cards]\nconfirm = "none"\n')      # filed with nobody asked
    bug_tests_fail(ctx.world)
    ctx.engine.agent.verdicts.update({("orchestrator", "finding"): investigate(outcome), ("triage", "finding"): triage})
    scene.comments = []

    def comment(number, text):
        scene.comments.append((number, text))
        return len(scene.comments)

    ctx.engine.tracker.comment = comment
    found = findings.make("vataga/engine/run.py:120", "the retry loop never stops", "the counter is reset on every pass")
    scene.finding, _ = findings.enter(ctx.engine, found, task=1)


def finding_journal(scene):
    return Journal(REPOSITORY, scene.finding.name(), scene.ctx.folder / "state").read()


@given(parsers.parse('the role writes a comment that holds "{word}" and then one that does not'))
def _once(scene, word):
    a_finding(scene, "comment on task", [confirmed(f"the {word.title()} client resets the counter"), confirmed("the second cause")])


@given(parsers.parse('the role proposes {count:d} tasks, the second holds "{word}", and then {again:d} that do not'))
def _tasks(scene, count, word, again):
    first = [f"task {n}" for n in range(1, count + 1)]
    first[1] += f" of {word}"
    a_finding(scene, "standalone", [confirmed("a cause", *first), confirmed("a cause", *(f"clean task {n}" for n in range(1, again + 1)))])


@given(parsers.parse('the role writes "{word}" into every comment'))
def _always(scene, word):
    a_finding(scene, "comment on task", [confirmed(f"{word} resets the counter")])


@when("the engine steps the finding until it ends")
def _ends(scene):
    step_until_it_waits(scene, scene.finding.text())
    assert any(str(e.get("step", "")).startswith("close finding") and e.get("result") == "ok" for e in finding_journal(scene)), finding_journal(scene)


@then("the second comment is on the task")
def _second(scene):
    assert [number for number, _ in scene.comments] == [1] and "the second cause" in scene.comments[0][1]


@then(parsers.parse('the journal of the finding does not hold "{word}"'))
def _clean(scene, word):
    assert word not in str(finding_journal(scene)).lower()
    again = [prompt for role, _, prompt in scene.ctx.engine.agent.prompts if role == "triage"][1]
    assert "data.cause" in again and f'"{word}"' in again      # the role is told the place and the word


@then(parsers.parse("{count:d} tasks were filed"))
def _filed(scene, count):
    assert [title for title, _ in scene.ctx.world.filed.values()] == [f"clean task {n}" for n in range(1, count + 1)]


@then(parsers.parse("the role was run {times:d} times for the comment"))
def _runs(scene, times):
    assert scene.ctx.engine.agent.runs("triage", "finding") == times


@then("nothing was written to the tracker")
def _nothing(scene):
    assert scene.comments == [] and scene.ctx.world.filed == {} and scene.ctx.world.asked == []
