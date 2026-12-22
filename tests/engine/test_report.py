"""The journal's end events (`data.pr` on a merge, one `ended` per task) and the weekly report (vataga/engine/report.py)."""
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import api, providers, report, run, settings, store
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr

from tests.engine.test_run import LOADED, NUMBER, SCRIPT, build, drive, engine_step, journal

TZ = timezone(timedelta(hours=1))
SHIPPED = run.flow_of_settings(LOADED, "task")


def merged_world(tmp_path):
    world, agent, engine = build(tmp_path, SCRIPT)
    drive(engine, 18)
    head = world.remote[world.branch]
    journal(tmp_path).append({"step": "owner yes on merge", "result": "yes", "head": head, "source": "owner", "payload": head})
    return world, engine


def test_merge_records_pr(tmp_path):
    world, engine = merged_world(tmp_path)
    engine_step(engine)
    merge = [e for e in journal(tmp_path).read() if e.get("step") == "merge"][0]
    assert merge["result"] == "ok" and merge["data"] == {"pr": 12, "pr_url": "https://pr", "target": "main", "merged": "mc"}


def test_recovered_merge_records_pr(tmp_path):
    from tests.engine.test_run import Crash
    world, engine = merged_world(tmp_path)
    world.crash = "merge"
    with pytest.raises(Crash):
        engine_step(engine)
    world.crash = None
    engine_step(engine)
    merge = [e for e in journal(tmp_path).read() if e.get("step") == "merge"][0]
    assert merge["data"] == {"pr": 12, "pr_url": "https://pr", "target": "main", "merged": "mc"}


def test_end_is_journaled_once(tmp_path):
    world, engine = merged_world(tmp_path)
    drive(engine, 4)                        # merge, status done, close
    for _ in range(3):
        engine_step(engine)
    assert [e["ended"] for e in journal(tmp_path).read() if "ended" in e] == ["done"]


# ---- the report

def entry(at, **fields):
    return {"at": at, **fields}


def week(entries, **kw):
    kw.setdefault("pr_of", lambda ref: None)
    kw.setdefault("tags_of", lambda ref: SHIPPED.tags)
    kw.setdefault("roles", ["worker", "reviewer"])
    return report.week(entries if isinstance(entries, dict) else {"a/b#1": entries}, kw.pop("week", "2026-W49"), TZ, **kw)


def test_report_week_boundary():
    entries = [entry("2026-12-06T22:30:00+00:00", step="merge", result="ok", data={"pr": 1, "pr_url": "u1"}),      # Sun 23:30 local
               entry("2026-12-06T23:10:00+00:00", step="merge", result="ok", data={"pr": 2, "pr_url": "u2"})]      # Mon 00:10 local
    assert [m["pr"] for m in week(entries)["merged"]] == ["u1"]
    assert [m["pr"] for m in week(entries, week="2026-W50")["merged"]] == ["u2"]


def test_report_week_and_range():
    found = week([])
    assert found["week"] == "2026-W49"
    assert found["from"] == "2026-11-30T00:00:00+01:00" and found["to"] == "2026-12-07T00:00:00+01:00"


def test_merged_field():
    entries = [entry("2026-12-02T10:00:00+00:00", step="merge", result="ok", data={"pr": 5, "pr_url": "https://x/5"}),
               entry("2026-12-02T11:00:00+00:00", step="merge", result="failed")]
    assert week(entries)["merged"] == [{"ref": "a/b#1", "pr": "https://x/5", "at": "2026-12-02T10:00:00+00:00"}]


def test_old_merge_pr_comes_from_resolver():
    entries = [entry("2026-12-02T10:00:00+00:00", step="merge", result="ok")]
    assert week(entries, pr_of=lambda ref: f"https://host/{ref}")["merged"][0]["pr"] == "https://host/a/b#1"


def test_unresolvable_pr_is_null():
    entries = [entry("2026-12-02T10:00:00+00:00", step="merge", result="ok")]
    assert week(entries)["merged"][0]["pr"] is None


def test_ended_field():
    entries = [entry("2026-12-02T10:00:00+00:00", ended="done"), entry("2026-11-20T10:00:00+00:00", ended="stopped by the owner")]
    assert week(entries)["ended"] == [{"ref": "a/b#1", "reason": "done", "at": "2026-12-02T10:00:00+00:00"}]


def test_rounds_count_handles_not_entries():
    at = "2026-12-02T10:00:00+00:00"
    entries = [entry(at, started="worker", handle="h1"), entry(at, started="worker", handle="h1"),
               entry(at, started="worker", handle="h2"), entry(at, started="reviewer", handle="h3"),
               entry(at, started="checks", handle="h4"), entry(at, started="merge")]
    assert week(entries)["rounds"] == {"worker": 2, "reviewer": 1}


def test_owner_answers_field():
    at = "2026-12-02T10:00:00+00:00"
    entries = [entry(at, step="x", result="yes", source="owner"), entry(at, step="y", answer="a", source="owner"),
               entry(at, step="z", result="ok", source="engine")]
    assert week(entries)["owner_answers"] == 2


