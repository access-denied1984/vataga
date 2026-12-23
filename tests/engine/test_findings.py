"""Findings (C13): the record, its text and marker, the journal `finding-<id>`, `WORKS_ON["finding"]` and the source `command`.

The fakes are those of test_run.py; a finding touches no tracker: the journal is the only record.
"""
from vataga import shipped
import pytest

from vataga import cli
from vataga.engine import findings, inbox, refs, run, settings
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.works_on import SOURCES, WORKS_ON
from tests.engine import test_run as base
from tests.engine.test_run import REPOSITORY

SCHEME = """
[workflows."finding test"]
prefix = "finding-"
id_pattern = "[0-9a-f]{12}"
works_on = "finding"
starts_from = "command"
takes_slot = false
start = "triage"
on_end = "cleanup"

[workflows."finding test".nodes.triage]
kind = "ask"
options = ["seen"]
passes = ["seen"]
next = "done"

[workflows."finding test".nodes.done]
kind = "end"
reason = "done"
"""
RECORD = dict(location="vataga/engine/run.py:120", seen="the retry loop never stops", why="the counter is reset on every pass")


def world_of(tmp_path, extra=SCHEME, workflows='"task", "finding test"'):
    folder = tmp_path / "machine"
    folder.mkdir()
    (folder / "engine.toml").write_text(f'[repository_defaults]\nworkflows = [{workflows}]\n[skills]\nadapter = "none"\n{extra}')
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
    world = base.World(tmp_path)
    engine = run.Engine(loaded, REPOSITORY, base.Tracker(world), base.Host(world), base.Git(world), base.Agent(world, {}),
                        state=tmp_path / "state", choose=base.PICK)
    return engine


def record(**changes):
    return findings.make(**{**RECORD, **changes})


# The workflow of these tests is `finding test`: the name `finding` is the shipped workflow (defaults.toml), which a table of that name here would merge into.

# ---- the record, its text and its marker

def test_a_finding_is_unverified_and_its_text_reads_back():
    one = record()
    assert one.status == "unverified"
    assert findings.parse(findings.text(one)) == one
    assert findings.marker(one) in findings.text(one)


def test_the_marker_ignores_spacing_and_follows_the_content():
    assert findings.marker(record()) == findings.marker(record(seen="the  retry loop\nnever stops "))
    assert findings.marker(record()) != findings.marker(record(location="vataga/engine/run.py:121"))
    assert findings.marker(record()) != findings.marker(record(why="another reason"))
    assert len(findings.marker(record())) == 12


@pytest.mark.parametrize("location", ["", "run.py", "run.py:", "run.py:0", "run.py:x", ":12", "run.py:1:2"])
def test_a_location_must_be_file_and_line(location):
    with pytest.raises(ValueError, match="file:line"):
        record(location=location)


@pytest.mark.parametrize("field", ["seen", "why"])
def test_what_was_seen_and_why_must_be_said(field):
    with pytest.raises(ValueError, match=field):
        record(**{field: "  "})


def test_a_text_that_is_no_finding_is_refused():
    with pytest.raises(ValueError):
        findings.parse("some other comment")


# ---- the journal

def test_the_command_enters_a_finding_once_and_a_retry_does_not_enter_it_again(tmp_path):
    engine = world_of(tmp_path)
    ref, entered = findings.enter(engine, record())
    assert entered and ref.text() == f"{REPOSITORY}#finding-{findings.marker(record())}"
    before = Journal(REPOSITORY, ref.name(), engine.state).read()
    assert [e.get("workflow") for e in before[:1]] == ["finding test"]
    assert before[1]["finding"] == {**RECORD, "status": "unverified"} and before[1]["marker"] == findings.marker(record())
    again, entered = findings.enter(engine, record())
    assert (again, entered) == (ref, False)
    assert Journal(REPOSITORY, ref.name(), engine.state).read() == before
    assert len(Journal.all(engine.state)) == 1


def test_a_different_finding_has_a_journal_of_its_own(tmp_path):
    engine = world_of(tmp_path)
    one, _ = findings.enter(engine, record())
    two, entered = findings.enter(engine, record(location="a.py:1"))
    assert entered and one != two and len(Journal.all(engine.state)) == 2


def test_the_entry_starts_the_scheme(tmp_path):
    engine = world_of(tmp_path)
    ref, _ = findings.enter(engine, record())
    [(found, _)] = SOURCES["command"].find(engine, "finding test", None)
    assert found == ref
    assert run.step(engine, found).decision == Wait("triage")
    [item] = inbox.listing(engine.state, lambda repository: engine)
    assert (item.reference, item.step, item.workflow) == (ref.text(), "triage", "finding test")


def test_the_source_finds_only_the_journals_of_its_workflow(tmp_path):
    engine = world_of(tmp_path)
    Journal(REPOSITORY, "7", engine.state, first={"workflow": "task"}).append({"note": "a task"})
    assert SOURCES["command"].find(engine, "finding test", None) == []
    ref, _ = findings.enter(engine, record())
    assert [r for r, _ in SOURCES["command"].find(engine, "finding test", None)] == [ref]
    assert SOURCES["command"].yields == "finding"


def test_no_workflow_for_findings_is_said(tmp_path):
    engine = world_of(tmp_path, extra="", workflows='"task"')
    with pytest.raises(ValueError, match="works_on"):
        findings.enter(engine, record())
    assert Journal.all(engine.state) == []


def test_the_settings_allow_one_workflow_to_take_findings_from_the_command(tmp_path):
    other = SCHEME.replace('"finding test"', '"finding2"').replace('prefix = "finding-"', 'prefix = "other-"')
    with pytest.raises(settings.SettingsError, match="same references"):
        world_of(tmp_path, extra=SCHEME + other, workflows='"task", "finding test", "finding2"')


