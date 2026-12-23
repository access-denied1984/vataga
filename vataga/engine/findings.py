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
A finding on the `location` of a finding not ended yet, or of one that ended with an open task filed, is not entered: no journal is made, so no role
runs; the covering journal gets one `covered` line (once per finding and day).
"""
import hashlib
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import asdict, dataclass

from ..findings import application as intake
from ..ports.tracker import TrackerError
from . import checks, refs, rounds
from .journal import Journal

UNVERIFIED = "unverified"
WORKS_ON = "finding"
SOURCE = "command"
FILE_SOURCE = "file"
LABEL_SOURCE = "tracker label"
ITEM = re.compile(r"\s*[-*+]\s+(.*\S)\s*")      # an item of a Markdown list
LOCATION = re.compile(r"[^:\s][^:]*:[1-9][0-9]*(-[1-9][0-9]*)?")      # file:line, or file:first-last
_LABELS = (("Location", "location"), ("Seen", "seen"), ("Why it looks wrong", "why"), ("Status", "status"))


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


def covering(engine, workflow, ref, finding):
    """`(journal, tasks)` of the finding of this repository on the same `location` that already covers `finding`, or None: one not ended yet (it is
    being worked on), or one that ended with an open task filed or named. The finding's own journal is no cover."""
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
        entries = journal.listed()
        try:
            if record_of(entries).location != finding.location:
                continue
        except (ValueError, TypeError):
            continue
        tasks = tasks_of(entries)
        if not any("ended" in entry for entry in entries):
            return journal, tasks
        for number in tasks:
            try:
                if engine.tracker.task(number).state == "open":
                    return journal, tasks
            except TrackerError:
                continue
    return None


def link_if_covered(engine, workflow, ref, finding):
    """True when `finding` is on the location of an open task or an open finding: no journal is made for it (no role runs) and one line in the
    covering journal says so, at most once per covering journal and day."""
    found = covering(engine, workflow, ref, finding)
    if found is None:
        return False
    journal, tasks = found
    today = datetime.now(timezone.utc).date().isoformat()
    if not any("covered" in entry and str(entry.get("at", "")).startswith(today) for entry in journal.listed()):
        journal.append({"covered": ref.name(), "marker": marker(finding), "location": finding.location, "tasks": tasks, "source": "engine"})
    return True


def reentered(engine, ref, journal, finding, source, issue, task):
    """True when the finding of `journal` was entered once more: its last round ended and the owner did not stop it, so a `restart` and a new
    record follow (the next step begins a round of the workflow again; the record count is the version the daemon wakes on)."""
    from . import run       # it imports this module
    entries = journal.read()
    last = rounds.last_ended(entries)
    if last < 0 or "ended" not in entries[last] or rounds.stopped_round(entries, run.workflow_of(engine, ref).on_end()):
        return False
    journal.append({"restart": True, "source": "engine"})
    journal.append({"finding": asdict(finding), "marker": marker(finding), "source": source, **({"issue": issue} if issue is not None else {}),
                    **({"task": task} if task is not None else {})})
    return True


def enter(engine, finding, source=SOURCE, issue=None, task=None, again=False):
    """`(Ref, entered)`: the finding's journal, made now (`entered`) or there already. The record is written once, under the journal's lock;
    `issue` is the number of the tracker issue it came from, `task` the task whose role's result held it (no part of the marker: the same finding
    seen from two tasks is one, and keeps the first). With `again` a journal whose last round ended, and was not stopped by the owner, gets a
    `restart` and the record once more (`entered`): the finding is looked into again."""
    loaded, repository = engine.loaded, engine.repository
    name = workflow_of(loaded, repository, source)
    prefix = loaded.workflow_value(repository, name, "prefix") or ""
    ref = refs.of_name(loaded, repository, f"{prefix}{marker(finding)}")
    if ref.workflow != name:
        raise ValueError(f"the reference {ref.text()} belongs to {ref.workflow}, not to {name}: give the workflows distinct prefixes")
    if Journal(repository, ref.name(), engine.state).listed() == [] and link_if_covered(engine, name, ref, finding):
        return ref, False
    journal = Journal(repository, ref.name(), engine.state, first={"workflow": name, "source": "engine"})
    if again and journal.listed() != []:
        return ref, reentered(engine, ref, journal, finding, source, issue, task)
    entered = journal.append({"finding": asdict(finding), "marker": marker(finding), "source": source, **({"issue": issue} if issue is not None else {}),
                              **({"task": task} if task is not None else {})}, only_new=True)
    return ref, entered is not None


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
        if ref.workflow == workflow:
            found.append((ref, str(sum("finding" in entry for entry in Journal(repository, name, engine.state).listed()))))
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
    """The ids of the tests that failed in the checks of a reference (docs/adr/0014, decision 1), every round of its journal: the `tests` of each result of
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
    path, line = finding.location.rsplit(":", 1)
    text = None
    if seen_at is not None:
        try:
            text = engine.git.text_at(seen_at, path)
        except (subprocess.CalledProcessError, OSError, ValueError):
            text = None
    return intake.restates(path, text, int(re.match(r"[0-9]+", line).group()), finding.seen, finding.why, list(failed), [],
                           engine.loaded.repository_value(engine.repository, "checks.test_place_from"))


def enter_all(engine, items, task=None, seen_at=None, failed=(), workflow=None):
    """`(new, problems, restated)` of the findings a role's result carries: each item that is a mapping with a `location` is entered as the command enters it
    (once: a retry finds its journal there); other items (a reviewer's plain lines, a QA finding with a title and a body) are not findings of this kind.
    `new` are the refs made now; `problems` say what was refused (a field missing, no workflow for findings); `restated` is `[(location, test id)]` of the
    items that restate a test of `failed`, the tests that failed in the checks of the role's reference: they are not entered."""
    new, problems, restated = [], [], []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or "location" not in item:
            continue
        try:
            found = make(item["location"], item.get("seen", ""), item.get("why", ""))
            test = restated_by(engine, found, seen_at, failed) if failed else None
            if test is not None:
                restated.append((found.location, test))
                continue
            ref, entered = enter(engine, found, task=task)
        except ValueError as error:
            problems.append(str(error))
            continue
        if entered:
            new.append(ref)
    return new, problems, restated