def test_gave_up_field():
    at = "2026-12-02T10:00:00+00:00"
    found = week({"a/b#1": [entry(at, asked="worker: gave up", options={}), entry(at, asked="worker: gave up", options={})],
                  "a/b#2": [entry(at, asked="owner yes on merge", options={})]})
    assert found["gave_up"] == ["a/b#1"]


# ---- through the API

def api_server(tmp_path, stored=None):
    """A server whose daemon knows what it read (`stored`: {reference: Entry}); a host that fails is never asked."""
    def asked(*args):
        raise AssertionError("the report asked the host")
    engine = SimpleNamespace(repository="a/b", state=tmp_path, tracker=SimpleNamespace(task=asked), git=SimpleNamespace(branch=asked),
                             host=SimpleNamespace(pr_for_branch=asked))
    return SimpleNamespace(daemon=SimpleNamespace(engines=lambda: {"a/b": engine}, state=tmp_path, facts=lambda: stored or {}), loaded=LOADED)


def test_old_journal_pr_from_the_store(tmp_path):
    Journal("a/b", 167, tmp_path).append({"step": "merge", "result": "ok", "head": "c"})
    server = api_server(tmp_path, {"a/b#167": store.Entry(None, Pr(9, "merged", "c", "main", "br-167", "https://gh/br-167"), 1.0)})
    status, found = api.ROUTES[("GET", "/api/report")](server, {}, {}, b"")
    assert status == 200 and found["merged"][0]["ref"] == "a/b#167" and found["merged"][0]["pr"] == "https://gh/br-167"


def test_api_unread_pr_is_null_and_the_host_is_not_asked(tmp_path):
    Journal("a/b", 167, tmp_path).append({"step": "merge", "result": "ok", "head": "c"})
    status, found = api.ROUTES[("GET", "/api/report")](api_server(tmp_path), {}, {}, b"")
    assert status == 200 and found["merged"][0]["pr"] is None


def test_api_bad_week(tmp_path):
    assert api.ROUTES[("GET", "/api/report")](api_server(tmp_path), {"week": "nope"}, {}, b"")[0] == 400


# ---- the report for any period (C7)

import json
from datetime import datetime


FIX = {"bug"}


def lines(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(item) + "\n" for item in items))


def at(day, hour=10, minute=0, month=12):
    return f"2026-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:00+01:00"


def world(tmp_path, journals=None, readings=None, epics=None, tasks=None, facts=None, loaded=LOADED):
    """A server with `journals` ({'a/b#1': [entries]}), `readings` (providers.jsonl lines), the epic snapshots and the listed tasks."""
    for reference, entries in (journals or {}).items():
        repository, _, name = reference.partition("#")
        lines(tmp_path / "journal" / repository / f"{name}.jsonl", entries)
    if readings:
        lines(tmp_path / "providers.jsonl", readings)
    engine = SimpleNamespace(repository="a/b", state=tmp_path)
    daemon = SimpleNamespace(engines=lambda: {"a/b": engine}, state=tmp_path, facts=lambda: facts or {},
                             epics_stored=lambda: epics or {}, listed=lambda: tasks or {})
    return SimpleNamespace(daemon=daemon, loaded=loaded)


def ask(server, **query):
    status, found = api.ROUTES[("GET", "/api/report")](server, query, {}, b"")
    return status, found


def get(server, **query):
    status, found = ask(server, **query)
    assert status == 200, found
    return found


def merge(day, hour=10, ref_pr="u"):
    return {"at": at(day, hour), "step": "merge", "result": "ok", "data": {"pr": 1, "pr_url": ref_pr}}


def take(day, hour=10, minute=0):
    return {"at": at(day, hour, minute), "step": "take task", "result": "ok"}


def reading(day, hour, week, provider="claude", five=0.0, minute=0):
    return {"at": at(day, hour, minute), "provider": provider, "five_hour": five, "week": week, "five_hour_resets": None, "week_resets": None}


def run_of(day, hour, output, model="claude:sonnet", minute=0, step="worker", **kinds):
    usage = {"input": 0, "output": output, "cache_read": 0, "cache_write": 0, "reasoning": 0, **kinds}
    return {"at": at(day, hour, minute), "step": step, "result": "done", "usage": usage, "model": model}


def test_old_keys_kept(tmp_path):
    journals = {"a/b#1": [merge(2), {"at": at(3), "ended": "done"}, {"at": at(3), "started": "worker", "handle": "h", "model": "claude:x"},
                          {"at": at(3), "step": "x", "result": "yes", "source": "owner"}, {"at": at(3), "asked": "worker: gave up", "options": {}}]}
    found = get(world(tmp_path, journals), week="2026-W49")
    assert found["week"] == "2026-W49"
    assert found["merged"] == [{"ref": "a/b#1", "machine": "", "pr": "u", "at": at(2)}]
    assert found["ended"] == [{"ref": "a/b#1", "machine": "", "reason": "done", "at": at(3)}]
    assert found["rounds"] == {"worker": 1} and found["owner_answers"] == 1 and found["gave_up"] == ["a/b#1"]


