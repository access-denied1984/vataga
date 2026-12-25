"""Findings (C13): something a role saw in the code that looks wrong, entered once and worked on by the workflow of the settings.

A finding is a record (`file:line`, what was seen, why it looks wrong, a status that starts as `unverified`), its text form and a marker:
the first 12 hex digits of the sha256 of the location, what was seen and why, spacing ignored. The marker is the id of the finding's journal
`<prefix><marker>` (`finding-<marker>`), so the same finding is never entered twice: the journal is made once, under its lock, and holds the
record in its second entry (the first names the workflow). The workflow is the enabled one that `works_on` findings and `starts_from` the
`command` (`engine finding add`); the daemon finds its journals through the source `command` and steps them like any other reference.
The source `file` reads a Markdown list (`findings.file`), one finding per item, `- file:line | what was seen | why it looks wrong`, and enters
each the same way: a re-read enters nothing again. It feeds the enabled workflow that `works_on` findings and `starts_from` the `file`.
The source `tracker label` (for a session that cannot call the engine) takes every open issue that carries the label `findings.label` and holds a finding
(`Location:`, `Seen:`, `Why it looks wrong:` lines in the body; the title stands for a missing location) and enters it the same way, with the issue's number
in the entry; its workflow `starts_from` the `tracker label`.
A finding at the place of a finding not ended yet, or of one that ended with an open task filed, is not entered: no journal is made, so no role
runs; the covering journal gets one `covered` line (once per finding and day). The place is the code the location points at: its
key and the digest of its text on the target are kept in the entry that holds the record. The rules of a place and of a cover are in the context `findings`.
"""
import fnmatch
import hashlib
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import asdict, dataclass

from ..findings import application as intake
from ..findings.application import repair as repairs
from ..ports.tracker import TrackerError
from . import checks, refs, rounds, take, targets
from .journal import NOTICES, Journal

UNVERIFIED = "unverified"
WORKS_ON = "finding"
SOURCE = "command"
FILE_SOURCE = "file"
LABEL_SOURCE = "tracker label"
ITEM = re.compile(r"\s*[-*+]\s+(.*\S)\s*")      # an item of a Markdown list
LOCATION = re.compile(r"[^:\s][^:]*:[1-9][0-9]*(-[1-9][0-9]*)?")      # file:line, or file:first-last
_LABELS = (("Location", "location"), ("Seen", "seen"), ("Why it looks wrong", "why"), ("Status", "status"))


NOT_LOOKED_INTO = "findings not looked into"     # the text of the notice of findings nothing looks into, and its token
SHIPPED_NOTICE_LINES = 30     # `repository_defaults.findings.notice_lines` of the shipped settings, for a reader that has no settings
NOT_AN_ITEM = "a finding is {location, seen, why}"
NO_LOCATION = "location must be said"


@dataclass(frozen=True)
class NotEntered:
    """An item of a role's `noticed` that was not entered: what it said (as it said it) and why not."""
    location: str       # as the role wrote it; "" when it gave none
    seen: str
    why: str
    because: str        # the refusal, or that the repository runs no workflow for findings


@dataclass(frozen=True)
class Finding:
    location: str       # file:line
    seen: str           # what was seen
    why: str            # why it looks wrong
    status: str = UNVERIFIED


def _line(text):
    """One line of text: every run of white space is one space."""
    return " ".join(str(text).split())


def make(location, seen, why, status=UNVERIFIED):
    """The finding of these fields, each as one line; ValueError naming the field that is empty or not `file:line`."""
    found = Finding(_line(location), _line(seen), _line(why), _line(status))
    if not LOCATION.fullmatch(found.location):
        raise ValueError(f"location must be file:line, not {location!r}")
    for name in ("seen", "why", "status"):
        if not getattr(found, name):
            raise ValueError(f"{name} of a finding must be said")
    return found


