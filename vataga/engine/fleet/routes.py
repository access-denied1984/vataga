"""The hub's routes: the runner listener's table (`HUB_ROUTES`, C5 join, C12 writes) and the owner's machine routes (C10).

A handler is `handler(server, query, headers, body) -> (status, json-able)`, as in `api.ROUTES`. On the runner listener
`api.route` has already checked `Authorization: Machine <token>` (join needs none) and put the machine's name in
`headers[":machine"]` and its token's hash in `headers[":machine_sha256"]`. Importing this module registers the owner's routes in `api.ROUTES` and `api.NAMED_ROUTES`.
"""
import hashlib
import json
import os
import re
import secrets
import threading
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ... import shipped
from ...dispatch.adapters import hub as leasing
from ...dispatch.domain.lease import Executor
from .. import api, machine_file, settings, settings_view
from ..writes import context, scopes
from ..writes import ledger as write_ledger
from . import channel, claims, clock, hub, keys, ledger, loss, placement, reconcile, relay, remote_writer, runner, store, writers

UNREADABLE = reconcile.UNREADABLE

HUB_ROUTES = {}                 # (method, path) -> handler: all the runner listener serves
JOINING = threading.Lock()      # the check of a name and its row are one step
NAME = re.compile(settings.NAME_PATTERN)


def moment(server):
    return datetime.fromtimestamp(server.clock(), timezone.utc)


def asked(body):
    """The JSON object of a request body; None when it is not one."""
    try:
        found = json.loads(body or b"{}")
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def hub_url(server, headers):
    return server.loaded.value("hub.listen_url") or f"http://{headers.get('host') or f'127.0.0.1:{server.hub_port}'}"


def join(server, query, headers, body):
    """`POST /api/hub/join {code, machine}`: a machine trades a one-time code for its token. Only the token's hash is kept."""
    given = asked(body)
    name, code = (given or {}).get("machine"), (given or {}).get("code")
    if not isinstance(name, str) or not isinstance(code, str) or not code or not NAME.fullmatch(name):
        return 400, {"error": "expected {code, machine} with a machine name of lower-case letters, digits and hyphens"}
    if not store.use_code(server.state, code, moment(server)):
        return 403, {"error": "refused"}
    with JOINING:
        if name in store.machines(server.state):
            return 409, {"error": f"the name {name} is taken"}
        token = secrets_token()
        store.save_machine(server.state, store.Machine(name, hashed(token), store.now_text(), None))
    found = store.term(server.state)
    return 200, {"token": token, "hub_url": hub_url(server, headers), "term": None if found is None else list(found)}


def secrets_token():
    return secrets.token_urlsafe(32)


