from dataclasses import replace
from types import SimpleNamespace

import pytest

from tests.engine import held_leases
from tests.engine.test_daemon import machine, REPOSITORY, settle
from tests.product.core_driver import CoreDriver, pull
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref


class FakeFleet:
    def __init__(self, placement=None, remote=False, discovery=True, notify=True, root=None):
        self.placement, self.remote, self.discovery, self.notify, self.root = placement, remote, discovery, notify, root
        self.sent, self.calls, self.away = [], [], set()
        self.slots = []

    def place(self, daemon, reference, begun, local_slots):
        self.calls.append(('place', reference, begun))
        self.slots.append((reference, local_slots))
        return self.placement

    def send(self, daemon, reference, placement): self.sent.append((reference, placement))
    def here(self, reference): return not self.remote and reference not in self.away
    def discovers(self, repository): return self.discovery
    def root_of(self, reference): return self.root
    def notifies(self): return self.notify
    def tick(self, daemon): self.calls.append(('tick',))
    def start(self, daemon): self.calls.append(('start',))
    def stop(self): self.calls.append(('stop',))


def test_solo_is_default(machine):
    from vataga.engine.fleet.solo import Solo
    assert isinstance(machine.core().fleet, Solo)


def test_not_here_is_not_watched_or_flushed(machine, monkeypatch):
    fleet = FakeFleet(remote=True)
    found = machine.daemon(fleet=fleet)
    ref = Ref(REPOSITORY, 'task', '1', '')
    found.add(ref, 'test')
    monkeypatch.setattr(found, 'handles_in', lambda *a: pytest.fail('remote watched'))
    monkeypatch.setattr('vataga.engine.daemon.chat.pending', lambda *a: pytest.fail('remote flushed'))
    found.watch_agents()
    found.flush_chat(ref)


def test_no_discovery_when_fleet_says_so(machine, monkeypatch):
    fleet = FakeFleet(discovery=False)
    found = machine.daemon(fleet=fleet)
    monkeypatch.setattr(found, 'discover', lambda *a: pytest.fail('discovery called'))
    called = []
    monkeypatch.setattr(found, 'read_known', lambda *a: called.append(a))
    found.poll_repository(REPOSITORY, found.engine(REPOSITORY))
    assert len(called) == 1


def test_hook_respects_discovery_permission_and_wakes_known_task(machine, monkeypatch):
    found = machine.daemon(fleet=FakeFleet(discovery=False))
    ref = Ref(REPOSITORY, 'task', '1', '')
    found.add(ref, 'test')
    found.woken.clear()
    monkeypatch.setattr(found, 'discover', lambda *a: pytest.fail('discovery called'))
    found.handle_hook('issue_comment', 'delivery', {
        'repository': {'full_name': 'acme/demo'}, 'issue': {'number': 1},
    })
    assert ref.text() in found.woken


def test_read_only_journal_for_remote(machine):
    from vataga.engine.journal import ReplicaWrite
    machine.set('[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n')
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'beta')
    machine.tracker.add(1)
    found = machine.core()
    journal = found.journal(found.engine(REPOSITORY), Ref(REPOSITORY, 'task', '1', ''))
    with pytest.raises(ReplicaWrite):
        journal.append({'step': 'worker'})
    machine.time += 1000                    # past the wait of a store made anew
    for _ in range(3):
        found.tick()
    assert machine.calls == [] and not journal.path.exists() and not machine.journal(1).path.exists()


def test_runner_has_no_notifier(machine, monkeypatch):
    fleet = FakeFleet(notify=False)
    found = machine.daemon(fleet=fleet)
    monkeypatch.setattr('vataga.engine.daemon.notify.ready', lambda *a: pytest.fail('notifier accessed'))
    found.connect_notifier()
    found.notify_owner()


def test_remote_agent_is_not_woken_after_placement_changes(machine):
    fleet = FakeFleet()
    found = machine.daemon(fleet=fleet)
    ref = Ref(REPOSITORY, 'task', '1', '')
    found.add(ref, 'test')
    found.woken.clear()
    found.flying[ref.text()] = 1
    fleet.remote = True
    found.watch_agents()
    assert ref.text() not in found.woken