def marker(finding):
    """What names a finding: the same location, seen and why (spacing aside) are the same finding. The status is no part of it."""
    return hashlib.sha256("\n".join((finding.location, finding.seen, finding.why)).encode()).hexdigest()[:12]


def text(finding):
    return "\n".join([f"Finding {marker(finding)}", *(f"{label}: {getattr(finding, key)}" for label, key in _LABELS)])


def parse(body):
    """The finding `text` wrote; ValueError when `body` is not one or its marker is not its own."""
    lines = str(body).split("\n")
    head = re.fullmatch(r"Finding ([0-9a-f]{12})", lines[0]) if lines else None
    if head is None or len(lines) != len(_LABELS) + 1:
        raise ValueError("not the text of a finding")
    fields = {}
    for line, (label, key) in zip(lines[1:], _LABELS):
        if not line.startswith(f"{label}: "):
            raise ValueError(f"not the text of a finding: {label!r} expected")
        fields[key] = line[len(label) + 2:]
    found = make(**fields)
    if marker(found) != head.group(1):
        raise ValueError("not the text of a finding: its marker is not its own")
    return found


def record_of(entries):
    """The finding the journal's `finding` entry holds; ValueError when there is none."""
    for entry in entries:
        if "finding" in entry:
            return make(**entry["finding"])
    raise ValueError("the journal holds no finding")


def read_list(body):
    """`(findings, bad)` of a Markdown list: each item `file:line | seen | why` is a finding; `bad` is `[(line number, reason)]` of the items
    that are none. Text that is no item is passed over."""
    found, bad = [], []
    for number, line in enumerate(str(body).splitlines(), 1):
        item = ITEM.fullmatch(line)
        if item is None:
            continue
        parts = [part.strip() for part in item.group(1).split("|")]
        try:
            if len(parts) != 3:
                raise ValueError("an item is `file:line | what was seen | why it looks wrong`")
            found.append(make(*parts))
        except ValueError as error:
            bad.append((number, str(error)))
    return found, bad


def workflow_of(loaded, repository, source=SOURCE):
    """The enabled workflow that works on findings and takes them from `source` (the settings allow one source to one workflow);
    ValueError when there is none."""
    for name in refs.enabled(loaded, repository):
        if loaded.workflow_value(repository, name, "works_on") == WORKS_ON and loaded.workflow_value(repository, name, "starts_from") == source:
            return name
    raise ValueError(f"{repository} runs no workflow with works_on = \"finding\" and starts_from = \"{source}\": a finding has nowhere to go")


def origin_of(entries):
    """The task whose role's result entered the finding of the journal (recorded in the entry that holds the record); None for any other source."""
    for entry in entries:
        if "finding" in entry:
            return entry.get("task")
    return None


def issue_of(entries):
    """The number of the tracker issue the finding of the journal came from (the source `tracker label`); None for any other source."""
    for entry in entries:
        if "finding" in entry:
            return entry.get("issue")
    return None


def tasks_of(entries):
    """The numbers of the tasks the last entry of the engine that filed or named some holds (`tasks` of its data)."""
    for entry in reversed(entries):
        found = entry.get("data", {}).get("tasks") if entry.get("source") == "engine" and isinstance(entry.get("data"), dict) else None
        if isinstance(found, list) and found:
            return found
    return []


LINE = re.compile(r"[0-9]+")
TEST_FINDING = re.compile(r"`([^`]+)` (?:passed when run again|fails without the change of a task)")     # what `seen` says of a finding the engine entered for a test
FAILURES = (subprocess.CalledProcessError, OSError, ValueError)        # what reading a file at a revision may raise


def line_of(finding):
    """`(file, line)` of the finding's location (the first line of a range)."""
    path, line = finding.location.rsplit(":", 1)
    return path, int(LINE.match(line).group())


def patterns_for(engine, path):
    """The regexes of `findings.places` whose glob matches `path` (`*` matches `/` too)."""
    table = engine.loaded.repository_value(engine.repository, "findings.places") or {}
    return [regex for glob, regex in table.items() if fnmatch.fnmatchcase(path, glob)]