def hashed(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def poll(server, query, headers, body):
    """`POST /api/hub/poll` (C5): record the runner's snapshot, claims and results, answer with its commands; held while
    there are none. One poll of a machine is handled at a time, so an older one cannot ingest its journal after a newer one."""
    with claims.poll_lock(server.state, headers[":machine"]):
        return handle_poll(server, headers, body)


def handle_poll(server, headers, body):
    given = asked(body)
    name = headers[":machine"]
    if given is None or given.get("machine", name) != name:
        return 400, {"error": "expected a poll body of the machine that sends it"}
    held = term_of(server.state)
    sent = given.get("term")
    if sent is not None and not (isinstance(sent, list) and len(sent) == 2 and type(sent[0]) is int and isinstance(sent[1], str)):
        return 400, {"error": "term is [number, name]"}
    if any(given.get(key) is not None and type(given[key]) is not int for key in ("slots_free", "slots_total")):
        return 400, {"error": "slots_free and slots_total are integers"}
    if sent is not None and held is not None and (tuple(sent) > held[0] or (tuple(sent) < held[0] and held[1])):
        return 409, {"term": list(held[0]), "hub_url": held[1]}      # a higher poller: this hub is stale; a lower one: it follows the URL
    try:
        report = claims.parse(given)
    except claims.InvalidClaims as error:
        return 400, {"error": f"invalid claim fields: {error}"}
    now, sha = moment(server), headers[":machine_sha256"]
    with claims.admission(server.state):
        row = channel.heartbeat(server.state, name, sha, given, now)
        if row is None:
            return 401, {"error": "refused"}
        registered = claims.register(server.state, name, sha, report)
        if registered in ("new", "new epoch") and isinstance(report, claims.Report):
            try:        # only a report accepted as new is kept: a stale, replayed or reordered one decides nothing
                reconcile.keep(server.state, name, report, given.get("unprotected"))
            except UNREADABLE as error:
                server.daemon.log(f"fleet: the unprotected handles of {name} are not kept: {error}")
    if registered == "revoked":
        return 401, {"error": "refused"}
    # F12 (#822): a "new epoch" answer moves the machine's replica aside inside `claims.register`, under the same
    # admission and before the record is saved, so a move that fails or a crash leaves the next poll to redo it.
    # A batch that is not ingested gets no acknowledgement, so the runner sends it again.
    if registered == "stale" or isinstance(report, claims.Legacy) and claims.current_epoch(server.state, name) is not None:
        given = {**given, "journal": None}
    channel.record(server.state, server.loaded, row, given.get("results"))
    until = clock.elapsed() + server.loaded.value("hub.poll_wait") if given.get("wait") is True else None
    return 200, channel.answer(server.state, server.loaded, row, given, now, until)


def term_of(state):
    row = channel.term_row(state)
    return None if row is None else ((row["number"], row["name"]), row.get("hub_url", ""))


def result(server, query, headers, body):
    """`POST /api/hub/result {id, outcome, detail}`: a command's result, recorded once."""
    given = asked(body)
    if given is None or not isinstance(given.get("id"), str) or not isinstance(given.get("outcome"), str):
        return 400, {"error": "expected {id, outcome, detail}"}
    name = headers[":machine"]
    known = {command.id for command in store.pending(server.state, name)} | store.withdrawn(server.state, name)
    if given["id"] not in known and store.result_of(server.state, given["id"]) is None:
        return 404, {"error": "no such command for this machine"}
    detail = given.get("detail") if isinstance(given.get("detail"), dict) else {}
    channel.take(server.state, name, store.Result(given["id"], given["outcome"], detail, store.now_text()),
                 server.loaded.value("hub.result_keep"))
    return 200, {"ok": True}


def op_of(given):
    """The `scopes.Op` of an `OpJson` (C9); None when it is not one."""
    if not isinstance(given, dict) or set(given) != {field.name for field in fields(scopes.Op)}:
        return None
    generation, tokens = given["generation"], given["scopes"]
    if not (all(isinstance(given[key], str) for key in ("id", "repository", "port", "method", "digest"))
            and isinstance(given["detail"], dict)
            and isinstance(tokens, list) and all(isinstance(token, str) for token in tokens)
            and isinstance(generation, list) and [type(part) for part in generation] == [int, str, int]):
        return None
    return scopes.Op(**{**given, "scopes": tuple(tokens), "generation": tuple(generation)})


def holds(server, machine, op, reference):
    """Whether `op` is of the generation `machine` holds `reference` at (C12); a taskless op has none."""
    if reference is None:
        return op.generation == context.NO_GENERATION
    if reference.rpartition("#")[0] != op.repository:
        return False
    if settings.pulled(server.loaded, op.repository):
        return leasing.held_at(server.state, server.loaded, machine, reference, op.generation)
    lease = store.leases(server.state).get(reference)
    return lease is not None and lease.machine == machine and op.generation == store.generation(lease)


def is_generation(given):
    return isinstance(given, list) and [type(part) for part in given] == [int, str, int]


def executor_of(given):
    """The `Executor` a request body names; None when it names none."""
    found = given.get("executor")
    if not (isinstance(found, dict) and isinstance(found.get("machine"), str) and type(found.get("epoch")) is int):
        return None
    return Executor(found["machine"], found["epoch"])


def lease_request(headers, body):
    """`(body, executor, None)` of a lease request of the machine that sends it, else `(None, None, the answer)`."""
    given = asked(body) or {}
    executor = executor_of(given)
    if executor is None:
        return None, None, (400, {"error": "expected {executor: {machine, epoch}, ...}"})
    if executor.machine != headers[":machine"]:
        return None, None, (403, {"error": "a machine takes leases under its own name"})
    return given, executor, None


def take(server, query, headers, body):
    """`POST /api/hub/take {executor, slots: {repository: n}, capabilities: {repositories}}`: leases for the runner's free slots."""
    given, executor, refused = lease_request(headers, body)
    if refused:
        return refused
    slots, capabilities = given.get("slots"), given.get("capabilities") or {}
    repositories = capabilities.get("repositories", []) if isinstance(capabilities, dict) else None
    if not (isinstance(slots, dict) and all(type(count) is int for count in slots.values()) and isinstance(repositories, list)):
        return 400, {"error": "expected {executor, slots: {repository: n}, capabilities: {repositories: []}}"}
    found = leasing.take(server.state, server.loaded, executor, slots, {name for name in repositories if isinstance(name, str)}, server.clock())
    return 200, {"leases": [{"reference": lease.reference, "generation": list(lease.generation), "until": lease.until} for lease in found]}


def renew(server, query, headers, body):
    """`POST /api/hub/renew {executor, leases: [{reference, generation}]}`."""
    given, executor, refused = lease_request(headers, body)
    if refused:
        return refused
    rows = given.get("leases")
    if not (isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("reference"), str)
                                           and is_generation(row.get("generation")) for row in rows)):
        return 400, {"error": "expected {executor, leases: [{reference, generation}]}"}
    held = [(row["reference"], tuple(row["generation"])) for row in rows]
    renewed, lost = leasing.renew(server.state, server.loaded, executor, held, server.clock())
    return 200, {"renewed": [{"reference": lease.reference, "until": lease.until} for lease in renewed], "lost": lost}