# ---- what the workflow works on

def test_the_facts_describe_and_fingerprint_follow_the_record(tmp_path):
    engine = world_of(tmp_path)
    ref, _ = findings.enter(engine, record())
    entries = Journal(REPOSITORY, ref.name(), engine.state).read()
    kind = WORKS_ON["finding"]
    facts = kind.facts(engine, ref, entries)
    assert facts.task is None and not facts.closed and facts.title == RECORD["location"]
    assert findings.parse(facts.finding) == record()
    assert RECORD["seen"] in kind.describe(engine, facts) and RECORD["why"] in kind.describe(engine, facts)
    assert kind.branch(engine, facts) is None
    assert kind.fingerprint(facts) == kind.fingerprint(kind.facts(engine, ref, entries))


def test_facts_of_a_journal_without_a_record_are_refused(tmp_path):
    engine = world_of(tmp_path)
    ref = refs.parse(engine.loaded, f"{REPOSITORY}#finding-{'a' * 12}")
    with pytest.raises(ValueError, match="no finding"):
        WORKS_ON["finding"].facts(engine, ref, [{"workflow": "finding test"}])


def test_a_source_that_yields_another_kind_is_refused_by_the_settings(tmp_path):
    with pytest.raises(settings.SettingsError, match="yields"):
        world_of(tmp_path, extra=SCHEME.replace('works_on = "finding"', 'works_on = "task"'))


# ---- the command

def test_the_cli_enters_once_and_says_so(tmp_path, monkeypatch, capsys):
    engine = world_of(tmp_path)
    monkeypatch.setattr(run, "connect", lambda loaded, repository: engine)
    monkeypatch.setattr(settings, "load", lambda repository, config, **kw: engine.loaded)
    argv = ["engine", "finding", "add", REPOSITORY, RECORD["location"], "--seen", RECORD["seen"], "--why", RECORD["why"]]
    assert cli.run(["--config", str(tmp_path / "machine.toml"), *argv]) == 0
    first = capsys.readouterr().out
    assert cli.run(["--config", str(tmp_path / "machine.toml"), *argv]) == 0
    second = capsys.readouterr().out
    name = f"{REPOSITORY}#finding-{findings.marker(record())}"
    assert f"entered {name}" in first and f"already entered {name}" in second
    assert len(Journal.all(engine.state)) == 1


def test_the_cli_refuses_a_location_without_a_line(tmp_path, monkeypatch, capsys):
    engine = world_of(tmp_path)
    monkeypatch.setattr(run, "connect", lambda loaded, repository: engine)
    monkeypatch.setattr(settings, "load", lambda repository, config, **kw: engine.loaded)
    assert cli.run(["--config", str(tmp_path / "machine.toml"), "engine", "finding", "add", REPOSITORY, "run.py", "--seen", "x", "--why", "y"]) == 2
    assert "file:line" in capsys.readouterr().err
    assert Journal.all(engine.state) == []


# ---- the source `file` (a Markdown list)

FILE_SCHEME = SCHEME.replace('[workflows."finding test"', "[workflows.filed").replace('prefix = "finding-"', 'prefix = "filed-"').replace('starts_from = "command"', 'starts_from = "file"')
LIST = """# Findings of the sweep

Some words that are no item.

- vataga/engine/run.py:120 | the retry loop never stops | the counter is reset on every pass
* a.py:1-3 | a branch is dead | nothing sets the flag
- not an item with a location
"""


def file_world(tmp_path, content=LIST):
    folder = tmp_path / "list.md"
    if content is not None:
        folder.write_text(content)
    engine = world_of(tmp_path, extra=FILE_SCHEME + f'\n[repository_defaults.findings]\nfile = "{folder}"\nsources = ["file"]\n', workflows='"task", "filed"')
    return engine, folder


def test_the_list_is_read_item_by_item():
    found, bad = findings.read_list(LIST)
    assert found == [record(), findings.make("a.py:1-3", "a branch is dead", "nothing sets the flag")]
    assert [line for line, _ in bad] == [7]


def test_the_source_file_enters_each_finding_once_and_a_re_read_enters_nothing_again(tmp_path):
    engine, _ = file_world(tmp_path)
    assert SOURCES["file"].yields == "finding"
    first = SOURCES["file"].find(engine, "filed", None)
    assert len(first) == 2 and len(Journal.all(engine.state)) == 2
    before = [Journal(REPOSITORY, ref.name(), engine.state).read() for ref, _ in first]
    assert {e[1]["source"] for e in before} == {"file"} and findings.marker(record()) in {e[1]["marker"] for e in before}
    again = SOURCES["file"].find(engine, "filed", None)
    assert [r for r, _ in again] == [r for r, _ in first]
    assert [Journal(REPOSITORY, ref.name(), engine.state).read() for ref, _ in again] == before


def test_a_finding_added_to_the_file_is_entered_at_the_next_read(tmp_path):
    engine, path = file_world(tmp_path)
    SOURCES["file"].find(engine, "filed", None)
    path.write_text(LIST + "- b.py:9 | seen | why\n")
    assert len(SOURCES["file"].find(engine, "filed", None)) == 3


def test_no_file_or_a_missing_file_finds_nothing(tmp_path):
    engine, path = file_world(tmp_path, content=None)
    assert SOURCES["file"].find(engine, "filed", None) == []
    assert Journal.all(engine.state) == []


# ---- a role's result carrying `noticed`