def text_at(engine, rev, path):
    """The file `path` at `rev`; None when there is none or it cannot be read."""
    try:
        return engine.git.text_at(rev, path)
    except FAILURES:
        return None


def target_text(engine, workflow, path):
    """The file `path` on the target of a task of `workflow` (the workflow `task` for none); None when the target is not known or holds no such file."""
    name = workflow or "task"
    try:
        target = targets.of_settings(engine.loaded, engine.repository, name, engine.git, engine.host)
        rev = targets.ref_of(engine.loaded.repository_value(engine.repository, "remote"), target, engine.loaded.workflow_value(engine.repository, name, "base_from", "remote"))
    except (targets.NoTarget, TrackerError, *FAILURES):
        return None
    return text_at(engine, rev, path)


def place_at(engine, finding, text):
    """The place of `finding` in `text`, the file as it was read."""
    path, line = line_of(finding)
    return intake.place_of(path, text, line, patterns_for(engine, path))


def reading(engine, finding, seen_at, place, workflow):
    """`(place, text of its file on the target)`: `place` when given, else the place of the location in the file at `seen_at` (the revision the role saw
    it at), else on the target."""
    target = target_text(engine, workflow, place.file if place is not None else line_of(finding)[0])
    if place is None:
        place = place_at(engine, finding, text_at(engine, seen_at, line_of(finding)[0]) if seen_at is not None else target)
    return place, target


def backfilled(engine, journal, finding, text_target):
    """`(place key, digest)` of a journal entered before places were recorded, made now from its location (from the test its `seen` names, for a finding
    the engine entered for a test) and the target, and appended to it."""
    path, _ = line_of(finding)
    test = TEST_FINDING.match(finding.seen)
    place = intake.place_of_test(test.group(1), engine.loaded.repository_value(engine.repository, "checks.test_place_from")) if test else None
    place = place or place_at(engine, finding, text_target)
    digest = intake.digest_of(place.file, text_target, place, patterns_for(engine, place.file))
    journal.append({"place": place.key(), "digest": digest, "backfilled": True, "source": "engine"})
    return place.key(), digest


def covering(engine, workflow, ref, place, text_target=None):
    """The findings of this repository at `place` as covers (`Known`): the journals of `workflow` whose place has the key of `place`, other than the
    finding's own. A journal with no place yet gets it when its location is in the file of `place` (`text_target`: that file on the target). Only
    for a finding that ended is the tracker asked whether a task it filed or named is open."""
    from . import run       # it imports this module
    found = []
    for repository, name in Journal.all(engine.state):
        if repository != engine.repository or name == ref.name():
            continue
        try:
            other = refs.of_name(engine.loaded, repository, name)
        except ValueError:
            continue
        if other.workflow != workflow:
            continue
        journal = Journal(repository, name, engine.state)
        if journal.unreadable():
            continue
        entries = journal.listed()
        try:
            record = record_of(entries)
        except (ValueError, TypeError):
            continue
        kept = next((entry for entry in reversed(entries) if "place" in entry), None)
        if kept is not None:
            key, digest = kept["place"], kept.get("digest")
        elif line_of(record)[0] == place.file:
            key, digest = backfilled(engine, journal, record, text_target)
        else:
            continue
        if key != place.key():
            continue
        opened = not any("ended" in entry for entry in entries[rounds.restart_cut(entries):])
        open_task = False
        if not opened:
            for number in tasks_of(entries):
                try:
                    open_task = engine.tracker.task(number).state == "open"
                except TrackerError:
                    continue
                if open_task:
                    break
        stopped = not opened and rounds.stopped_round(entries, run.workflow_of(engine, other).on_end())
        found.append(intake.Known(name, opened, open_task, stopped, digest))
    return found