def test_range_from_to(tmp_path):
    journals = {"a/b#1": [merge(1, ref_pr="w1"), merge(10, ref_pr="w2"), merge(17, ref_pr="w3"), merge(24, ref_pr="w4")]}
    found = get(world(tmp_path, journals), **{"from": "2026-12-08", "to": "2026-12-22"})
    assert [m["pr"] for m in found["merged"]] == ["w2", "w3"] and [m["pr"] for m in found["done"]["merged"]] == ["w2", "w3"]
    assert found["week"] is None and found["from"].startswith("2026-12-08T00:00:00")


def test_week_shorthand_same_as_range(tmp_path):
    server = world(tmp_path, {"a/b#1": [merge(2), merge(9)]})
    assert get(server, week="2026-W49") == get(server, **{"from": "2026-11-30", "to": "2026-12-07"})


def test_to_not_after_from_400(tmp_path):
    server = world(tmp_path)
    assert ask(server, **{"from": "2026-12-08", "to": "2026-12-08"})[0] == 400
    assert ask(server, **{"from": "2026-12-08", "to": "2026-12-01"})[0] == 400
    assert ask(server, **{"from": "nope", "to": "2026-12-01"})[0] == 400


def test_took_minutes_and_median(tmp_path):
    def task(minutes):
        return [take(2, 10), {"at": at(2, 10 + minutes // 60, minutes % 60), "step": "merge", "result": "ok", "data": {"pr": 1, "pr_url": "u"}}]
    server = world(tmp_path, {"a/b#1": task(52), "a/b#2": task(100), "a/b#3": task(190)})
    done = get(server, week="2026-W49")["done"]
    assert sorted(m["took_minutes"] for m in done["merged"]) == [52, 100, 190]
    assert done["median_minutes"] == 100 and done["longest"] == {"ref": "a/b#3", "machine": "", "minutes": 190}
    server = world(tmp_path / "even", {"a/b#1": task(10), "a/b#2": task(20), "a/b#3": task(30), "a/b#4": task(40)})
    assert get(server, week="2026-W49")["done"]["median_minutes"] == 20


def test_local_delivery_counts(tmp_path, monkeypatch):
    tags = {"merge": frozenset({"delivers"}), "merge locally": frozenset({"delivers"}), "take task": frozenset({"takes"})}
    monkeypatch.setattr(run, "flow_of_settings", lambda *a: SimpleNamespace(tags=lambda node: tags.get(node, frozenset())))
    local = [take(2, 10), {"at": at(2, 11), "step": "merge locally", "result": "ok", "data": {"merged": "mc"}}]
    server = world(tmp_path, {"a/b#1": local, "a/b#2": [merge(3)]})
    found = get(server, week="2026-W49")
    assert [(m["ref"], m["took_minutes"]) for m in found["done"]["merged"]] == [("a/b#1", 60), ("a/b#2", None)]
    assert [m["ref"] for m in found["merged"]] == ["a/b#1", "a/b#2"]      # a node tagged `delivers` counts, whatever it is called


def test_classified_steps_not_names(tmp_path, monkeypatch):
    tags = {"grab": frozenset({"takes"}), "ship": frozenset({"delivers"})}
    monkeypatch.setattr(run, "flow_of_settings", lambda *a: SimpleNamespace(tags=lambda node: tags.get(node, frozenset())))
    journals = {"a/b#1": [{"at": at(2, 10), "step": "grab", "result": "ok"}, {"at": at(2, 11, 30), "step": "ship", "result": "ok"}]}
    assert get(world(tmp_path, journals), week="2026-W49")["done"]["merged"][0]["took_minutes"] == 90


def epic(first_read="2026-11-01T10:00:00+01:00", members=None):
    members = members or {1: store.Member("closed", "m1", "2026-11-01T10:00:00+01:00"), 2: store.Member("open", "m2", "2026-12-03T10:00:00+01:00")}
    return store.EpicEntry("10", "The epic", members, tuple(members), 1.0, first_read)


def test_epic_added_in_period(tmp_path):
    server = world(tmp_path, {"a/b#1": [merge(2)]}, epics={"a/b#epic-10": epic()})
    row = get(server, week="2026-W49")["done"]["epics"]
    assert row == [{"ref": "a/b#epic-10", "title": "The epic", "done": 1, "all": 2, "added": 1, "added_known": True}]
    older = world(tmp_path / "o", {"a/b#1": [merge(2)]}, epics={"a/b#epic-10": epic(first_read="2026-12-02T10:00:00+01:00")})
    assert get(older, week="2026-W49")["done"]["epics"][0]["added_known"] is False
    other = world(tmp_path / "x", {"a/b#9": [merge(2)]}, epics={"a/b#epic-10": epic()})
    assert get(other, week="2026-W49")["done"]["epics"] == []


def test_asked_excludes_stop(tmp_path):
    stop = [{"at": at(2, 10), "stopping": [], "source": "owner"}, {"at": at(2, 10), "action": "stop", "aborted": [], "source": "owner"}]
    assert get(world(tmp_path, {"a/b#1": stop}), week="2026-W49")["stuck"]["asked"] == 0
    open_stop = [{"at": at(2, 9), "asked": "owner yes on merge", "options": {}}, *stop]
    found = get(world(tmp_path / "b", {"a/b#1": open_stop}), week="2026-W49")
    assert found["stuck"]["asked"] == 0 and found["owner_answers"] == 2
    answered = [{"at": at(2, 9), "asked": "owner yes on merge", "options": {}}, {"at": at(2, 9, 30), "step": "owner yes on merge", "result": "yes", "source": "owner"}]
    assert get(world(tmp_path / "c", {"a/b#1": answered}), week="2026-W49")["stuck"]["asked"] == 1


def test_waited_minutes(tmp_path):
    entries = [{"at": at(2, 10), "asked": "q1", "options": {}}, {"at": at(2, 10, 30), "step": "q1", "result": "yes", "source": "owner"},
               {"at": at(2, 11), "asked": "q2", "options": {}}, {"at": at(2, 11, 10), "step": "q2", "result": "yes", "source": "owner"}]
    assert get(world(tmp_path, {"a/b#1": entries}), week="2026-W49")["stuck"]["waited_minutes"] == 40
    assert get(world(tmp_path / "n"), week="2026-W49")["stuck"]["waited_minutes"] is None


def test_first_review(tmp_path):
    first = [{"at": at(2, 10), "step": "reviewer", "result": "go"}]
    later = [{"at": at(2, 10), "step": "reviewer", "result": "no_go"}, {"at": at(2, 11), "step": "reviewer", "result": "go"}]
    found = get(world(tmp_path, {"a/b#1": first, "a/b#2": later}), week="2026-W49")
    assert found["stuck"]["first_review"] == {"accepted": 1, "reviewed": 2}


def overridden(**paths):
    """The shipped settings with `paths` ({dotted path: value}) laid over them."""
    import copy
    found = copy.copy(LOADED)
    found.values = {**LOADED.values, **{path: (value, "repository") for path, value in paths.items()}}
    found.segments = {**LOADED.segments, **{path: tuple(path.split(".")) for path in paths}}
    return found


def test_review_steps_setting(tmp_path, monkeypatch):
    loaded = overridden(**{"report.review_steps": ["checker"], "roles.checker.passes": ["fine"]})
    entries = [{"at": at(2, 10), "step": "checker", "result": "fine"}, {"at": at(2, 11), "step": "reviewer", "result": "go"}]
    found = get(world(tmp_path, {"a/b#1": entries}, loaded=loaded), week="2026-W49")
    assert found["stuck"]["first_review"] == {"accepted": 1, "reviewed": 1}


def test_causes_from_settings(tmp_path):
    entries = [{"at": at(2, 10), "step": "checks", "result": "failed"}, {"at": at(2, 10), "aborted": "merge base", "reason": "x"},
               {"at": at(2, 10), "step": "reviewer", "result": "no_go"}, {"at": at(2, 10), "waiting": "worker", "reason": "no model is open: x"}]
    assert get(world(tmp_path, {"a/b#1": entries}), week="2026-W49")["stuck"]["causes"] == {"checks_failed": 1, "base_conflict": 1, "review_no_go": 1, "no_model": 1}
    loaded = overridden(**{"report.causes.lint_failed": {"step": "lint", "result": "failed"}})
    found = get(world(tmp_path / "c", {"a/b#1": [{"at": at(2, 10), "step": "lint", "result": "failed"}]}, loaded=loaded), week="2026-W49")
    assert found["stuck"]["causes"]["lint_failed"] == 1


def test_round_limit_and_gave_up(tmp_path):
    entries = [{"at": at(2, 10), "asked": "reviewer: round limit", "options": {}}, {"at": at(2, 10), "asked": "worker: gave up", "options": {}}]
    stuck = get(world(tmp_path, {"a/b#1": entries}), week="2026-W49")["stuck"]
    assert stuck["round_limit"] == ["a/b#1"] and stuck["gave_up"] == ["a/b#1"]


def listed(created, labels=("bug",), first="2026-11-20T10:00:00+01:00"):
    return store.Listed("fix", tuple(labels), created, first, first)


def test_fixes_opened_not_taken(tmp_path):
    tasks = {"a/b#3": listed(at(2)), "a/b#4": listed(at(1, month=11)), "a/b#5": listed(at(2), labels=("feature",))}
    found = get(world(tmp_path, tasks=tasks), week="2026-W49")
    assert found["stuck"]["fixes"] == ["a/b#3"]


def test_epic_member_fix_counted(tmp_path):
    tasks = {"a/b#2": listed(at(3))}                     # an untaken bug member of a queued epic
    server = world(tmp_path, tasks=tasks, epics={"a/b#epic-10": epic()})
    assert get(server, week="2026-W49")["stuck"]["fixes"] == ["a/b#2"]


def test_old_fix_counted_in_its_period(tmp_path):
    created = "2025-11-05T10:00:00+01:00"
    server = world(tmp_path, tasks={"a/b#8": listed(created, first="2026-11-20T10:00:00+01:00")})
    assert get(server, **{"from": "2025-11-01", "to": "2025-12-01"})["stuck"]["fixes"] == ["a/b#8"]


def test_fixes_since(tmp_path):
    tasks = {"a/b#3": listed(at(2), first="2026-11-20T10:00:00+01:00"), "a/b#4": listed(at(2), first="2026-11-25T10:00:00+01:00")}
    found = get(world(tmp_path, tasks=tasks), week="2026-W49")
    assert found["stuck"]["fixes_since"] == "2026-11-20T10:00:00+01:00"
    assert get(world(tmp_path / "e"), week="2026-W49")["stuck"]["fixes_since"] is None


def test_rate_from_calibration(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0), reading(2, 15, 16.0)]
    journals = {"a/b#1": [run_of(2, 10, 300), run_of(2, 11, 100), run_of(3, 10, 200)]}
    limits = get(world(tmp_path, journals, readings), week="2026-W49")["limits"]
    rate = limits["rates"][0]
    assert (rate["provider"], rate["model"]) == ("claude", "claude:sonnet") and rate["rate"]["output"] == pytest.approx(400 / 6)
    row = limits["by_task"][0]
    assert row["ref"] == "a/b#1" and row["measured_runs"] == 3 and row["percent_week"] == pytest.approx(600 / (400 / 6))
    assert limits["by_role"][0]["role"] == "worker" and limits["state"] == "measured" and limits["not_recorded"] is False


def test_single_run_percent(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0)]
    journals = {"a/b#1": [run_of(2, 10, 400)], "a/b#2": [run_of(4, 10, 200)]}
    rows = {r["ref"]: r for r in get(world(tmp_path, journals, readings), week="2026-W49")["limits"]["by_task"]}
    assert rows["a/b#2"]["percent_week"] == pytest.approx(3.0)


def test_rate_per_model(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 20.0)]
    journals = {"a/b#1": [run_of(2, 10, 300, model="claude:sonnet"), run_of(2, 11, 100, model="claude:opus")]}
    rates = {r["model"]: r["rate"]["output"] for r in get(world(tmp_path, journals, readings), week="2026-W49")["limits"]["rates"]}
    assert rates == {"claude:sonnet": pytest.approx(300 / 7.5), "claude:opus": pytest.approx(100 / 2.5)}


