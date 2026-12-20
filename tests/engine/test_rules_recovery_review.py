from types import SimpleNamespace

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


def test_git_input_failure_is_not_a_tracker_wait():
    assert getattr(inputs.InputUnavailable('git failed'), 'waiting_for', None) != 'tracker_read'
