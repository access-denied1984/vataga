"""The task facts the core keeps for its task list."""
from types import SimpleNamespace

from vataga.dispatch.adapters import facts
from vataga.engine import store


def test_no_file_is_no_facts(tmp_path):
    assert facts.load(tmp_path) == {}


def test_a_read_that_fails_keeps_what_was_read_before(tmp_path, monkeypatch):
    kept = store.Entry(None, None, 5.0)
    facts.save(tmp_path, {"demo#1": kept, "other#1": kept})
    lines = []

    def refused(engine, ref, now):
        raise OSError("no answer")

    monkeypatch.setattr(facts, "read_one", refused)
    facts.record(tmp_path, SimpleNamespace(repository="demo"), [SimpleNamespace(text=lambda: "demo#1")], 10.0, lines.append)

    assert facts.load(tmp_path) == {"demo#1": kept, "other#1": kept}
    assert lines == ["core: demo#1: the facts are not read: no answer"]
