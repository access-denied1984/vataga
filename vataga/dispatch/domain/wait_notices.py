"""When the notice of a task held at a wait that says why is opened and when it is closed, over the entries of the journal that holds the notices."""

WAIT = "wait:"                # the token of the notice: `wait:<name of the reference>`
SEEN_BY_OWNER = "seen"        # the result that puts it away until the reasons change
ENDED = "resolved"            # the result that closes it: the task left the wait, or holds for other reasons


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