def test_kinds_kept_apart(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 14.0)]
    journals = {"a/b#1": [run_of(2, 10, 200, input=1000, cache_read=8000, cache_write=400)]}
    limits = get(world(tmp_path, journals, readings), week="2026-W49")["limits"]
    rate = limits["rates"][0]["rate"]
    assert rate == {"input": pytest.approx(250), "output": pytest.approx(50), "cache_read": pytest.approx(2000), "cache_write": pytest.approx(100)}
    assert limits["by_task"][0]["percent_week"] == pytest.approx(4.0) and limits["by_task"][0]["tokens"]["cache_read"] == 8000


def test_calibration_window_ends_at_period_end(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0), reading(2, 13, 16.0), reading(12, 9, 16.0), reading(12, 12, 46.0)]
    journals = {"a/b#1": [run_of(2, 10, 400), run_of(12, 10, 100)]}
    limits = get(world(tmp_path, journals, readings), week="2026-W49")["limits"]
    assert limits["rates"][0]["rate"]["output"] == pytest.approx(400 / 6)


def test_no_rate_unmeasured(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0)]
    journals = {"a/b#1": [run_of(2, 10, 400), run_of(3, 10, 500, model="codex:terra")]}
    limits = get(world(tmp_path, journals, readings), week="2026-W49")["limits"]
    by = {r["model"]: r for r in limits["rates"]}
    assert by["codex:terra"]["rate"] is None and limits["state"] == "partial" and limits["not_recorded"] is True
    only = world(tmp_path / "o", {"a/b#1": [run_of(3, 10, 500, model="codex:terra")]}, readings)
    row = get(only, week="2026-W49")["limits"]["by_task"][0]
    assert row["percent_week"] is None and row["unmeasured_runs"] == 1 and row["tokens"]["output"] == 500


