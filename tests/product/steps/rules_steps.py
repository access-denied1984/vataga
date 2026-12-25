"""Steps of `product/architecture/rules-guard.feature`: the repository's rules as files of a fake repository, the head of a task or an epic
that changes them, and the engine stepped over the fake world (`tests/product/world.py`).

A scenario collects a `plan` (settings, the files at the fork and at the head, the tracker's parents); the engine is built from it at the
first step that needs it. The owner's yes on a merge is given by the step that runs the engine (the examples are about the checks that come
before it); a scenario that wants the question unanswered says so by holding the engine before.
"""
import re
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import application, inbox, run, settings, works_on
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from vataga.engine.refs import Ref
from tests.product.steps import rules_epic
from tests.product.steps.workflow_steps import serve
from tests.product.world import REPOSITORY, build

STATIC = {"product/glossary.md": "The words of the product.\n", "product/README.md": "How the product is read.\n",
          "docs/adr/0001-a-decision.md": "# 1. A decision\n", "tests/product/steps/inbox_steps.py": "# steps\n", "tests/product/plain_words.txt": "words\n",
          "tests/contract/steps.py": "# steps\n"}
HEADER = "Feature: Area\n  What the area is about.\n\n"
DOC_RULE = "  @doc\n  Rule: A documented rule\n    The words of the rule.\n\n"


def plan_of(scene):
    if getattr(scene, "plan", None) is None:
        scene.plan = SimpleNamespace(paths=None, task_tag=None, repo=[], answered_by=None, always_owner=None, workflow="task", base={}, head={},
                                     no_folders=[], parts=[], apart=False, listed=True, unreadable=set(), owner_yes=True, own_workflow=None,
                                     counter=0, ctx=None, epic=None, rule=None, extra_files=[], pre_run=None, extra_workflows=[],
                                     rules_question_kind=None, verdicts=None, runs=None)
    return scene.plan


# ---- the files of the rules

def feature_path(plan, path=None):
    if path:
        return path
    folders = [p for p in plan.paths or [] if p.endswith("/")]
    return "product/area/a.feature" if not folders or "product/" in folders else f"{folders[0]}area/a.feature"


def put(plan, path, base, head):
    """Appends a block to the feature at `path` as it is at the fork and at the head (None: not there)."""
    path = feature_path(plan, path)
    for files, text in ((plan.base, base), (plan.head, head)):
        files.setdefault(path, HEADER)
        files[path] += text or ""


def untagged(tags):
    return "".join(f"  {tag}\n" for tag in tags)


def title(plan, what):
    plan.counter += 1
    return f"{what} {plan.counter}"


def example_text(tags, name, step="Given a step"):
    return f"{untagged(tags)}  Scenario: {name}\n    {step}\n    Then a result\n\n"


def split_tags(text):
    return text.split()


def without(tags, tag):
    return [t for t in tags if t != tag]


def turn_on(plan, kind, tag, tags, path=None):
    """`kind` of item tagged `tags`, whose head has `tags` without `tag`."""
    before, after = split_tags(tags), without(split_tags(tags), tag)
    name = title(plan, kind)
    if kind == "example":
        put(plan, path, example_text(before, name), example_text(after, name))
    elif kind == "rule":
        put(plan, path, f"{untagged(before)}  Rule: {name}\n\n    Scenario: Inside {name}\n      Given a step\n\n",
            f"{untagged(after)}  Rule: {name}\n\n    Scenario: Inside {name}\n      Given a step\n\n")
    else:
        outline = lambda lines: f"  Scenario Outline: {name}\n    Given a <word>\n\n" + "".join(f"    {t}\n" for t in lines) + "    Examples: words\n      | word |\n      | one |\n\n"
        put(plan, path, outline(before), outline(after))


def change_step(plan, tags, path=None):
    name = title(plan, "example")
    put(plan, path, example_text(split_tags(tags), name), example_text(split_tags(tags), name, "Given another step"))


# One entry per way a head changes the rules: (pattern of the change, what it does to the plan).
def _glossary(plan, m): plan.head[m["path"]] = plan.head.get(m["path"], STATIC.get(m["path"], "")) + "A changed line.\n"
def _added_file(plan, m): plan.head[m["path"]] = "# 99. A new decision\n"
def _take_line_off(plan, m): put(plan, None, example_text(split_tags(m["tags"]), title(plan, "example")), example_text([], plan.counter and f"example {plan.counter}"))
def _two_lines(plan, m):
    name = title(plan, "example")
    put(plan, None, f"  @target\n  @task-12\n  Scenario: {name}\n    Given a step\n    Then a result\n\n", f"  @task-12\n  Scenario: {name}\n    Given a step\n    Then a result\n\n")
def _add_target(plan, m):
    name = title(plan, "example")
    tags = split_tags(m["tags"])
    put(plan, None, example_text(tags, name), example_text([*tags, "@target"], name))