def done(server, query, headers, body):
    """`POST /api/hub/done {executor, reference, generation, outcome}`: the outcome of a step; 409 when the lease was given away."""
    given, executor, refused = lease_request(headers, body)
    if refused:
        return refused
    reference, generation, outcome = (given.get(key) for key in ("reference", "generation", "outcome"))
    if not (isinstance(reference, str) and is_generation(generation) and isinstance(outcome, dict) and isinstance(outcome.get("decision"), str)):
        return 400, {"error": "expected {executor, reference, generation, outcome: {decision}}"}
    if not leasing.done(server.state, server.loaded, executor, reference, tuple(generation), outcome, server.clock()):
        return 409, {"error": "lost"}
    return 200, {"ok": True}


def write(server, query, headers, body):
    """`POST /api/hub/write {op, reference}` (C12): whether a runner may make the write. The hub's ledger admits it when the hub
    is the repository's writer; another writer is asked by a command, `pending` when it does not answer in time."""
    given = asked(body) or {}
    op, reference = op_of(given.get("op")), given.get("reference")
    if op is None or not (reference is None or isinstance(reference, str)):
        return 400, {"error": "expected {op, reference}"}
    if op.repository not in server.loaded.names("repositories"):
        return 200, {"result": "refused", "reason": "unknown repository"}
    loaded = settings.load(op.repository, machine_file=server.loaded.files[settings.MACHINE], shipped=server.loaded.shipped, others_stop=True)
    hub_name = settings.machine_name(server.loaded)
    with claims.admission(server.state):        # the lease is the same at the grant as at its check
        if not holds(server, headers[":machine"], op, reference):
            return 200, {"result": "refused", "reason": "superseded"}
        writer = writers.writer_of(server.state, loaded, op.repository, hub_name)
        if writer == hub_name:
            answer = write_ledger.admit(server.state, op, reference)
    if writer != hub_name:      # outside the admission: the writer's poll, which brings the answer, takes it
        answer = hub.RelayWriter(server.state, writer, server.loaded).admit(op, reference)
        if isinstance(answer, hub.Unanswered):
            return 200, {"result": "pending"}
    return 200, remote_writer.wire(answer)