def test_not_here_is_not_scrubbed(machine):
    fleet = FakeFleet(remote=True)
    found = machine.daemon(fleet=fleet)
    found.add(Ref(REPOSITORY, 'task', '1', ''), 'test')
    machine.journal(1).append({'started': 'worker', 'handle': 'old', 'source': 'engine'})
    machine.agent.pending = ['left-over']
    found.scrub_leftovers()
    assert not any('stopping' in entry for entry in machine.journal(1).read())
    assert machine.agent.scrubs == []


# ---- the lease machine in task rows

def row_map(machine, found):
    """The task rows by reference, as the daemon reads them from its own state."""
    from vataga.engine import api
    return {row.reference: row for row in api.read_rows(SimpleNamespace(daemon=found.front, loaded=found.loaded))[2]}


def test_task_rows_show_the_machine_of_the_current_lease(machine):
    from vataga.engine import fleet
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.core()
    settle(found)
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    rows = row_map(machine, found)
    assert rows[f'{REPOSITORY}#1'].machine == 'alpha'
    assert rows[f'{REPOSITORY}#2'].machine == ''                     # unleased: an empty string


def test_replacing_or_dropping_the_lease_changes_the_next_read(machine):
    from vataga.engine import fleet
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == 'alpha'
    held_leases.drop(machine.state, f'{REPOSITORY}#1')
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == ''   # dropped: no machine
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'beta', (2, 'beta'))
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == 'beta'   # replaced: the new machine


def test_tasks_and_queue_apis_expose_the_lease_machine(machine):
    from vataga.engine import api, fleet
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.core()
    settle(found)
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    server = SimpleNamespace(daemon=found.front, loaded=found.loaded)
    status, tasks = api.ROUTES[('GET', '/api/tasks')](server, {}, {}, b'')
    assert status == 200
    by = {row['ref']: row for row in tasks}
    assert by[f'{REPOSITORY}#1']['machine'] == 'alpha'
    assert by[f'{REPOSITORY}#2']['machine'] == ''
    status, queue = api.ROUTES[('GET', '/api/queue')](server, {}, {}, b'')
    assert status == 200
    assert {row['ref']: row['machine'] for row in queue['tasks']} == {f'{REPOSITORY}#1': 'alpha', f'{REPOSITORY}#2': ''}


def test_task_rows_resolve_default_and_explicit_lease_roots(machine, tmp_path, monkeypatch):
    from vataga.engine import api, daemon
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'xdg'))
    default = tmp_path / 'xdg' / 'vataga'
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.core()
    settle(found)
    held_leases.hold(default, f'{REPOSITORY}#1', 'default-host', (1, 'default-host'))
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'isolated-host', (1, 'isolated-host'))
    for state, expected in ((None, 'default-host'), (machine.state, 'isolated-host')):
        pulled, facts, _ = api.read_rows(SimpleNamespace(daemon=found.front, loaded=found.loaded))
        rows = {row.reference: row.machine for row in daemon.task_rows(found.loaded, found.engines(), state, facts)}
        assert rows == {f'{REPOSITORY}#1': expected, f'{REPOSITORY}#2': ''}


@pytest.mark.parametrize('path', ['/api/tasks', '/api/queue'])
def test_default_daemon_listener_serves_lease_machines(machine, tmp_path, monkeypatch, path):
    import json
    import urllib.error
    import urllib.request
    from vataga.engine import api
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'xdg'))
    machine.tracker.add(1)
    machine.tracker.add(2)
    machine.agent.home = lambda handle: machine.root / 'runs' / handle
    pull(machine.root, REPOSITORY)
    found = CoreDriver(machine.machine, state=None, connect=lambda loaded, name: replace(machine.connect(loaded, name), state=None), step=machine.step, clock=lambda: machine.time,
                       now=lambda: machine.clock_now, turns=1)
    settle(found)
    held_leases.hold(tmp_path / 'xdg' / 'vataga', f'{REPOSITORY}#1', 'default-host', (1, 'default-host'))
    server = api.Server(found.front, found.loaded, ports=(0, 0))
    server.start()
    try:
        request = urllib.request.Request(f'http://127.0.0.1:{server.local_port}{path}',
                                         headers={'Authorization': f'Bearer {server.token}'})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                status, body = response.status, json.load(response)
        except urllib.error.HTTPError as error:
            status, body = error.code, json.load(error)
        assert status == 200, body
        rows = body if path == '/api/tasks' else body['tasks']
        assert {row['ref']: row['machine'] for row in rows} == {f'{REPOSITORY}#1': 'default-host', f'{REPOSITORY}#2': ''}
    finally:
        server.stop()


# ---- task rows over the journals of every machine