def _add_example(plan, m): put(plan, None, "", example_text(split_tags(m["tags"]), title(plan, "example")))
def _remove_example(plan, m): put(plan, None, example_text(split_tags(m["tags"]), title(plan, "example")), "")
def _doc_rule_text(plan, m): put(plan, None, DOC_RULE, DOC_RULE.replace("The words of the rule.", "Other words."))
def _background(plan, m):
    for files, step in ((plan.base, "Given a thing"), (plan.head, "Given another thing")):
        files[feature_path(plan)] = files.get(feature_path(plan), HEADER) + f"  Background:\n    {step}\n\n"
    put(plan, None, example_text(["@task-12"], title(plan, "example")), example_text(["@task-12"], plan.counter and f"example {plan.counter}"))
def _broken(plan, m):
    name = title(plan, "example")
    put(plan, None, example_text(["@task-12"], name), example_text(["@task-12"], name) + "  Scenario: Broken\n    Given a step\n    and then plain words\n")
def _move(plan, m):
    plan.base[m["old"]] = plan.head.pop(m["old"], None) or HEADER + example_text(["@task-12"], "A moved example")
    plan.base[m["old"]] = plan.base[m["old"]] if plan.base[m["old"]].strip() else HEADER
    plan.head[m["old"]] = None
    plan.head[m["new"]] = plan.base[m["old"]]
def _description(plan, m):
    put(plan, None, example_text(["@task-12"], title(plan, "example")), example_text(["@task-12"], plan.counter and f"example {plan.counter}"))
    plan.head[feature_path(plan)] = plan.head[feature_path(plan)].replace("What the area is about.", "What else the area is about.")
def _doc_rule_tag(plan, m): put(plan, None, DOC_RULE, DOC_RULE.replace("  @doc\n", "  @doc @target\n"))
def _same_title(plan, m):
    one = "    Scenario: Same title\n      Given a step\n\n"
    put(plan, None, f"  Rule: A rule\n\n{one}", f"  Rule: A rule\n\n{one}{one}")
def _step_files(plan, m):
    for path in (m["first"], m["second"]):
        plan.head[path] = STATIC[path] + "changed\n"
def _takes_out(plan, m):
    kind = {"an example": "example", "a rule": "rule", "an Examples block of an outline": "block"}[m["kind"]]
    turn_on(plan, kind, m["tag"], m["tags"])
def _takes_out_two(plan, m):
    for tags in (m["first"], m["second"]):
        turn_on(plan, "example", "@target", tags)
def _takes_out_line(plan, m):
    name = title(plan, "example")
    put(plan, None, f"  {m['above']}\n  {m['line']}\n  Scenario: {name}\n    Given a step\n    Then a result\n\n", f"  {m['line']}\n  Scenario: {name}\n    Given a step\n    Then a result\n\n")
def _takes_off(plan, m):
    name = title(plan, "example")
    put(plan, None, example_text(split_tags(m["line"]), name), example_text([], name))
def _change_step(plan, m): change_step(plan, m["tags"], m.get("path"))
def _every(plan, m): pass


CHANGES = [
    (r'takes "(?P<tag>[^"]+)" out of the tags "(?P<tags>[^"]+)" of (?P<kind>an example|a rule|an Examples block of an outline)', _takes_out),
    (r'takes "@target" out of the tags "(?P<first>[^"]+)" and "(?P<second>[^"]+)" of two examples', _takes_out_two),
    (r'takes out the line "(?P<line>@target)" above the line "(?P<above>@task-\d+)" of an example', lambda plan, m: _takes_out_line(plan, {"line": m["above"], "above": m["line"]})),
    (r'takes the line "(?P<line>[^"]+)" off an example', _takes_off),
    (r'adds "@target" to the tags "(?P<tags>[^"]+)" of an example', _add_target),
    (r'changes a step of an example tagged "(?P<tags>[^"]+)"(?: in "(?P<path>[^"]+)")?', _change_step),
    (r'adds an example tagged "(?P<tags>[^"]+)"', _add_example),
    (r'removes an example tagged "(?P<tags>[^"]+)"', _remove_example),
    (r'changes "(?P<first>tests/product/steps/inbox_steps\.py)" and "(?P<second>tests/product/plain_words\.txt)"', _step_files),
    (r'changes the code of a step in "(?P<path>[^"]+)"', _glossary),
    (r'changes "(?P<path>product/(?:glossary|README)\.md)"', _glossary),
    (r'adds "(?P<path>[^"]+\.md)"', _added_file),
    (r'adds "(?P<path>[^"]+\.feature)"', lambda plan, m: plan.head.__setitem__(m["path"], HEADER + example_text(["@task-12"], "A new example"))),
    (r'changes the text of a rule tagged "@doc"', _doc_rule_text),
    (r'changes a step of the background of a feature', _background),
    (r'leaves a feature that does not parse', _broken),
    (r'moves "(?P<old>[^"]+)" to "(?P<new>[^"]+)"', _move),
    (r'changes the description of a feature', _description),
    (r'adds "@target" to the tags of a rule tagged "@doc"', _doc_rule_tag),
    (r'gives two examples of one rule the same title', _same_title),
]


