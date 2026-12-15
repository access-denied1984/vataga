"""Fleet questions (C16): what the hub asks the owner, kept in `<state>/fleet/asks.json`, listed in the inbox as `fleet:<id>`.

One `lost` ask for each (lease id, episode); one `conflict` ask for each (reference, set of machines). An ask is never deleted:
closing it records the answer, so the same key is never asked twice.
"""
import hashlib
from datetime import datetime

from . import store

FILE = "asks.json"
PREFIX = "fleet"
VERSION = 1


def _rows(root):
    return store.read(root, FILE, {"asks": []})["asks"]


def key_of(kind, reference, machines, lease, episode):
    """The id of an ask: `<lease id or reference sha1[:12]>.<episode as epoch seconds>`; a conflict's machines tell its asks apart."""
    base = lease["id"] if kind == "lost" and lease and lease.get("id") else hashlib.sha1(reference.encode()).hexdigest()[:12]
    if kind == "conflict":
        base += "-" + hashlib.sha1(",".join(sorted(machines)).encode()).hexdigest()[:8]
    return f"{base}.{int(datetime.fromisoformat(episode).timestamp())}"


def ensure(state, kind, reference, machines, lease, episode, options) -> str:
    """The id of the ask of this key, recorded now when there is none (an answered one counts: it is not asked again)."""
    id = key_of(kind, reference, machines, lease, episode)
    with store.locked(state) as root:
        rows = _rows(root)
        if kind == "conflict":      # one for each (reference, set of machines), whenever the conflict was noted
            same = next((row for row in rows if row["kind"] == kind and row["reference"] == reference
                         and sorted(row["machines"]) == sorted(machines)), None)
            id = id if same is None else same["id"]
        if all(row["id"] != id for row in rows):
            rows.append({"id": id, "kind": kind, "reference": reference, "machines": list(machines), "lease": lease,
                         "episode": episode, "options": dict(options), "answer": None})
            store.write(root, FILE, {"version": VERSION, "asks": rows})
    return id


def _all(state):
    """Every ask, read without the lock and creating nothing (a machine that is no hub has no file)."""
    return _rows(store.folder(state))


def answered(state, kind) -> list[dict]:
    return [row for row in _all(state) if row["kind"] == kind and row["answer"] is not None]


def open(state) -> list[dict]:
    return [row for row in _all(state) if row["answer"] is None]


def close(state, id, option) -> bool:
    """Record `option` as the answer of the open ask `id`; False when there is none."""
    with store.locked(state) as root:
        rows = _rows(root)
        row = next((one for one in rows if one["id"] == id and one["answer"] is None), None)
        if row is None:
            return False
        row["answer"] = {"option": option, "at": store.now_text()}
        store.write(root, FILE, {"version": VERSION, "asks": rows})
        return True


def answer(daemon, qid, option, text=None):
    """`inbox.ANSWERERS["fleet"]`: the owner's answer to `fleet:<id>`; it is recorded, and the daemon looks at its inbox again."""
    from .. import inbox        # the inbox imports this module
    from ..journal import state_root
    state = daemon.state if daemon.state is not None else state_root()
    id = qid.partition(":")[2]
    row = next((one for one in _all(state) if one["id"] == id), None)
    if row is None:
        raise inbox.AnswerError(f"{qid!r} is not a question")
    if row["answer"] is None and option not in row["options"]:
        raise inbox.BadOption(f"{option!r} is not an option of the question (options: {', '.join(row['options'])})", list(row["options"]))
    if not close(state, id, option):
        raise inbox.AnswerError("already answered")
    daemon.inbox_changed = True
