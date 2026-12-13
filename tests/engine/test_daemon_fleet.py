from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import machine, REPOSITORY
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
    assert isinstance(machine.daemon().fleet, Solo)


def test_place_is_told_the_local_slots_left_in_the_pass(machine):
    from vataga.engine.fleet.ports import Here
    fleet = FakeFleet(Here())
    found = machine.daemon(fleet=fleet)
    assert found.value('queue.parallel') == 1
    machine.tracker.add(1)
    machine.tracker.add(2)
    found.poll()
    found.dispatch()
    assert fleet.slots == [('demo#1', 1), ('demo#2', 0)]
    assert machine.calls == [1] and 'demo#2' in found.woken


def test_elsewhere_sends_and_takes_no_slot(machine):
    from vataga.engine.fleet.ports import Elsewhere, Here
    fleet = FakeFleet(Here())
    found = machine.daemon(fleet=fleet)
    machine.tracker.add(1)
    found.tick()
    assert machine.calls == [1] and found.free_slots() == 0
    fleet.placement = Elsewhere('beta')
    fleet.away.add('demo#2')
    machine.tracker.add(2)
    found.polled_at.clear()
    found.next_poll = 0
    found.tick()
    assert fleet.sent == [('demo#2', Elsewhere('beta'))]
    assert 'demo#2' not in found.busy and 'demo#2' not in found.woken and machine.calls == [1]


def test_hold_keeps_task_woken_and_logs_once(machine):
    from vataga.engine.fleet.ports import Hold
    fleet = FakeFleet(Hold('offline'))
    found = machine.daemon(fleet=fleet)
    logs = []
    found.log = logs.append
    machine.tracker.add(1)
    found.tick()
    found.tick()
    assert 'demo#1' in found.woken and machine.calls == []
    assert logs.count('demo#1: wait offline') == 1
    fleet.placement = Hold('busy')
    found.tick()
    assert logs.count('demo#1: wait busy') == 1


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


def test_read_only_journal_for_remote(machine, tmp_path, monkeypatch):
    from vataga.engine.fleet.ports import Elsewhere
    from vataga.engine.journal import ReplicaWrite
    fleet = FakeFleet(Elsewhere('beta'), remote=True, root=tmp_path / 'replica')
    found = machine.daemon(fleet=fleet)
    ref = Ref(REPOSITORY, 'task', '1', '')
    journal = found.journal(found.engine(REPOSITORY), ref)
    with pytest.raises(ReplicaWrite):
        journal.append({'step': 'worker'})
    monkeypatch.setattr(found, 'fail', lambda *a: pytest.fail('fail called for remote task'))
    monkeypatch.setattr(found, 'failed', lambda *a: pytest.fail('failed called for remote task'))
    machine.tracker.add(1)
    found.tick()
    assert fleet.sent and not journal.path.exists()


def test_runner_has_no_notifier(machine, monkeypatch):
    fleet = FakeFleet(notify=False)
    found = machine.daemon(fleet=fleet)
    monkeypatch.setattr('vataga.engine.daemon.notify.ready', lambda *a: pytest.fail('notifier accessed'))
    found.connect_notifier()
    found.notify_owner()


def test_fleet_tick_before_dispatch(machine):
    from vataga.engine.fleet.ports import Hold
    fleet = FakeFleet(Hold('wait'))
    found = machine.daemon(fleet=fleet)
    machine.tracker.add(1)
    found.tick()
    assert fleet.calls[0] == ('tick',)
    assert fleet.calls[1] == ('place', 'demo#1', False)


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


def test_not_here_is_not_orphan_scanned_or_scrubbed(machine):
    fleet = FakeFleet(remote=True)
    found = machine.daemon(fleet=fleet)
    found.orphaned = True
    found.add(Ref(REPOSITORY, 'task', '1', ''), 'test')
    machine.journal(1).append({'started': 'worker', 'handle': 'old', 'source': 'engine'})
    machine.agent.pending = ['left-over']
    found.stop_orphans()
    found.scrub_leftovers()
    assert not any('stopping' in entry for entry in machine.journal(1).read())
    assert machine.agent.scrubs == []


