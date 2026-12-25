"""The plan of steps a task body carries.

The section `## Steps` of a body is an ordered list; each item is one step: its goal (the item's first line) and the label lines
`Files:`, `Green:` (pytest ids, at least one) and, optionally, `Size:`. No I/O here.
"""
import hashlib
import re
from dataclasses import dataclass

SIZES = ("s", "m", "l")
LABELS = ("Files", "Green", "Size")

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t#]*$")
_ITEM = re.compile(r"^\s{0,3}\d+[.)](?:\s+(.*))?$")
_LABEL = re.compile(r"^\s*([A-Z][A-Za-z]*):\s*(.*)$")
_COMMA = re.compile(r",\s*(?![^\[]*\])")        # a comma outside the brackets of a test id's parameters


@dataclass(frozen=True)
class Step:
    number: int                 # 1-based, as listed
    goal: str                   # the item's first line
    files: tuple[str, ...]      # `Files:` paths, may be empty
    green: tuple[str, ...]      # `Green:` pytest ids, at least one
    size: str | None            # `Size:`, one of SIZES


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]     # at least one
    key: str                    # sha256 of the section's text, first 12 hex digits


def _section(lines):
    """`(start, end)` of the lines of the `## Steps` section (its heading up to the next heading of level 1 or 2); None without one."""
    start, fence = None, False
    for index, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        found = None if fence else _HEADING.match(line)
        if not found:
            continue
        if start is None:
            if len(found[1]) == 2 and found[2].strip().lower() == "steps":
                start = index
        elif len(found[1]) <= 2:
            return start, index
    return None if start is None else (start, len(lines))


def _values(text):
    return tuple(one.strip().strip("`").strip() for one in _COMMA.split(text) if one.strip().strip("`").strip())


def _step(number, first, rest):
    """`(Step | None, problem | None)` of one item: its first line and the lines after it."""
    goal, found, problem = first.strip(), {"Files": [], "Green": [], "Size": []}, None
    for line in rest:
        label = _LABEL.match(line)
        if not label:
            continue
        if label[1] not in LABELS:
            problem = problem or f"step {number}: the line label {label[1]!r} is none of {', '.join(LABELS)}"
        else:
            found[label[1]].append(label[2])
    if not goal:
        problem = problem or f"step {number}: it has no goal"
    green = tuple(one for text in found["Green"] for one in _values(text))
    if not green:
        problem = problem or f"step {number}: it has no test (a `Green:` line with a pytest id)"
    sizes = [text.strip().lower() for text in found["Size"] if text.strip()]
    if len(sizes) > 1 or (sizes and sizes[0] not in SIZES) or (found["Size"] and not sizes):
        problem = problem or f"step {number}: `Size:` is one of {', '.join(SIZES)}"
    if problem:
        return None, problem
    return Step(number, goal, tuple(one for text in found["Files"] for one in _values(text)), green, sizes[0] if sizes else None), None


def _items(section):
    """`(first line, the lines after it)` of each item of the lines of a section."""
    items, fence = [], False
    for line in section:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        found = None if fence else _ITEM.match(line)
        if found:
            items.append((found[1] or "", []))
        elif items:
            items[-1][1].append(line)
    return items


def listed_steps(body: str) -> int:
    """How many steps the `## Steps` section lists, whether or not each can be read; 0 without one."""
    lines = (body or "").splitlines()
    span = _section(lines)
    return 0 if span is None else len(_items(lines[span[0] + 1:span[1]]))


def plan_of(body: str) -> tuple[Plan | None, tuple[str, ...]]:
    """`(None, ())` without a `## Steps` section; `(None, problems)` when an item has no goal, no `Green:`, a `Size:` not in SIZES, or a label line
    other than Files, Green, Size (or the section lists no item); else `(plan, ())`."""
    lines = (body or "").splitlines()
    span = _section(lines)
    if span is None:
        return None, ()
    items = _items(lines[span[0] + 1:span[1]])
    if not items:
        return None, ("the section lists no step",)
    steps, problems = [], []
    for number, (first, rest) in enumerate(items, 1):
        step, problem = _step(number, first, rest)
        if problem:
            problems.append(problem)
        else:
            steps.append(step)
    if problems:
        return None, tuple(problems)
    key = hashlib.sha256("\n".join(lines[span[0]:span[1]]).strip().encode("utf-8")).hexdigest()[:12]
    return Plan(tuple(steps), key), ()


def without_steps(body: str) -> str:
    """The body without its `## Steps` section."""
    lines = (body or "").splitlines(keepends=True)
    span = _section(lines)
    if span is None:
        return body
    return "".join(lines[:span[0]] + lines[span[1]:])


def size_of(step: Step | None, labels: tuple[str, ...], size_labels: dict[str, str]) -> str:
    """The step's size, else the key whose label the task has (`cards.size_labels` read backwards), else ""."""
    if step is not None and step.size:
        return step.size
    return next(iter(_labelled(labels, size_labels)), "")


def size_label(labels: tuple[str, ...], size_labels: dict[str, str]) -> str:
    """The size the task's labels say: the key of its one size label; "" with none, and with more than one."""
    found = _labelled(labels, size_labels)
    return found[0] if len(found) == 1 else ""


def _labelled(labels, size_labels):
    """The keys of `size_labels` whose label the task has."""
    return [key for key, label in size_labels.items() if label in labels]
