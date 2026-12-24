"""The shipped roles that file tasks say the size of a task as product/glossary.md does."""

from pathlib import Path

ROLES = Path(__file__).resolve().parents[2] / "vataga" / "shipped" / "roles"


def test_the_roles_that_file_tasks_are_told_the_largest_size():
    for name in ("triage.md", "splitter.md"):
        text = " ".join((ROLES / name).read_text(encoding="utf-8").split())
        assert "`size` is `s` (one step or one module) or `m` (two to four steps)." in text, name
        assert "`l`" not in text, name
        assert "at most four steps" in text, name
        assert "each with a result of its own, also when it is one mechanism" in text, name
        assert "The part that comes later says in its body what it builds on" in text, name
        assert "Do not cut a remainder that is one mechanism" not in text, name
