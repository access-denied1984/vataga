"""The repository itself keeps the import rules of `docs/adr/0002-new-code-by-context.md`; the normal run and CI run this."""
from pathlib import Path

from tests.product import boundaries

ROOT = Path(__file__).resolve().parents[2]


def test_contexts_file_lists_modules_and_legacy():
    modules, legacy = boundaries.read_contexts((ROOT / "product" / "contexts.md").read_text("utf-8"))
    assert "vataga.plan" in modules
    assert {"vataga.engine", "vataga.cli"} <= set(legacy)


def test_the_repository_keeps_the_import_rules(tmp_path):
    passed, output = boundaries.check(ROOT, ROOT / "product" / "contexts.md", tmp_path)
    assert passed, output
