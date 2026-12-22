"""The result check `cards`: a role that cuts a card into parts (or refuses to) and reports the parts (the registry entry in `..checks`).

There is nothing to choose before the role starts, so `select` gives an empty selection: the start journals a `check` and `problems` reads the answer.
"""
NAME = "cards"
NONE = "no cards"                # never returned by `select`: the role is always started
INVALID = "invalid result"       # the answer does not keep to the shape of the parts
SETTINGS = {}
TEMPLATES = {}
CUTTING = ("split", "remainder")


def select(ctx, role, folder):
    """`{"sizes": [keys of cards.size_labels], "task": number}`: what a part's `size` is checked against and the task being cut (a part's `after`
    never names it); each key is left out without its source (a settings view, a task)."""
    loaded = getattr(ctx, "loaded", None)
    number = getattr(getattr(ctx, "task", None), "number", None)
    return ({"sizes": sorted(loaded.repository_value(ctx.engine.repository, "cards.size_labels") or {})} if loaded is not None else {}) | \
           ({"task": number} if isinstance(number, int) else {})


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
    found = [f"part {i}: after is a list of task numbers, the open cards it waits for" for i, one in enumerate(parts)
             if "after" in one and not (isinstance(one["after"], list) and all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in one["after"]))]
    own = record.get("task") if isinstance(record, dict) else None
    found += [f"part {i}: after names #{own}, the task being split" for i, one in enumerate(parts) if own is not None and own in (one.get("after") or ())] if not found else []
    if verdict == "remainder":
        return [f"part {i}: a remainder's part has no needs" for i, one in enumerate(parts) if "needs" in one] + \
               [f"part {i}: a remainder's part has no after" for i, one in enumerate(parts) if "after" in one] + found
    return found or _needs(parts)
