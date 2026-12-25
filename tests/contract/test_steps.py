"""The steps go through the stand: a step that does more is refused.

It keeps an honest hand from a shortcut. What keeps a task from changing the steps at all is that this folder is one of the rules.
"""
import ast
from pathlib import Path

import pytest

from tests.contract.stand import Engine, Outside

STEP_CODE = Path(__file__).with_name("steps.py")
IMPORTS = {("pytest", None), ("pytest_bdd", "given"), ("pytest_bdd", "parsers"), ("pytest_bdd", "then"), ("pytest_bdd", "when"),
           ("tests.contract.stand", "Engine"), ("tests.contract.stand", "Outside")}
SEEN = {name for one in (Engine, Outside) for name in vars(one) if not name.startswith("_")} | {"parse", "re", "fixture", "branch", "pop", "append", "close"}
BUILT_IN = {"str", "len", "int", "any"}


def shortcuts(text):
    """`["line: what"]` for each place where the code of a step does more than the stand offers."""
    tree, found = ast.parse(text), []
    own = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} | {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)} \
        | {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)} | {name or module for module, name in IMPORTS} | BUILT_IN
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [(node.module, a.name) for a in node.names] if isinstance(node, ast.ImportFrom) else [(a.name, None) for a in node.names]
            found += [f"{node.lineno}: imports {module}.{name}" if name else f"{node.lineno}: imports {module}" for module, name in names if (module, name) not in IMPORTS]
        elif isinstance(node, ast.Attribute) and node.attr not in SEEN:
            found.append(f"{node.lineno}: uses .{node.attr}")
        elif isinstance(node, ast.Name) and node.id not in own:
            found.append(f"{node.lineno}: uses {node.id}")
        elif isinstance(node, ast.arg) and node.arg in ("request", "monkeypatch"):
            found.append(f"{node.lineno}: takes {node.arg}")
    return found


def test_the_steps_use_only_the_stand():
    assert shortcuts(STEP_CODE.read_text("utf-8")) == []


@pytest.mark.parametrize("code, seen", [
    ("from vataga.engine import run", "1: imports vataga.engine.run"),
    ("from tests.contract.stand import Core", "1: imports tests.contract.stand.Core"),
    ("def step(outside): outside.agents.w.prs.clear()", "1: uses .agents"),
    ("def step(serving): serving()._core.tick()", "1: uses ._core"),
    ("pytest.MonkeyPatch()", "1: uses .MonkeyPatch"),
    ("def step(request): pass", "1: takes request"),
    ("eval('outside.engine')", "1: uses eval"),
    ("pytest.skip('x')", "1: uses .skip"),
])
def test_a_step_that_does_more_is_named(code, seen):
    assert seen in shortcuts(code)