def link_if_covered(engine, workflow, ref, finding, place, text_target, engine_test=False):
    """True when `finding` is at the place of an open task or an open finding: no journal is made for it (no role runs) and one line in the
    covering journal says so, at most once per covering journal and day."""
    known = covering(engine, workflow, ref, place, text_target)
    cover = intake.covered_by(place, text_target, known, patterns_for(engine, place.file), engine_test)
    if cover is None:
        return False
    journal = Journal(engine.repository, cover.reference, engine.state)
    tasks = tasks_of(journal.listed())
    today = datetime.now(timezone.utc).date().isoformat()
    if not any("covered" in entry and str(entry.get("at", "")).startswith(today) for entry in journal.listed()):
        journal.append({"covered": ref.name(), "marker": marker(finding), "location": finding.location, "tasks": tasks, "source": "engine"})
    return True


def record_entry(finding, source, issue, task, kept):
    """The entry that holds the record of a finding: its marker, its place and digest (`kept`), where it came from."""
    return {"finding": asdict(finding), "marker": marker(finding), **kept, "source": source, **({"issue": issue} if issue is not None else {}),
            **({"task": task} if task is not None else {})}


def reentered(engine, ref, journal, finding, source, issue, task, kept):
    """True when the finding of `journal` was entered once more: its last round ended and the owner did not stop it, so a `restart` and a new
    record follow (the next step begins a round of the workflow again; the record count is the version the daemon wakes on). `kept()` gives the
    place and digest of the new record."""
    from . import run       # it imports this module
    entries = journal.read()
    last = rounds.last_ended(entries)
    if last < 0 or "ended" not in entries[last] or rounds.stopped_round(entries, run.workflow_of(engine, ref).on_end()):
        return False
    journal.append({"restart": True, "source": "engine"})
    journal.append(record_entry(finding, source, issue, task, kept()[2]))
    return True


def enter(engine, finding, source=SOURCE, issue=None, task=None, seen_at=None, place=None, workflow=None, engine_test=False, by_owner=False, again=False, repair=None):
    """`(Ref, entered)`: the finding's journal, made now (`entered`) or there already. The record is written once, under the journal's lock;
    `issue` is the number of the tracker issue it came from, `task` the task whose role's result held it (no part of the marker: the same finding
    seen from two tasks is one, and keeps the first). The record's entry keeps the finding's place (`place` when given, else the place of the location
    in the file at `seen_at`, else on the target of `workflow`, the task's when none) and the digest of the place on the target; `engine_test` marks the
    finding the engine enters for a test. A finding at the place of an open finding or of one with an open task is not entered, unless
    `by_owner`: the owner adds it himself. With `again` a journal whose last round ended, and was not stopped by the owner, gets a `restart` and the
    record once more (`entered`): the finding is looked into again, whatever covers its place. `repair` is the key of the cause of a finding the
    engine enters for its own failure, kept in the record's entry."""
    loaded, repository = engine.loaded, engine.repository
    name = workflow_of(loaded, repository, source)
    prefix = loaded.workflow_value(repository, name, "prefix") or ""
    ref = refs.of_name(loaded, repository, f"{prefix}{marker(finding)}")
    if ref.workflow != name:
        raise ValueError(f"the reference {ref.text()} belongs to {ref.workflow}, not to {name}: give the workflows distinct prefixes")

    def kept():
        found, target = reading(engine, finding, seen_at, place, workflow)
        digest = intake.digest_of(found.file, target, found, patterns_for(engine, found.file))
        return found, target, {"place": found.key(), "digest": digest, **({"engine_test": True} if engine_test else {}),
                               **({"repair": repair} if repair else {})}

    own = Journal(repository, ref.name(), engine.state)
    if own.unreadable():        # it is there, and nothing is written to it
        return ref, False
    fresh = own.listed() == []
    keep = {}
    if fresh:
        found, target, keep = kept()
        if not by_owner and link_if_covered(engine, name, ref, finding, found, target, engine_test):
            return ref, False
    journal = Journal(repository, ref.name(), engine.state, first={"workflow": name, "source": "engine"})
    if again and journal.listed() != []:
        return ref, reentered(engine, ref, journal, finding, source, issue, task, kept)
    entered = journal.append(record_entry(finding, source, issue, task, keep), only_new=True)
    return ref, entered is not None


