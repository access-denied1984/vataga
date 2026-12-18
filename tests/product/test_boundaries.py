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


def test_every_legacy_path_and_the_parent_of_every_module_exist():
    modules, legacy = boundaries.read_contexts((ROOT / "product" / "contexts.md").read_text("utf-8"))
    assert [name for name in legacy if not boundaries.exists(ROOT, name)] == []
    assert [m for m in modules if not boundaries.exists(ROOT, m.rsplit(".", 1)[0])] == []


def test_real_contexts_file_runs_against_a_tree_with_a_plan_domain(tmp_path):
    tree = tmp_path / "tree"
    modules, legacy = boundaries.read_contexts((ROOT / "product" / "contexts.md").read_text("utf-8"))
    for name in legacy:
        base = tree.joinpath(*name.split("."))
        if ROOT.joinpath(*name.split(".")).is_dir():
            base.mkdir(parents=True, exist_ok=True)
            (base / "__init__.py").touch()
        else:
            base.parent.mkdir(parents=True, exist_ok=True)
            base.with_suffix(".py").touch()
    (tree / "vataga" / "__init__.py").touch()
    for layer in ("domain", "application"):
        (tree / "vataga" / "plan" / layer).mkdir(parents=True)
        (tree / "vataga" / "plan" / layer / "__init__.py").touch()
    (tree / "vataga" / "plan" / "__init__.py").touch()
    work = tmp_path / "work"
    work.mkdir()
    passed, output = boundaries.check(tree, ROOT / "product" / "contexts.md", work)
    assert passed, output


def test_a_domain_importing_its_own_sibling_module_is_not_a_legacy_import(tmp_path):
    tree = tmp_path / "tree"
    modules, legacy = boundaries.read_contexts((ROOT / "product" / "contexts.md").read_text("utf-8"))
    (tree / "vataga" / "engine").mkdir(parents=True)
    (tree / "vataga" / "engine" / "__init__.py").touch()
    (tree / "vataga" / "__init__.py").touch()
    domain = tree / "vataga" / "plan" / "domain"
    domain.mkdir(parents=True)
    (tree / "vataga" / "plan" / "__init__.py").touch()
    (domain / "__init__.py").touch()
    (tree / "vataga" / "plan" / "shared.py").touch()
    (domain / "goal.py").write_text("from vataga.plan.domain import horizon\nfrom vataga.plan import shared\n", "utf-8")
    (domain / "horizon.py").touch()
    work = tmp_path / "work"
    work.mkdir()
    passed, output = boundaries.check(tree, ROOT / "product" / "contexts.md", work)
    assert passed, output


def test_domain_import_of_legacy_root_is_reported(tmp_path):
    tree = tmp_path / "tree"
    domain = tree / "vataga" / "plan" / "domain"
    domain.mkdir(parents=True)
    for package in (tree / "vataga", tree / "vataga" / "plan", domain):
        (package / "__init__.py").touch()
    (domain / "goal.py").write_text("import vataga\n", "utf-8")
    work = tmp_path / "work"
    work.mkdir()
    passed, output = boundaries.check(tree, ROOT / "product" / "contexts.md", work)
    assert not passed
    assert "the domain layer of plan does not import legacy code" in output
    assert "vataga.plan.domain.goal -> vataga" in output


def test_layer_initializer_import_of_legacy_root_is_reported(tmp_path):
    for layer in ("domain", "application"):
        tree = tmp_path / layer / "tree"
        source = tree / "vataga" / "plan" / layer
        source.mkdir(parents=True)
        for package in (tree / "vataga", tree / "vataga" / "plan"):
            (package / "__init__.py").touch()
        (source / "__init__.py").write_text("import vataga\n", "utf-8")
        work = tmp_path / layer / "work"
        work.mkdir()
        passed, output = boundaries.check(tree, ROOT / "product" / "contexts.md", work)
        assert not passed, output
        assert f"the {layer} layer of plan does not import legacy code" in output
        assert f"vataga.plan.{layer} -> vataga" in output


def test_unlisted_code_folders_fail_even_without_import_contracts(tmp_path):
    package = tmp_path / "app"
    (package / "extra" / "nested").mkdir(parents=True)
    (package / "extra" / "nested" / "code.py").touch()
    contexts = tmp_path / "contexts.md"
    contexts.write_text('| Context | Kind | Module | What |\n| plan | core | `app/plan` | |\n', 'utf-8')
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert 'app/extra' in output


def test_listed_and_non_code_folders_are_allowed(tmp_path):
    package = tmp_path / "app"
    for name in ("plan", "old", "assets", "__pycache__"):
        (package / name).mkdir(parents=True)
    (package / "plan" / "code.py").touch()
    (package / "old" / "code.py").touch()
    (package / "assets" / "readme.txt").touch()
    contexts = tmp_path / "contexts.md"
    contexts.write_text('| plan | core | `app/plan` | |\n## Legacy\n- `app/old`\n', 'utf-8')
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_unlisted_sibling_of_nested_module_is_reported(tmp_path):
    extra = tmp_path / 'app' / 'group' / 'extra'
    extra.mkdir(parents=True)
    (extra / 'code.py').touch()
    contexts = tmp_path / 'contexts.md'
    contexts.write_text('| plan | core | `app/group/plan` | |\n', 'utf-8')
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert 'app/group/extra' in output


def test_unlisted_top_level_code_folder_is_reported(tmp_path):
    extra = tmp_path / 'extra'
    extra.mkdir()
    (extra / 'code.py').touch()
    contexts = tmp_path / 'contexts.md'
    contexts.write_text('| plan | core | `app/plan` | |\n', 'utf-8')
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert 'extra' in output


def test_real_contexts_reject_unlisted_folder_beneath_root_initializer(tmp_path):
    tree = tmp_path / 'tree'
    extra = tree / 'vataga' / 'extra'
    extra.mkdir(parents=True)
    (tree / 'vataga' / '__init__.py').touch()
    (extra / 'code.py').touch()
    passed, output = boundaries.check(tree, ROOT / 'product' / 'contexts.md', tmp_path)
    assert not passed
    assert 'vataga/extra' in output


def test_legacy_file_does_not_authorize_same_named_code_folder(tmp_path):
    tree = tmp_path / 'tree'
    folder = tree / 'vataga' / 'cli'
    folder.mkdir(parents=True)
    (tree / 'vataga' / 'cli.py').touch()
    (folder / 'code.py').touch()
    passed, output = boundaries.check(tree, ROOT / 'product' / 'contexts.md', tmp_path)
    assert not passed
    assert 'vataga/cli' in output


def test_unlisted_folders_under_development_trees_are_reported(tmp_path):
    contexts = tmp_path / 'contexts.md'
    contexts.write_text('| plan | core | `app/plan` | |\n', 'utf-8')
    for parent in ('tests', 'scripts', 'tools', 'plugins'):
        folder = tmp_path / parent / 'new_feature'
        folder.mkdir(parents=True)
        (folder / 'code.py').touch()
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    for parent in ('tests', 'scripts', 'tools', 'plugins'):
        assert f'{parent}/new_feature' in output


def test_unlisted_javascript_folder_is_reported(tmp_path):
    folder = tmp_path / 'app' / 'extra'
    folder.mkdir(parents=True)
    (folder / 'plugin.js').touch()
    contexts = tmp_path / 'contexts.md'
    contexts.write_text('| plan | core | `app/plan` | |\n', 'utf-8')
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert 'app/extra' in output
