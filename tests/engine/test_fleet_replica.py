"""Journal replication preserves bytes, offsets and progress across polls."""
import pytest

from vataga.engine.fleet import replica


def journal(state, name, data):
    path = state / 'journal' / 'owner' / 'app' / f'{name}.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_replica_byte_identical(tmp_path):
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    data = '{"text":"привет"}\n{"a": 1}\n'.encode()
    journal(source, '1', data)
    batch = replica.pending(source, {}, 4096)
    assert replica.append(hub, 'beta', batch) == {'owner/app#1': len(data)}
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == data
    assert replica.roots(hub) == [('', hub), ('beta', replica.root_of(hub, 'beta'))]


def test_offset_mismatch_ignored_and_acked_size(tmp_path):
    batch = [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'lines': ['{}\n']}]
    assert replica.append(tmp_path, 'beta', batch) == {'owner/app#1': 3}
    batch[0]['offset'] = 1
    assert replica.append(tmp_path, 'beta', batch) == {'owner/app#1': 3}
    assert (replica.root_of(tmp_path, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b'{}\n'


def test_partial_last_line_not_sent(tmp_path):
    journal(tmp_path, '1', b'{}\n{"unfinished"')
    assert replica.pending(tmp_path, {}, 4096)[0]['lines'] == ['{}\n']


def test_batch_limit(tmp_path):
    journal(tmp_path, '1', b'123\n456\n789\n')
    batch = replica.pending(tmp_path, {}, 8)
    assert batch[0]['lines'] == ['123\n', '456\n']


def test_line_longer_than_batch_sent_alone(tmp_path):
    journal(tmp_path, '1', b'123456789\n')
    journal(tmp_path, '2', b'{}\n')
    batch = replica.pending(tmp_path, {}, 4)
    assert len(batch) == 1 and batch[0]['lines'] == ['123456789\n']


def test_round_robin_no_starvation(tmp_path):
    journal(tmp_path, '1', b'111\n111\n111\n')
    journal(tmp_path, '2', b'222\n222\n')
    first = replica.pending(tmp_path, {}, 4)
    second = replica.pending(tmp_path, {'owner/app#1': 4}, 4)
    assert first[0]['name'] == '1' and second[0]['name'] == '2'


def test_resend_after_lost_answer_not_duplicated(tmp_path):
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    journal(source, '1', b'{}\n')
    batch = replica.pending(source, {}, 4096)
    replica.append(hub, 'beta', batch)
    ack = replica.append(hub, 'beta', batch)
    assert ack == {'owner/app#1': 3}
    assert replica.pending(source, ack, 4096) == []
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b'{}\n'


def test_notices_journal_replicated(tmp_path):
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    data = b'{"asked":"help"}\n'
    journal(source, '0', data)
    batch = replica.pending(source, {}, 4096)
    assert batch[0]['name'] == '0'
    assert replica.append(hub, 'beta', batch) == {'owner/app#0': len(data)}
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/0.jsonl').read_bytes() == data


def test_large_line_after_small_journal_is_not_starved(tmp_path):
    journal(tmp_path, '1', b'1\n' * 10)
    journal(tmp_path, '2', b'2' * 8 + b'\n')
    journal(tmp_path, '3', b'3\n' * 10)
    first = replica.pending(tmp_path, {}, 4)
    second = replica.pending(tmp_path, {'owner/app#1': 4}, 4)
    assert first[0]['name'] == '1'
    assert len(second) == 1 and second[0]['name'] == '2'


def test_replica_rejects_paths_outside_machine_root(tmp_path):
    batch = [{'repository': '../escape', 'name': '1', 'offset': 0, 'lines': ['{}\n']},
             {'repository': 'owner/app', 'name': '../escape', 'offset': 0, 'lines': ['{}\n']}]
    assert replica.append(tmp_path, 'beta', batch) == {}
    assert replica.append(tmp_path, '../escape', batch) == {}
    assert not (tmp_path / 'fleet/escape').exists()


def test_large_line_after_short_line_gets_next_poll(tmp_path):
    journal(tmp_path, '1', b'1\n' * 10)
    journal(tmp_path, '2', b'2' * 8 + b'\n')
    journal(tmp_path, '3', b'3\n' * 10)
    first = replica.pending(tmp_path, {}, 3)
    second = replica.pending(tmp_path, {'owner/app#1': 2, 'owner/app#3': 2}, 3)
    assert first[0]['name'] == '1'
    assert second[0]['name'] == '2'


def test_oversized_line_not_skipped_when_other_lines_fit(tmp_path):
    journal(tmp_path, '1', b'1\n')
    journal(tmp_path, '2', b'2' * 8 + b'\n')
    journal(tmp_path, '3', b'3\n')
    replica.pending(tmp_path, {}, 4)
    second = replica.pending(tmp_path, {}, 4)
    assert len(second) == 1 and second[0]['name'] == '2'


def test_interrupted_replica_write_recovers_complete_lines(tmp_path):
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    data = '{}\n{"text":"привет"}\n'.encode()
    journal(source, '1', data)
    batch = replica.pending(source, {}, 4096)
    path = replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl'
    path.parent.mkdir(parents=True)
    path.write_bytes(data[:13])  # Interrupted in the first UTF-8 character.
    ack = replica.append(hub, 'beta', batch)
    assert ack == {'owner/app#1': 3}
    retry = replica.pending(source, ack, 4096)
    assert replica.append(hub, 'beta', retry) == {'owner/app#1': len(data)}
    assert path.read_bytes() == data


def test_set_aside_moves_the_replica_folder_aside(tmp_path):
    hub = tmp_path / 'hub'
    replica.append(hub, 'beta', [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'lines': ['{}\n']}])
    moved = replica.set_aside(hub, 'beta', 'new-epoch')
    assert moved is not None and moved.is_dir()
    assert moved.parent == hub / 'fleet' / 'replica-aside'
    assert moved.name.startswith('beta-') and moved.name.endswith('-new-epoch')
    assert (moved / 'journal/owner/app/1.jsonl').read_bytes() == b'{}\n'
    assert not replica.root_of(hub, 'beta').exists()
    assert replica.roots(hub) == [('', hub)]            # the aside folder is never read back


def test_set_aside_with_nothing_to_move(tmp_path):
    hub = tmp_path / 'hub'
    assert replica.set_aside(hub, 'beta', 'new-epoch') is None
    replica.append(hub, 'beta', [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'lines': ['{}\n']}])
    assert replica.set_aside(hub, '../escape', 'new-epoch') is None
    assert replica.set_aside(hub, 'Beta', 'new-epoch') is None
    assert not (hub / 'fleet' / 'replica-aside').exists()
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b'{}\n'