def write_outcome(server, query, headers, body):
    """`POST /api/hub/write-outcome {repository, id, outcome, result}` (C12): how a granted write ended. No lease is asked: a
    write already made is recorded whoever holds the task now."""
    given = asked(body) or {}
    repository, id, outcome = (given.get(key) for key in ("repository", "id", "outcome"))
    if not (isinstance(repository, str) and isinstance(id, str) and outcome in ("done", "failed")):
        return 400, {"error": "expected {repository, id, outcome, result}"}
    writer = writers.table(server.state).get(repository)
    if writer in (None, settings.machine_name(server.loaded)):
        write_ledger.settle(server.state, repository, id, outcome, given.get("result"))
    else:
        hub.RelayWriter(server.state, writer, server.loaded).settle(repository, id, outcome, given.get("result"))
    return 200, {"ok": True}


def listed(server, machine, held, hub_name):
    loaded = server.loaded
    repositories = {}
    for repository in loaded.names("repositories"):
        allowed = loaded.value(f"repositories.{repository}.machines")
        allowed = [hub_name] if allowed is None else allowed
        wanted = loaded.value(f"repositories.{repository}.on")
        wanted = ([hub_name] if hub_name in allowed else []) if wanted is None else wanted
        repositories[repository] = {"may": machine.name in allowed, "on": machine.name in wanted}
    return {"name": machine.name, "hub": machine.hub, "online": channel.online(machine, server.loaded), "last_seen": machine.last_seen,
            "version": machine.version, "commit": machine.commit, "api_url": machine.api_url,
            "slots": {"free": machine.slots_free, "total": machine.slots_total},
            "leases": sorted(reference for reference, lease in held.items() if lease.machine == machine.name),
            "repositories": repositories, "providers": machine.capabilities.get("providers", {}),
            "local": machine.capabilities.get("local", {}),
            "readings": ledger.of_machine(server.state, machine.name, machine.name == hub_name)}


def get_machines(server, query, headers, body):
    """`GET /api/machines`: the hub's own row and every joined machine."""
    held, hub_name = store.leases(server.state), settings.machine_name(server.loaded)
    return 200, [listed(server, machine, held, hub_name) for machine in sorted(store.machines(server.state).values(), key=lambda one: (not one.hub, one.name))]


def join_code(server, query, headers, body):
    """`POST /api/machines/join-code`: a one-time code and the command that uses it. Local listener only."""
    if headers.get(":listener") != api.LOCAL:
        return 404, {"error": "not found"}
    if server.hub_port is None:
        return 409, {"error": "this machine is not a hub: hub.port is 0"}
    ttl, now = server.loaded.value("hub.join_code_ttl"), moment(server)
    code = store.make_code(server.state, ttl, now)
    url = server.loaded.value("hub.listen_url") or f"http://127.0.0.1:{server.hub_port}"
    return 200, {"code": code, "expires": (now + timedelta(seconds=ttl)).isoformat(), "command": f"vataga machine join {url} {code}"}


def promote(server, query, headers, body):
    """`POST /api/hub/promote`: this runner becomes the hub with a higher term. Local listener only. The term is stored first, then the
    machine rows (the token hashes the runner last received) and the writers table, and last `hub.url` is unset in one
    `machine_file.transaction`: a crash before that leaves a runner from which promote yields the same term."""
    if headers.get(":listener") != api.LOCAL:
        return 404, {"error": "not found"}
    loaded = server.loaded
    if not loaded.value("hub.port") or not loaded.value("hub.listen_url"):
        return 409, {"error": "set hub.port and hub.listen_url first"}
    if not loaded.value("hub.url"):
        return 409, {"error": "this machine is already a hub"}
    name = settings.machine_name(loaded)
    seen, tokens, table = runner.promotion(server.state)
    new = ((seen[0] if seen else 0) + 1, name)
    with store.locked(server.state) as root:       # the former hub's URL is kept first: the new hub tells it the term until it answers
        store.write(root, hub.FORMER_FILE, {"term": list(new), "url": loaded.value("hub.url")})
    store.set_term(server.state, *new, loaded.value("hub.listen_url"))
    known = store.machines(server.state)
    for other, sha in sorted(tokens.items()):
        if other != name and other not in known:
            store.save_machine(server.state, store.Machine(other, sha, store.now_text(), None))
    if table:
        with store.locked(server.state) as root:
            store.write(root, writers.NAME, table)
    file = settings.engine_file(server.daemon.machine_file)
    machine_file.transaction(file, machine_file.read(file)[1], lambda text: machine_file.apply(text, [machine_file.Change(("hub", "url"), remove=True)]))
    from ..daemon import RESTART_CODE
    server.daemon.exit_code = RESTART_CODE
    return 200, {"term": list(new), "hub_url": loaded.value("hub.listen_url")}