def test_reset_only_no_rate(tmp_path):
    readings = [reading(2, 9, 90.0), reading(2, 12, 5.0)]
    limits = get(world(tmp_path, {"a/b#1": [run_of(2, 10, 400)]}, readings), week="2026-W49")["limits"]
    assert limits["rates"][0]["rate"] is None and limits["by_task"][0]["percent_week"] is None


def test_zero_output_rate(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0)]
    limits = get(world(tmp_path, {"a/b#1": [run_of(2, 10, 0, input=500)]}, readings), week="2026-W49")["limits"]
    assert limits["rates"][0]["rate"] is None and limits["by_task"][0]["unmeasured_runs"] == 1 and limits["by_task"][0]["tokens"]["input"] == 500


def test_limits_state(tmp_path):
    assert get(world(tmp_path / "a"), week="2026-W49")["limits"]["state"] == "none"
    assert get(world(tmp_path / "b"), week="2030-W10")["limits"]["state"] == "none"
    runs = {"a/b#1": [run_of(2, 10, 400)]}
    assert get(world(tmp_path / "c", runs), week="2026-W49")["limits"]["state"] == "no_readings"
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0)]
    assert get(world(tmp_path / "d", runs, readings), week="2026-W49")["limits"]["state"] == "measured"
    mixed = {"a/b#1": [run_of(2, 10, 400), {"at": at(2, 11), "step": "worker", "result": "done", "model": "claude:sonnet"}]}
    assert get(world(tmp_path / "e", mixed, readings), week="2026-W49")["limits"]["state"] == "partial"


