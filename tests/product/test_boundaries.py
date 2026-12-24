"""The repository itself keeps the import rules of `docs/adr/0001-a-module-per-context.md`; the normal run and CI run this."""
from pathlib import Path

import pytest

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


def _questions_module(tree):
    """The other listed module of the real contexts file, so that a scratch tree has every listed module."""
    _touch(tree / "vataga" / "questions" / "__init__.py")


def test_every_listed_module_exists_and_the_real_tree_builds_an_import_rule():
    text = (ROOT / "product" / "contexts.md").read_text("utf-8")
    modules, legacy = boundaries.read_contexts(text)
    assert [m for m in modules if not boundaries.exists(ROOT, m)] == []
    planned = boundaries.read_planned(text)
    assert not set(planned) & set(modules)
    assert boundaries.contracts(ROOT, modules + [m for m in planned if boundaries.exists(ROOT, m)], legacy)


def test_a_listed_module_missing_from_the_tree_fails(tmp_path):
    _plan_module(tmp_path)
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n| gone | core | `app/gone` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed and "app.gone" in output


def test_a_check_that_builds_no_import_rule_fails(tmp_path):
    (tmp_path / "app" / "engine").mkdir(parents=True)
    contexts = _contexts(tmp_path, "## Legacy\n- `app/engine`\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed and "no import rule" in output


def test_a_planned_module_may_be_absent_and_is_checked_once_it_exists(tmp_path):
    _plan_module(tmp_path)
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n## Planned\n| later | core | `app/later` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output
    _touch(tmp_path / "app" / "later" / "__init__.py")
    _touch(tmp_path / "app" / "later" / "adapters" / "__init__.py")
    _touch(tmp_path / "app" / "later" / "domain" / "__init__.py")
    (tmp_path / "app" / "later" / "domain" / "x.py").write_text("from app.later import adapters\n", "utf-8")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed and "domain layer of later" in output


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
    _questions_module(tree)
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
    _questions_module(tree)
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
    _questions_module(tree)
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
        _questions_module(tree)
        work = tmp_path / layer / "work"
        work.mkdir()
        passed, output = boundaries.check(tree, ROOT / "product" / "contexts.md", work)
        assert not passed, output
        assert f"the {layer} layer of plan does not import legacy code" in output
        assert f"vataga.plan.{layer} -> vataga" in output


def _contexts(tmp_path, text):
    contexts = tmp_path / "contexts.md"
    contexts.write_text(text, "utf-8")
    return contexts


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def _plan_module(tmp_path):
    """The listed module `app/plan` with its three layers and what a real module holds."""
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "__init__.py")


def test_unlisted_folder_fails_even_without_import_contracts(tmp_path):
    (tmp_path / "app" / "extra" / "nested").mkdir(parents=True)
    (tmp_path / "app" / "extra" / "nested" / "code.py").touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/extra" in output


def test_unlisted_folder_with_code_fails(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "__init__.py")
    for name, file in (("sql", "code.sql"), ("deep", "nested/code.py")):
        (tmp_path / "app" / name / file).parent.mkdir(parents=True)
        (tmp_path / "app" / name / file).touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/sql" in output and "app/deep" in output


