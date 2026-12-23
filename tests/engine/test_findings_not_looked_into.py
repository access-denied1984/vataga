"""A finding nothing looks into (ADR 0008, decision 6): what `enter_all` gives back, what journal 0 records, the text of the notice."""
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import findings, inbox, run, settings
from vataga.engine.findings import NOT_LOOKED_INTO, NotEntered
from vataga.engine.journal import NOTICES, Journal
from tests.engine import test_run as base
from tests.engine.test_run import REPOSITORY

RECORD = dict(location="vataga/engine/run.py:120", seen="the retry loop never stops", why="the counter is reset on every pass")


def world_of(tmp_path, workflows='"task", "finding"', extra=""):
    """An engine over the fake world; the repository runs `workflows` (the shipped workflow `finding` among them, or not)."""
    folder = tmp_path / "machine"
    folder.mkdir()
    (folder / "engine.toml").write_text(f'[repository_defaults]\nenabled_workflows = [{workflows}]\n[skills]\nadapter = "none"\n{extra}')
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
    world = base.World(tmp_path)
    return run.Engine(loaded, REPOSITORY, base.Tracker(world), base.Host(world), base.Git(world), base.Agent(world, {}), state=tmp_path / "state", choose=base.PICK)


def one(location="a.py:1", seen="one", why="first", because="no workflow", role="worker", reference=f"{REPOSITORY}#1"):
    return {"not_looked_into": {"location": location, "seen": seen, "why": why}, "because": because, "role": role, "reference": reference, "source": "engine"}


# ---- enter_all names every item it did not enter

def test_enter_all_gives_each_refused_item_as_not_entered(tmp_path):
    engine = world_of(tmp_path)
    items = [dict(location="b.py", seen="two", why="second"), dict(seen="it fails", why="no browser"), "the browser is not installed",
             dict(location="c.py:3", seen="", why="x"), RECORD]
    new, refused, restated = findings.enter_all(engine, items, task=1)
    assert len(new) == 1 and restated == []
    assert [(o.location, o.seen, o.why) for o in refused] == [("b.py", "two", "second"), ("", "it fails", "no browser"),
                                                              ("", "the browser is not installed", ""), ("c.py:3", "", "x")]
    assert "location must be file:line" in refused[0].because
    assert refused[1].because == "location must be said"
    assert refused[2].because == "a finding is {location, seen, why}"
    assert "seen of a finding must be said" in refused[3].because


def test_enter_all_names_the_missing_workflow(tmp_path):
    engine = world_of(tmp_path, workflows='"task"')
    _, refused, _ = findings.enter_all(engine, [RECORD])
    assert [(o.location, o.because) for o in refused] == [(RECORD["location"], f"{REPOSITORY} runs no workflow with works_on = \"finding\" and starts_from = \"command\": a finding has nowhere to go")]


# ---- journal 0

def entries(engine):
    return Journal(REPOSITORY, NOTICES, engine.state).read()


def test_busy_notice_journal_is_retried_and_records_the_finding(tmp_path, monkeypatch):
    engine = world_of(tmp_path)
    real_record = findings.record_not_entered
    attempts = iter([True, False])

    def busy_once(*args):
        if next(attempts):
            raise inbox.AnswerError("busy")
        return real_record(*args)

    monkeypatch.setattr(findings, "record_not_entered", busy_once)
    ctx = SimpleNamespace(engine=engine, ref=SimpleNamespace(text=lambda: "r#1"), journal=SimpleNamespace(append=lambda entry: None))
    run.record_not_looked_into(ctx, "worker", [NotEntered("a.py:1", "one", "first", "why not")])
    found = entries(engine)
    assert found[0]["asked"] == NOT_LOOKED_INTO
    assert found[1]["not_looked_into"] == {"location": "a.py:1", "seen": "one", "why": "first"}


