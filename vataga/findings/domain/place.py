"""The place of a finding: the code it points at, not its line (docs/adr/0014-a-finding-is-entered-once-per-place.md, decisions 2 and 3)."""
import ast
import hashlib
import re
from dataclasses import dataclass

NAME_CUT = 60       # characters of the first line of a Markdown block that name its place
HEADING = re.compile(r"#{1,6}\s")


@dataclass(frozen=True)
class Place:
    file: str
    name: str | None        # None: the place is the line
    line: int               # the line the place was read at (0 for a test id)

    def key(self) -> str:
        return f"{self.file}::{self.name}" if self.name is not None else f"{self.file}:{self.line}"


Segment = tuple[str, int, int]      # (name, first line, last line), lines from 1


def place_of(path: str, text: str | None, line: int, patterns: list[str]) -> Place:
    """The place of `path:line` in `text`, the file as the role saw it. A Python file has the innermost `def`, `async def` or `class` that
    holds the line (its decorators too), named by its qualified name; a Markdown file the paragraph (the block between blank lines, a heading a
    block of its own), named by the nearest heading above and its first line; another file the nearest line at or above `line` that a regex of
    `patterns` matches, named by the first group that matched. A name that occurs again is numbered `#2` from its second occurrence on. A line
    outside every place, and a file that cannot be read or parsed, give the line itself."""
    holding = [segment for segment in _segments(path, text, patterns) if segment[1] <= line <= segment[2]]
    if holding:
        return Place(path, max(holding, key=lambda segment: segment[1])[0], line)      # the innermost starts last
    return Place(path, None, line)


def place_of_test(test_id: str, test_place_from: str) -> Place | None:
    """The place of a test id: the groups `file` and `name` of the regex (`::` in the name is read as `.`); None when it does not match."""
    found = re.match(test_place_from, test_id)
    if found is None:
        return None
    return Place(found.group("file"), found.group("name").replace("::", "."), 0)


def digest_of(path: str, text: str | None, place: Place, patterns: list[str]) -> str | None:
    """The first 12 hex digits of the sha256 of the lines of `place` in `text` (trailing spaces aside): found by its name, or by `place.line` when it
    has none; None when the place is not in `text` or `text` is None."""
    if text is None:
        return None
    lines = _lines(text)
    if place.name is None:
        span = (place.line, place.line) if 1 <= place.line <= len(lines) else None
    else:
        span = next(((first, last) for name, first, last in _segments(path, text, patterns) if name == place.name), None)
    if span is None:
        return None
    body = "\n".join(line.rstrip() for line in lines[span[0] - 1:span[1]])
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def _segments(path: str, text: str | None, patterns: list[str]) -> list[Segment]:
    """The places of a file in the order they begin, each named once (a repeat `#2`...); none for a file that cannot be read or parsed."""
    if text is None:
        return []
    if path.endswith(".py"):
        found = _python_segments(text)
    elif path.endswith(".md"):
        found = _markdown_segments(text)
    else:
        found = _pattern_segments(text, patterns)
    seen: dict[str, int] = {}
    named = []
    for name, first, last in found:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", first, last))
    return named


def _python_segments(text: str) -> list[Segment]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    found: list[Segment] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, prefix)
                continue
            qualified = prefix + child.name
            first = min([child.lineno, *(one.lineno for one in child.decorator_list)])
            found.append((qualified, first, child.end_lineno or child.lineno))
            visit(child, qualified + ".")

    visit(tree, "")
    return found


def _lines(text: str) -> list[str]:
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _markdown_segments(text: str) -> list[Segment]:
    lines = _lines(text)
    found: list[Segment] = []
    heading, start = None, None

    def close(end: int) -> None:
        if start is not None:
            first = " ".join(lines[start - 1].split())[:NAME_CUT].rstrip()
            found.append((f"{heading} / {first}" if heading else first, start, end))

    for number, line in enumerate(lines, 1):
        if not line.strip():
            close(number - 1)
            start = None
        elif HEADING.match(line):
            close(number - 1)
            start = number
            close(number)
            heading, start = " ".join(line.split()), None
        elif start is None:
            start = number
    close(len(lines))
    return found


def _pattern_segments(text: str, patterns: list[str]) -> list[Segment]:
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(pattern))
        except re.error:
            continue
    lines = _lines(text)
    starts: list[tuple[str, int]] = []
    for number, line in enumerate(lines, 1):
        for regex in compiled:
            matched = regex.search(line)
            if matched is not None:
                name = next((group for group in matched.groups() if group is not None), None)
                if name is not None:
                    starts.append((name, number))
                    break
    return [(name, first, (starts[index + 1][1] - 1) if index + 1 < len(starts) else len(lines)) for index, (name, first) in enumerate(starts)]