def role_world(tmp_path, reviews, extra=SCHEME, workflows='"task", "finding test"', work=("done", {})):
    """The shipped `task` scheme with a reviewer that answers from `reviews`, and the `finding` workflow beside it."""
    folder = tmp_path / "machine"
    folder.mkdir()
    (folder / "engine.toml").write_text(f'[repository_defaults]\nworkflows = [{workflows}]\n[skills]\nadapter = "none"\n{extra}')
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
    world = base.World(tmp_path)
    agent = base.Agent(world, {"worker": [work] * 3, "reviewer": list(reviews)})
    return run.Engine(loaded, REPOSITORY, base.Tracker(world), base.Host(world), base.Git(world), agent,
                      state=tmp_path / "state", choose=base.PICK)


def drive_to_review(engine):
    for _ in range(12):
        run.step(engine, base.TASK)
        if any(e.get("step") == "reviewer" and e.get("source") == "role" for e in base.journal(engine.state.parent).read()):
            return
    raise AssertionError("the reviewer never answered")


def entered(engine):
    return sorted(name for repository, name in Journal.all(engine.state) if name.startswith("finding-"))


def test_a_result_with_findings_enters_each_once(tmp_path):
    other = dict(location="a.py:3", seen="x is unused", why="nothing reads it")
    engine = role_world(tmp_path, [("no_go", {"noticed": [RECORD, other, "plain text", {"title": "t", "body": "b"}]})] * 2)
    drive_to_review(engine)
    assert entered(engine) == sorted(f"finding-{findings.marker(record(**r))}" for r in (RECORD, other))
    ref = refs.of_name(engine.loaded, REPOSITORY, f"finding-{findings.marker(record())}")
    assert Journal(REPOSITORY, ref.name(), engine.state).read()[1]["finding"] == {**RECORD, "status": "unverified"}


def test_a_retried_result_enters_none_again(tmp_path):
    engine = role_world(tmp_path, [("no_go", {"noticed": [RECORD]})] * 2)
    drive_to_review(engine)
    ref = refs.of_name(engine.loaded, REPOSITORY, f"finding-{findings.marker(record())}")
    before = Journal(REPOSITORY, ref.name(), engine.state).read()
    again, problems, _ = findings.enter_all(engine, [RECORD])
    assert again == [] and problems == [] and Journal(REPOSITORY, ref.name(), engine.state).read() == before and len(entered(engine)) == 1


def test_a_result_without_noticed_or_with_other_items_enters_nothing(tmp_path):
    engine = role_world(tmp_path, [("no_go", {"noticed": ["plain text"]})] * 2)
    drive_to_review(engine)
    assert entered(engine) == []


def test_a_finding_without_a_workflow_is_said_not_lost_silently(tmp_path):
    engine = role_world(tmp_path, [("no_go", {"noticed": [RECORD]})] * 2, extra="", workflows='"task"')
    drive_to_review(engine)
    entry = [e for e in base.journal(tmp_path).read() if e.get("step") == "reviewer" and e.get("source") == "role"][-1]
    assert entry["result"] == "no_go"
    assert any("was not entered" in e.get("note", "") for e in base.journal(tmp_path).read())


# ---- the source `tracker label` (an open issue with the label `findings.label`)

import json
from pathlib import Path

from vataga.engine import bridge, guard
from vataga.engine.adapters import github
from vataga.engine.trackers import ReadOnly, TrackerPluginError
from vataga.ports.tracker import TrackerError

LABEL_SCHEME = SCHEME.replace('[workflows."finding test"', "[workflows.labelled").replace('prefix = "finding-"', 'prefix = "labelled-"').replace('starts_from = "command"', 'starts_from = "tracker label"')
LABELLED = json.loads((Path(__file__).parent / "fixtures" / "github" / "labelled.json").read_text())
ISSUE = next(call for call in LABELLED["calls"] if call["name"] == "open_labelled")["body"][0]      # the row GitHub answered for the labelled issue


class Labelled(base.Tracker):
    """A tracker whose issues are rows as GitHub answered them; `open_labelled` answers as the real call does: open issues with the label."""

    def __init__(self, world, *rows):
        super().__init__(world)
        self.rows, self.asked = list(rows), []

    def open_labelled(self, label):
        self.asked.append(label)
        return [github.task_of(row, row["number"], "status/") for row in self.rows if row["state"] == "open" and label in [one["name"] for one in row["labels"]]]


def label_world(tmp_path, *rows, extra=""):
    engine = world_of(tmp_path, extra=LABEL_SCHEME + f'\n[repository_defaults.findings]\nsources = ["tracker label"]\n{extra}', workflows='"task", "labelled"')
    engine.tracker = Labelled(engine.tracker.w, *rows)
    return engine


def row_of(**changes):
    return {**ISSUE, **changes}


def find_labelled(engine):
    return SOURCES["tracker label"].find(engine, "labelled", None)


def test_an_issue_with_the_label_is_entered_once_and_a_re_read_enters_nothing_again(tmp_path):
    engine = label_world(tmp_path, ISSUE)
    assert SOURCES["tracker label"].yields == "finding"
    first = find_labelled(engine)
    assert len(first) == 1 and len(Journal.all(engine.state)) == 1 and engine.tracker.asked == ["finding"]
    entry = Journal(REPOSITORY, first[0][0].name(), engine.state).read()[1]
    assert (entry["source"], entry["issue"], entry["finding"]["location"]) == ("tracker label", ISSUE["number"], LABELLED["finding"]["location"])
    again = find_labelled(engine)
    assert [ref for ref, _ in again] == [ref for ref, _ in first] and len(Journal.all(engine.state)) == 1


def test_an_issue_without_the_label_is_not_entered(tmp_path):
    engine = label_world(tmp_path, row_of(labels=[{"name": "bug"}]))
    assert find_labelled(engine) == [] and Journal.all(engine.state) == []


