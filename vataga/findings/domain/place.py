"""The place of a finding: the code it points at, not its line (docs/adr/0014-a-finding-is-entered-once-per-place.md, decision 2)."""
import ast
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Place:
    file: str
    name: str | None        # None: the place is the line
    line: int               # the line the place was read at (0 for a test id)

    def key(self) -> str:
        return f"{self.file}::{self.name}" if self.name is not None else f"{self.file}:{self.line}"


def place_of(path: str, text: str | None, line: int, patterns: list[str]) -> Place:
    """The place of `path:line` in `text`, the file as the role saw it. A Python file has the innermost `def`, `async def` or `class` that
    holds the line (its decorators too), named by its qualified name, `#2` from the second occurrence of a name on; a line outside any of them,
    a file that cannot be read or parsed, and (for now) any other file are the line itself."""
    if text is not None and path.endswith(".py"):
        found = _python_name(text, line)
        if found is not None:
            return Place(path, found, line)
    return Place(path, None, line)


def _python_name(text: str, line: int) -> str | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    seen: dict[str, int] = {}
    found: list[str | None] = [None]

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, prefix)
                continue
            qualified = prefix + child.name
            seen[qualified] = seen.get(qualified, 0) + 1
            named = qualified if seen[qualified] == 1 else f"{qualified}#{seen[qualified]}"
            first = min([child.lineno, *(one.lineno for one in child.decorator_list)])
            if first <= line <= (child.end_lineno or child.lineno):
                found[0] = named        # a deeper one that holds the line comes later and replaces it
            visit(child, qualified + ".")

    visit(tree, "")
    return found[0]


def place_of_test(test_id: str, test_place_from: str) -> Place | None:
    """The place of a test id: the groups `file` and `name` of the regex (`::` in the name is read as `.`); None when it does not match."""
    found = re.match(test_place_from, test_id)
    if found is None:
        return None
    return Place(found.group("file"), found.group("name").replace("::", "."), 0)