def test_no_readings_not_recorded(tmp_path):
    limits = get(world(tmp_path, {"a/b#1": [run_of(2, 10, 400)]}), week="2026-W49")["limits"]
    assert limits["not_recorded"] is True and limits["by_task"][0]["percent_week"] is None and limits["providers"] == []


def test_limits_providers_latest_reading(tmp_path):
    readings = [reading(2, 9, 10.0, five=3.0), reading(3, 9, 12.0, five=5.0), reading(20, 9, 50.0)]
    found = get(world(tmp_path, readings=readings), week="2026-W49")["limits"]["providers"]
    assert [(p["name"], p["week"], p["five_hour"]) for p in found] == [("claude", 12.0, 5.0)]


def test_titles_from_facts(tmp_path):
    from vataga.engine.ports import Facts
    server = world(tmp_path, {"a/b#1": [merge(2)], "a/b#2": [merge(3)]}, facts={"a/b#1": store.Entry(SimpleNamespace(title="Fix it"), None, 1.0)})
    assert [(m["ref"], m["title"]) for m in get(server, week="2026-W49")["done"]["merged"]] == [("a/b#1", "Fix it"), ("a/b#2", "2")]


def test_settings_shipped():
    assert LOADED.value("report.review_steps") == ["reviewer", "pr reviewer"] and LOADED.value("report.fix_labels") == ["bug"]
    assert LOADED.value("report.calibration_days") == 14
    assert set(LOADED.table("report.causes")) == {"checks_failed", "base_conflict", "review_no_go", "no_model"}


def test_by_task_row_has_title(tmp_path):
    readings = [reading(2, 9, 10.0), reading(2, 12, 16.0)]
    journals = {"a/b#1": [run_of(2, 10, 300)]}
    row = get(world(tmp_path, journals, readings), week="2026-W49")["limits"]["by_task"][0]
    assert row["ref"] == "a/b#1" and row["title"] == "1"


# ---- a daemon on the default state folder (its `state` is None)