def looks_into_findings(engine, workflow):
    """Whether `workflow` is one that works on findings."""
    return engine.loaded.workflow_value(engine.repository, workflow, "works_on") == WORKS_ON


def enter_repair(engine, key, location, commit, waits, looked, served):
    """Enter the finding of the cause `key` in the repository of `engine` (`repairs.repository`), at `location`, the line of the engine that
    raised, as `commit` of its code has it. `waits` names the waits for the cause a reader found in the repositories `looked`, of those
    `served`: journal 0 keeps, for each repository, the waits a finding was entered for, so that one cause is entered once, whoever looks and
    however often. With no wait, only those that ended are taken off (`location` is not read). ValueError when the repository runs no workflow
    for findings."""
    journal = Journal(engine.repository, NOTICES, engine.state)
    new, changed = repairs.settle(recorded_waits(journal).get(key, {}), waits, looked, served)
    if new:
        enter(engine, make(location, *repairs.finding_of(key)), seen_at=commit, again=True, repair=key)
    for repository, kept in changed.items():
        journal.append({"repair_cause": key, "repository": repository, "waits": kept, "source": "engine"})


def recorded_waits(journal):
    """`{key: {repository: waits}}` as `journal` (journal 0) last recorded them."""
    found = {}
    for entry in journal.listed():
        if "repair_cause" in entry:
            found.setdefault(entry["repair_cause"], {})[entry["repository"]] = entry["waits"]
    return found


def waited_causes(engine):
    """The keys of the causes journal 0 of `engine`'s repository still records a wait for."""
    return [key for key, kept in recorded_waits(Journal(engine.repository, NOTICES, engine.state)).items() if any(kept.values())]


def split_repair(engine, source, parts, loaded):
    """Task `source` is being split into `parts`: each finding of a repair that holds it records them, so they stand where it stood.
    Returns `repair_tasks` with them."""
    if engine.repository == loaded.value("repairs.repository"):
        for journal, entries in repair_journals(engine):
            split = {"of": source, "parts": list(parts)}
            if source in repair_numbers(entries) and not any(entry.get("repair_split") == split for entry in entries):
                journal.append({"repair_split": split, "source": "engine"})
    return repair_tasks(engine, loaded)


def repair_journals(engine):
    """`(journal, entries)` of each finding of a repair of `engine`'s repository whose journal can be read, by the name of the journal."""
    for name_of, name in sorted(Journal.all(engine.state)):
        if name_of != engine.repository:
            continue
        journal = Journal(name_of, name, engine.state)
        if journal.unreadable():
            continue
        entries = journal.listed()
        if any("finding" in entry and "repair" in entry for entry in entries):
            yield journal, entries


def repair_numbers(entries):
    """The numbers of the tasks of a finding of a repair, the parts of each split one after it."""
    numbers = list(tasks_of(entries))
    for entry in entries:
        split = entry.get("repair_split")
        if split and split["of"] in numbers:
            at = numbers.index(split["of"]) + 1
            numbers[at:at] = [part for part in split["parts"] if part not in numbers]
    return numbers


def repair_tasks(engine, loaded=None):
    """The tasks of the findings of a repair that join the order the queue of `engine`'s repository is read in: none unless it is
    `repairs.repository`, takes by order and `repairs.queue` places them. Which of them are open the read of the queue says."""
    loaded, repository = loaded or engine.loaded, engine.repository
    if (repository != loaded.value("repairs.repository") or loaded.value("repairs.queue") == "none"
            or take.mode(loaded, repository) != take.ORDER):
        return []
    numbers = dict.fromkeys(number for _, entries in repair_journals(engine) for number in repair_numbers(entries))
    return [take.text_of(loaded, repository, number) for number in numbers]