def test_a_closed_issue_is_not_entered(tmp_path):
    engine = label_world(tmp_path, row_of(state="closed"))
    assert find_labelled(engine) == [] and Journal.all(engine.state) == []


def test_the_label_is_the_setting(tmp_path):
    engine = label_world(tmp_path, row_of(labels=[{"name": "suspect"}]), extra='label = "suspect"\n')
    assert len(find_labelled(engine)) == 1 and engine.tracker.asked == ["suspect"]


def test_the_label_is_shipped_as_finding(tmp_path):
    assert label_world(tmp_path).loaded.repository_value(REPOSITORY, "findings.label") == "finding"


def test_an_issue_that_holds_no_finding_is_passed_over(tmp_path):
    engine = label_world(tmp_path, row_of(title="a thought", body="no fields here"))
    assert find_labelled(engine) == []


def test_the_finding_may_be_the_title_and_two_fields(tmp_path):
    engine = label_world(tmp_path, row_of(title="a.py:4", body="Seen: a dead branch\nWhy it looks wrong: nothing sets the flag"))
    found = find_labelled(engine)
    assert len(found) == 1
    entry = Journal(REPOSITORY, found[0][0].name(), engine.state).read()[1]
    assert (entry["finding"]["location"], entry["finding"]["seen"], entry["finding"]["why"]) == ("a.py:4", "a dead branch", "nothing sets the flag")


# ---- the calls the source needs, through `guard`, `bridge` and `trackers`

class Written:
    def __init__(self):
        self.calls = []

    def comment(self, number, text):
        self.calls.append(("comment", number, text))
        return 5


def test_a_comment_passes_the_guard_and_a_forbidden_word_is_refused_before_it_is_written():
    inner = Written()
    tracker = guard.Tracker(inner, guard.Guard(lambda: ["zebra"]))
    assert tracker.comment(3, "closed: not a defect") == 5
    with pytest.raises(guard.Forbidden):
        tracker.comment(3, "a Zebra here")
    assert inner.calls == [("comment", 3, "closed: not a defect")]


def test_the_close_reason_passes_the_guard_too():
    class Closer:
        def close(self, number, reason):
            return True
    with pytest.raises(guard.Forbidden):
        guard.Tracker(Closer(), guard.Guard(lambda: ["zebra"])).close(3, "zebra")


def test_the_bridge_forwards_open_labelled_and_comment():
    asked = []
    answers = {"open_labelled": [{"number": 4, "title": "t", "state": "open", "status": None, "labels": ["finding"], "body": "b"}], "comment": 9}

    class Process:
        def call(self, port, method, params):
            asked.append((port, method, params))
            return answers[method]

    proxy = bridge.TrackerProxy(Process(), {})
    found = proxy.open_labelled("finding")
    assert [(task.number, task.labels, task.body) for task in found] == [(4, ("finding",), "b")]
    assert proxy.comment(4, "hello") == 9
    assert asked == [("tracker", "open_labelled", {"label": "finding"}), ("tracker", "comment", {"number": 4, "text": "hello"})]


def test_the_read_only_probe_reads_the_labelled_issues_and_refuses_a_comment():
    class Inner:
        def open_labelled(self, label):
            return [label]
    probe = ReadOnly(Inner())
    assert probe.open_labelled("finding") == ["finding"]
    with pytest.raises(TrackerPluginError, match="read-only"):
        probe.comment(1, "x")


def test_a_tracker_that_cannot_list_by_label_is_said_not_crashed_on(tmp_path):
    engine = label_world(tmp_path)
    engine.tracker = base.Tracker(engine.tracker.w)
    with pytest.raises(TrackerError, match="cannot list"):
        find_labelled(engine)


# ---- the task a finding came from

def test_a_finding_from_a_role_records_its_task_and_its_facts_carry_it_as_origin(tmp_path):
    engine = role_world(tmp_path, [("no_go", {"noticed": [RECORD]})] * 2)
    drive_to_review(engine)
    ref = refs.of_name(engine.loaded, REPOSITORY, f"finding-{findings.marker(record())}")
    entries = Journal(REPOSITORY, ref.name(), engine.state).read()
    assert entries[1]["task"] == int(base.TASK.id) == WORKS_ON["finding"].facts(engine, ref, entries).origin


def test_the_same_finding_from_two_tasks_is_one_finding(tmp_path):
    engine = world_of(tmp_path)
    first, *_ = findings.enter_all(engine, [RECORD], task=4)
    again, *_ = findings.enter_all(engine, [RECORD], task=5)
    assert len(first) == 1 and again == [] and len(entered(engine)) == 1
    entries = Journal(REPOSITORY, first[0].name(), engine.state).read()
    assert entries[1]["task"] == 4 and WORKS_ON["finding"].facts(engine, first[0], entries).origin == 4


def test_a_finding_of_the_command_has_no_origin(tmp_path):
    engine = world_of(tmp_path)
    ref, _ = findings.enter(engine, record())
    entries = Journal(REPOSITORY, ref.name(), engine.state).read()
    assert "task" not in entries[1] and WORKS_ON["finding"].facts(engine, ref, entries).origin is None


# ---- `noticed` of any role

def test_a_refused_question_keeps_what_the_role_noticed_and_left_over(tmp_path):
    """The journal holds the refusal; the items of the answer the check refused are entered all the same."""
    answer = ("ask_owner", {"noticed": [RECORD], "remainder": "rename the module"})
    engine = role_world(tmp_path, [], workflows='"task", "finding test", "remainder"', work=answer)
    for _ in range(12):
        run.step(engine, base.TASK)
        results = [e for e in base.journal(tmp_path).read() if e.get("step") == "worker" and "result" in e]
        if results:
            break
    assert results[0]["result"] == "invalid question" and set(results[0]["data"]) == {"problems"}
    assert entered(engine) == [f"finding-{findings.marker(record())}"]
    assert [name for _, name in Journal.all(engine.state) if name.startswith("remainder-")]