def apply_change(plan, change):
    for pattern, action in CHANGES:
        found = re.fullmatch(pattern, change)
        if found:
            action(plan, found.groupdict())
            return
    raise AssertionError(f"the step does not know the change: {change}")


# ---- the settings and the files, as they are given

@given(parsers.re(r"the repository's rules are (?P<paths>.+)"))
def _rules_are(scene, paths):
    plan_of(scene).paths = re.findall(r'"([^"]*)"', paths)


@given("the repository keeps the shipped rules")
def _shipped_rules(scene):
    plan_of(scene).paths = None


@given("the repository has no rules")
def _no_rules(scene):
    plan_of(scene).paths = []


@given(parsers.parse('the repository\'s tag of a task is "{tag}"'))
def _task_tag(scene, tag):
    plan_of(scene).task_tag = tag


@given(parsers.parse('the repository has no folder "{folder}"'))
def _no_folder(scene, folder):
    plan_of(scene).no_folders.append(folder)


@given("the repository merges tasks without the owner")
def _without_owner(scene):
    plan_of(scene).repo.append("merge_without_owner = true")


@given("the repository's questions are answered by the orchestrator")
def _orchestrator(scene):
    plan_of(scene).answered_by = "orchestrator"


@given(parsers.parse('the repository\'s questions that always reach the owner are of the kind "{kind}"'))
def _always(scene, kind):
    plan_of(scene).always_owner = [kind]


@given("no kind of question always reaches the owner in the repository")
def _no_kind(scene):
    plan_of(scene).always_owner = []


@given(parsers.parse('the repository\'s own workflow "{name}" merges without a rules node'))
def _fast(scene, name):
    plan_of(scene).own_workflow = name


@given(parsers.parse('task {number:d} runs in the workflow "{name}"'))
def _runs_in(scene, number, name):
    plan_of(scene).workflow = name


@given("the tracker keeps epics apart from tasks")
def _apart(scene):
    plan_of(scene).apart = True


@given("the tracker names an epic by a task number")
def _by_number(scene):
    plan_of(scene).apart = False


@given(parsers.parse("epic {epic:d} has the tasks {first:d} and {second:d}"))
def _epic_has(scene, epic, first, second):
    plan_of(scene).epic = SimpleNamespace(id=str(epic), tasks=[first, second], workflow="epic", delivered=False)


@given(parsers.parse('epic "{epic}" runs in the workflow "{workflow}" and has the tasks {first:d} and {second:d}'))
def _epic_runs(scene, epic, workflow, first, second):
    plan = plan_of(scene)
    plan.epic = SimpleNamespace(id=epic, tasks=[first, second], workflow=workflow, delivered=False)
    plan.ids = True


@given(parsers.parse("task {part:d} is a part of task {parent:d}"))
def _part(scene, part, parent):
    plan_of(scene).parts.append((part, parent, None))


@given(parsers.parse('task {part:d} is a part of task {parent:d} in epic "{epic}"'))
def _part_in_epic(scene, part, parent, epic):
    plan_of(scene).parts.append((part, parent, epic))


@given("the repository's tracker is a plugin that does not list the method parent_of")
def _plugin(scene):
    plan_of(scene).listed = False


@given(parsers.parse("the tracker cannot read the parent of task {number:d} now"))
def _unreadable(scene, number):
    plan = plan_of(scene)
    plan.unreadable.add(number)
    if plan.ctx is not None:
        plan.ctx.world.unreadable_parents.add(number)


@given(parsers.parse('a rule tagged "{tag}" holds an example tagged "{first}" and an example tagged "{second}"'))
def _rule_holds(scene, tag, first, second):
    plan = plan_of(scene)
    plan.rule = f"  {tag}\n  Rule: A big rule\n\n    {first}\n    Scenario: Of the first\n      Given a step\n\n    {second}\n    Scenario: Of the second\n      Given a step\n\n"
    put(plan, None, plan.rule, plan.rule)


@given(parsers.parse('the head of task {number:d} takes "@target" out of the tags of the rule'))
def _rule_turned_on(scene, number):
    plan = plan_of(scene)
    path = feature_path(plan)
    plan.head[path] = plan.head[path].replace("  @target\n  Rule: A big rule", "  Rule: A big rule")


@given(parsers.re(r'the head of (?:task|epic) (?P<number>"?\w+"?) (?P<change>(?:takes|adds|removes|changes|leaves|moves|gives).+)'))
def _head_changes(scene, number, change):
    apply_change(plan_of(scene), change)