def of_command(engine, workflow, since):
    """The journals of this repository that belong to `workflow`: the findings the command entered. The version is the count of the finding
    records of the journal: a finding entered again has a new one, and the daemon steps it."""
    found = []
    for repository, name in Journal.all(engine.state):
        if repository != engine.repository:
            continue
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:
            continue
        journal = Journal(repository, name, engine.state)
        if ref.workflow == workflow and not journal.unreadable():
            found.append((ref, str(sum("finding" in entry for entry in journal.listed()))))
    return found


def list_path(engine):
    """The Markdown file `findings.file` names (relative to the repository's `path` when it has one); None when none is set."""
    value = engine.loaded.repository_value(engine.repository, "findings.file")
    if not value:
        return None
    path = Path(value).expanduser()
    base = engine.loaded.value(f"repositories.{engine.repository}.path")
    return path if path.is_absolute() or not base else Path(base).expanduser() / path


def of_file(engine, workflow, since):
    """Enters the findings of the Markdown list (once each: a re-read enters nothing again), then gives the journals of `workflow`.
    No file set, or none there: nothing is entered. An item that is no finding is passed over."""
    path = list_path(engine)
    if path is not None and path.is_file():
        for one in read_list(path.read_text())[0]:
            enter(engine, one, FILE_SOURCE)
    return of_command(engine, workflow, since)


def of_issue(title, body):
    """The finding an issue holds: the `Location:`, `Seen:` and `Why it looks wrong:` lines of its body (the title is the location when the body has none);
    ValueError when it holds none."""
    fields = {}
    for line in str(body).splitlines():
        for label, key in _LABELS[:3]:
            if line.startswith(f"{label}:"):
                fields.setdefault(key, line[len(label) + 1:])
    fields.setdefault("location", title)
    return make(fields["location"], fields.get("seen", ""), fields.get("why", ""))


def of_label(engine, workflow, since):
    """Enters the open issues that carry `findings.label` and hold a finding (once each: the marker names the finding, not the issue), then gives the
    journals of `workflow`. An issue with no finding in it is passed over; a tracker that cannot list by label is an error."""
    label = engine.loaded.repository_value(engine.repository, "findings.label")
    listing = getattr(engine.tracker, "open_labelled", None)
    if not callable(listing):
        raise TrackerError(f"the tracker of {engine.repository} cannot list issues by label: the source {LABEL_SOURCE!r} is not possible")
    for task in listing(label):
        try:
            found = of_issue(task.title, task.body)
        except ValueError:
            continue
        enter(engine, found, LABEL_SOURCE, task.number)
    return of_command(engine, workflow, since)


def failed_tests(entries, output, failures_from, steps):
    """The ids of the tests that failed in the checks of a reference, every round of its journal: the `tests` of each result of
    a step of `steps` (the nodes that run the action `checks`: the task's, flaky and base ones), and the ids `failures_from` finds in the whole output of
    each command run those steps started (`output(handle)`: the text, or None). Each id once, in the order found."""
    found = []
    for entry in entries:
        if entry.get("step") in steps and isinstance(entry.get("data"), dict) and isinstance(entry["data"].get("tests"), dict):
            found += [test for kind in ("task", "flaky", "base") for test in entry["data"]["tests"].get(kind, [])]
        elif entry.get("started") in steps and entry.get("handle"):
            found += checks.failed_ids(output(entry["handle"]) or "", failures_from)
    return list(dict.fromkeys(found))


def restated_by(engine, finding, seen_at, failed):
    """The failed test (one of `failed`) that `finding` restates, or None: its place is read from its file as the role saw it, at `seen_at`."""
    path, line = line_of(finding)
    text = text_at(engine, seen_at, path) if seen_at is not None else None
    return intake.restates(path, text, line, finding.seen, finding.why, list(failed), patterns_for(engine, path),
                           engine.loaded.repository_value(engine.repository, "checks.test_place_from"))


