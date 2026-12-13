"""The physical journals of every machine and the one a reference is read from."""
import json
import os

import pytest

from vataga.engine.fleet import replica, roots
from vataga.engine.fleet.store import Lease
from vataga.engine.journal import Journal, ReadOnly, ReplicaWrite

REFERENCE = 'owner/app#1'


def write(state, machine, *ats, name='1', tail=''):
    root = replica.root_of(state, machine) if machine else state
    path = Journal('owner/app', name, root).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps({'step': 'worker', 'at': at}) + '\n' for at in ats) + tail, encoding='utf-8')
    return path


def lease(machine):
    return Lease(REFERENCE, machine, (1, 'hub'), '', '')


def pick(state, held=None, local='hub'):
    found = roots.selected(state, REFERENCE, roots.physical(state), held, local)
    return None if found is None else found.machine


EARLY, LATE = '2026-01-01T10:00:00+00:00', '2026-01-02T10:00:00+00:00'


def test_physical_lists_every_journal_of_every_root_but_the_notices(tmp_path):
    write(tmp_path, '', EARLY)
    write(tmp_path, 'beta', EARLY)
    write(tmp_path, 'alpha', EARLY, name='2')
    write(tmp_path, 'alpha', EARLY, name='0')
    assert roots.physical(tmp_path) == [
        roots.Physical('', 'owner/app', '1', tmp_path),
        roots.Physical('alpha', 'owner/app', '2', replica.root_of(tmp_path, 'alpha')),
        roots.Physical('beta', 'owner/app', '1', replica.root_of(tmp_path, 'beta'))]


def test_nothing_is_selected_without_a_journal(tmp_path):
    write(tmp_path, '', EARLY, name='2')
    assert pick(tmp_path) is None
    assert pick(tmp_path, lease('beta')) is None


def test_the_lease_machine_wins_when_its_journal_exists(tmp_path):
    write(tmp_path, '', LATE)
    write(tmp_path, 'alpha', LATE)
    write(tmp_path, 'beta', EARLY)
    assert pick(tmp_path, lease('beta')) == 'beta'
    assert pick(tmp_path, lease('hub')) == ''           # the lease of this machine is the local journal
    assert pick(tmp_path, lease('gamma')) == ''         # no journal there: the local one


def test_the_local_journal_wins_over_a_replica(tmp_path):
    write(tmp_path, '', EARLY)
    write(tmp_path, 'beta', LATE)
    assert pick(tmp_path) == ''


def test_the_replica_with_the_newest_last_complete_entry_wins(tmp_path):
    write(tmp_path, 'alpha', LATE, EARLY)
    write(tmp_path, 'beta', EARLY, '2026-01-01T13:00:00+00:00', tail='{"at": "2027-01-01')
    write(tmp_path, 'gamma', '2026-01-01T13:30:00+02:00')     # 11:30 UTC
    write(tmp_path, 'delta')                                  # empty: older than any entry
    assert pick(tmp_path) == 'beta'


@pytest.mark.parametrize('order', [1, -1])
def test_equal_times_pick_the_same_machine_in_any_order(tmp_path, order):
    write(tmp_path, 'beta', LATE)
    write(tmp_path, 'alpha', LATE)
    found = roots.physical(tmp_path)[::order]
    assert roots.selected(tmp_path, REFERENCE, found, None, 'hub').machine == 'alpha'


def test_an_unreadable_replica_is_not_skipped(tmp_path):
    write(tmp_path, 'alpha', LATE)
    write(tmp_path, 'beta', EARLY).write_text('not json\n{}\n', encoding='utf-8')
    with pytest.raises(ValueError):
        pick(tmp_path)


def test_a_replica_journal_is_read_only(tmp_path):
    write(tmp_path, '', EARLY)
    path = write(tmp_path, 'beta', LATE)
    before = os.stat(path).st_mtime_ns
    local, remote = map(roots.journal_of, roots.physical(tmp_path))
    assert not isinstance(local, ReadOnly) and local.path == Journal('owner/app', '1', tmp_path).path
    assert remote.path == path and remote.read()[0]['at'] == LATE
    with pytest.raises(ReplicaWrite):
        remote.append({'step': 'worker'})
    assert os.stat(path).st_mtime_ns == before


def test_a_last_line_cut_inside_a_character_is_not_a_complete_entry(tmp_path):
    path = write(tmp_path, 'alpha', EARLY)
    with path.open('ab') as file:
        file.write('{"text": "п'.encode()[:-1])
    write(tmp_path, 'beta', LATE)
    assert pick(tmp_path) == 'beta'
    assert [entry['at'] for entry in Journal('owner/app', '1', replica.root_of(tmp_path, 'alpha')).read()] == [EARLY]