def test_shrunken_journal_is_sent_again_from_zero(tmp_path):
    source = tmp_path / 'source'
    journal(source, '1', b'{}\n{"a":1}\n')
    acked = {'owner/app#1': 8}
    journal(source, '1', b'{}\n')                      # the journal is below its acknowledged offset
    assert replica.pending(source, acked, 4096) == [
        {'repository': 'owner/app', 'name': '1', 'offset': 0, 'reset': True, 'lines': ['{}\n']}]


def test_reset_item_rewrites_the_replica_from_zero(tmp_path):
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    journal(source, '1', b'{"a":1}\n{"a":2}\n')
    replica.append(hub, 'beta', replica.pending(source, {}, 4096))    # the hub's replica: 16 bytes
    acked = {'owner/app#1': 16}
    journal(source, '1', b'{"b":1}\n')                                # the runner's journal shrank below the ack
    batch = replica.pending(source, acked, 4096)
    assert batch == [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'reset': True, 'lines': ['{"b":1}\n']}]
    assert replica.append(hub, 'beta', batch) == {'owner/app#1': 8}
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b'{"b":1}\n'
    aside = sorted((hub / 'fleet' / 'replica-aside').iterdir())
    assert [one.read_bytes() for one in aside] == [b'{"a":1}\n{"a":2}\n']   # nothing is deleted, only moved aside


@pytest.mark.parametrize("shrunken", [b"", b'{"a"'], ids=["empty", "only a partial line"])
def test_journal_shrunken_without_a_complete_line_still_resets(tmp_path, shrunken):
    """A journal below its acknowledged offset sends a reset item even with no line to send, so the ack drops to 0 and
    the journal growing again is sent from 0 instead of resuming mid-file."""
    source, hub = tmp_path / 'source', tmp_path / 'hub'
    journal(source, '1', b'{"a":1}\n')
    replica.append(hub, 'beta', replica.pending(source, {}, 4096))    # the hub's replica: 8 bytes
    journal(source, '1', shrunken)                                    # the journal shrank below the ack, no complete line left
    batch = replica.pending(source, {'owner/app#1': 8}, 4096)
    assert batch == [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'reset': True, 'lines': []}]
    assert replica.append(hub, 'beta', batch) == {'owner/app#1': 0}   # the old replica file moved aside, the fresh one is empty
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b''
    journal(source, '1', b'{"b":1}\n')                                # the journal grows again
    batch = replica.pending(source, {'owner/app#1': 0}, 4096)
    assert batch == [{'repository': 'owner/app', 'name': '1', 'offset': 0, 'lines': ['{"b":1}\n']}]
    assert replica.append(hub, 'beta', batch) == {'owner/app#1': 8}
    assert (replica.root_of(hub, 'beta') / 'journal/owner/app/1.jsonl').read_bytes() == b'{"b":1}\n'