def test_the_first_finding_opens_the_notice_and_the_next_only_adds_a_record(tmp_path):
    engine = world_of(tmp_path)
    findings.record_not_entered(engine, [NotEntered("a.py:1", "one", "first", "why not")], "worker", "r#1")
    findings.record_not_entered(engine, [NotEntered("b.py:2", "two", "second", "why not")], "reviewer", "r#1")
    found = entries(engine)
    assert [bool("asked" in e) for e in found] == [True, False, False]
    assert found[0]["asked"] == found[0]["token"] == NOT_LOOKED_INTO and found[0]["options"] == {} and found[0]["head"] is None
    assert found[1]["not_looked_into"] == {"location": "a.py:1", "seen": "one", "why": "first"}
    assert (found[1]["because"], found[1]["role"], found[1]["reference"], found[1]["source"]) == ("why not", "worker", "r#1", "engine")


def test_after_the_owner_has_seen_it_the_next_finding_opens_a_new_notice(tmp_path):
    engine = world_of(tmp_path)
    findings.record_not_entered(engine, [NotEntered("a.py:1", "one", "first", "x")], "worker", "r#1")
    inbox.see_notice(engine, f"{REPOSITORY}#{NOTICES}@0", "seen")
    findings.record_not_entered(engine, [NotEntered("c.py:3", "three", "third", "x")], "worker", "r#2")
    assert len(inbox.open_asks(entries(engine))) == 1 and [e["asked"] for e in entries(engine) if "asked" in e] == [NOT_LOOKED_INTO] * 2


def test_the_journal_setting_records_without_a_notice(tmp_path):
    engine = world_of(tmp_path, extra='[repository_defaults.findings]\nnot_looked_into = "journal"\n')
    findings.record_not_entered(engine, [NotEntered("a.py:1", "one", "first", "x")], "worker", "r#1")
    assert [("asked" in e, "not_looked_into" in e) for e in entries(engine)] == [(False, True)]


def test_a_record_that_is_there_already_is_not_written_again(tmp_path):
    engine = world_of(tmp_path)
    for _ in range(2):
        findings.record_not_entered(engine, [NotEntered("a.py:1", "one", "first", "x")], "worker", "r#1")
    assert len(entries(engine)) == 2


# ---- the text

def test_the_text_counts_distinct_findings_and_lists_each_once():
    records = [one(), one(role="reviewer"), one("b.py:2", "two", "second")]
    text = findings.notice_text(records, "owner/name", 30)
    assert text.splitlines()[0] == "2 findings of owner/name were not looked into:"
    assert text.splitlines()[1:] == ["- a.py:1 | one | first — no workflow (worker of demo#1)",
                                     "- b.py:2 | two | second — no workflow (worker of demo#1)"]


def test_the_text_of_one_finding_is_singular():
    assert findings.notice_text([one()], "r", 30).splitlines()[0] == "1 finding of r was not looked into:"


def test_a_long_list_is_cut_after_the_lines():
    records = [one(f"{name}.py:1") for name in "abc"]
    text = findings.notice_text(records, "r", 2)
    assert text.splitlines()[0].startswith("3 findings") and text.splitlines()[-1] == "… and 1 more" and "c.py" not in text


def test_the_cut_without_settings_is_the_shipped_one(tmp_path):
    engine = world_of(tmp_path)
    assert engine.loaded.repository_value(REPOSITORY, "findings.notice_lines") == findings.SHIPPED_NOTICE_LINES
    assert inbox.notice_lines_of(lambda repository: None, REPOSITORY, None) == findings.SHIPPED_NOTICE_LINES
    assert inbox.notice_lines_of(lambda repository: None, REPOSITORY, engine.loaded) == 30


def test_the_listing_cuts_the_notice_by_the_settings_it_is_given_when_no_engine_serves_the_repository(tmp_path):
    engine = world_of(tmp_path, extra="[repository_defaults.findings]\nnotice_lines = 1\n")
    findings.record_not_entered(engine, [NotEntered("a.py:1", "one", "first", "x"), NotEntered("b.py:2", "two", "second", "x")], "worker", "demo#1")
    [row] = inbox.listing(engine.state, lambda repository: None, loaded=engine.loaded)
    assert row.output.splitlines()[-1] == "… and 1 more"
    [row] = inbox.listing(engine.state, lambda repository: engine)
    assert row.output.splitlines()[-1] == "… and 1 more"
    [row] = inbox.listing(engine.state, lambda repository: None)
    assert "… and" not in row.output
