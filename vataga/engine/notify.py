"""Telling the owner that a question waits: what is due, when, and what was already sent (C3).

No second store of workflow state: a question is the open `asked` entry of a journal. This module keeps only what was
*sent*, in `<state>/telegram/sent.jsonl`: one line per fact, `{qid, short, state: sending}` before a send,
`{qid, short, state: sent, chat, message}` after each owner's message, `{qid, state: closed}` when answered. A digest's
`sending` line also holds `notices`, the qids it was made of. Delivery is at least once: a `sending` without `sent` is sent
again on start.
"""
import fcntl
import hashlib
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .journal import state_root
from .ports import NotifyError

NOTIFIERS = {}          # via -> a function `(loaded, log) -> Notify`; the adapters register themselves (adapters/notify_*.py)
ALL, GAVE_UP = "all", "gave up"
PROVIDERS = "providers"  # the `kind` of a line of sent.jsonl that records the provider list a `/providers` message was sent with
KEYS = "keys"           # the `kind` of a line of sent.jsonl that records a keyboard generation
SHORTS = (10, 16, 40)   # hex digits of a short, tried in turn
FILED = "filed"         # the notice of the tasks filed for a finding: it closes when it was sent
DIGEST = "digest"       # the step of a digest, and the prefix of its qid: no question of a journal
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DIGEST_TIME = re.compile(rf"(?:({'|'.join(WEEKDAYS)}) )?([01]\d|2[0-3]):([0-5]\d)")
DIGEST_LINE = 200       # the most characters of one notice in a digest
DIGEST_ROOM = 3500      # the most characters of the lines of one digest message; more notices go into a further one


def status(loaded):
    """`"ok"`, or `not set up (<key>)` naming the first setting missing; nothing is sent while it is not `ok`."""
    via = loaded.value("telegram.via")
    if via == "none":
        return "not set up (telegram.via)"
    if via == "bot" and not loaded.value("telegram.token_file"):
        return "not set up (telegram.token_file)"
    if not loaded.value("telegram.owners"):
        return "not set up (telegram.owners)"
    if not loaded.value("web.api_url"):
        return "not set up (web.api_url)"
    return "ok"


def ready(loaded):
    """Whether the daemon goes through the notifications at all: `none` does (its adapter only logs), the others need `status` ok."""
    return loaded.value("telegram.via") == "none" or status(loaded) == "ok"


def connect(loaded, log=print, **wiring):
    """The adapter of `telegram.via`; `wiring` (what the daemon hands an adapter that takes taps: `answer`) goes to it."""
    from .adapters import notify_hermes, notify_none, telegram_bot     # noqa: F401  each adapter registers itself in NOTIFIERS
    via = loaded.value("telegram.via")
    if via.startswith("process:"):      # an adapter program (bridge.py): `[adapters.<name>]`
        from . import bridge
        try:
            return bridge.NotifyProxy(bridge.process_for(loaded, via.partition(":")[2], None), answer=wiring.get("answer"))
        except bridge.AdapterError as error:
            raise NotifyError(str(error)) from None
    if via not in NOTIFIERS:
        raise NotifyError(f"telegram.via = {via!r} has no adapter")
    return NOTIFIERS[via](loaded, log, **wiring)


def open_url(loaded, ref, qid, choice=None):
    """The link of the "Open" button: the page, and the API it reaches, the task, the question and the choice to show selected (a key of
    `ItemJson.choices`; the page sends nothing until the owner presses Send)."""
    return (loaded.value("web.page") + "#api=" + quote(loaded.value("web.api_url"), safe="")
            + (f"&ref={quote(ref, safe='')}" if ref else "") + (f"&qid={quote(qid, safe='')}" if qid else "")
            + (f"&choice={quote(choice, safe=':')}" if choice else ""))


def choices_of(item):
    """The choices of an `ItemJson`: its `choices`, or (an item of an adapter that predates them) its `options` as engine choices."""
    return item.get("choices") or [{"key": f"e:{option}", "label": option, "recommended": False} for option in item.get("options", [])]


def recommended_key(item):
    return next((one["key"] for one in choices_of(item) if one.get("recommended")), None)


def wanted(loaded, item):
    """Whether `telegram.notify` lists this question: `all`, its step's name, or `gave up`. It filters no problem of a service."""
    if item["qid"].startswith("problem:"):
        return True
    listed = loaded.value("telegram.notify", [])
    step = item["step"]
    return ALL in listed or step.partition(": ")[0] in listed or (GAVE_UP in listed and step.endswith(f": {GAVE_UP}"))