def test_unlisted_non_code_folders_are_allowed(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "__init__.py")
    for name, file in (("empty", None), ("data", "readme.md"), ("assets", "logo.png")):
        (tmp_path / "app" / name).mkdir(parents=True)
        if file:
            (tmp_path / "app" / name / file).touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_nested_module_under_a_container_is_allowed(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "group" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    # app/group is a namespace container: no __init__.py and no code of its own
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_namespace_container_with_non_code_files_is_allowed(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "group" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "readme.md")
    _touch(tmp_path / "app" / "group" / "logo.png")
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_regular_container_with_a_listed_module_is_reported(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "group" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "__init__.py")      # a regular package, not a namespace
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/group" in output


def test_container_with_its_own_code_file_is_reported(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "group" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "utils.py")          # the namespace container's own code
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/group" in output


def test_container_with_its_own_code_folder_is_reported(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "group" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "tools" / "code.py")  # the namespace container's own code folder
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/group/tools" in output


@pytest.mark.parametrize("folder,file", (
    ("stubs", "file.pyi"),
    ("cython", "file.pyx"),
    ("pxd", "file.pxd"),
    ("components", "file.vue"),
    ("svelte", "file.svelte"),
    ("modula-2", "file.mod"),
    ("new-language", "file.zig"),
    ("xsl", "file.xsl"),
    ("xslt", "file.xslt"),
    ("xsd", "file.xsd"),
))
def test_unlisted_folder_with_other_source_languages_fails(tmp_path, folder, file):
    _plan_module(tmp_path)
    (tmp_path / "app" / folder / file).parent.mkdir(parents=True)
    (tmp_path / "app" / folder / file).touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert f"app/{folder}" in output


def test_unlisted_folder_with_an_unknown_extension_fails_closed(tmp_path):
    _plan_module(tmp_path)
    (tmp_path / "app" / "mystery" / "file.zzz").parent.mkdir(parents=True)
    (tmp_path / "app" / "mystery" / "file.zzz").touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/mystery" in output


def test_unlisted_sibling_of_nested_module_is_reported(tmp_path):
    _touch(tmp_path / "app" / "group" / "plan" / "domain" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "extra" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/group/extra" in output


def test_unlisted_folder_inside_a_module_is_reported(tmp_path):
    _touch(tmp_path / "app" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "domain" / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "extra" / "nested" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/plan/extra" in output


def test_every_nested_unlisted_code_folder_inside_a_layer_is_named(tmp_path):
    # The check names every code folder, not just the outermost one of a nested chain.
    _plan_module(tmp_path)
    _touch(tmp_path / "app" / "plan" / "domain" / "extra" / "nested" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/plan/domain/extra" in output, output
    assert "app/plan/domain/extra/nested" in output, output
    modules, legacy = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(
        tmp_path, "app", modules, boundaries.legacy_folders(contexts.read_text("utf-8"))
    ) == ["app/plan/domain/extra", "app/plan/domain/extra/nested"]


@pytest.mark.parametrize("layer", ("domain", "application", "adapters"))
def test_unlisted_folder_inside_a_layer_is_reported(tmp_path, layer):
    _plan_module(tmp_path)
    _touch(tmp_path / "app" / "plan" / layer / "extra" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert f"app/plan/{layer}/extra" in output, output
    modules, legacy = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(
        tmp_path, "app", modules, boundaries.legacy_folders(contexts.read_text("utf-8"))
    ) == [f"app/plan/{layer}/extra"]


def test_non_code_folder_inside_a_layer_is_allowed(tmp_path):
    _plan_module(tmp_path)
    (tmp_path / "app" / "plan" / "application" / "assets").mkdir(parents=True)
    (tmp_path / "app" / "plan" / "application" / "assets" / "logo.png").touch()
    (tmp_path / "app" / "plan" / "adapters" / "notes").mkdir(parents=True)
    (tmp_path / "app" / "plan" / "adapters" / "notes" / "readme.md").touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_unlisted_folder_inside_a_listed_module_under_a_legacy_folder_is_reported(tmp_path):
    # app/engine is legacy, but app/engine/plan is a listed module; its own folders are still checked
    _touch(tmp_path / "app" / "engine" / "__init__.py")
    _touch(tmp_path / "app" / "engine" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "engine" / "plan" / "extra" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/engine/plan` | |\n## Legacy\n- `app/engine`\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/engine/plan/extra" in output, output
    modules, legacy = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(
        tmp_path, "app", modules, boundaries.legacy_folders(contexts.read_text("utf-8"))
    ) == ["app/engine/plan/extra"]


def test_regular_container_inside_a_layer_with_a_listed_module_is_reported(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "domain" / "sub" / "__init__.py")   # a regular package
    _touch(tmp_path / "app" / "plan" / "domain" / "sub" / "other.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n| other | core | `app/plan/domain/sub/other` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/plan/domain/sub" in output, output
    modules, legacy = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(
        tmp_path, "app", modules, boundaries.legacy_folders(contexts.read_text("utf-8"))
    ) == ["app/plan/domain/sub"]


def test_regular_container_inside_legacy_is_allowed_and_module_is_checked(tmp_path):
    _touch(tmp_path / "app" / "engine" / "group" / "__init__.py")
    _touch(tmp_path / "app" / "engine" / "group" / "plan" / "extra" / "code.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/engine/group/plan` | |\n## Legacy\n- `app/engine`\n")
    modules, _ = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(tmp_path, "app", modules, {"app.engine"}) == ["app/engine/group/plan/extra"]


def test_reported_container_still_names_nested_unlisted_folders(tmp_path):
    _touch(tmp_path / "app" / "group" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "group" / "extra" / "code.py")
    assert boundaries.scan_folders(tmp_path, "app", ["app.group.plan"], set()) == [
        "app/group", "app/group/extra"
    ]


def test_scan_folders_allows_a_namespace_container_inside_a_layer(tmp_path):
    for layer in ("domain", "application", "adapters"):
        _touch(tmp_path / "app" / "plan" / layer / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "__init__.py")
    _touch(tmp_path / "app" / "plan" / "domain" / "sub" / "other" / "__init__.py")
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n| other | core | `app/plan/domain/sub/other` | |\n")
    modules, legacy = boundaries.read_contexts(contexts.read_text("utf-8"))
    assert boundaries.scan_folders(
        tmp_path, "app", modules, boundaries.legacy_folders(contexts.read_text("utf-8"))
    ) == []


def test_container_with_a_listed_module_file_and_its_own_code_is_reported(tmp_path):
    _touch(tmp_path / "app" / "group" / "plan.py")          # a listed module file
    _touch(tmp_path / "app" / "group" / "utils.py")          # the container's own code
    contexts = _contexts(tmp_path, "| plan | core | `app/group/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed, output
    assert "app/group" in output, output


def test_hidden_folder_with_code_fails(tmp_path):
    (tmp_path / "app" / "plan").mkdir(parents=True)
    (tmp_path / "app" / "old").mkdir(parents=True)
    (tmp_path / "app" / ".hidden" / "nested").mkdir(parents=True)
    (tmp_path / "app" / ".hidden" / "nested" / "code.py").touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n## Legacy\n- `app/old`\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/.hidden" in output, output


def test_listed_folders_and_caches_are_allowed(tmp_path):
    _plan_module(tmp_path)      # a listed module with layers, so that an import rule is built
    _touch(tmp_path / "app" / "old" / "__init__.py")
    (tmp_path / "app" / "__pycache__").mkdir(parents=True)
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n## Legacy\n- `app/old`\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output


def test_folders_outside_the_package_are_not_checked(tmp_path):
    _plan_module(tmp_path)
    for parent in ("tests", "scripts", "tools"):
        (tmp_path / parent / "new_feature").mkdir(parents=True)
        (tmp_path / parent / "new_feature" / "code.py").touch()
    contexts = _contexts(tmp_path, "| plan | core | `app/plan` | |\n")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output

    _touch(tmp_path / "app" / "new_feature" / "code.py")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "app/new_feature" in output


def test_contexts_without_module_or_legacy_fail_cleanly(tmp_path):
    contexts = _contexts(tmp_path, "")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "no module and no legacy folder" in output


def test_legacy_file_does_not_authorize_same_named_folder(tmp_path):
    folder = tmp_path / "vataga" / "cli"
    folder.mkdir(parents=True)
    (folder / "code.py").touch()
    (tmp_path / "vataga" / "cli.py").touch()
    passed, output = boundaries.check(tmp_path, ROOT / "product" / "contexts.md", tmp_path)
    assert not passed
    assert "vataga/cli" in output


def _namespace_tree(tmp_path):
    """`app/plan/domain/sub/other` is a listed module; `sub` is a namespace package (no __init__.py)."""
    other = tmp_path / "app" / "plan" / "domain" / "sub" / "other"
    for package in (tmp_path / "app", other):    # only the root and the module are regular packages
        _touch(package / "__init__.py")
    for layer in ("domain", "application"):
        _touch(other / layer / "__init__.py")
    return other, _contexts(tmp_path, "| other | core | `app/plan/domain/sub/other` | |\n")


def test_contracts_under_namespace_package(tmp_path):
    other, contexts = _namespace_tree(tmp_path)
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output
    (other / "domain" / "goal.py").write_text("from app.plan.domain.sub.other import application\n", "utf-8")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert "the domain layer of other does not import its application layer" in output


@pytest.mark.parametrize("layer", ["domain", "application"])
@pytest.mark.parametrize("imported", ["pkg.old.legacy", "pkg.old.legacy_pkg", "pkg.old.legacy_pkg.deep", "pkg.old"])
def test_domain_and_application_cannot_import_legacy_ancestor_descendants(tmp_path, layer, imported):
    # `pkg/old` is legacy and holds the listed module `pkg/old/new`; only code beside the module is legacy.
    for name in ("domain", "application", "adapters"):
        _touch(tmp_path / "pkg" / "old" / "new" / name / "__init__.py")
    for init in ("pkg/__init__.py", "pkg/old/__init__.py", "pkg/old/new/__init__.py", "pkg/old/legacy.py",
                 "pkg/old/legacy_pkg/__init__.py", "pkg/old/legacy_pkg/deep.py", "pkg/old/new/shared.py"):
        _touch(tmp_path / init)
    contexts = _contexts(tmp_path, "| new | core | `pkg/old/new` | |\n## Legacy\n- `pkg/old`\n")
    source = tmp_path / "pkg" / "old" / "new" / layer / "code.py"

    source.write_text("from pkg.old.new import shared\nfrom pkg.old.new.%s import code\n" % layer, "utf-8")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert passed, output

    source.write_text(f"import {imported}\n", "utf-8")
    passed, output = boundaries.check(tmp_path, contexts, tmp_path)
    assert not passed
    assert f"the {layer} layer of new does not import legacy code" in output
    assert f"pkg.old.new.{layer}.code -> {imported}" in output