def test_findings_of_the_reviewer_are_not_entered_as_findings(tmp_path):
    engine = role_world(tmp_path, [("no_go", {"findings": [RECORD, "plain text"]})] * 2)
    drive_to_review(engine)
    assert entered(engine) == []


def test_noticed_of_any_role_is_entered_once(tmp_path):
    """Every role that answers gives `noticed`; each item is one finding journal, and a retry of the step makes none."""
    for role in ("worker", "reviewer", "qa", "fixer"):
        (tmp_path / role).mkdir()
        engine = role_world(tmp_path / role, [("no_go", {})] * 2)
        item = dict(location=f"{role}.py:1", seen=f"{role} saw it", why="outside the task")
        ctx, data = noticing(tmp_path / role, [], engine), {"noticed": [item]}
        new, problems, _ = run.enter_noticed(ctx, data)
        assert problems == [] and len(new) == 1, role
        again, *_ = run.enter_noticed(ctx, data)
        assert again == [] and len(entered(engine)) == 1, role


# ---- a finding on a location an open task or an open finding already covers runs no role

def filed(engine, finding, tasks=(7,), ended=True):
    """Enters `finding` and records what the finding workflow records when its tasks are filed (and, with `ended`, that it ended)."""
    ref, _ = findings.enter(engine, finding)
    journal = Journal(REPOSITORY, ref.name(), engine.state)
    journal.append({"step": "add tasks: standalone", "result": "ok", "data": {"tasks": list(tasks)}, "source": "engine"})
    if ended:
        journal.append({"ended": "done", "source": "engine"})
    return ref


def finding_journals(engine):
    return [name for _, name in Journal.all(engine.state)]


def test_a_second_finding_on_the_location_of_an_open_task_runs_no_role(tmp_path):
    engine = world_of(tmp_path)
    first = filed(engine, record())
    ref, entered = findings.enter(engine, record(seen="the same test failed again"))
    assert not entered and ref != first
    assert finding_journals(engine) == [first.name()]
    assert SOURCES["command"].find(engine, "finding test", None) == [(first, "1")]
    [link] = [e for e in Journal(REPOSITORY, first.name(), engine.state).read() if "covered" in e]
    assert link["covered"] == ref.name() and link["tasks"] == [7]


def test_a_second_finding_on_the_location_of_an_open_finding_runs_no_role(tmp_path):
    engine = world_of(tmp_path)
    first, _ = findings.enter(engine, record())
    _, entered = findings.enter(engine, record(why="another reason"))
    assert not entered and finding_journals(engine) == [first.name()]


def test_the_link_is_written_once_per_covering_journal_and_day(tmp_path):
    engine = world_of(tmp_path)
    first = filed(engine, record())
    for _ in range(3):
        findings.enter(engine, record(seen="again"))
    findings.enter(engine, record(seen="and another"))
    links = [e for e in Journal(REPOSITORY, first.name(), engine.state).read() if "covered" in e]
    assert len(links) == 1


def test_a_finding_on_the_location_of_a_closed_task_is_entered(tmp_path):
    engine = world_of(tmp_path)
    filed(engine, record())
    engine.tracker.w.closed = True
    _, entered = findings.enter(engine, record(seen="the same test failed again"))
    assert entered and len(finding_journals(engine)) == 2


def test_a_finding_on_another_location_is_entered(tmp_path):
    engine = world_of(tmp_path)
    filed(engine, record())
    _, entered = findings.enter(engine, record(location="other.py:3"))
    assert entered


def test_an_ended_finding_with_no_task_covers_nothing(tmp_path):
    engine = world_of(tmp_path)
    filed(engine, record(), tasks=())
    _, entered = findings.enter(engine, record(seen="again"))
    assert entered


# ---- a finding entered again (docs/adr/0012: a test that fails on the base is entered again when the first finding is done)

def records_of(engine, ref):
    return [e for e in Journal(REPOSITORY, ref.name(), engine.state).read() if "finding" in e]


def test_a_finding_whose_round_ended_is_entered_again_with_a_restart(tmp_path):
    engine = world_of(tmp_path)
    ref = filed(engine, record())
    again, entered = findings.enter(engine, record(), again=True)
    assert (again, entered) == (ref, True)
    entries = Journal(REPOSITORY, ref.name(), engine.state).read()
    assert [("restart" in e, "finding" in e) for e in entries[-2:]] == [(True, False), (False, True)]
    assert len(records_of(engine, ref)) == 2


def test_a_finding_whose_round_is_not_ended_is_not_entered_again(tmp_path):
    engine = world_of(tmp_path)
    ref, _ = findings.enter(engine, record())
    assert findings.enter(engine, record(), again=True) == (ref, False)
    assert len(records_of(engine, ref)) == 1


def test_a_finding_the_owner_stopped_stays_stopped(tmp_path):
    engine = world_of(tmp_path)
    ref, _ = findings.enter(engine, record())
    journal = Journal(REPOSITORY, ref.name(), engine.state)
    journal.append({"action": "stop", "source": "owner"})
    journal.append({"ended": "done", "source": "engine"})
    assert findings.enter(engine, record(), again=True) == (ref, False)
    assert len(records_of(engine, ref)) == 1


def test_a_finding_entered_again_and_ended_again_can_be_entered_a_third_time(tmp_path):
    engine = world_of(tmp_path)
    ref = filed(engine, record())
    findings.enter(engine, record(), again=True)
    Journal(REPOSITORY, ref.name(), engine.state).append({"ended": "done", "source": "engine"})
    assert findings.enter(engine, record(), again=True) == (ref, True)
    assert len(records_of(engine, ref)) == 3