def quiet(loaded, now):
    from .daemon import in_window       # the daemon imports this module
    return in_window(now, loaded.value("telegram.quiet_hours", []))


def due(loaded, items, sent, now):
    """The questions to send now: listed in `telegram.notify`, not sent before (`sent`: every qid in `sent.jsonl`), and none
    while `now` is inside a quiet window (they stay due and go out when it ends)."""
    if quiet(loaded, now):
        return []
    return [item for item in items if item["qid"] not in sent and wanted(loaded, item)]


def local(moment):
    """`moment` as naive local time, the clock the times of the settings are read by."""
    return moment.astimezone().replace(tzinfo=None)


def last_digest(times, now):
    """The latest of the `times` of `telegram.digest_at` that is not after `now`, as naive local time; None with no times."""
    now, found = local(now), []
    for text in times:
        weekday, hour, minute = DIGEST_TIME.fullmatch(text).groups()
        for back in range(8):
            moment = (now - timedelta(days=back)).replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
            if moment <= now and (weekday is None or WEEKDAYS[moment.weekday()] == weekday):
                found.append(moment)
                break
    return max(found, default=None)


def name_of(item):
    """The name of a notice (`filed`, `held`, ...): what its text starts with."""
    return item["step"].partition(": ")[0]


def is_filed(item):
    return item.get("kind") == "notice" and name_of(item) == FILED


def in_digest(loaded, item):
    """Whether `item` waits for the digest: a notice `telegram.digest` names. A question never does."""
    return item.get("kind") == "notice" and name_of(item) in loaded.value("telegram.digest", [])


def line_of(item):
    """The line of a notice in a digest."""
    return item["step"] if len(item["step"]) <= DIGEST_LINE else item["step"][:DIGEST_LINE - 1] + "\u2026"


def chunks(items):
    """`items` in runs whose lines fit one message."""
    found, size = [[]], 0
    for item in items:
        length = len(line_of(item)) + 1
        if found[-1] and size + length > DIGEST_ROOM:
            found.append([])
            size = 0
        found[-1].append(item)
        size += length
    return [one for one in found if one]


def digest_item(items, qid=None):
    """The message of a digest, in the shape of an `ItemJson` that offers nothing. Its qid is made of its notices; a retry passes the
    `qid` it was first sent with, so that the owners who got it are not sent it again."""
    if qid is None:
        qid = f"{DIGEST}:{hashlib.sha1(chr(10).join(item['qid'] for item in items).encode()).hexdigest()[:16]}"
    repositories = sorted({item["ref"].rpartition("#")[0] for item in items})
    return {"qid": qid, "kind": "notice", "choices": [], "ref": ", ".join(repositories),
            "branch": None, "title": "\n".join(["Digest", *(line_of(item) for item in items)]), "step": DIGEST, "options": [], "pr": None, "output": None,
            "head": None, "workflow": "", "id": "0", "number": None, "question": None, "recommended": None, "reason": None, "machine": "",
            "answer_text": False}


