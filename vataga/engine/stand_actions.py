"""The stands of a live-check role: selection, acquisition, start and take down, and the processes of their commands."""
import re
import shlex
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from . import epics, isolation, journal, processes, providers, rounds, settings, settings_view, stands, surfaces, tools, walk
from .adapters.command_check import FINISHED, RUNNING, TAIL, UNKNOWN
from .per import PER, recorded_value

OUTPUT_LINE = re.compile(r"^([a-z][a-z0-9_]*)=(.*)$")
TAKEN_BACK = "the stand was taken back"


def mask(ctx, role, given=()):
    """The one mask of what the stand actions record; `given`: the values a stand's process got, hidden too."""
    from .command_node import _settings_secrets
    hidden = set(_settings_secrets(ctx.loaded))
    tables = [ctx.loaded.table('repository_defaults.live_check.env'),
              ctx.loaded.table(f'repositories.{ctx.engine.repository}.live_check.env')]
    tables += [surface.env for surface in surfaces.configured(ctx.loaded, ctx.engine.repository)]
    for table in tables:
        for reference in table.values():
            try:
                value = Path(reference[6:-1]).expanduser().read_text().removesuffix('\n')
                if value:
                    hidden.add(value)
            except (OSError, UnicodeDecodeError):
                pass
    hidden.update(form for value in given for form in (value, value.strip()) if form.strip())
    # a file's last newline is no part of its value: masked with it, a line of output would run into the next one
    hidden = {value.rstrip("\n") for value in hidden if value.strip()}
    def hide(value, output_keys=False):
        if isinstance(value, str):
            return settings_view.redact_all(value, list(hidden))
        if isinstance(value, list):
            return [hide(item) for item in value]
        if isinstance(value, dict):
            found = {}
            for key, item in value.items():
                masked_key = hide(key) if output_keys else key
                while masked_key in found:
                    masked_key += '_'
                found[masked_key] = hide(item, key == 'outputs')
            return found
        return value
    return hide


def mask_record(hide, entry):
    """Preserve the origin of a record when its source must be redacted."""
    masked = hide(entry)
    if entry.get("source") == "engine" and masked.get("source") != "engine":
        masked["origin"] = 1
    return masked


def validate_words(ctx, step, hide):
    from . import run
    if any(hide(word) != word for word in (step, getattr(ctx, 'token', ''), *run.ACTIONS["stands up"].results)):
        raise run.LiveCheckError(hide("Sensitive configuration collision"))


class NotStarted(Exception):
    pass


def stand_timeout(loaded, stand):
    return loaded.value(f"stands.{stand}.timeout", loaded.value("stand_defaults.timeout"))


def _command(loaded, claim, kind):
    """`(folder, argv, given)` of the `up` or `down` of `claim` (C7); `given` are the values its words hold that must not be shown.
    `down` is the command recorded at `take`, run in the worktree while it exists, else in the main checkout."""
    from . import command_node
    folder = claim.context["folder"]
    if kind == "down" and not Path(folder).is_dir():
        folder = claim.context["checkout"]
    words = shlex.split(claim.context["down"] if kind == "down" else loaded.value(f"stands.{claim.stand}.up"))
    given = command_node._given(SimpleNamespace(run=words, env=[]), folder)
    values = {key: claim.context[key] or "" for key in ("folder", "head", "branch", "ref")}
    values.update(stand=claim.stand, slot=str(claim.slot), **given)
    argv = [settings_view.REFERENCE.sub(lambda m: values.get(m[1], m[0]), word) for word in words]
    return folder, argv, given


def _shown(loaded, claim, kind, state):
    """The masked output of the `up` or `down` run of `claim`, the file rewritten with it; None (and the file deleted) when the values
    the run was given cannot be verified."""
    from .command_node import Unresolved
    home = Path(state) / getattr(claim, kind)
    out = home / "out.txt"
    try:
        given = _command(loaded, claim, kind)[2]
    except (Unresolved, ValueError):
        given = None
    if (given is None or not out.exists() or not (home / processes.HIDDEN_FILE).exists()
            or not processes.hidden_unchanged(home, given)):
        processes.scrub_file(out, None)
        return None
    text = out.read_text(errors="replace")
    # the mask reads no role; the whole text first: a cut could leave a part of a value
    ctx = SimpleNamespace(loaded=loaded, engine=SimpleNamespace(repository=claim.repository))
    shown = mask(ctx, None, given.values())(text)
    if shown != text:
        out.write_text(shown)
    return shown