def not_entered(item, because):
    """The `NotEntered` of a `noticed` item: a mapping says its fields, any other item is its text as `seen`."""
    if not isinstance(item, dict):
        return NotEntered("", _line(item), "", NOT_AN_ITEM)
    return NotEntered(*(_line(item.get(key, "")) for key in ("location", "seen", "why")), because)


def enter_all(engine, items, task=None, seen_at=None, failed=(), workflow=None):
    """`(new, not_entered, restated)` of the findings a role's result carries: each item that is a mapping with a `location` is entered as the command enters it
    (once: a retry finds its journal there). `new` are the refs made now; `not_entered` are the `NotEntered` of every item that was not: no `location` or a wrong
    one, a field empty, an item that is no mapping, no workflow for findings; `restated` is `[(location, test id)]` of the
    items that restate a test of `failed`, the tests that failed in the checks of the role's reference: they are not entered. `seen_at` is the revision the
    role saw its files at, `workflow` the one the role ran in (its target gives the place its digest)."""
    new, refused, restated = [], [], []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            refused.append(not_entered(item, NOT_AN_ITEM))
            continue
        if "location" not in item:
            refused.append(not_entered(item, NO_LOCATION))
            continue
        try:
            found = make(item["location"], item.get("seen", ""), item.get("why", ""))
            test = restated_by(engine, found, seen_at, failed) if failed else None
            if test is not None:
                restated.append((found.location, test))
                continue
            ref, entered = enter(engine, found, task=task, seen_at=seen_at, workflow=workflow)
        except ValueError as error:
            refused.append(not_entered(item, str(error)))
            continue
        if entered:
            new.append(ref)
    return new, refused, restated


def record_not_entered(engine, found, role, reference):
    """Journal 0 of the repository records each of `found` (`NotEntered`) as not looked into, under its step lock; with `findings.not_looked_into = "notice"`
    and no open notice `NOT_LOOKED_INTO`, the notice is opened first. A record that is there already (after the open notice, else anywhere) is not written again."""
    from . import inbox         # the inbox imports run, which imports this module
    journal = Journal(engine.repository, NOTICES, engine.state)
    with inbox.step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        entries = journal.read()
        notice = engine.loaded.repository_value(engine.repository, "findings.not_looked_into") == "notice"
        opened = inbox.open_ask_index(entries, NOT_LOOKED_INTO) if notice else None
        if notice and opened is None:
            opened = len(entries)
            journal.append({"asked": NOT_LOOKED_INTO, "token": NOT_LOOKED_INTO, "options": {}, "head": None, "source": "engine"})
            entries = journal.read()
        known = entries[opened + 1:] if opened is not None else entries
        for one in found:
            record = {"not_looked_into": {"location": one.location, "seen": one.seen, "why": one.why}, "because": one.because, "role": role,
                      "reference": reference, "source": "engine"}
            if not any({key: entry.get(key) for key in record} == record for entry in known):
                journal.append(record)


def notice_text(records, repository, lines):
    """The output of the notice: how many distinct findings (same location, seen and why) the `records` of journal 0 hold, and one line each, cut after `lines`."""
    distinct = {}
    for entry in records:
        found = entry["not_looked_into"]
        distinct.setdefault((found["location"], found["seen"], found["why"]), entry)
    count = len(distinct)
    head = f"{count} finding of {repository} was not looked into:" if count == 1 else f"{count} findings of {repository} were not looked into:"
    rows = [f"- {location} | {seen} | {why} — {entry['because']} ({entry['role']} of {entry['reference']})" for (location, seen, why), entry in distinct.items()]
    return "\n".join([head, *rows[:lines], *([f"… and {len(rows) - lines} more"] if len(rows) > lines else [])])
