"""A runner's writer (C12): the hub is asked over its runner listener, with `hub.request_timeout`.

Whatever keeps the answer from being read (no connection, a refused token, an answer of another shape) holds the write:
nothing is sent. A grant whose answer was lost stays open in the hub's ledger, so the next call of the same id is held
there. An outcome that does not reach the hub is logged and left open the same way, for the hub's verifier.

A repository whose writer is this runner does not wait for a hub it cannot reach: its own ledger, the one the hub would
ask, admits and settles.
"""
import http.client
import json
import urllib.error
import urllib.request
from dataclasses import asdict, replace

from .. import settings
from ..journal import state_root
from ..writes import context, ledger
from . import runner, store


class Link:
    """What a runner asks its hub with: its settings, its token and the leases it holds."""

    def __init__(self, loaded, state=None, *, log=print):
        self.loaded, self.log = loaded, log
        self.state = state if state is not None else state_root()

    def token(self):
        path = settings.path_of(self.loaded, "hub.token_file", self.loaded.files[settings.MACHINE])
        return path.read_text(encoding="utf-8").strip()

    def generation(self, reference):
        """The generation of the lease of `reference` as the runner last saved it: the hub admits no other."""
        row = (store.read(store.folder(self.state), runner.STATE_FILE, {}).get("leases") or {})
        lease = row.get(reference) if isinstance(row, dict) else None
        return context.NO_GENERATION if lease is None else (*lease["term"], lease["seq"])


class HubWriter:
    """`gate.Writer` over `POST /api/hub/write` and `/api/hub/write-outcome`."""

    def __init__(self, runner):
        self.runner = runner

    def admit(self, op, reference):
        # A step begun on the fallback has no generation; the lease the hub gave since is in the runner's state.
        if reference is not None and op.generation == context.NO_GENERATION:
            op = replace(op, generation=self.runner.generation(reference))
        try:
            found = parsed(op.id, self._post("write", {"op": asdict(op), "reference": reference}))
            if reference is not None and found == ledger.Refused("superseded"):
                if op.generation == context.NO_GENERATION:
                    return ledger.Held("the hub has not leased the task to this machine yet", ())
                held = self.runner.generation(reference)
                if (held[0], held[2]) > (op.generation[0], op.generation[2]):    # term and sequence
                    return ledger.Held("the hub has leased the task anew since this step began", ())
            return found
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as error:
            # An `HTTPError` is the hub's answer, except from 502 on: a proxy or tunnel in front of a gone hub.
            answered = isinstance(error, urllib.error.HTTPError) and error.code < 502
            if isinstance(error, OSError) and not answered and self._writes_here(op.repository):
                return ledger.admit(self.runner.state, op, reference)
            return ledger.Held(f"writer unreachable: {self._clean(error)}", ())

    def settle(self, repository, id, outcome, result):
        """Never raises: the call it reports was made already."""
        try:
            self._post("write-outcome", {"repository": repository, "id": id, "outcome": outcome, "result": result})
        except (OSError, ValueError, TypeError, http.client.HTTPException) as error:
            try:
                if self._writes_here(repository) and ledger.settle(self.runner.state, repository, id, outcome, result):
                    return
            except (OSError, ValueError, ledger.LedgerError) as failed:
                error = failed
            self.runner.log(f"fleet: the outcome of {id} did not reach the writer: {self._clean(error)}")

    def fence(self, repository, reference, generation):
        """T2: the runner's writes of a repository the hub writes are admitted by the hub's ledger, where this
        generation is already recorded at the grant; the runner keeps no record of its own to raise, so a fence
        carries nothing here."""

    def _writes_here(self, repository):
        """Whether the hub last named this machine the writer of the repository."""
        saved = store.read(store.folder(self.runner.state), runner.STATE_FILE, {})
        return (saved.get("writers") or {}).get(repository) == settings.machine_name(self.runner.loaded)

    def _post(self, route, body):
        loaded = self.runner.loaded
        request = urllib.request.Request(f"{loaded.value('hub.url').rstrip('/')}/api/hub/{route}", data=json.dumps(body).encode(),
                                         method="POST", headers={"Authorization": f"Machine {self.runner.token()}",
                                                                 "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=loaded.value("hub.request_timeout")) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def _clean(self, error):
        """The error as text without the token."""
        text = f"{type(error).__name__}: {error}"
        try:
            token = self.runner.token()
        except (OSError, ValueError):
            return text
        return text.replace(token, "<token>") if token else text


def wire(answer):
    """The JSON a ledger's answer is sent as: of `/api/hub/write` and of an `admit` command's result."""
    if isinstance(answer, ledger.Granted):
        return {"result": "granted"}
    if isinstance(answer, ledger.Done):
        return {"result": "done", "value": answer.result}
    if isinstance(answer, ledger.Held):
        return {"result": "held", "reason": answer.reason, "blocking": list(answer.blocking)}
    return {"result": "refused", "reason": answer.reason}


def parsed(id, found):
    """The ledger's answer the hub's JSON stands for; ValueError when it is none."""
    result = found.get("result") if isinstance(found, dict) else None
    if result == "granted":
        return ledger.Granted(id)
    if result == "done" and "value" in found:
        return ledger.Done(id, found["value"])
    if result == "pending":
        return ledger.Held("the writer has not answered yet", ())
    reason = found.get("reason") if result in ("held", "refused") else None
    if isinstance(reason, str):
        if result == "refused":
            return ledger.Refused(reason)
        blocking = found.get("blocking")
        if isinstance(blocking, list) and all(isinstance(one, str) for one in blocking):
            return ledger.Held(reason, tuple(blocking))
    raise ValueError("the hub's answer is not an answer to a write")
