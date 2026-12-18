"""The result check `cards`: a role that cuts a card into parts (or refuses to) and reports the parts (the registry entry in `..checks`).

There is nothing to choose before the role starts: `select` reads what `problems` checks the answer against (the size keys, the open tasks of the
split task's epic the role was shown, and the open tasks that wait for the split task); the start journals it as the `check`.
"""
import re

from ..inputs import InputUnavailable
from ..ports import TrackerError
NAME = "cards"
NONE = "no cards"                # never returned by `select`: the role is always started
INVALID = "invalid result"       # the answer does not keep to the shape of the parts
SETTINGS = {}
TEMPLATES = {}
CUTTING = ("split", "remainder")


def waiting_for(tracker, number):
    """The open tasks that wait for task `number`, directly or through other open tasks (`blocking` followed from it over the open tasks)."""
    found, queue = [], [number]
    while queue:
        for one in tracker.blocking(queue.pop()):
            if one != number and one not in found:
                found.append(one)
                queue.append(one)
    return sorted(found)


def select(ctx, role, folder):
    """`{"sizes": [keys of cards.size_labels], "shown": [...], "blocks": [...]}`: what a part's `size` is checked against; `shown` the numbers of the open
    tasks of the split task's epic (`open_cards` lists them, without the split task) and `blocks` the open tasks that wait for the split task, directly
    or through other open tasks. Each is left out without a settings view or a tracker."""
    selection = {}
    loaded = getattr(ctx, "loaded", None)
    if loaded is not None:
        selection["sizes"] = sorted(loaded.repository_value(ctx.engine.repository, "cards.size_labels") or {})
    tracker = getattr(ctx, "tracker", None)
    number = ctx.facts.task.number if tracker is not None and getattr(ctx.facts, "task", None) else None
    if number is not None:
        try:
            epic = tracker.epic_of(number)
            selection["shown"] = sorted(t.number for t in tracker.epic_members(epic) if t.state == "open" and t.number != number) if epic else []
            selection["blocks"] = waiting_for(tracker, number)
        except TrackerError as error:
            raise InputUnavailable(str(error)) from None
    return selection


def shown_from_input(selection, blocks, number):
    """Record task numbers in the open_cards block supplied to the role."""
    match = re.search(r"(?:^|\n)## open_cards\n(.*?)(?=\n## [^\n]+\n|\Z)", blocks, re.DOTALL)
    selection["shown"] = sorted({int(n) for n in re.findall(r"(?m)^#(\d+) ", match.group(1)) if int(n) != number}) if match else []


def refusal(ctx, selection):
    return []


def prompt(ctx, selection, last_checks, tail_lines):
    return ""


def record(selection, mask):
    return dict(selection)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _needs(parts):
    """What is wrong with the `needs` of the parts: not integers, out of the list, itself, a cycle."""
    found, graph = [], {}
    for i, one in enumerate(parts):
        needs = one.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in needs):
            found.append(f"part {i}: needs is a list of integers, the 0-based indices of the parts it waits for")
            continue
        bad = [n for n in needs if not 0 <= n < len(parts) or n == i]
        if bad:
            found.append(f"part {i}: needs {bad} name no other part of the list")
            continue
        graph[i] = needs
    if not found:
        state = {}

        def cyclic(node):
            if state.get(node) == 1:
                return True
            if state.get(node) == 2:
                return False
            state[node] = 1
            if any(cyclic(n) for n in graph[node]):
                return True
            state[node] = 2
            return False

        if any(cyclic(i) for i in graph):
            found.append("needs of the parts make a cycle")
    return found


def _after(parts, record):
    """What is wrong with the `after` of the parts: not integers, a task the role was not shown, one that waits for the parts, a repeated one."""
    found = []
    shown, blocks = set(record.get("shown", ())), set(record.get("blocks", ()))
    for i, one in enumerate(parts):
        after = one.get("after", [])
        if not isinstance(after, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in after):
            found.append(f"part {i}: after is a list of integers, the numbers of the open tasks it waits for")
            continue
        found += [f"part {i}: #{n} is not an open task you were shown" for n in after if n not in shown]
        found += [f"part {i}: #{n} waits for the parts" for n in after if n in shown and n in blocks]
        found += [f"part {i}: #{n} is named twice in after" for n in sorted({n for n in after if after.count(n) > 1})]
    return found


def problems(verdict, data, record):
    """What makes `data` of a role that answered `verdict` invalid; [] when valid."""
    data = data if isinstance(data, dict) else {}
    if verdict == "refuse":
        return [] if _text(data.get("reason")) else ["refuse: data.reason is the reason, a text that is not empty"]
    if verdict not in CUTTING:
        return []
    parts = data.get("tasks")
    if not isinstance(parts, list):
        return [f"{verdict}: data.tasks is the list of the parts"]
    least = 2 if verdict == "split" else 1
    found = [f"{verdict}: data.tasks holds at least {least} part{'s' if least > 1 else ''}"] if len(parts) < least else []
    for i, one in enumerate(parts):
        if not isinstance(one, dict):
            found.append(f"part {i}: an object with title, body and result")
        else:
            found += [f"part {i}: {key} is a text that is not empty" for key in ("title", "body", "result") if not _text(one.get(key))]
    if found:
        return found
    sizes = record.get("sizes") if isinstance(record, dict) else None
    if verdict == "split" and sizes is not None:
        found += [f"part {i}: size is one of {', '.join(sizes)}" for i, one in enumerate(parts) if "size" in one and one["size"] not in sizes]
        if found:
            return found
    if verdict == "remainder":
        return [f"part {i}: a remainder's part has no {key}" for i, one in enumerate(parts) for key in ("needs", "after") if key in one]
    return _needs(parts) or _after(parts, record if isinstance(record, dict) else {})