def term_notice(server, query, headers, body):
    """`POST /api/hub/term {term, hub_url}` (C17): the promoted hub tells this former hub its term. Only a higher term is accepted:
    the hub-only leaves of the machine file are set aside, `hub.url` becomes the caller's URL and the daemon restarts as a runner.
    The settings change precedes the term, so a retry after a crash can finish recording the higher term."""
    given = asked(body)
    sent, url = (given or {}).get("term"), (given or {}).get("hub_url")
    if not (isinstance(sent, list) and len(sent) == 2 and type(sent[0]) is int and isinstance(sent[1], str)) or not isinstance(url, str) or not url:
        return 400, {"error": "expected {term: [number, name], hub_url}"}
    with claims.admission(server.state):
        held = term_of(server.state)
        if held is not None and tuple(sent) <= held[0]:
            return 409, {"term": list(held[0])}
        if headers[":machine"] != sent[1]:
            return 403, {"error": "the term names another machine"}
        try:
            settings.flatten({"hub": {"url": url}}, settings.SPEC, settings.MACHINE, "notice")
        except settings.SettingsError:
            return 400, {"error": "invalid hub_url"}
        loaded = settings.load(None, machine_file=server.daemon.machine_file, shipped=server.loaded.shipped, others_stop=True)
        if loaded.value("hub.url") != url:
            written = []
            if not loaded.value("hub.url"):
                written, _ = keys.set_aside(Path(server.daemon.machine_file).parent, loaded, moment(server))
            file = settings.engine_file(server.daemon.machine_file)
            machine_file.transaction(file, machine_file.read(file)[1], lambda text: machine_file.apply(
                text, [machine_file.Change(segments, remove=True) for segments in written] + [machine_file.Change(("hub", "url"), url)]))
            from ..daemon import RESTART_CODE
            server.daemon.exit_code = RESTART_CODE
        store.set_term(server.state, *sent, url)
    return 200, {"ok": True}


def delete_machine(server, query, headers, body):
    """`DELETE /api/machines/{m}`: revoke a machine; its token stops working at once, after the holds of `loss`. The hub's own row stays."""
    name = headers[":name"]
    found = store.machines(server.state).get(name)
    if found is None:
        return 404, {"error": f"no machine {name}"}
    if found.hub:
        return 409, {"error": f"{name} is this hub's own row"}
    # The token stops working only once every writer that may be affected holds its repository (W8); a refusal is retried.
    outcome = loss.secure(server, name, "revocation", lambda: store.remove_machine(server.state, name))
    if not outcome.done:
        return 409, {"error": f"{name} is not revoked yet: {outcome.reason}", "retry": True}
    return 200, {"ok": True}


def update_machine(server, query, headers, body):
    """`POST /api/machines/{m}/update` (U1): queue `update <commit>` for the machine, the commit being the hub's own. `409` when the
    machine is offline or, with `hub.update_requires_checks`, when the checks of that commit on the code host of
    `daemon.code_repository` do not read `passed` (a read that fails is refused too)."""
    name = headers[":name"]
    rows = store.machines(server.state)
    found = rows.get(name)
    if found is None:
        return 404, {"error": f"no machine {name}"}
    if not channel.online(found, server.loaded):
        return 409, {"error": f"{name} offline"}
    own = rows.get(settings.machine_name(server.loaded))
    commit = own.commit if own else None
    if not commit:
        return 409, {"error": "the hub's commit is not known"}
    if server.loaded.value("hub.update_requires_checks"):
        repository = server.loaded.value("daemon.code_repository")
        engine = server.daemon.engine(repository) if repository else None
        if engine is None:
            return 409, {"error": f"checks of {commit} are unreadable: daemon.code_repository is not served"}
        try:
            state = engine.host.checks(commit)
        except Exception as error:      # the host may fail in any way; an unreadable read is a refusal
            return 409, {"error": f"checks of {commit} are unreadable: {type(error).__name__}"}
        if state != "passed":
            return 409, {"error": f"checks of {commit} are {state}"}
    return 202, {"command": store.enqueue(server.state, name, "update", {"commit": commit}).id}