def default_state(tmp_path, monkeypatch, **given):
    """`world` over the default state folder, as a served daemon is: nothing hands it a `state`."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    server = world(tmp_path / "vataga", **given)
    server.daemon.state = None
    return server


def test_api_report_on_the_default_state(tmp_path, monkeypatch):
    server = default_state(tmp_path, monkeypatch, journals={"a/b#1": [merge(2)]}, readings=[reading(2, 9, 12.0)])
    found = get(server, week="2026-W49")
    assert [m["ref"] for m in found["merged"]] == ["a/b#1"] and [p["week"] for p in found["limits"]["providers"]] == [12.0]


def test_api_report_on_an_empty_default_state(tmp_path, monkeypatch):
    assert get(default_state(tmp_path, monkeypatch))["limits"]["providers"] == []


def test_latest_readings_of_the_default_state(tmp_path, monkeypatch):
    default_state(tmp_path, monkeypatch, readings=[reading(2, 9, 12.0), reading(2, 11, 15.0)])
    assert providers.latest_readings(None, settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR))["claude"]["week"] == 15.0


# ---- every machine's journal is its own stream

def replica(tmp_path, machine, reference, entries):
    repository, _, name = reference.partition("#")
    lines(tmp_path / "fleet" / "replica" / machine / "journal" / repository / f"{name}.jsonl", entries)


def fleet_server(tmp_path, journals):
    """`journals`: {machine ("": this one): {reference: entries}}; a host, tracker or git that is asked fails the test."""
    server = world(tmp_path, journals.get("", {}))
    for machine, found in journals.items():
        for reference, entries in found.items():
            if machine:
                replica(tmp_path, machine, reference, entries)

    def asked(*args):
        raise AssertionError("the report asked the host")
    engine = SimpleNamespace(repository="a/b", state=tmp_path, tracker=SimpleNamespace(task=asked), git=SimpleNamespace(branch=asked),
                             host=SimpleNamespace(pr_for_branch=asked))
    server.daemon.engines = lambda: {"a/b": engine}
    return server


def one_round(pr, minutes, output=100):
    """A delivered round; every machine writes the same handles and question."""
    return [take(2, 9),
            {"at": at(2, 9), "started": "worker", "handle": "h1", "model": "claude:sonnet"},
            {**run_of(2, 9, output), "handle": "h1"},
            {"at": at(2, 9), "asked": "owner yes on merge", "options": {}},
            {"at": at(2, 9, minutes), "step": "owner yes on merge", "result": "yes", "source": "owner"},
            {"at": at(2, 9, minutes), "step": "reviewer", "result": "go"},
            merge(2, 10, pr), {"at": at(2, 10), "ended": "done"}]


def test_each_machine_is_counted_once(tmp_path):
    server = fleet_server(tmp_path, {"alpha": {"a/b#1": one_round("pa", 10, 100)}, "beta": {"a/b#1": one_round("pb", 30, 300)}})
    found = get(server, week="2026-W49")
    rows = [("a/b#1", "alpha"), ("a/b#1", "beta")]

    def of(items):
        return [(item["ref"], item["machine"]) for item in items]
    assert of(found["merged"]) == of(found["ended"]) == of(found["done"]["merged"]) == of(found["limits"]["by_task"]) == rows
    assert [row["title"] for row in found["limits"]["by_task"]] == ["1", "1"]
    assert [row["tokens"]["output"] for row in found["limits"]["by_task"]] == [100, 300]
    assert found["rounds"] == {"worker": 2} and found["owner_answers"] == 2
    assert found["stuck"]["asked"] == 2 and found["stuck"]["waited_minutes"] == 40
    assert found["stuck"]["first_review"] == {"accepted": 2, "reviewed": 2}
    assert found["done"]["longest"] == {"ref": "a/b#1", "machine": "alpha", "minutes": 60}


def test_local_and_replica_of_one_ref(tmp_path):
    server = fleet_server(tmp_path, {"": {"a/b#1": [merge(2, ref_pr="here")], "a/b#10": [merge(2, ref_pr="ten")]},
                                     "alpha": {"a/b#1": [merge(3, ref_pr="there")]}})
    found = get(server, week="2026-W49")
    assert [(m["ref"], m["machine"], m["pr"]) for m in found["merged"]] == [("a/b#1", "", "here"), ("a/b#1", "alpha", "there"), ("a/b#10", "", "ten")]


def test_an_answer_never_closes_another_machines_question(tmp_path):
    asked = {"at": at(2, 10), "asked": "owner yes on merge", "options": {}}
    answer = {"at": at(2, 11), "step": "owner yes on merge", "result": "yes", "source": "owner"}
    server = fleet_server(tmp_path, {"alpha": {"a/b#1": [asked]}, "beta": {"a/b#1": [answer]}})
    stuck = get(server, week="2026-W49")["stuck"]
    assert stuck["asked"] == 0 and stuck["waited_minutes"] is None


def test_a_ref_is_listed_once_in_the_stuck_lists(tmp_path):
    entries = [{"at": at(2, 10), "asked": "reviewer: round limit", "options": {}}, {"at": at(2, 10), "asked": "worker: gave up", "options": {}}]
    found = get(fleet_server(tmp_path, {"alpha": {"a/b#1": entries}, "beta": {"a/b#1": entries}}), week="2026-W49")
    assert found["gave_up"] == found["stuck"]["gave_up"] == found["stuck"]["round_limit"] == ["a/b#1"]


def test_epic_of_a_replica_delivery(tmp_path):
    server = fleet_server(tmp_path, {"alpha": {"a/b#1": [merge(2)]}})
    server.daemon.epics_stored = lambda: {"a/b#epic-10": epic()}
    assert [row["ref"] for row in get(server, week="2026-W49")["done"]["epics"]] == ["a/b#epic-10"]


def test_models_block_outcomes_and_starts():
    from datetime import datetime
    start = datetime.fromisoformat('2026-12-07T00:00:00+00:00')
    end = start + timedelta(days=7)
    entries = [
        entry('2026-12-07T01:00:00+00:00', started='worker', runs='agent', handle='h', model='p:m', role='worker'),
        entry('2026-12-07T01:10:00+00:00', step='worker', result='failed'),
        entry('2026-12-07T02:00:00+00:00', runtime='start', provider='p', result='ready', seconds=4),
        entry('2026-12-07T03:00:00+00:00', runtime='start', provider='p', result='failed', seconds=9),
    ]
    block = report.models_block({'repo#1~host': entries}, start, end, TZ, LOADED)
    assert block['models'] == [{'model': 'p:m', 'role': 'worker', 'machine': 'host', 'runs': 1, 'failed': 1,
                                'stopped': 0, 'aborted': 0, 'released': 0, 'going': 0, 'accepted': 0, 'rejected': 0,
                                'rounds_per_task': 1, 'run_minutes': 10, 'tasks': ['repo#1']}]
    assert block['model_starts'] == [{'provider': 'p', 'machine': 'host', 'starts': 2, 'failed': 1, 'start_seconds': 4}]


def test_models_block_empty():
    from datetime import datetime
    start = datetime.fromisoformat('2026-12-07T00:00:00+00:00')
    assert report.models_block({}, start, start + timedelta(days=7), TZ, LOADED) == {'models': [], 'model_starts': []}



def models(journals):
    from datetime import datetime
    start = datetime.fromisoformat("2026-12-07T00:00:00+00:00")
    return report.models_block(journals, start, start + timedelta(days=7), timezone.utc, LOADED)


def began(at, model="p:m", role="worker", step=None, token=None, handle="h"):
    fields = {"started": step or role, "runs": "agent", "handle": handle, "model": model, "role": role}
    return entry(at, **fields, **({"token": token} if token else {}))


def test_models_rows_per_model_role_machine():
    one = [began("2026-12-07T01:00:00+00:00"), began("2026-12-07T02:00:00+00:00", role="fixer", handle="g"),
           began("2026-12-07T03:00:00+00:00", model="q:n", handle="i"),
           began("2026-12-14T00:00:00+00:00", handle="late")]                         # outside the range
    found = models({"a/b#1": one, "a/b#2~laptop": [began("2026-12-08T01:00:00+00:00")]})["models"]
    assert [(r["model"], r["role"], r["machine"], r["runs"], r["tasks"]) for r in found] == [
        ("p:m", "fixer", "", 1, ["a/b#1"]), ("p:m", "worker", "", 1, ["a/b#1"]), ("p:m", "worker", "laptop", 1, ["a/b#2"]),
        ("q:n", "worker", "", 1, ["a/b#1"])]


def test_models_runs_failed_stopped_aborted_released_going():
    def run(handle, token, *after):
        return [began("2026-12-07T01:00:00+00:00", token=token, handle=handle, step=f"worker{token}"), *after]
    journal_ = [
        *run("a", "1", entry("2026-12-07T01:05:00+00:00", step="worker1", token="1", result="failed")),
        *run("b", "2", entry("2026-12-07T01:05:00+00:00", action="stop", aborted=["worker2"], source="owner")),
        *run("c", "3", entry("2026-12-07T01:05:00+00:00", aborted="worker3", token="3", source="engine")),
        *run("d", "4", entry("2026-12-07T01:05:00+00:00", released="worker4", token="4", handle="d", source="owner")),
        *run("e", "5"),
        *run("f", "6", entry("2026-12-07T01:05:00+00:00", step="worker6", token="6", result="done")),
    ]
    row = models({"a/b#1": journal_})["models"][0]
    assert {k: row[k] for k in ("runs", "failed", "stopped", "aborted", "released", "going")} == {
        "runs": 6, "failed": 1, "stopped": 1, "aborted": 1, "released": 1, "going": 1}


def test_models_accepted_rejected():
    def work(handle, commit, verdict, at):
        return [began(at, handle=handle),
                entry(at, step="worker", result="done", head="x", data={"commit": commit}),
                entry(at, step="reviewer", result=verdict, head=commit)]
    row = models({"a/b#1": work("a", "c1", "go", "2026-12-07T01:00:00+00:00") + work("b", "c2", "no_go", "2026-12-07T02:00:00+00:00")
                  + [began("2026-12-07T03:00:00+00:00", handle="c")]})["models"][0]
    assert (row["runs"], row["accepted"], row["rejected"]) == (3, 1, 1)


def test_rounds_and_minutes_medians():
    row = models({"a/b#1": [began("2026-12-07T01:00:00+00:00", handle="a", token="1"), entry("2026-12-07T01:10:00+00:00", step="worker", token="1", result="done"),
                            began("2026-12-07T02:00:00+00:00", handle="b", token="2"), entry("2026-12-07T02:30:00+00:00", step="worker", token="2", result="done")],
                  "a/b#2": [began("2026-12-07T03:00:00+00:00", handle="c")]})["models"][0]
    assert row["rounds_per_task"] == 1 and row["run_minutes"] == 10
    only = models({"a/b#1": [began("2026-12-07T03:00:00+00:00")]})["models"][0]
    assert only["run_minutes"] is None and only["going"] == 1
    assert models({"a/b#1": [entry("2026-12-07T03:00:00+00:00", step="merge", result="ok")]})["models"] == []


def test_model_starts_block():
    runtime = lambda at, provider, result, seconds, **kw: entry(at, runtime="start", provider=provider, result=result, seconds=seconds, source="engine", **kw)
    found = models({"a/b#1": [runtime("2026-12-07T01:00:00+00:00", "p", "ready", 8), runtime("2026-12-07T02:00:00+00:00", "p", "failed", 3, reason="x"),
                              runtime("2026-12-07T03:00:00+00:00", "p", "ready", 4), runtime("2026-12-20T03:00:00+00:00", "p", "ready", 1)],
                    "a/b#2~laptop": [runtime("2026-12-07T01:00:00+00:00", "q", "failed", 5)]})["model_starts"]
    assert found == [{"provider": "p", "machine": "", "starts": 3, "failed": 1, "start_seconds": 4},
                     {"provider": "q", "machine": "laptop", "starts": 1, "failed": 1, "start_seconds": None}]


def period_of(journals):
    from datetime import datetime
    start = datetime.fromisoformat("2026-12-07T00:00:00+00:00")
    return report.period(journals, start, start + timedelta(days=7), timezone.utc, loaded=LOADED,
                         tags_of=lambda ref: SHIPPED.tags, roles=["worker", "reviewer"])


def test_blocks_present_empty():
    found = period_of({})
    assert found["models"] == [] and found["model_starts"] == []


def test_first_review_unchanged():
    reviews = [began("2026-12-07T01:00:00+00:00"), entry("2026-12-07T01:10:00+00:00", step="worker", result="done", head="x", data={"commit": "c1"}),
               entry("2026-12-07T01:20:00+00:00", step="reviewer", result="no_go", head="c1"),
               entry("2026-12-07T01:30:00+00:00", step="reviewer", result="go", head="c2")]
    found = period_of({"a/b#1": reviews})
    assert found["stuck"]["first_review"] == {"accepted": 0, "reviewed": 1}
    assert found["models"][0]["rejected"] == 1