class Sent:
    """`<state>/telegram/sent.jsonl`: what was sent to whom, and the `short` of each question (the Telegram button's id)."""

    def __init__(self, state=None):
        self.path = (Path(state) if state is not None else state_root()) / "telegram" / "sent.jsonl"

    def records(self):
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            return []
        found = []
        for raw in text.split("\n"):
            try:
                line = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(line, dict) and "qid" in line:
                found.append(line)
        return found

    def lines(self):
        """The delivery lines (sending, sent, closed); the `keys` records of the keyboards are `generation`'s."""
        return [line for line in self.records() if line.get("kind") not in (KEYS, PROVIDERS)]

    def add_providers(self, chat, message, providers):
        """Record the list `[[machine, name]]` the `/providers` message `message` of `chat` was sent with (machine `""`: this one)."""
        self.add({"qid": f"{PROVIDERS}:{chat}:{message}", "kind": PROVIDERS, "chat": chat, "message": message, "providers": [list(one) for one in providers]})

    def providers_of(self, chat, message):
        """The list `[[machine, name]]` of that `/providers` message, or None when it is none."""
        return next((line["providers"] for line in reversed(self.records())
                     if line.get("kind") == PROVIDERS and line.get("chat") == chat and line.get("message") == message), None)

    def generation(self, short, g):
        """The choice keys of keyboard generation `g` of `short`, or None when there is none (never written)."""
        return next((line["keys"] for line in self.records() if line.get("kind") == KEYS and line.get("short") == short and line.get("g") == g), None)

    def next_generation(self, qid, short, keys):
        """Write the keys of the next keyboard generation of `short` (1 for the first) and return its number. Under the lock
        `<state>/telegram/sent.lock`: read the highest `g`, append, fsync, release, so two refreshes never get the same `g`."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_name("sent.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            g = 1 + max((line["g"] for line in self.records() if line.get("kind") == KEYS and line.get("short") == short), default=0)
            self.add({"kind": KEYS, "qid": qid, "short": short, "g": g, "keys": list(keys)})
        return g

    def add(self, line):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as handle:
            handle.write(json.dumps(line) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def known(self):
        """Every qid with a line, open or closed."""
        return {line["qid"] for line in self.lines()}

    def short_of(self, qid):
        return next((line["short"] for line in self.lines() if line["qid"] == qid and "short" in line), None)

    def mark_sending(self, qid, notices=None):
        """Record that `qid` is about to be sent (`notices`: the qids a digest is made of); its short (the same one when it was
        recorded before). A short is never reused: 10 hex of `sha1(qid)`, 16 when another qid (open or closed) has them, else all 40."""
        lines = self.lines()
        short = next((line["short"] for line in lines if line["qid"] == qid and "short" in line), None)
        if short is None:
            digest = hashlib.sha1(qid.encode()).hexdigest()
            taken = {line["short"] for line in lines if "short" in line}
            short = next((digest[:size] for size in SHORTS if digest[:size] not in taken), digest)
        self.add({"qid": qid, "short": short, "state": "sending", **({"notices": list(notices)} if notices else {})})
        return short

    def mark_sent(self, qid, sent):
        """`sent`: `[{chat, message}]`, one per owner; none (an adapter that sends nothing) still ends the `sending`."""
        short = self.short_of(qid)
        for one in sent or [{}]:
            self.add({"qid": qid, "short": short, "state": "sent", **one})

    def mark_closed(self, qid):
        self.add({"qid": qid, "short": self.short_of(qid), "state": "closed"})

    def mark_told(self, qid):
        """The owner was told of the notice `qid`: it is not sent again, and it has no message whose buttons would be removed."""
        self.add({"qid": qid, "state": "closed", "told": True})

    def told(self, qid):
        return any(line["qid"] == qid and line.get("told") for line in self.lines())

    def reached(self, qid):
        """Whether a message of `qid` went out to anybody."""
        return any(line["qid"] == qid and line["state"] == "sent" and "chat" in line for line in self.lines())

    def pending(self):
        """The qids whose last line is `sending`: the send did not finish, it is done again."""
        last = {}
        for line in self.lines():
            last[line["qid"]] = line["state"]
        return [qid for qid, state in last.items() if state == "sending"]

    def notices_of(self, qid):
        """The qids of the notices the digest `qid` was last sent with."""
        return next((line["notices"] for line in reversed(self.lines()) if line["qid"] == qid and "notices" in line), [])

    def of(self, qid):
        """`{qid, short, state, sent: [{chat, message}]}` of the last send of `qid`, or None."""
        found = None
        for line in self.lines():
            if line["qid"] != qid:
                continue
            if found is None or line["state"] == "sending":
                found = {"qid": qid, "short": line.get("short"), "state": line["state"], "sent": []}
            found["state"] = line["state"]
            if line["state"] == "sent" and "chat" in line:
                found["sent"].append({"chat": line["chat"], "message": line["message"]})
        return found

    def qid(self, short):
        return next((line["qid"] for line in self.lines() if line.get("short") == short), None)

    def open_sent(self):
        """The qids with messages out that were not closed: `{qid: [{chat, message}]}`."""
        found = {}
        for line in self.lines():
            if line["state"] == "closed":
                found.pop(line["qid"], None)
            elif line["state"] == "sent" and "chat" in line:
                found.setdefault(line["qid"], []).append({"chat": line["chat"], "message": line["message"]})
        return found


def deliver(loaded, notifier, sent, item):
    """Send one question: `sending` first, `sent` after; a refusal (`NotifyError`) leaves it `sending` and is raised."""
    sent.mark_sending(item["qid"])
    url = open_url(loaded, item["ref"], item["qid"], recommended_key(item)) if loaded.value("web.api_url") else ""
    sent.mark_sent(item["qid"], notifier.send(item, url))


def deliver_digest(loaded, notifier, sent, items, qid=None):
    """One digest message for the notices of `items`, under `qid` when it is a retry. Returns the notices somebody was told of;
    a refusal (`NotifyError`) leaves the digest `sending` and is raised."""
    message = digest_item(items, qid)
    qid = message["qid"]
    sent.mark_sending(qid, [item["qid"] for item in items])
    sent.mark_sent(qid, notifier.send(message, ""))
    reached = sent.reached(qid)
    sent.mark_closed(qid)           # a digest has no buttons: nothing is removed from it later
    for item in items:
        sent.mark_told(item["qid"]) if reached else sent.mark_sent(item["qid"], [])
    return items if reached else []


def deliver_filed(loaded, notifier, sent, item):
    """The notice `filed` sent by itself: no buttons, since it closes now. Whether somebody was told."""
    sent.mark_sending(item["qid"])
    sent.mark_sent(item["qid"], notifier.send({**item, "options": [], "choices": []}, ""))
    if not sent.reached(item["qid"]):
        return False
    sent.mark_told(item["qid"])
    return True


def run(loaded, notifier, sent, items, now, log=print, still_open=lambda qid: True, since=lambda qid: None, told=lambda qid: None, hold=False):
    """One pass: send what is due, send again what start left `sending`, send the digest, close the buttons of answered questions.
    False when a digest or a notice `filed` was refused; with `hold`, neither is tried (the caller waits after a refusal).
    `since(qid)`: when the notice `qid` was opened (it goes into the first digest after that); `told(qid)`: close the notice `filed`."""
    if not ready(loaded):
        return
    known = sent.known()
    by_qid = {item["qid"]: item for item in items}
    for item in items:          # told before, but not closed then
        if is_filed(item) and sent.told(item["qid"]):
            told(item["qid"])
    todo = [by_qid[qid] for qid in sent.pending() if qid in by_qid and not quiet(loaded, now)]
    todo += [item for item in due(loaded, items, known, now) if item not in todo]
    unsent = {qid: sent.notices_of(qid) for qid in sent.pending() if qid.startswith(f"{DIGEST}:")}
    held = {notice for notices in unsent.values() for notice in notices}       # they go out with their digest, or not yet
    failed = False
    for item in todo:
        if in_digest(loaded, item) or item["qid"] in held or (hold and is_filed(item)):
            continue
        try:
            if not is_filed(item):
                deliver(loaded, notifier, sent, item)
            elif deliver_filed(loaded, notifier, sent, item):
                told(item["qid"])
        except NotifyError as error:
            log(f"engine: {item['qid']}: not sent: {error}")
            failed = failed or is_filed(item)
    digests = []            # `(notices, qid)`: the unfinished ones first, then the new ones
    for qid, notices in unsent.items():
        still = [by_qid[notice] for notice in notices if notice in by_qid]
        if not still:
            sent.mark_closed(qid)
        elif not quiet(loaded, now):
            digests.append((still, qid))
    slot = None if hold else last_digest(loaded.value("telegram.digest_at", []), now)
    if slot is not None:
        waiting = [item for item in due(loaded, items, known, now) if item["qid"] not in held
                   and in_digest(loaded, item) and (opened := since(item["qid"])) is not None and local(opened) <= slot]
        digests += [(chunk, None) for chunk in chunks(waiting)]
    for notices, qid in [] if hold else digests:
        try:
            delivered = deliver_digest(loaded, notifier, sent, notices, qid)
        except NotifyError as error:
            log(f"engine: the digest is not sent: {error}")
            failed = True
            continue
        for item in delivered:
            if is_filed(item):
                told(item["qid"])
    for qid, messages in sent.open_sent().items():
        if qid.startswith(f"{DIGEST}:") or still_open(qid):
            continue
        try:
            notifier.close(qid, messages, "answered")
        except NotifyError as error:
            log(f"engine: {qid}: buttons not removed: {error}")
        sent.mark_closed(qid)
    for qid in sent.pending():
        if not qid.startswith(f"{DIGEST}:") and qid not in by_qid and not still_open(qid):
            sent.mark_closed(qid)       # asked once, answered before it went out: nothing to resend
    return not failed