def test_serve_starts_and_stops_fleet_around_loop(machine, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    fleet = FakeFleet()
    found = machine.daemon(fleet=fleet, pool=ThreadPoolExecutor())
    stop = Event()
    monkeypatch.setattr('vataga.engine.daemon.api.Server', lambda *a, **kw: SimpleNamespace(start=lambda: None, stop=lambda: None))
    monkeypatch.setattr(found, 'reconcile_funnel', lambda: None)
    def tick():
        fleet.calls.append(('loop',))
        stop.set()
        found.kick.set()
    monkeypatch.setattr(found, 'tick', tick)
    found.serve(stop)
    assert fleet.calls == [('start',), ('loop',), ('stop',)]


def test_no_free_slot_leaves_blocked_task_untouched_under_solo(machine, monkeypatch):
    found = machine.daemon()
    found.log = (logs := []).append
    machine.tracker.add(1)
    found.tick()
    machine.tracker.add(2)
    found.polled_at.clear()
    found.next_poll = 0
    found.poll()
    assert found.free_slots() == 0 and 'demo#2' in found.known
    found.woken['demo#2'] = 'test'
    monkeypatch.setattr(found, 'passed_over', lambda known: pytest.fail('passed_over called'))
    monkeypatch.setattr(found, 'blocked', lambda known: pytest.fail('blocked called'))
    read = []
    monkeypatch.setattr(found, 'journal', lambda engine, ref: read.append(ref) or SimpleNamespace(read=lambda: []))
    found.dispatch()
    assert 'demo#2' in found.woken and not [r for r in read if str(r) == 'demo#2']
    assert not [line for line in logs if 'wait' in line and 'demo#2' in line]


def test_held_queue_never_places_or_sends(machine, monkeypatch):
    from vataga.engine.fleet.ports import Elsewhere
    fleet = FakeFleet(Elsewhere('beta'))
    found = machine.daemon(fleet=fleet)
    machine.tracker.add(1)
    monkeypatch.setattr(found, 'may_start', lambda: False)
    found.tick()
    assert 'demo#1' in found.woken
    assert fleet.sent == [] and not [c for c in fleet.calls if c[0] == 'place']


def test_elsewhere_sends_with_no_free_slot(machine):
    from vataga.engine.fleet.ports import Elsewhere, Here
    fleet = FakeFleet(Here())
    found = machine.daemon(fleet=fleet)
    machine.tracker.add(1)
    found.tick()
    assert machine.calls == [1] and found.free_slots() == 0
    machine.tracker.add(2)
    found.polled_at.clear()
    found.next_poll = 0
    found.tick()
    assert 'demo#2' in found.woken and machine.calls == [1]      # Here at no slot: stays woken
    fleet.placement = Elsewhere('beta')
    found.tick()
    assert fleet.sent == [('demo#2', Elsewhere('beta'))] and 'demo#2' not in found.woken
    assert machine.calls == [1]


def test_blocked_unbegun_leaves_woken_before_place(machine, monkeypatch):
    from vataga.engine.fleet.ports import Hold
    fleet = FakeFleet(Hold('offline'))
    found = machine.daemon(fleet=fleet)
    found.log = (logs := []).append
    machine.tracker.add(1)
    found.poll()
    found.woken['demo#1'] = 'test'
    monkeypatch.setattr(found, 'blocked', lambda known: True)
    found.dispatch()
    assert 'demo#1' not in found.woken
    assert not [c for c in fleet.calls if c[0] == 'place']
    assert not [line for line in logs if 'wait' in line]


# ---- the lease machine in task rows

def row_map(machine, found):
    """The task rows by reference, as the daemon reads them from its own state."""
    from vataga.engine import daemon
    return {row.reference: row for row in daemon.task_rows(found.loaded, found.engines(), machine.state, found.facts())}


def test_task_rows_show_the_machine_of_the_current_lease(machine):
    from vataga.engine import fleet
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.daemon()
    found.tick()
    fleet.store.grant(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    rows = row_map(machine, found)
    assert rows[f'{REPOSITORY}#1'].machine == 'alpha'
    assert rows[f'{REPOSITORY}#2'].machine == ''                     # unleased: an empty string


def test_replacing_or_dropping_the_lease_changes_the_next_read(machine):
    from vataga.engine import fleet
    machine.tracker.add(1)
    found = machine.daemon()
    found.tick()
    fleet.store.grant(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == 'alpha'
    fleet.store.drop_lease(machine.state, f'{REPOSITORY}#1')
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == ''   # dropped: no machine
    fleet.store.grant(machine.state, f'{REPOSITORY}#1', 'beta', (2, 'beta'))
    assert row_map(machine, found)[f'{REPOSITORY}#1'].machine == 'beta'   # replaced: the new machine


def test_tasks_and_queue_apis_expose_the_lease_machine(machine):
    from vataga.engine import api, fleet
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.daemon()
    found.tick()
    fleet.store.grant(machine.state, f'{REPOSITORY}#1', 'alpha', (1, 'alpha'))
    server = SimpleNamespace(daemon=found, loaded=found.loaded)
    status, tasks = api.ROUTES[('GET', '/api/tasks')](server, {}, {}, b'')
    assert status == 200
    by = {row['ref']: row for row in tasks}
    assert by[f'{REPOSITORY}#1']['machine'] == 'alpha'
    assert by[f'{REPOSITORY}#2']['machine'] == ''
    status, queue = api.ROUTES[('GET', '/api/queue')](server, {}, {}, b'')
    assert status == 200
    assert {row['ref']: row['machine'] for row in queue['tasks']} == {f'{REPOSITORY}#1': 'alpha', f'{REPOSITORY}#2': ''}


def test_task_rows_resolve_default_and_explicit_lease_roots(machine, tmp_path, monkeypatch):
    from vataga.engine import daemon, fleet
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'xdg'))
    default = tmp_path / 'xdg' / 'vataga'
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = machine.daemon()
    found.tick()
    fleet.store.grant(default, f'{REPOSITORY}#1', 'default-host', (1, 'default-host'))
    fleet.store.grant(machine.state, f'{REPOSITORY}#1', 'isolated-host', (1, 'isolated-host'))
    for state, expected in ((None, 'default-host'), (machine.state, 'isolated-host')):
        rows = {row.reference: row.machine for row in daemon.task_rows(found.loaded, found.engines(), state, found.facts())}
        assert rows == {f'{REPOSITORY}#1': expected, f'{REPOSITORY}#2': ''}


@pytest.mark.parametrize('path', ['/api/tasks', '/api/queue'])
def test_default_daemon_listener_serves_lease_machines(machine, tmp_path, monkeypatch, path):
    import json
    import urllib.error
    import urllib.request
    from vataga.engine import api, daemon, fleet
    from tests.engine.test_daemon import Inline
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'xdg'))
    machine.tracker.add(1)
    machine.tracker.add(2)
    found = daemon.Daemon(machine.machine, state=None, connect=machine.connect, step=machine.step,
                          pool=Inline(), clock=lambda: machine.time, now=lambda: machine.clock_now, log=lambda text: None)
    found.tick()
    fleet.store.grant(tmp_path / 'xdg' / 'vataga', f'{REPOSITORY}#1', 'default-host', (1, 'default-host'))
    server = api.Server(found, found.loaded, ports=(0, 0))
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