@given(parsers.parse("task {number:d} has an open pull request"))
def _open_pull_request(scene, number):
    plan_of(scene).pre_run = number


@given(parsers.parse('the reviewer of task {number:d} answered "go"'))
def _reviewer_go(scene, number):
    """Its verdict is the fake agent's usual one; the engine is run up to the owner's question, the head as it is."""
    plan, ctx = plan_of(scene), None
    plan.owner_yes = False
    step_until_it_waits(scene, "task", number)
    plan.owner_yes = True
    assert any(entry.get("step") == "reviewer" and entry.get("result") == "go" for entry in entries_of(scene, "task", number))


@given(parsers.re(r'a new head of task (?P<number>\d+) (?P<change>(?:takes|adds|removes|changes).+)'))
def _new_head(scene, number, change):
    plan, ctx = plan_of(scene), world_of(scene)
    world = ctx.world
    apply_change(plan, change)
    world.rules_base, head = files_of(plan)
    branch = next(e["data"]["name"] for e in entries_of(scene, "task", number)
                  if e.get("step") == "branch" and (e.get("data") or {}).get("name"))
    world.rules_at[world.remote[branch]] = world.rules_base     # the head reviewed changed no rule; the new one does, and so do the worker's after it
    world.rules_head = head
    world.remote[branch] = "head-new"
    world.prs[branch] = Pr(world.prs[branch].number, "open", "head-new", world.prs[branch].base, branch, world.prs[branch].url)


@given(parsers.re(r'every head of task (?P<number>\d+) (?P<change>changes .+)'))
def _every_head(scene, number, change):
    apply_change(plan_of(scene), change)


# ---- the engine

def engine_toml(plan):
    lines = ["[skills]", 'adapter = "none"']
    enabled = []
    for name in [plan.workflow, *([plan.epic.workflow] if plan.epic else []), *plan.extra_workflows]:
        if name not in enabled:
            enabled.append(name)
    if plan.epic and plan.epic.workflow == "epic local":
        enabled = ["task local", "epic local"]
    if plan.runs is not None:       # the list the example names: what the repository runs, whatever its workflow is
        lines += ["[repository_defaults]", "enabled_workflows = " + rules_list(plan.runs)]
    elif enabled != ["task"]:
        lines += ["[repository_defaults]", "workflows = " + rules_list(enabled)]
    lines += [f"[repositories.{REPOSITORY}]", 'engine = "new"', 'tracker = "github:a/b"', *plan.repo]
    if any("local" in name for name in enabled):
        lines.append('base = "main"')
    if plan.paths is not None or plan.task_tag:
        lines.append(f"[repositories.{REPOSITORY}.rules]")
        lines += [f"paths = {rules_list(plan.paths)}"] if plan.paths is not None else []
        lines += [f'task_tag = "{plan.task_tag}"'] if plan.task_tag else []
        lines += [f'question_kind = "{plan.rules_question_kind}"'] if plan.rules_question_kind else []
    if plan.answered_by or plan.always_owner is not None:
        lines.append(f"[repositories.{REPOSITORY}.questions]")
        lines += [f'answered_by = "{plan.answered_by}"'] if plan.answered_by else []
        lines += [f"always_owner = {rules_list(plan.always_owner)}"] if plan.always_owner is not None else []
    own = {name: ['checks_from = "codehost"'] for name in enabled if "local" in name and plan.epic}     # the fake host answers the checks
    if plan.epic and not plan.epic.id.isdigit():
        own.setdefault(plan.epic.workflow, []).append('id_pattern = "[A-Za-z0-9][A-Za-z0-9_-]*"')
    for name, rows in own.items():
        lines += [f'[workflows."{name}"]', *rows]
    if plan.own_workflow:
        from tests.engine import schemes
        lines.append(schemes.minimal(plan.own_workflow, start="merge")
                     + f'[workflows."{plan.own_workflow}".nodes.merge]\nkind = "action"\ndo = "merge"\npasses = ["ok"]\nnext = "done"\n'
                     + f'[workflows."{plan.own_workflow}".edges."merge: owner"]\nfrom = "merge"\nto = "@owner"\n' + schemes.fails(plan.own_workflow))
    return "\n".join(lines) + "\n"


def rules_list(items):
    return "[" + ", ".join(f'"{item}"' for item in items) + "]"


def files_of(plan):
    """`(at the fork, at a head)` as the fake Git reads them."""
    kept = {path: text for path, text in STATIC.items() if not any(path.startswith(folder) for folder in plan.no_folders)}
    base = {**kept, **plan.base}
    head = {**kept, **plan.head}
    return ({p: t for p, t in base.items() if t is not None}, {p: t for p, t in head.items() if t is not None})


