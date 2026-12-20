"""Fleet questions (C16): what the hub asks the owner, kept in `<state>/fleet/asks.json`, listed in the inbox as `fleet:<id>`.

One `lost` ask for each (lease id, episode); one `conflict` ask for each (reference, set of machines). An ask is never deleted:
closing it records the answer, so the same key is never asked twice.
"""
import hashlib
from dataclasses import replace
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


def ensure(state, kind, reference, machines, lease, episode, options, ahead=0) -> str:
    """The id of the ask of this key, recorded now when there is none (an answered one counts: it is not asked again).
    `ahead` is the commits ahead the old machine last reported, kept for a `move` answer (C15)."""
    id = key_of(kind, reference, machines, lease, episode)
    with store.locked(state) as root:
        rows = _rows(root)
        if kind == "conflict":      # one for each (reference, set of machines), whenever the conflict was noted
            same = next((row for row in rows if row["kind"] == kind and row["reference"] == reference
                         and sorted(row["machines"]) == sorted(machines)), None)
            id = id if same is None else same["id"]
        if all(row["id"] != id for row in rows):
            rows.append({"id": id, "kind": kind, "reference": reference, "machines": list(machines), "lease": lease,
                         "episode": episode, "options": dict(options), "ahead": ahead, "answer": None})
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
    """`inbox.ANSWERERS["fleet"]`: the owner's answer to `fleet:<id>`; it is recorded, and the daemon looks at its inbox again.
    An answer to a `lost` ask acts only while the lease the ask names is the current lease of its reference (else `stale`):
    `wait` closes it, `move:<m>` is the C15 move with the count ahead the ask kept, `stop` marks the lease `releasing` and queues
    `release` for the machine (taken first when it returns). An action that is refused leaves the ask open."""
    from .. import inbox        # the inbox imports this module
    from ..journal import state_root
    state = daemon.state if daemon.state is not None else state_root()
    id = qid.partition(":")[2]
    row = next((one for one in _all(state) if one["id"] == id), None)
    if row is None:
        raise inbox.AnswerError(f"{qid!r} is not a question")
    if row["answer"] is not None:
        raise inbox.AnswerError("already answered")
    if option not in row["options"]:
        raise inbox.BadOption(f"{option!r} is not an option of the question (options: {', '.join(row['options'])})", list(row["options"]))
    if row["kind"] == "lost":
        _act(daemon, state, row, option)
    close(state, id, option)        # False when the change the action made closed it already (`gone`)
    daemon.inbox_changed = True


def _act(daemon, state, row, option):
    from .. import inbox, refs
    from . import claims, hub
    reference, named = row["reference"], row["lease"]

    def current():
        lease = store.leases(state).get(reference)
        if lease is None or lease.id != named["id"]:
            raise inbox.AnswerError("stale")
        return lease

    if option == "wait":
        current()
    elif option == "stop":
        with claims.admission(state):
            lease = current()
            if lease.releasing is None:
                store.set_lease(state, replace(lease, releasing=store.now_text()))
                store.enqueue(state, lease.machine, "release", {"reference": reference})
    elif option.startswith("move:"):
        current()
        if not isinstance(daemon.fleet, hub.Hub):
            raise inbox.AnswerError("this machine is not a hub")
        try:
            ref = refs.parse(daemon.loaded, reference)
        except ValueError as error:
            raise inbox.AnswerError(str(error)) from error
        engine = daemon.engine(ref.repository)
        if engine is None:
            raise inbox.AnswerError(f"no repository {ref.repository}")
        status, body = daemon.fleet.move(daemon, engine, ref, option[len("move:"):], row.get("ahead", 0))
        if status != 200:
            raise inbox.AnswerError(body.get("error") or f"the task is not moved ({status})")