def switch(server, query, headers, body):
    """`PUT /api/machines/{m}/repositories/{r} {on, version}`: put the machine into `repositories.<r>.on` or take it out, in the
    machine's engine.toml; the answer is the machine's row of `GET /api/machines`. Only new placements follow: a leased task stays."""
    name, repository = headers[":name"], headers[":repository"]

    def work():
        given = api.asked(body, "{on: bool, version: str}")
        wanted, version = given.get("on"), given.get("version")
        if type(wanted) is not bool or not isinstance(version, str):
            raise settings_view.Refused(400, None, "expected {on: bool, version: str}")
        api.check_repository(server, repository)
        file = server.daemon.machine_file

        def read(text):
            return settings.load(None, file, text, shipped=shipped.DIR, others_stop=True)

        current = read(machine_file.read(settings.engine_file(file))[0])
        if name not in placement.may(current, settings.machine_name(current), repository):
            return 409, {"error": f"{name} may not run {repository}"}
        row = store.machines(server.state).get(name)
        if row is None:
            return 404, {"error": f"no machine {name}"}
        path = ("repositories", repository, "on")

        def build(text):
            found = read(text)
            hub_name = settings.machine_name(found)
            on = placement.listed(found, f"repositories.{repository}.on")
            if on is None:
                on = placement.switched_on(found, hub_name, repository, placement.may(found, hub_name, repository))
            on = [one for one in on if one != name] + ([name] if wanted else [])
            new = api.apply_changes(text, [machine_file.Change(path, on)])
            settings.validate(file, new)
            return new

        api.commit(server, headers, version, {settings.toml_key(path): [name]}, [], build)
        return 200, listed(server, row, store.leases(server.state), settings.machine_name(server.loaded))
    return api.guarded(server, {}, work)


def move(server, query, headers, body):
    """`POST /api/task/move {ref, machine, ahead_seen}` (C15): the owner moves a leased task to `machine`, which starts it at once.
    `409` when the old machine's last reported commits ahead differ from `ahead_seen` (with the count), or `machine` is not in the
    task's set; `404` for an unknown reference. The old machine is released, whether it is online or not."""
    given = asked(body) or {}
    text, target, seen = (given.get(key) for key in ("ref", "machine", "ahead_seen"))
    if not (isinstance(text, str) and isinstance(target, str) and type(seen) is int and seen >= 0):
        return 400, {"error": "expected {ref: str, machine: str, ahead_seen: int}"}
    try:
        engine, ref = api.locate(server, text)
    except api.UnknownRepository as error:
        return 404, {"error": str(error)}
    except ValueError as error:
        return 400, {"error": str(error)}
    if not isinstance(server.daemon.fleet, hub.Hub):
        return 409, {"error": "this machine is not a hub"}
    try:
        return server.daemon.fleet.move(server.daemon, engine, ref, target, seen)
    except (*UNREADABLE, write_ledger.Moved, write_ledger.LedgerError) as error:
        return 503, {"error": f"the task is not moved: {error}"}


def get_machine_settings(server, query, headers, body):
    """`GET /api/machines/{m}/settings?section=`: the hub's own as `GET /api/settings`; another machine's own answer to `settings.get`."""
    name = headers[":name"]
    if name == settings.machine_name(server.loaded):
        return api.get_settings(server, query, headers, body)
    if query.get("repository"):
        return 400, {"error": "repository layers are decided by the hub"}
    section = query.get("section")
    return relay.call(server, name, "settings.get", {"section": section} if section else {})