def world_of(scene):
    """The context of a daemon over the fake world, built from the plan once."""
    plan = plan_of(scene)
    if plan.ctx is not None:
        return plan.ctx
    folder = scene.tmp
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text(engine_toml(plan))
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
    ctx = serve_with(folder, loaded, parents=plan.listed, apart=plan.apart and plan.epic is not None, verdicts=plan.verdicts)
    world = ctx.world
    world.rules_base, world.rules_head = files_of(plan)
    for number in (12, 13, 14):
        world.states[number], world.blockers[number] = "open", []
    for part, parent, epic in plan.parts:
        world.parents[part] = parent
        if epic or plan.apart:
            world.epic_ids[part] = epic or f"E{parent}"
    world.unreadable_parents |= plan.unreadable
    plan.ctx = ctx
    rules_epic.prepare(scene, plan, ctx)
    return ctx


def serve_with(folder, loaded, parents=True, apart=False, verdicts=None):
    """`workflow_steps.serve` over settings of the plan."""
    from tests.product.steps.workflow_steps import drive
    world, engine = build(folder, verdicts, loaded=loaded, parents=parents, apart=apart)
    found = drive(folder, engine)
    return SimpleNamespace(daemon=found, loaded=found.loaded, engine=engine, world=world, folder=folder)


def reference(kind, number):
    return f"{REPOSITORY}#{number}" if kind == "task" else f"{REPOSITORY}#epic-{number}"


def journal_of(ctx, kind, number):
    return Journal(REPOSITORY, str(number) if kind == "task" else f"epic-{number}", ctx.folder / "state")


def waiting_for_yes(ctx, ref):
    return [item for item in application.list_inbox(ctx) if item["ref"] == ref and not item["question"] and item["step"] == "owner yes on merge"]


def step_until_it_waits(scene, kind, number):
    ctx, plan = world_of(scene), plan_of(scene)
    ref = reference(kind, number)
    if kind == "epic" and not plan.epic.delivered:
        step_until_it_waits_on(scene, ctx, plan, ref, 80)        # up to the members it waits for
        rules_epic.deliver_members(ctx, plan)
    step_until_it_waits_on(scene, ctx, plan, ref, 80)


def step_until_it_waits_on(scene, ctx, plan, ref, limit):
    for _ in range(limit):
        if not application.step_task(ctx, ref)["entries"]:
            if plan.owner_yes and (asked := waiting_for_yes(ctx, ref)):
                application.answer_option(ctx, asked[0]["qid"], "yes", None)
                continue
            return
    pytest.fail(f"{ref} did not settle in {limit} steps")


@given(parsers.re(r'the inbox holds the question "(?P<text>[^"]+)" of epic (?P<number>[0-9]{2,}|[0-9a-z]{10,})'))
def _inbox_held(scene, text, number):
    step_until_it_waits(scene, "epic", number)
    assert text in items_of(scene, "epic", number), items_of(scene, "epic", number)


@given(parsers.re(r'the head of epic (?P<number>\d+) is fixed by hand'))
def _fixed(scene, number):
    plan = plan_of(scene)
    rules_epic.fix_by_hand(scene, plan, world_of(scene))


@given("nothing has changed")
def _nothing(scene):
    pass


@when(parsers.re(r'the owner answers "(?P<answer>[^"]+)" to the question of epic (?P<number>\w+)'))
def _owner_answers(scene, answer, number):
    ctx, ref = world_of(scene), reference("epic", number)
    for _ in range(2):
        asked = [item for item in application.list_inbox(ctx) if item["ref"] == ref]
        try:
            application.answer_option(ctx, asked[0]["qid"], answer, None)
            return
        except inbox.AnswerError as error:
            # a head fixed by hand is a new head: the question is put again for it, and the owner answers that one
            assert "stale: head changed" in str(error), str(error)
            application.step_task(ctx, ref)
    pytest.fail("the question is stale again")


@then(parsers.re(r'epic (?P<number>\w+) was not merged and holds the question "(?P<text>[^"]+)"'))
def _not_merged_holds(scene, number, text):
    assert not merged(scene, "epic", number) and text in items_of(scene, "epic", number)


@then(parsers.re(r'epic (?P<number>\w+) was stopped'))
def _stopped(scene, number):
    entries = entries_of(scene, "epic", number)
    assert any(entry.get("step") == "rules: changed" and entry.get("result") == "stop" for entry in entries) and not merged(scene, "epic", number)


@then(parsers.parse("the orchestrator was not started for epic {number:d}"))
def _no_orchestrator(scene, number):
    assert not [start for start in world_of(scene).engine.agent.starts if start[0] == "orchestrator"]


@when(parsers.re(r'the engine steps (?P<kind>task|epic) "?(?P<number>\w+)"? until it waits'))
def _steps(scene, kind, number):
    step_until_it_waits(scene, kind, number)


def entries_of(scene, kind, number):
    return journal_of(world_of(scene), kind, number).read()


def merged(scene, kind, number):
    return any(entry.get("step") == "merge" and entry.get("result") == "ok" or entry.get("step") == "merge locally" and entry.get("result") == "ok"
               for entry in entries_of(scene, kind, number))