EARLY, LATE = '2026-01-01T10:00:00+00:00', '2026-01-02T10:00:00+00:00'


def put(machine, where, number, *entries):
    """The journal of task `number` on machine `where` ("" this one), its entries with their own times."""
    import json
    from vataga.engine.fleet import replica
    root = replica.root_of(machine.state, where) if where else machine.state
    path = Journal(REPOSITORY, str(number), root).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries), encoding='utf-8')
    return path


def stepped(at):
    return {'step': 'worker', 'result': 'done', 'source': 'engine', 'at': at}


def local_time(at):
    from vataga.engine import daemon
    return daemon.at_text([{'at': at}])


def times(rows):
    """`{reference: (machine, time of the last entry)}` of the rows."""
    return {reference: (row.machine, row.since) for reference, row in rows.items()}


def test_a_remote_only_task_has_a_row(machine):
    from vataga.engine import fleet
    path = put(machine, 'beta', 1, stepped(EARLY))
    fleet.store.save_machine(machine.state, fleet.store.Machine('beta', 'synthetic', EARLY, None))     # never seen: offline
    found = machine.core()
    assert times(row_map(machine, found)) == {f'{REPOSITORY}#1': ('beta', local_time(EARLY))}
    assert not Journal(REPOSITORY, '1', machine.state).path.exists() and path.exists()


def test_a_moved_task_shows_once_from_the_lease_root(machine):
    from vataga.engine import fleet
    put(machine, 'alpha', 1, stepped(LATE))
    put(machine, 'beta', 1, stepped(EARLY))
    held_leases.hold(machine.state, f'{REPOSITORY}#1', 'beta', (1, 'beta'))
    assert times(row_map(machine, machine.core())) == {f'{REPOSITORY}#1': ('beta', local_time(EARLY))}


def test_an_older_remote_run_does_not_override_the_local_one(machine):
    put(machine, '', 1, stepped(EARLY))
    put(machine, 'beta', 1, stepped(LATE))
    assert times(row_map(machine, machine.core())) == {f'{REPOSITORY}#1': ('', local_time(EARLY))}


def test_a_remote_started_step_is_running_without_asking_the_local_agent(machine, monkeypatch):
    put(machine, 'beta', 1, {'started': 'worker', 'handle': 'far', 'source': 'engine', 'at': EARLY})
    found = machine.core()
    monkeypatch.setattr(machine.agent, 'poll', lambda handle: pytest.fail('a remote handle polled here'))
    [row] = row_map(machine, found).values()
    assert row.state == 'running'


def test_rows_write_no_replica_file(machine, monkeypatch):
    """A round pinned to a scheme this engine cannot serve leaves a notice in a local journal; a replica gets none and no local one appears."""
    from dataclasses import replace
    from vataga.engine import daemon, pin
    machine.tracker.add(1)
    found = machine.core()
    found.tick()
    facts = found.facts()
    local = Journal(REPOSITORY, '1', machine.state).path
    local.unlink()
    path = put(machine, 'beta', 1, stepped(EARLY))
    monkeypatch.setattr(pin, 'pin_of', lambda entries: object())
    monkeypatch.setattr(pin, 'refusal', lambda found: 'too new')
    before = {str(p): p.stat().st_mtime_ns for p in (machine.state / 'fleet' / 'replica').rglob('*')}
    daemon.task_rows(found.loaded, found.engines(), machine.state, facts)
    assert {str(p): p.stat().st_mtime_ns for p in (machine.state / 'fleet' / 'replica').rglob('*')} == before
    assert not local.exists() and path.exists()


def test_a_daemon_with_a_hub_port_uses_the_hub(machine):
    from vataga.engine.fleet.hub import Hub
    machine.set('[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n')
    assert isinstance(machine.core().fleet, Hub)


def test_the_start_scrub_leaves_the_folders_of_a_pulled_repository(machine):
    machine.set('[repositories.other]\nengine = "new"\ntracker = "github:acme/other"\ncore = "pull"\n')
    found = machine.core()
    found.add(Ref(REPOSITORY, 'task', '1', ''), 'test')
    Journal('other', 1, machine.state).append({'started': 'worker', 'handle': 'pulled-run', 'source': 'engine'})
    machine.agent.pending = ['pulled-run', 'left-over']
    found.scrub_leftovers()
    assert machine.agent.scrubs == [('left-over', None)]      # a run the core has not recorded yet keeps its result