def put_machine_settings(server, query, headers, body):
    """`PUT /api/machines/{m}/settings {version, set?, reset?}`: the hub's own as `PUT /api/settings`; another machine's as
    `settings.put`, never queued. The runner writes as its local listener, so what the listener of this request may not edit,
    and every secret, is refused here, before anything is sent."""
    name = headers[":name"]
    if name == settings.machine_name(server.loaded):
        return api.put_settings(server, query, headers, body)
    submitted = {}

    def work():
        shape = "{version, set?: {key: value}, reset?: [key]}"
        given = api.asked(body, shape)
        version, set_, reset = given.get("version"), given.get("set") or {}, given.get("reset") or []
        if not (isinstance(version, str) and isinstance(set_, dict) and isinstance(reset, list)
                and all(isinstance(key, str) for key in [*set_, *reset])):
            raise settings_view.Refused(400, None, f"expected {shape}")
        if given.get("repository") is not None:
            raise settings_view.Refused(400, None, "repository layers are decided by the hub")
        submitted.update(set_)
        listener = headers.get(":listener", api.LOCAL)
        settings_view.check_edit(settings_view.Context(listener, server.loaded), set_, reset)
        if listener == api.PUBLIC:
            check_public_tables(server.loaded, reset)
        return relay.call(server, name, "settings.put", {"version": version, "set": set_, "reset": reset})
    return api.guarded(server, submitted, work)


def check_public_tables(loaded, reset):
    """403 for the reset of a table a `web.public_readonly` pattern reaches into: which of its leaves the other machine set is
    not known here."""
    patterns = [pattern.split(".") for pattern in loaded.value("web.public_readonly")]
    for key in reset:
        found = settings.parse_key(key)
        if settings.is_table(found) and any(all(part in ("*", segment) for part, segment in zip(pattern, found)) for pattern in patterns):
            raise settings_view.Refused(403, key, f"{key} is read-only from the public listener")


def ensure_self(loaded, state):
    """The hub's own row (`hub=True`) with a token in `hub.token_file` (0600), created when missing. Only the hash is stored;
    the token is for this machine when it later becomes a runner."""
    file = settings.path_of(loaded, "hub.token_file", loaded.files[settings.MACHINE])
    file.parent.mkdir(parents=True, exist_ok=True)
    token = file.read_text().strip() if file.is_file() else ""
    if not token:
        token = secrets_token()
        descriptor = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(token + "\n")
        os.chmod(file, 0o600)
    name, digest = settings.machine_name(loaded), hashed(token)
    from ..daemon import Checkout
    row = store.machines(state).get(name)
    commit, version = Checkout().head() or "", api.version()
    if row is None or not row.hub or (row.token_sha256, row.commit, row.version) != (digest, commit, version):
        store.save_machine(state, replace(row, token_sha256=digest, commit=commit, version=version, hub=True) if row else
                           store.Machine(name, digest, store.now_text(), None, hub=True, commit=commit, version=version))


HUB_ROUTES.update({("POST", "/api/hub/take"): take, ("POST", "/api/hub/renew"): renew, ("POST", "/api/hub/done"): done,
                   ("POST", "/api/hub/join"): join, ("POST", "/api/hub/poll"): poll, ("POST", "/api/hub/result"): result,
                   ("POST", "/api/hub/write"): write, ("POST", "/api/hub/term"): term_notice, ("POST", "/api/hub/write-outcome"): write_outcome})
api.ROUTES.update({("POST", "/api/hub/promote"): promote, ("POST", "/api/task/move"): move, ("GET", "/api/machines"): get_machines, ("POST", "/api/machines/join-code"): join_code,
                   ("DELETE", "/api/machines/{m}"): delete_machine, ("PUT", "/api/machines/{m}/repositories/{r}"): switch,
                   ("GET", "/api/machines/{m}/settings"): get_machine_settings, ("POST", "/api/machines/{m}/update"): update_machine,
                   ("PUT", "/api/machines/{m}/settings"): put_machine_settings})
api.NAMED_ROUTES.extend([(re.compile(r"/api/machines/([^/]+)"), "/api/machines/{m}"),
                         (re.compile(r"/api/machines/([^/]+)/repositories/([^/]+)"), "/api/machines/{m}/repositories/{r}"),
                         (re.compile(r"/api/machines/([^/]+)/settings"), "/api/machines/{m}/settings"),
                         (re.compile(r"/api/machines/([^/]+)/update"), "/api/machines/{m}/update")])
