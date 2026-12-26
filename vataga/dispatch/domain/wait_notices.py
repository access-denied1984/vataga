"""The notice of a task held at a wait that says why: which waits it tells, what it says, and when it is opened and closed over the entries of
the journal that holds the notices."""

WAIT = "wait:"                # the token of the notice: `wait:<name of the reference>`
SEEN_BY_OWNER = "seen"        # the result that puts it away until the reasons change
ENDED = "resolved"            # the result that closes it: the task left the wait, or holds for other reasons


def standing_waits(tasks):
    """`{token: (mark, asked, reason)}` of the tasks held now at waits told in the inbox. `tasks`: `(reference, name, waits)`, `waits` the
    `(index, waiting entry)` of each wait in force; an entry with `inbox` is told. The mark is the indexes of those entries in the journal, so
    it is new whenever the reasons of one change."""
    standing = {}
    for reference, name, waits in tasks:
        told = sorted((wait for wait in waits if wait[1].get("inbox")), key=lambda wait: wait[0])
        if told:
            standing[f"{WAIT}{name}"] = ([index for index, _ in told], f"{reference} waits: {', '.join(entry['waiting'] for _, entry in told)}",
                                         "; ".join(entry["reason"] for _, entry in told))
    return standing


def unread_tokens(names):
    """The tokens of the tasks that cannot be read now, by the names of their references."""
    return {f"{WAIT}{name}" for name in names}


def wait_notice_changes(entries, standing, unknown=()):
    """`(tokens to open, asks to close)`. `standing`: `{token: mark}` of the tasks held now, the mark new whenever the reasons change;
    `unknown`: the tokens whose task cannot be read now, so that their notices stay as they are."""
    told, seen = {}, {}       # token -> its open ask; token -> the mark of the ask the owner has seen
    for entry in entries:
        token = str(entry.get("token") or "")
        if not token.startswith(WAIT):
            continue
        if "asked" in entry:
            told[token] = entry
            seen.pop(token, None)
        elif "step" in entry and (ask := told.pop(token, None)) is not None and entry.get("result") == SEEN_BY_OWNER:
            seen[token] = ask["waits"]
    closed = [ask for token, ask in told.items() if token not in unknown and standing.get(token) != ask["waits"]]
    opened = [token for token, mark in standing.items()
              if seen.get(token) != mark and (token not in told or told[token]["waits"] != mark)]
    return opened, closed