def tail_of(loaded, claim, kind, state):
    """The masked end of the output of the `up` or `down` run of `claim` ("" when there was none)."""
    if getattr(claim, kind) is None:
        return ""
    shown = _shown(loaded, claim, kind, state)
    return settings_view.MASK if shown is None else shown[-TAIL:]


def _output(ctx, claim):
    """`(outputs, tail)` of the `up` run of `claim`, masked; both withheld when the values the run was given cannot be verified."""
    fixed = ctx.loaded.table(f"stands.{claim.stand}.outputs")
    if claim.up is None:
        return dict(fixed), ""
    shown = _shown(ctx.loaded, claim, "up", run_state(ctx))
    if shown is None:
        return {name: settings_view.MASK for name in fixed}, settings_view.MASK
    printed = dict(found.groups() for line in shown.split("\n") if (found := OUTPUT_LINE.match(line)))
    return {**fixed, **printed}, shown[-TAIL:]


def run_state(ctx):
    from . import run
    return run.command_check(ctx).state


def launch_down(loaded, runner, where, claim, owner):
    """Start the `down` of a `stopping` claim; the reason it has to wait for the boundary, else None. `NotStarted`, `OSError` or
    `ValueError` when its command cannot be run."""
    from .command_node import Unresolved
    try:
        folder, argv, given = _command(loaded, claim, "down")
    except Unresolved as error:
        raise NotStarted(str(error)) from None
    if not argv:
        raise NotStarted("the command is empty")
    isolate = isolation.required(loaded, claim.repository)
    if isolate:
        try:
            if reason := isolation.check(loaded, folder):
                return f"isolation required for {claim.repository}: {reason}"
            if name := isolation.holding(loaded, {**isolation.kept_env(loaded, {}, {}), **given}):
                return f"isolation required for {claim.repository}: credential value in variable {name}"
        except (isolation.IsolationUnavailable, settings.SettingsError) as error:
            return f"isolation required for {claim.repository}: {error}"

    def begin(name):
        runner.start_argv(name, folder, argv, {}, given, **({"isolate": True} if isolate else {}))
    stands.launch(where, claim.stand, claim.slot, "down", begin, owner=owner)
    return None


def _launch(ctx, step, record, claim, owner):
    """Start the `up` of `claim`: the journal holds the handle before the process exists. `(result, reason)`: a result that ends or holds
    the step, else the reason the command could not be started."""
    from . import run
    from .command_node import Unresolved
    folder = claim.context["folder"]
    if stop := run.command_wait(ctx, step, folder):
        return stop, None
    try:
        _, argv, given = _command(ctx.loaded, claim, "up")
    except (Unresolved, ValueError) as error:
        return None, f"the command was not started: {error}"
    if stop := run.values_wait(ctx, {}, given):
        return stop, None
    handle, runner = uuid.uuid4().hex, run.command_check(ctx)
    ctx.journal.append({**record, "handle": handle, **run.isolation_mark(ctx)})

    def begin(name):
        runner.start_argv(name, folder, argv, {}, given, **run.isolated(ctx))
    try:
        launched = stands.launch(stands.folder(ctx.loaded), claim.stand, claim.slot, "up", begin, handle=handle, owner=owner)
    except (OSError, ValueError) as error:         # its text may quote a word of the command
        return None, f"the command was not started: {error.__class__.__name__}"
    if launched is None:
        return run.Done("failed", {"failed": [], "reason": TAKEN_BACK}), None
    return run.Pending(f"command {handle}", started=True), None