@then(parsers.re(r'(?P<kind>task|epic) "?(?P<number>\w+)"? was merged'))
def _merged(scene, kind, number):
    assert merged(scene, kind, number), "\n".join(str({k: v for k, v in e.items() if k not in ("at", "source")}) for e in entries_of(scene, kind, number)[-12:])


@then(parsers.re(r'(?P<kind>task|epic) "?(?P<number>\w+)"? was not merged'))
def _not_merged(scene, kind, number):
    assert not merged(scene, kind, number)


def worker_prompts(scene, number):
    return [prompt for role, n, prompt in world_of(scene).engine.agent.prompts if role == "worker" and n == number]


@then(parsers.parse('the worker of task {number:d} was started again with a problem that says "{text}"'))
def _problem_says(scene, number, text):
    prompts = worker_prompts(scene, number)
    assert len(prompts) >= 2 and text in prompts[-1], prompts[-1][-600:] if prompts else "the worker was not started"


@then(parsers.parse('the worker of task {number:d} was started again with a problem that names the example of "{tag}"'))
def _problem_names(scene, number, tag):
    plan = plan_of(scene)
    path = feature_path(plan)
    line = next(i for i, text in enumerate(world_of(scene).world.rules_head[path].splitlines(), 1) if text.strip() == tag) + 1       # the line of its scenario
    prompts = worker_prompts(scene, number)
    assert len(prompts) >= 2 and f"{path}:{line}:" in prompts[-1], prompts[-1][-600:] if prompts else "the worker was not started"


@then(parsers.parse("the worker of task {number:d} was not started again"))
def _not_again(scene, number):
    if world := getattr(scene, "update", None):       # the threaded world of the lost runs
        starts = [handle for role, task, handle in world.agent.starts if (role, task) == ("worker", number)]
        assert starts == [scene.handle], starts
        return
    assert len(worker_prompts(scene, number)) == 1


def items_of(scene, kind, number):
    ref = reference(kind, number)
    return [(item["question"]["text"] if item["question"] else item["step"]) for item in application.list_inbox(world_of(scene)) if item["ref"] == ref]


@then(parsers.re(r'the inbox holds the question "(?P<text>[^"]+)" of (?P<kind>task|epic) (?P<number>[0-9]{2,}|[0-9a-z]{10,})'))
def _inbox_holds(scene, text, kind, number):
    assert text in items_of(scene, kind, number), items_of(scene, kind, number)


@then(parsers.re(r'the inbox holds no question "(?P<text>[^"]+)" of (?P<kind>task|epic) (?P<number>[0-9]{2,}|[0-9a-z]{10,})'))
def _inbox_holds_none(scene, text, kind, number):
    assert text not in items_of(scene, kind, number)


# ---- the prompts of the roles

def prompt_for(scene, kind, number, role):
    """The prompt the engine would make for `role` on task `number` (or on pull request `number` in `pr comments`)."""
    ctx = world_of(scene)
    if kind == "task":
        ref = Ref(REPOSITORY, "task", str(number), "")
        journal = Journal(REPOSITORY, str(number), ctx.folder / "state")
        facts = works_on.WORKS_ON["task"].facts(ctx.engine, ref, [])
    else:
        ref = Ref(REPOSITORY, "pr comments", str(number), "pr-")
        journal = Journal(REPOSITORY, ref.name(), ctx.folder / "state")
        facts = works_on.WORKS_ON["pr"].facts(ctx.engine, ref, [])
    return run.role_prompt(run.Ctx(ctx.engine, ref, journal, [], facts), role, "/f")


def run_until_role(scene, kind, number, role, limit=80):
    """Step the reference until `role` starts and return its prompt; the engine is left at that start."""
    ctx = world_of(scene)
    ref = Ref(REPOSITORY, kind, str(number), "")
    for _ in range(limit):
        run.step(ctx.engine, ref)
        prompts = [prompt for found_role, found_number, prompt in ctx.engine.agent.prompts
                   if found_role == role and found_number == number]
        if prompts:
            return prompts[-1]
    pytest.fail(f"{role} for {reference(kind, number)} did not start")


def ensure_task_journal(scene, number, branch):
    """Run the task until a role starts on `branch`, so `works_on.task_of_branch` reads a real journal."""
    ctx = world_of(scene)
    journal = Journal(REPOSITORY, str(number), ctx.folder / "state")
    if any(entry.get("branch") == branch and "started" in entry for entry in journal.read()):
        return
    ref = Ref(REPOSITORY, "task", str(number), "")
    for _ in range(40):
        run.step(ctx.engine, ref)
        if any(entry.get("branch") == branch and "started" in entry for entry in journal.read()):
            return
    pytest.fail(f"task {number} did not start a role on {branch}")