def test_without_again_an_ended_finding_is_left_alone(tmp_path):
    engine = world_of(tmp_path)
    ref = filed(engine, record())
    assert findings.enter(engine, record()) == (ref, False)
    assert len(records_of(engine, ref)) == 1


def test_the_version_of_a_finding_is_the_count_of_its_records(tmp_path):
    engine = world_of(tmp_path)
    ref = filed(engine, record())
    assert findings.of_command(engine, "finding test", None) == [(ref, "1")]
    findings.enter(engine, record(), again=True)
    assert findings.of_command(engine, "finding test", None) == [(ref, "2")]


# ---- a finding that restates a failed test of its task's checks is not entered (docs/adr/0014, decision 1)

FAILURES_FROM = r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$"
PLACE_FROM = r"^(?P<file>[^:\s]+)::(?P<name>[^\[\s]+)"
TESTS_FILE = "\n" * 9 + "def test_t1():\n" + "    pass\n" * 9 + "\ndef test_t2():\n" + "    pass\n" * 7        # test_t1 on lines 10 to 19, test_t2 on 21 to 28


class Texts:
    """The files a git reads at a revision, and what it was asked."""

    def __init__(self, files):
        self.files, self.asked = files, []

    def commit(self, branch):
        return None

    def text_at(self, rev, path):
        self.asked.append((rev, path))
        return self.files.get(path)


def checks_entries(*tests, handle="h1"):
    """The journal of a task whose step `checks` started a command run and recorded the tests of its result."""
    return [{"started": "checks", "handle": handle, "runs": "command"},
            {"step": "checks", "result": "failed", "data": {"tests": {"task": list(tests), "flaky": [], "base": []}}}]


def test_the_failed_tests_are_those_of_the_results_and_of_the_whole_output_of_each_run():
    entries = [{"started": "checks", "handle": "h1", "runs": "command"}, {"started": "checks", "handle": "h2", "runs": "command", "purpose": "rerun head"},
               {"step": "checks", "result": "failed", "data": {"tests": {"task": ["a.py::t1"], "flaky": ["a.py::t2"], "base": ["a.py::t4"]}}}]
    outputs = {"h1": "FAILED a.py::t1 - boom\nFAILED a.py::t3\n", "h2": "ERROR a.py::t5 - x\n"}
    found = findings.failed_tests(entries, outputs.get, FAILURES_FROM, {"checks"})
    assert sorted(found) == ["a.py::t1", "a.py::t2", "a.py::t3", "a.py::t4", "a.py::t5"] and len(found) == len(set(found))


def test_only_the_steps_that_run_the_checks_count():
    entries = [{"started": "step tests", "handle": "h1", "runs": "command"}, {"started": "worker", "handle": "h2"},
               {"step": "step tests", "result": "failed", "data": {"tests": {"task": ["a.py::t1"]}}}]
    assert findings.failed_tests(entries, lambda handle: "FAILED a.py::t9\n", FAILURES_FROM, {"checks"}) == []
    assert findings.failed_tests(entries, lambda handle: "FAILED a.py::t9\n", FAILURES_FROM, set()) == []


def test_a_run_without_output_or_a_result_without_tests_adds_nothing():
    entries = [{"started": "checks", "handle": "h1", "runs": "command"}, {"step": "checks", "result": "passed", "data": {"exit": 0}},
               {"step": "checks", "result": "failed", "data": "text"}, {"started": "checks"}]
    assert findings.failed_tests(entries, lambda handle: None, FAILURES_FROM, {"checks"}) == []


def test_a_finding_at_a_failed_test_is_not_entered_and_is_told_with_the_test(tmp_path):
    engine = world_of(tmp_path)
    engine.git = Texts({"tests/a.py": TESTS_FILE})
    items = [dict(location="tests/a.py:12", seen="it fails", why="slow"), dict(location="tests/a.py:25", seen="test_t2 builds twice", why="the fixture")]
    new, problems, restated = findings.enter_all(engine, items, task=1, seen_at="c1", failed=["tests/a.py::test_t1"])
    assert restated == [("tests/a.py:12", "tests/a.py::test_t1")] and problems == [] and len(new) == 1 and len(entered(engine)) == 1
    assert [asked for asked in engine.git.asked if asked[0] == "c1"] == [("c1", "tests/a.py")] * 3       # each item: the check, then its place


def test_a_finding_that_names_a_failed_test_in_its_words_is_not_entered_whatever_its_file(tmp_path):
    engine = world_of(tmp_path)
    engine.git = Texts({})
    new, _, restated = findings.enter_all(engine, [dict(location="docs/x.md:5", seen="test_t1 got 200", why="gone")], failed=["tests/a.py::test_t1"], seen_at="c1")
    assert new == [] and restated == [("docs/x.md:5", "tests/a.py::test_t1")] and entered(engine) == []


def test_with_no_failed_test_nothing_is_restated_and_the_place_is_read_where_the_role_saw_it(tmp_path):
    engine = world_of(tmp_path)
    engine.git = Texts({})
    new, _, restated = findings.enter_all(engine, [RECORD], seen_at="c1")
    assert len(new) == 1 and restated == [] and ("c1", "vataga/engine/run.py") in engine.git.asked


def test_a_file_that_cannot_be_read_leaves_the_line_as_the_place(tmp_path):
    engine = world_of(tmp_path)

    class Broken:
        def text_at(self, rev, path): raise ValueError("no such revision")

    engine.git = Broken()
    new, _, restated = findings.enter_all(engine, [dict(location="tests/a.py:12", seen="it fails", why="slow")], failed=["tests/a.py::test_t1"], seen_at="c1")
    assert len(new) == 1 and restated == []


