"""An owner action on a task another machine holds: it goes to that machine as a hub command (C7) and the machine's answer
is the owner's answer."""
from . import channel, store


def owner_of(daemon, reference: str) -> str:
    """The machine the lease of `reference` names when it is not this one; "" when the task is this machine's."""
    fleet = getattr(daemon, "fleet", None)
    return "" if fleet is None or fleet.here(reference) else fleet.holder(reference)


def call(server, machine: str, kind: str, args: dict) -> tuple[int, dict]:
    """Send the command and wait up to `hub.relay_wait` for its result: the machine's own `(status, body)`; 409 when it is
    offline (nothing is enqueued); 202 with the command's id when no result came in time."""
    row = store.machines(server.state).get(machine)
    if row is None or not channel.online(row, server.loaded):
        return 409, {"error": f"{machine} offline"}
    command = store.enqueue(server.state, machine, kind, args)
    result = channel.await_result(server.state, command.id, server.loaded.value("hub.relay_wait"))
    if result is None:
        return 202, {"command": command.id, "state": "sent"}
    return answer_of(machine, result)


def answer_of(machine: str, result: store.Result) -> tuple[int, dict]:
    """The HTTP answer a result carries (C7: `{status, body}`); 200 for a command that ran and has none (`start`, `wake`,
    `release`); 409 for a command the machine did not run."""
    if result.outcome == "ok" and not result.detail:
        return 200, {"ok": True}
    status, body = result.detail.get("status"), result.detail.get("body")
    if result.outcome == "ok" and type(status) is int and isinstance(body, dict):
        return status, body
    if result.outcome == "unknown command":
        return 409, {"error": f"{machine} does not know this command: update it"}
    return 409, {"error": f"{machine}: {result.detail.get('reason') or result.outcome}"}


def state_of(server, id: str) -> tuple[int, dict]:
    """What became of the command `id`: still `sent`, or `done` with the machine's answer; 404 when the hub has neither."""
    queued, result = store.command_state(server.state, id)
    if result is not None:
        status, body = answer_of("the machine", result)     # a result does not name its machine
        return 200, {"state": "done", "status": status, "body": body}
    if queued:
        return 200, {"state": "sent"}
    return 404, {"error": "no such command"}