@given(parsers.parse("pull request {number:d} is the pull request of task {task:d}"))
def _pr_of_task(scene, number, task):
    plan = plan_of(scene)
    plan.extra_workflows = [*plan.extra_workflows, "pr comments"]
    ctx = world_of(scene)
    # the branch the engine gives the task from its title (works_on.title_name), so the PR and the journal name the same branch
    branch = works_on.title_name(ctx.engine, task, ctx.engine.tracker.task(task).title)
    ctx.world.prs[branch] = Pr(number, "open", f"head-{number}", "main", branch, f"https://pr/{number}", f"PR {number}", "me")
    ensure_task_journal(scene, task, branch)


@given(parsers.parse("pull request {number:d} is the pull request of no task"))
def _pr_of_no_task(scene, number):
    plan = plan_of(scene)
    plan.extra_workflows = [*plan.extra_workflows, "pr comments"]
    ctx = world_of(scene)
    branch = f"feat/sp-{number}/x"
    ctx.world.prs[branch] = Pr(number, "open", f"head-{number}", "main", branch, f"https://pr/{number}", f"PR {number}", "me")


@given("the worker of task 12 asks a question")
def _worker_asks(scene):
    plan_of(scene).verdicts = {("worker", 12): ("ask_owner", {"question": "Is the example wrong?",
                                                             "options": [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]})}


@given(parsers.parse('the repository marks a question about a wrong rule with the kind "{kind}"'))
def _mark_rule_kind(scene, kind):
    plan_of(scene).rules_question_kind = kind


@given(parsers.parse("the repository's questions of the kind \"{kind}\" always reach the owner"))
def _questions_kind_owner(scene, kind):
    plan = plan_of(scene)
    plan.always_owner = [*(plan.always_owner or []), kind]


@given(parsers.parse("the worker of task {number:d} asks, with the kind it was told, whether an example is wrong"))
def _worker_asks_kind(scene, number):
    kind = plan_of(scene).rules_question_kind or "rules"
    plan_of(scene).verdicts = {("worker", number): ("ask_owner", {"question": "Is the example wrong?", "kind": kind,
                                                                 "options": [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]})}


@when(parsers.parse('the prompt of the role "{role}" for task {number:d} is made'))
def _prompt_for_task(scene, role, number):
    scene.prompt = prompt_for(scene, "task", number, role)


@when(parsers.parse('the prompt of the role "{role}" for pull request {number:d} is made'))
def _prompt_for_pr(scene, role, number):
    scene.prompt = prompt_for(scene, "pr", number, role)


@when("the prompt of the orchestrator for that question is made")
def _prompt_for_orchestrator(scene):
    scene.prompt = run_until_role(scene, "task", 12, "orchestrator")


@then(parsers.re(r'it names (?P<texts>"[^"]+"(?: and "[^"]+")+)$'))
def _names_all(scene, texts):
    for expected in re.findall(r'"([^"]*)"', texts):
        assert expected in scene.prompt, (expected, scene.prompt[-2000:])


@then(parsers.re(r'it does not name (?P<texts>"[^"]+"(?: and "[^"]+")+)$'))
def _not_names_all(scene, texts):
    for expected in re.findall(r'"([^"]*)"', texts):
        assert expected not in scene.prompt, (expected, scene.prompt[-2000:])


@then(parsers.re(r'it does not name (?P<text>"[^"]+")$'))
def _not_name_one(scene, text):
    assert re.findall(r'"([^"]*)"', text)[0] not in scene.prompt, scene.prompt[-2000:]


@then(parsers.parse('it names the kind "{kind}"'))
def _names_kind(scene, kind):
    assert f'"kind": "{kind}"' in scene.prompt, scene.prompt[-2000:]


@then("it says that a step definition loosened for the examples that use it is a must")
def _loosened_must(scene):
    assert "loosened" in scene.prompt and "must" in scene.prompt, scene.prompt[-2000:]


@then("it does not say that a step definition loosened for the examples that use it is a must")
def _not_loosened_must(scene):
    assert "loosened" not in scene.prompt, scene.prompt[-2000:]


@then("it says that a change of the rules is never an answer")
def _never_an_answer(scene):
    assert "never an answer" in scene.prompt, scene.prompt[-2000:]


@then("the inbox holds the question of the worker of task 12")
def _inbox_holds_worker_question(scene):
    ctx = world_of(scene)
    ref = reference("task", 12)
    found = [item for item in application.list_inbox(ctx) if item["ref"] == ref and item["question"]]
    assert any(item["question"]["text"] == "Is the example wrong?" and item.get("step") == "worker" for item in found), found


@then(parsers.parse("the orchestrator was not started for task {number:d}"))
def _no_orchestrator_task(scene, number):
    assert not [start for start in world_of(scene).engine.agent.starts if start[0] == "orchestrator" and start[1] == number]


# ---- the settings