def noticing(tmp_path, entries, engine=None):
    """A context that `run.enter_noticed` reads: the entries of the reference, its task, its workflow and its git."""
    from types import SimpleNamespace
    engine = engine or world_of(tmp_path)
    engine.git = Texts({"tests/a.py": TESTS_FILE})
    engine.command = SimpleNamespace(output=lambda handle: "FAILED tests/a.py::test_t1 - boom\n")
    flow = run.workflow_of(engine, base.TASK)
    return SimpleNamespace(engine=engine, entries=entries, task=SimpleNamespace(number=1), facts=SimpleNamespace(origin=None, target="main"), flow=flow,
                           branch="feat/sp-1/task-1", git=engine.git, loaded=engine.loaded, ref=base.TASK, source=lambda: ("remote", True))


def test_the_noticed_of_a_run_are_checked_against_the_failed_tests_of_the_reference(tmp_path):
    ctx = noticing(tmp_path, checks_entries("tests/a.py::test_t1"))
    data = {"commit": "c9", "noticed": [dict(location="tests/a.py:12", seen="it fails", why="slow"), dict(location="vataga/x.py:3", seen="odd", why="so")]}
    new, problems, restated = run.enter_noticed(ctx, data)
    assert len(new) == 1 and problems == [] and restated == [("tests/a.py:12", "tests/a.py::test_t1")]
    assert ctx.engine.git.asked[0][0] == "c9"


def test_a_reference_with_no_check_has_no_failed_test(tmp_path):
    ctx = noticing(tmp_path, [])
    new, _, restated = run.enter_noticed(ctx, {"noticed": [dict(location="tests/a.py:12", seen="test_t1 fails", why="slow")]})
    assert len(new) == 1 and restated == []


# ---- one place is one finding (docs/adr/0014, decisions 2 and 3)

TARGET = "origin/main"
PLACES = {"tests/a.py": TESTS_FILE}


class Revs:
    """A git that reads `{rev: {path: text}}`; `asked` keeps what it was asked."""

    def __init__(self, revs):
        self.revs, self.asked = revs, []

    def text_at(self, rev, path):
        self.asked.append((rev, path))
        return self.revs.get(rev, {}).get(path)


def on_target(engine, files=PLACES, **revs):
    engine.git = Revs({TARGET: files, **revs})
    return engine


def first_entry(engine, ref):
    return next(entry for entry in Journal(REPOSITORY, ref.name(), engine.state).read() if "finding" in entry)


def test_an_entered_finding_keeps_its_place_and_the_digest_of_the_place_on_the_target(tmp_path):
    engine = on_target(world_of(tmp_path))
    ref, _ = findings.enter(engine, record(location="tests/a.py:12"))
    entry = first_entry(engine, ref)
    assert entry["place"] == "tests/a.py::test_t1" and len(entry["digest"]) == 12 and "engine_test" not in entry


def test_a_place_the_target_does_not_hold_has_no_digest(tmp_path):
    engine = on_target(world_of(tmp_path), {})
    ref, _ = findings.enter(engine, record(location="tests/a.py:12"))
    entry = first_entry(engine, ref)
    assert entry["place"] == "tests/a.py:12" and entry["digest"] is None


def test_a_target_nobody_can_name_leaves_no_digest(tmp_path):
    engine = on_target(world_of(tmp_path))
    engine.host.default_branch = lambda: (_ for _ in ()).throw(findings.TrackerError("host down"))
    ref, _ = findings.enter(engine, record(location="tests/a.py:12"))
    entry = first_entry(engine, ref)
    assert entry["place"] == "tests/a.py:12" and entry["digest"] is None


def test_the_place_is_read_where_the_role_saw_the_file(tmp_path):
    moved = "\n" * 30 + TESTS_FILE
    engine = on_target(world_of(tmp_path), seen={"tests/a.py": moved})
    ref, _ = findings.enter(engine, record(location="tests/a.py:42"), seen_at="seen")
    entry = first_entry(engine, ref)
    assert entry["place"] == "tests/a.py::test_t1"
    assert entry["digest"] == findings.intake.digest_of("tests/a.py", TESTS_FILE, findings.intake.Place("tests/a.py", "test_t1", 0), [])     # the target's text


def test_a_finding_in_the_place_of_an_open_finding_is_not_entered(tmp_path):
    engine = on_target(world_of(tmp_path))
    first, _ = findings.enter(engine, record(location="tests/a.py:12"))
    ref, entered = findings.enter(engine, record(location="tests/a.py:19", seen="the same test, in other words"))
    assert not entered and finding_journals(engine) == [first.name()]
    [link] = [e for e in Journal(REPOSITORY, first.name(), engine.state).read() if "covered" in e]
    assert link["covered"] == ref.name() and link["location"] == "tests/a.py:19"


@pytest.mark.parametrize("second", ["tests/a.py:25", "tests/a.py:5"])
def test_a_finding_in_another_place_of_the_file_is_entered(tmp_path, second):
    engine = on_target(world_of(tmp_path))
    findings.enter(engine, record(location="tests/a.py:12"))
    assert findings.enter(engine, record(location=second))[1]


def test_a_finding_the_owner_adds_is_entered_at_a_covered_place(tmp_path):
    engine = on_target(world_of(tmp_path))
    findings.enter(engine, record(location="tests/a.py:12"))
    assert findings.enter(engine, record(location="tests/a.py:19"), by_owner=True)[1]
    assert len(finding_journals(engine)) == 2


def test_a_finding_that_ended_with_nothing_filed_covers_nothing_at_its_place(tmp_path):
    engine = on_target(world_of(tmp_path))
    filed(engine, record(location="tests/a.py:12"), tasks=())
    assert findings.enter(engine, record(location="tests/a.py:19"))[1]


