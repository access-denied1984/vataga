"""When the notice of a journal that cannot be read is opened and when it is closed, over the entries of the journal that holds the notices."""

UNREADABLE = "journal:"       # the token of the notice: `journal:<journal>`
READABLE = "readable"         # the result that closes it: the file can be read again


def notice_changes(entries, unreadable):
    """`(tokens to open, asks to close)` when the journals named `unreadable` cannot be read: a task is told once while that lasts, also when
    the owner has seen the notice, and its notice is closed when the file can be read again."""
    wanted = [f"{UNREADABLE}{name}" for name in unreadable]
    told = {}       # token -> its ask, while the file has not been read since
    for entry in entries:
        token = str(entry.get("token") or "")
        if not token.startswith(UNREADABLE):
            continue
        if "asked" in entry:
            told[token] = entry
        elif entry.get("result") == READABLE:
            told.pop(token, None)
    return [token for token in wanted if token not in told], [ask for token, ask in told.items() if token not in wanted]