@when("the settings of the repository are loaded")
def _load(scene):
    plan = plan_of(scene)
    folder = scene.tmp
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text(engine_toml(plan))
    try:
        scene.loaded, scene.refused = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR), None
    except settings.SettingsError as error:
        scene.loaded, scene.refused = None, error


@then("the load stops naming rules.question_kind and questions.always_owner")
def _load_stops(scene):
    assert scene.refused is not None and "rules.question_kind" in str(scene.refused) and "questions.always_owner" in str(scene.refused)


@then("the settings load")
def _settings_load(scene):
    assert scene.refused is None, str(scene.refused)


@then(parsers.parse('the load warns that "{name}" merges without the rules check'))
def _load_warns(scene, name):
    assert scene.refused is None, str(scene.refused)
    assert any(f"{name}: merge merges without the rules check" in warning.message for warning in scene.loaded.warnings), [w.message for w in scene.loaded.warnings][-5:]


def step_until_worker_started(scene, kind, number, limit=80):
    """Step until `worker` starts; the engine is left at that start."""
    ctx, ref = world_of(scene), reference(kind, number)
    for _ in range(limit):
        application.step_task(ctx, ref)
        if worker_prompts(scene, number):
            return
    pytest.fail(f"the worker for {reference(kind, number)} did not start")


def notice_items(scene, number):
    title = f"{reference('task', number)} waits for the tracker"
    return [item for item in application.list_inbox(world_of(scene))
            if item["ref"] == f"{REPOSITORY}#0" and item["kind"] == "notice" and item["step"] == title]


@when(parsers.parse("the daemon ticks {seconds:d} seconds after the tracker wait of task {number:d} began"))
def _tick_after_wait(scene, seconds, number):
    ctx = world_of(scene)
    waits = [entry for entry in entries_of(scene, "task", number) if entry.get("waiting_for") == "tracker_read"]
    assert waits, "the task has no tracker wait"
    now = datetime.fromisoformat(waits[0]["at"]).timestamp() + seconds
    ctx.daemon.clock = lambda: now
    ctx.daemon.tick()


@then(parsers.parse("the inbox holds no tracker notice for task {number:d}"))
def _no_tracker_notice(scene, number):
    assert not notice_items(scene, number)


@then(parsers.parse('the inbox holds one tracker notice for task {number:d} with only "{option}"'))
def _one_tracker_notice(scene, number, option):
    items = notice_items(scene, number)
    assert len(items) == 1, items
    assert not items[0]["question"] and items[0]["options"] == [option], items[0]


@when(parsers.parse('the owner answers "{answer}" to the tracker notice for task {number:d}'))
def _ack_tracker_notice(scene, answer, number):
    item, = notice_items(scene, number)
    application.answer_option(world_of(scene), item["qid"], answer, None)


@when(parsers.re(r"the engine steps task (?P<number>\d+) until the worker of task (?P<worker>\d+) was started once"))
def _until_worker_started(scene, number, worker):
    assert int(number) == int(worker)
    step_until_worker_started(scene, "task", int(worker))


@when(parsers.parse('the engine steps task {number:d} until the reviewer of task {reviewed:d} answered "go"'))
def _until_reviewer_go(scene, number, reviewed):
    assert number == reviewed
    ctx, ref = world_of(scene), reference("task", number)
    for _ in range(80):
        application.step_task(ctx, ref)
        if any(entry.get("step") == "reviewer" and entry.get("result") == "go" for entry in entries_of(scene, "task", number)):
            return
    pytest.fail(f"the reviewer of {ref} did not answer go")


@then(parsers.parse("the worker of task {number:d} was not started"))
def _not_started(scene, number):
    assert len(worker_prompts(scene, number)) == 0


@then(parsers.parse("the worker of task {number:d} was started once"))
def _started_once(scene, number):
    assert len(worker_prompts(scene, number)) == 1


@then(parsers.parse("the journal has no start of the worker of task {number:d}"))
def _no_worker_start(scene, number):
    starts = [entry for entry in entries_of(scene, "task", number) if entry.get("started") == "worker"]
    assert starts == [], starts


@then(parsers.parse("the journal has one wait of the worker of task {number:d} for the tracker"))
def _one_worker_wait(scene, number):
    waits = [entry for entry in entries_of(scene, "task", number)
             if entry.get("waiting") == "worker" and entry.get("waiting_for") == "tracker_read"]
    assert len(waits) == 1 and waits[0].get("reason"), waits


@then(parsers.parse("the rules action of task {number:d} is waiting on the tracker"))
def _rules_waiting(scene, number):
    entries = entries_of(scene, "task", number)
    waits = [entry for entry in entries if entry.get("waiting") == "rules" and entry.get("waiting_for") == "tracker_read"]
    assert len(waits) == 1 and waits[0].get("reason"), entries[-12:]
    assert not any(entry.get("step") == "rules" and entry.get("result") == "changed" for entry in entries), entries[-12:]