def test_a_finding_that_ended_with_an_open_task_covers_its_place(tmp_path):
    engine = on_target(world_of(tmp_path))
    filed(engine, record(location="tests/a.py:12"))
    assert not findings.enter(engine, record(location="tests/a.py:19"))[1]


def test_a_finding_restarted_after_it_ended_is_open_again(tmp_path):
    engine = on_target(world_of(tmp_path))
    ref = filed(engine, record(location="tests/a.py:12"), tasks=())
    Journal(REPOSITORY, ref.name(), engine.state).append({"restart": True, "source": "owner"})
    assert not findings.enter(engine, record(location="tests/a.py:19"))[1]


def test_the_place_a_finding_was_entered_at_is_read_once_per_marker(tmp_path):
    engine = on_target(world_of(tmp_path))
    findings.enter(engine, record(location="tests/a.py:12"))
    engine.git.asked.clear()
    findings.enter(engine, record(location="tests/a.py:12"))
    assert engine.git.asked == []


def old_journal(engine, finding, **extra):
    """The journal of `finding` as it was written before places were recorded: its record has neither `place` nor `digest`."""
    from dataclasses import asdict
    ref = refs.of_name(engine.loaded, REPOSITORY, f"finding-{findings.marker(finding)}")
    Journal(REPOSITORY, ref.name(), engine.state, first={"workflow": "finding test", "source": "engine"}).append(
        {"finding": asdict(finding), "marker": findings.marker(finding), "source": "command", **extra})
    return ref


def test_a_journal_with_no_place_gets_it_when_it_is_read_as_a_cover(tmp_path):
    engine = on_target(world_of(tmp_path))
    ref = old_journal(engine, record(location="tests/a.py:12"))
    assert not findings.enter(engine, record(location="tests/a.py:19"))[1]
    [put] = [e for e in Journal(REPOSITORY, ref.name(), engine.state).read() if e.get("backfilled")]
    assert put["place"] == "tests/a.py::test_t1" and len(put["digest"]) == 12


def test_a_journal_is_backfilled_once(tmp_path):
    engine = on_target(world_of(tmp_path))
    ref = old_journal(engine, record(location="tests/a.py:12"))
    findings.enter(engine, record(location="tests/a.py:19"))
    findings.enter(engine, record(location="tests/a.py:18"))
    assert len([e for e in Journal(REPOSITORY, ref.name(), engine.state).read() if e.get("backfilled")]) == 1


def test_only_the_journals_of_the_file_of_the_item_are_backfilled(tmp_path):
    engine = on_target(world_of(tmp_path), {**PLACES, "b.py": "x = 1\n"})
    other = old_journal(engine, record(location="b.py:1"))
    findings.enter(engine, record(location="tests/a.py:19"))
    assert [e for e in Journal(REPOSITORY, other.name(), engine.state).read() if "place" in e] == []


def test_the_backfilled_place_of_a_finding_of_a_test_is_the_place_of_the_test(tmp_path):
    engine = on_target(world_of(tmp_path))
    ref = old_journal(engine, record(location="tests/a.py:1", seen="`tests/a.py::test_t2` passed when run again"))
    assert not findings.enter(engine, record(location="tests/a.py:26"))[1]
    [put] = [e for e in Journal(REPOSITORY, ref.name(), engine.state).read() if e.get("backfilled")]
    assert put["place"] == "tests/a.py::test_t2"


def test_the_engine_finding_of_a_test_is_at_the_place_of_the_test_not_of_its_location(tmp_path):
    engine = on_target(world_of(tmp_path))
    place = findings.intake.place_of_test("tests/a.py::test_t1", PLACE_FROM)
    first, _ = findings.enter(engine, record(location="tests/a.py:1", seen="t1 flaky"), place=place, engine_test=True)
    assert first_entry(engine, first)["place"] == "tests/a.py::test_t1" and first_entry(engine, first)["engine_test"] is True
    other = findings.intake.place_of_test("tests/a.py::test_t2", PLACE_FROM)
    assert findings.enter(engine, record(location="tests/a.py:1", seen="t2 flaky"), place=other, engine_test=True)[1]


def test_the_engine_finding_of_a_test_is_covered_by_an_open_finding_of_its_place(tmp_path):
    engine = on_target(world_of(tmp_path))
    findings.enter(engine, record(location="tests/a.py:12"))
    place = findings.intake.place_of_test("tests/a.py::test_t1", PLACE_FROM)
    assert not findings.enter(engine, record(location="tests/a.py:1", seen="t1 flaky"), place=place, engine_test=True)[1]


# ---- `findings.places`

@pytest.mark.parametrize("regex, message", [("(unclosed", "regular expression"), ("no group", "group")])
def test_a_regex_of_places_that_is_no_regex_or_has_no_group_stops_the_load(tmp_path, regex, message):
    with pytest.raises(settings.SettingsError, match=message):
        world_of(tmp_path, SCHEME + f'[repository_defaults.findings.places]\n"*.js" = "{regex}"\n')


def test_the_places_of_a_file_are_the_regexes_whose_glob_matches_its_path(tmp_path):
    engine = world_of(tmp_path, SCHEME + '[repository_defaults.findings.places]\n"web/*.js" = "(js)"\n"*.rb" = "(rb)"\n')
    assert findings.patterns_for(engine, "web/deep/a.js") == ["(js)"] and findings.patterns_for(engine, "x.rb") == ["(rb)"] and findings.patterns_for(engine, "a.py") == []
    (tmp_path / "shipped").mkdir()
    assert findings.patterns_for(world_of(tmp_path / "shipped"), "app/a.ts") != []
