from types import SimpleNamespace

import pytest

from vataga.engine import inputs, run


def test_handleless_role_start_is_aborted():
    found = run.role_recover(SimpleNamespace(), 'worker', [{'started': 'worker'}])
    assert isinstance(found, run.Aborted)
    assert found.reason == 'role preparation did not launch'


def test_waits_are_per_token_and_restart_after_progress():
    class Journal:
        def __init__(self): self.entries = []
        def read(self): return self.entries
        def append(self, entry): self.entries.append(entry)
    journal = Journal()
    ctx = SimpleNamespace(journal=journal, token='a', do='', args={})
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    ctx.token = 'b'
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    ctx.token = 'a'
    journal.append({'started': 'worker', 'handle': 'h', 'token': 'a'})
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    assert [e.get('token') for e in journal.entries if 'waiting' in e] == ['a', 'b', 'a']


@pytest.mark.parametrize('closing', [{'ended': 'done'}, {'restart': True}, {'action': 'stop'}])
def test_a_wait_of_a_closed_round_does_not_hide_a_new_one(closing):
    entries = []
    ctx = SimpleNamespace(journal=SimpleNamespace(read=lambda: entries, append=entries.append), token='', do='', args={})
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    entries.append(closing)
    run.journal_waiting(ctx, 'worker', 'offline', {'waiting_for': 'tracker_read'})
    assert len([e for e in entries if 'waiting' in e]) == 2


@pytest.mark.parametrize('error, wait', [(inputs.TrackerUnavailable('offline'), {'waiting_for': 'tracker_read'}),
                                         (inputs.InputUnavailable('git failed'), {})])
def test_only_a_failed_tracker_read_is_a_tracker_wait(monkeypatch, error, wait):
    def fail(*args):
        raise error
    for name in ('workspace', 'remote_head', 'snapshot_of'):
        monkeypatch.setattr(run, name, lambda *args: None)
    monkeypatch.setattr(run, 'live_check_env', fail)
    ctx = SimpleNamespace(flow=SimpleNamespace(role_of_node=lambda step: step), branch=None)
    found = run.role_run(ctx, 'worker')
    assert (found.note, found.wait) == (str(error), wait)


def test_closing_a_handleless_start_spends_no_failure_round():
    from vataga.engine import daemon
    entries = [{'step': 'worker', 'result': 'failed'}]
    ctx = SimpleNamespace(journal=SimpleNamespace(read=lambda: entries, append=entries.append), token='', do='', args={})
    run.settle(ctx, 'worker', run.role_recover(SimpleNamespace(), 'worker', [{'started': 'worker'}]))
    assert daemon.failures(entries, 'worker') == 1
    entries.append({'started': 'worker', 'handle': 'h'})
    assert daemon.failures(entries, 'worker') == 1
    run.settle(ctx, 'worker', run.Aborted('refused'))
    assert daemon.failures(entries, 'worker') == 2
