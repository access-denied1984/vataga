"""The cache: what a key is, when an entry is stale, what a read and a write do to the store."""
import pytest

from vataga.intake.adapters.store import FactStore
from vataga.intake.application.cache import facts_of, mark_written
from vataga.intake.application.passes import apply_read, plan_pass
from vataga.intake.domain.cache import Key, NeedsFacts, stale, lifetime

TASK = Key("tracker", "task", (1,))
QUEUE = Key("tracker", "queue", ())
PR = Key("host", "pr_for_branch", ("feat/1",))


@pytest.fixture
def store(tmp_path):
    found = FactStore(tmp_path / "core.db")
    yield found
    found.close()


def test_a_key_is_its_text_and_back():
    assert Key.of(PR.text()) == PR
    assert Key.of(Key("git", "fetch", ("a", "b")).text()).args == ("a", "b")


def test_needs_facts_passes_every_except_exception():
    with pytest.raises(NeedsFacts):
        try:
            raise NeedsFacts("github", [TASK])
        except Exception:       # must not catch it
            pytest.fail("caught")


@pytest.mark.parametrize("read_at, listed_at, marked, now, stale_", [
    (100, None, False, 150, False),     # younger than max_age
    (100, None, False, 1100, True),     # older
    (100, 1000, False, 1100, False),    # a list answered it since
    (100, None, True, 101, True),       # an event or a write marked it
])
def test_an_entry_is_stale(read_at, listed_at, marked, now, stale_):
    assert stale(read_at, listed_at, marked, now, 900) is stale_


def test_a_value_that_is_not_final_lives_one_poll_interval():
    class Pending:
        pass
    assert lifetime(Key("host", "checks", ("abc",)), "pending", 900, 60) == 60
    assert lifetime(Key("host", "checks", ("abc",)), "passed", 900, 60) == 900
    assert lifetime(Key("host", "branch_head", ("develop",)), "abc", 900, 60) == 60
    assert lifetime(TASK, object(), 900, 60) == 900


def test_a_read_fills_the_entry_and_a_list_fills_what_it_answers(store):
    changed = apply_read(store, "github", QUEUE, ["row"], None, 10.0, {TASK: "one", PR: None})
    assert changed == []
    assert store.entry(TASK).value == "one" and store.entry(TASK).listed_at == 10.0
    assert store.entry(PR).value is None and store.entry(PR).read_at == 10.0


def test_a_changed_value_readies_its_readers_and_an_equal_one_the_waiting(store):
    apply_read(store, "github", TASK, "one", None, 1.0, {})
    store.add_reader(TASK, "app#1")
    store.add_wanted(PR, "app#2", 2.0)
    store.add_wanted(TASK, "app#3", 2.0)
    assert apply_read(store, "github", TASK, "two", None, 3.0, {}) == [("app#1", "changed"), ("app#3", "changed")]
    store.add_wanted(TASK, "app#3", 4.0)
    assert apply_read(store, "github", TASK, "two", None, 5.0, {}) == [("app#3", "read")]
    assert store.wanted() == [(PR, "app#2")]


def test_a_pass_plans_the_lists_then_the_wanted_stale_keys_once(store):
    apply_read(store, "github", TASK, "one", None, 1.0, {})
    store.add_wanted(TASK, "app#1", 2.0)
    store.add_wanted(PR, "app#1", 2.0)
    store.add_wanted(PR, "app#2", 2.0)
    store.mark_stale([TASK])
    assert plan_pass(store, "github", [QUEUE], 3.0) == [QUEUE, PR, TASK]


def test_a_fresh_wanted_key_is_not_read_again(store):
    apply_read(store, "github", TASK, "one", None, 1.0, {})
    store.add_wanted(TASK, "app#1", 2.0)
    assert plan_pass(store, "github", [], 3.0, max_age=900) == []


def test_a_write_makes_what_it_touched_stale(store):
    other = Key("tracker", "task", (2,))
    for key in (TASK, other, QUEUE, PR):
        apply_read(store, "github", key, "v", None, 1.0, {})
    mark_written(store, "github", ["issue:1"])
    assert [key for key in (TASK, other, QUEUE, PR) if store.entry(key).stale] == [TASK, QUEUE]
    mark_written(store, "github", ["branch:feat/1"])
    assert store.entry(PR).stale


def test_a_write_to_a_branch_makes_the_cached_pr_of_that_branch_stale(store):
    from vataga.engine.ports import Pr
    mine = Key("host", "pr", (7,))
    other = Key("host", "pr", (8,))
    apply_read(store, "github", mine, Pr(7, "open", "aaa", "main", "feat/1"), None, 1.0, {})
    apply_read(store, "github", other, Pr(8, "open", "bbb", "main", "feat/2"), None, 1.0, {})
    mark_written(store, "github", ["branch:feat/1"])
    assert store.entry(mine).stale
    assert not store.entry(other).stale


def test_the_facts_of_a_reference_are_what_it_read(store):
    apply_read(store, "github", TASK, "one", None, 1.0, {})
    store.add_reader(TASK, "app#1")
    assert facts_of(store, "app#1") == {TASK.text(): "one"}
    assert facts_of(store, "app#9") is None


def test_a_store_written_before_keys_named_a_repository_is_read_anew_and_keeps_its_waits(tmp_path):
    path = tmp_path / "core.db"
    old = FactStore(path)
    db, was = old.connection(), '["tracker","task",[1]]'
    db.execute("INSERT INTO facts (key, source, value, read_at) VALUES (?, 'github', NULL, 1.0)", (was,))
    db.execute("INSERT INTO readers VALUES (?, 'o/a#1')", (was,))
    for reference in ("o/a#1", "o/b#1", ""):       # "": a read no task waited for
        db.execute("INSERT INTO wanted VALUES (?, ?, 2.0)", (was, reference))
    old.close()
    found = FactStore(path)
    a, b = (Key("tracker", "task", (1,), name) for name in ("o/a", "o/b"))
    assert found.keys() == []
    assert found.wanted() == [(a, "o/a#1"), (b, "o/b#1")]
    assert found.readers(a) == ["o/a#1"]
    found.close()