def _advance(ctx, step, record, started, data):
    """Bring the recorded stands up one at a time, in name order, as far as they go now: a `Pending` while an `up` runs or a failed stand
    is taken down, else the result. `started`: the entries of this unfinished start."""
    from . import run
    where = stands.folder(ctx.loaded)
    owner = (ctx.engine.repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
    mine = {entry.get("handle") for entry in started} - {None}
    failed = {item["stand"]: item for entry in started for item in entry.get("failed", [])}
    head = record.get("head")

    def done(result, extra):
        return run.Done(result, mask(ctx, ctx.args["role"])({**data, **extra}), head)

    def fail(claim, code, tail):
        item = mask(ctx, ctx.args["role"])({"stand": claim.stand, "slot": claim.slot, "exit": code, "tail": tail})
        failed[claim.stand] = item
        ctx.journal.append({**record, "handle": None, "failed": list(failed.values())})      # before the claim says so
        stands.update(where, claim.stand, claim.slot, owner=owner, states=("starting",), state="stopping")

    for expected in sorted(record["stands"], key=lambda item: item["stand"]):
        name, slot = expected["stand"], expected["slot"]
        claim = next((c for c in stands.claims_of(where, owner) if (c.stand, c.slot) == (name, slot)), None)
        if name in failed:
            if claim is not None:
                stands.update(where, name, slot, owner=owner, states=("starting",), state="stopping")
            continue
        if claim is None or claim.state not in ("starting", "held"):
            return done("failed", {"failed": list(failed.values()), "reason": TAKEN_BACK})
        if claim.state == "starting" and ctx.loaded.value(f"stands.{name}.up"):
            runner = run.command_check(ctx)
            handle = claim.up if claim.up in mine else None
            state = runner.poll(handle) if handle else UNKNOWN
            if state == UNKNOWN:            # not started, or the engine died before the process was
                stop, reason = _launch(ctx, step, record, claim, owner)
                if isinstance(stop, run.Done):
                    return done(stop.result, stop.data)
                if stop is not None:
                    return stop
                fail(claim, None, reason)
                continue
            if state != FINISHED:
                if state == RUNNING and runner.age(handle) > stand_timeout(ctx.loaded, name):
                    runner.kill(handle)
                return run.Pending(f"command {handle} is running")
            found = runner.result(handle)
            if why := found.get("lost"):       # it died after `up_recover` looked
                return _lost_up(ctx, step, claim, why, runner)
            if (found["exit"] is None or found.get("timeout")) and runner.stop(handle, force=True) != "gone":
                return run.Pending(f"command {handle} is being killed")
            outputs, tail = _output(ctx, claim)
            if found["exit"] != 0 or found.get("timeout"):
                fail(claim, found["exit"], tail)
                continue
        else:
            outputs = _output(ctx, claim)[0]
        if not stands.update(where, name, slot, owner=owner, states=("starting", "held"), state="held"):
            return done("failed", {"failed": list(failed.values()), "reason": TAKEN_BACK})
        data["stands"].append({"stand": name, "slot": slot, "outputs": outputs})
    if not failed:
        return done("ok", {})
    for claim in stands.claims_of(where, owner):
        if claim.stand in failed and claim.state != "dirty":
            return run.Pending(mask(ctx, ctx.args["role"])(f"waiting for stand {claim.stand} to be taken down"))
    return done("failed", {"failed": [failed[name] for name in sorted(failed)]})


def _lost_up(ctx, step, claim, why, runner):
    """A lost `up`: what is left of it is stopped, then the loss is recorded (`run.lost_run`); the claim stays `starting`."""
    from . import run
    loss = run.lost_run(ctx, step, claim.up, why, runner.stop)
    if isinstance(loss, run.Aborted):
        _output(ctx, claim)         # scrubs what it printed
    return loss


def _retire(ctx, owner):
    """The head of the code in the run's folder; the round's claims brought up from another head are moved to `stopping`."""
    checked = epics.checkout_entry(ctx.entries)      # a checked out target stays while the target moves
    head = checked["head"] if checked else ctx.facts.head
    where = stands.folder(ctx.loaded)
    if (where / stands.FILE).exists():
        for claim in stands.claims_of(where, owner):
            if claim.context.get("head", head) != head:
                stands.update(where, claim.stand, claim.slot, owner=owner, states=("starting", "held"), state="stopping")
    return head


def up_run(ctx, step):
    from . import run
    role = ctx.args['role']
    repository = ctx.engine.repository
    if role not in run.live_check_roles(ctx) or not surfaces.configured(ctx.loaded, repository):
        return run.Done('none', {'surfaces': [], 'stands': [], 'unavailable': []})
    hide = mask(ctx, role)
    validate_words(ctx, step, hide)
    def done(result, data):
        return run.Done(result, hide(data))

    if ctx.args.get('without'):
        previous = run.stands_of_round(ctx, role, result='failed') or {}
        owner = (repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
        selected = {surface.stand for surface in run.chosen_surfaces(ctx, previous) if surface.stand}
        held = [claim for claim in stands.claims_of(stands.folder(ctx.loaded), owner)
                if claim.state == 'held' and claim.stand in selected]
        old = {item['stand']: item for item in previous.get('stands', [])}
        kept = [old.get(claim.stand, {'stand': claim.stand, 'slot': claim.slot,
                 'outputs': {k: hide(v) for k, v in ctx.loaded.table(f'stands.{claim.stand}.outputs').items()}})
                for claim in held]
        return done('ok', {'surfaces': previous.get('surfaces', []), 'check': previous.get('check'),
                               'stands': kept, 'unavailable': sorted({item['stand'] for item in previous.get('failed', [])})})
    head = _retire(ctx, (repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1))     # built from other code: not walked
    folder = run.workspace(ctx)
    selection = walk.select(ctx, role, folder)
    errors = walk.refusal(ctx, selection)
    if errors:
        return done('no scenario', {'errors': [hide(e) for e in errors]})
    check = walk.record(selection, hide, mask_keywords=True)
    chosen, reasons = surfaces.choose(ctx, selection)
    names_chosen = [s.name for s in chosen]
    if any(hide(name) != name for surface in chosen for name in (surface.name, surface.stand) if name):
        raise run.LiveCheckError(hide('Sensitive configuration collision'))
    data = {'surfaces': names_chosen, 'check': check, 'stands': [], 'unavailable': []}
    if not chosen:
        return done('none', {**data, **({'reasons': [hide(r) for r in reasons]} if reasons else {})})
    general = {**ctx.loaded.table('repository_defaults.live_check.env'),
               **ctx.loaded.table(f'repositories.{repository}.live_check.env')}
    conflicts = surfaces.env_conflicts(chosen, general)
    if conflicts:
        return done('failed', {**data, 'failed': [], 'reason': 'conflicting live-check variables: ' + ', '.join(conflicts)})
    needed = tools.needed(ctx.loaded, role, names_chosen, repository)
    now = ctx.engine.now()
    stamp = now.timestamp() if hasattr(now, "timestamp") else now
    task = run.task_facts(ctx, role)
    choice = tools.pick(ctx.engine, role, needed, stamp, task, run.demoted(ctx, role))
    if choice == 'no tool':
        how = sorted({tools.install(ctx.loaded, adapter, tool) for adapter, tool in tools.configured(ctx.loaded) if tool in needed} - {''})
        return done('no tool', {'tools': needed, 'install': [hide(h) for h in how]})
    if choice == 'closed':
        if hasattr(ctx.engine, 'choose'):
            state = Path(ctx.engine.state) if ctx.engine.state is not None else journal.state_root()
            picked = ctx.engine.choose(role, ctx.loaded, ctx.engine.now(), lacks=tools.lacking(ctx.loaded, needed, stamp, state),
                                       **({'task': task} if task is not None else {}), demote=run.demoted(ctx, role))
            if isinstance(picked, providers.Wait):
                return run.model_wait(ctx, role, step, picked, hide)
        return run.Pending('no model is open')
    names = sorted({s.stand for s in chosen if s.stand})
    wanted = {name: ctx.loaded.value(f'stands.{name}.slots', ctx.loaded.value('stand_defaults.slots')) for name in names}
    ref = ctx.ref.text()
    owner = (repository, ref, rounds.last_ended(ctx.entries) + 1)
    context = {name: {'folder': str(folder), 'head': head, 'branch': ctx.branch, 'ref': ref,
                      'checkout': ctx.loaded.repository_value(repository, 'path'),
                      'down': ctx.loaded.value(f'stands.{name}.down')} for name in names}
    if wanted and (hide(list(owner)) != list(owner) or hide(context) != context):
        raise run.LiveCheckError(hide('Sensitive configuration collision'))
    where = stands.folder(ctx.loaded)
    claims = stands.take(where, wanted, owner, context, stamp) if wanted else []
    if claims is None:
        # Register before retrying: a release on either side of registration
        # then either wakes this reference or is observed by the second take.
        for name in names:
            stands.add_waiter(where, name, repository, ref)
        claims = stands.take(where, wanted, owner, context, stamp)
        if claims is None:
            existing = stands.read(where)
            for name in names:
                occupying = [claim for claim in existing if claim.stand == name]
                own_blocked = any((c.repository, c.ref, c.round) == owner and c.state in ('stopping', 'dirty') for c in occupying)
                if own_blocked or len(occupying) >= wanted[name]:
                    holder = next((c.ref for c in occupying if (c.repository, c.ref) != (repository, ref)), None)
                    note = f'waiting for stand {name}' + (f' (held by {holder})' if holder else '')
                    return run.Pending(hide(note))
            return run.Pending('waiting for stand')
    bound = {fact: recorded_value(fact, ctx.facts, ctx.round) for fact in ctx.flow.per_of(step)
             if fact != 'head' and not PER[fact].at_end and PER[fact].applies(ctx.facts)}
    record = mask_record(hide, {'started': step, 'handle': None, 'runs': 'command',
                        'stands': [{'stand': c.stand, 'slot': c.slot} for c in claims],
                        'surfaces': data['surfaces'], 'check': check, 'folder': str(folder),
                        'head': ctx.facts.head, 'source': 'engine', **run.marks(ctx, step),
                        **({'per': bound} if bound else {})})
    record.update(started=step, runs='command')       # the engine's own words: recovery and Stop read them
    if not any(c.state == 'starting' and ctx.loaded.value(f'stands.{c.stand}.up') for c in claims):
        ctx.journal.append(record)                    # nothing to launch: each launch journals its own entry
    found = _advance(ctx, step, record, [], data)
    return replace(found, head=None) if isinstance(found, run.Done) else found


def up_recover(ctx, step, started):
    from . import run
    record = next((entry for entry in reversed(started) if "check" in entry and "surfaces" in entry), None)
    if record is None:
        return None
    for handle in (entry.get("handle") for entry in started):
        if handle and run.newer_format(ctx.engine, handle):
            return run.newer_wait(ctx, handle)
    hide = mask(ctx, ctx.args["role"])
    validate_words(ctx, step, hide)
    owner = (ctx.engine.repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
    expected = record.get("stands")
    wanted = {(item["stand"], item["slot"]) for item in expected} if expected is not None else set()
    claims = [claim for claim in stands.claims_of(stands.folder(ctx.loaded), owner)
              if (claim.stand, claim.slot) in wanted]
    if any(hide(name) != name for name in [*record["surfaces"], *(c.stand for c in claims)]):
        raise run.LiveCheckError(hide("Sensitive configuration collision"))
    data = {"surfaces": record["surfaces"], "check": record["check"], "stands": [], "unavailable": []}
    actual = sorted((c.stand, c.slot) for c in claims)
    failed = {item["stand"] for entry in started for item in entry.get("failed", [])}
    if expected is None or any((item["stand"], item["slot"]) not in actual and item["stand"] not in failed for item in expected):
        return run.Done("failed", hide({**data, "failed": [], "reason": TAKEN_BACK}))
    mine = {entry.get("handle") for entry in started} - {None}
    for claim in claims:
        if claim.state != "starting" or claim.up not in mine or claim.stand in failed:
            continue
        runner = run.command_check(ctx)
        if runner.poll(claim.up) == FINISHED and (why := runner.result(claim.up).get("lost")):
            return _lost_up(ctx, step, claim, why, runner)
    base = {key: value for key, value in record.items() if key not in ("handle", "failed", "isolation")}
    return _advance(ctx, step, base, started, data)


def down_run(ctx, step):
    """Move every claim of the round to `stopping`: the reconcile (`stands.reconcile`) runs their `down`s."""
    from . import run
    if ctx.args["role"] not in run.live_check_roles(ctx):
        return run.Done("ok", {"stopped": [], "failed": []})
    where = stands.folder(ctx.loaded)
    owner = (ctx.engine.repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
    claims = stands.claims_of(where, owner)
    if not claims:
        return run.Done("ok", {"stopped": [], "failed": []})
    hide = mask(ctx, ctx.args["role"])
    record = mask_record(hide, {"started": step, "handle": None, "runs": "command",
                                "stands": [{"stand": c.stand, "slot": c.slot} for c in claims], "source": "engine",
                                **run.marks(ctx, step)})
    record.update(started=step, runs="command")
    ctx.journal.append(record)             # before the claims change: what is reported survives a crash
    return _down(ctx, record)


def handles_of_claims(engine, ref, entries, started):
    """The `up` and `down` runs of the claims of this round that an unfinished start of `ref` records."""
    wanted = {(item["stand"], item["slot"]) for entry in started for item in entry.get("stands") or ()}
    owner = (engine.repository, ref.text(), rounds.last_ended(entries) + 1)
    return [handle for claim in stands.claims_of(stands.folder(engine.loaded), owner) if (claim.stand, claim.slot) in wanted
            for handle in (claim.up, claim.down) if handle]


def down_recover(ctx, step, started):
    from . import run
    record = next((entry for entry in reversed(started) if "stands" in entry), None)
    if record is None:
        return None
    for handle in handles_of_claims(ctx.engine, ctx.ref, ctx.entries, [record]):
        if run.newer_format(ctx.engine, handle):
            return run.newer_wait(ctx, handle)
    where = stands.folder(ctx.loaded)
    owner = (ctx.engine.repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
    wanted = {(item["stand"], item["slot"]) for item in record["stands"]}
    aborted = waiting = None
    # every lost `down` before the return: an `Aborted` closes the start, and the reconcile would mark one left over `dirty`
    for claim in stands.claims_of(where, owner):
        if (claim.stand, claim.slot) not in wanted or not claim.down or claim.state != "stopping":
            continue
        runner = run.command_check(ctx)
        if runner.poll(claim.down) == FINISHED and (why := runner.result(claim.down).get("lost")):
            loss = run.lost_run(ctx, step, claim.down, why, runner.stop)
            if isinstance(loss, run.Aborted):
                tail_of(ctx.loaded, claim, "down", run_state(ctx))         # scrubs what it printed
                stands.update(where, claim.stand, claim.slot, owner=owner, states=("stopping",), down=None)
                aborted = loss
            else:
                waiting = loss
    return waiting or aborted or _down(ctx, record)


def _down(ctx, record):
    """The result once every claim the record names is released or `dirty`, a `Pending` until then."""
    from . import run
    where = stands.folder(ctx.loaded)
    owner = (ctx.engine.repository, ctx.ref.text(), rounds.last_ended(ctx.entries) + 1)
    hide = mask(ctx, ctx.args["role"])
    for claim in stands.claims_of(where, owner):
        stands.update(where, claim.stand, claim.slot, owner=owner, states=("starting", "held"), state="stopping")
    claims = {(claim.stand, claim.slot): claim for claim in stands.claims_of(where, owner)}
    stopped, failed = [], []
    for item in record["stands"]:
        claim = claims.get((item["stand"], item["slot"]))
        if claim is None:
            stopped.append(item)
        elif claim.state != "dirty":
            return run.Pending(hide(f"waiting for stand {claim.stand} to be taken down"))
        else:
            state = run_state(ctx)
            code = run.command_check(ctx).result(claim.down)["exit"] if claim.down else None
            failed.append({**item, "exit": code, "tail": tail_of(ctx.loaded, claim, "down", state)})
    return run.Done("failed" if failed else "ok", hide({"stopped": stopped, "failed": failed}))
