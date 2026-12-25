"""The test of a bug in a text of the tracker: the section `## Test`, written by `write` and read back by `read`."""
import re

HEADING = "## Test"
_FENCE_LINE = re.compile(r"(\s*)(`{3,}|~{3,}|)(.*)")
_FILE_LINE = re.compile(r"File: `([^`]+)`")


def write(body, path, text):
    """`body` ending with the section of the test `text` of the file `path`. The fence is longer than any run of backticks
    in the text; a fence `body` left open is closed first, so that the section is not shown as its code."""
    body = (body or "").rstrip()
    _, opened = _walk(body.split("\n"))
    if opened:
        body += "\n" + opened[1]
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", text)), default=0))
    language = "python" if path.endswith(".py") else ""
    newline = "" if text.endswith("\n") else "\n"
    section = f"{HEADING}\n\nFile: `{path}`\n\n{fence}{language}\n{text}{newline}{fence}"
    return f"{body}\n\n{section}" if body else section


def read(body):
    """`{"path", "text"}` of the last whole section of `body`, or None. The text ends with a newline."""
    lines = (body or "").replace("\r\n", "\n").split("\n")      # not `splitlines`: it also breaks at characters a test may hold
    outside, _ = _walk(lines)
    for at in reversed(outside):
        if lines[at].rstrip() == HEADING and (found := _section(lines[at + 1:])):
            return found
    return None


def _section(lines):
    """The test that `lines`, what follows the heading, start with."""
    filled = (at for at, line in enumerate(lines) if line.strip())
    named, start = next(filled, None), next(filled, None)
    if start is None or not (file := _FILE_LINE.fullmatch(lines[named].strip())):
        return None
    opened = _opening(lines[start])
    if not opened:
        return None
    for end in range(start + 1, len(lines)):
        if _closes(lines[end], opened):
            return {"path": file[1], "text": "".join(f"{line}\n" for line in lines[start + 1:end])}
    return None


def _walk(lines):
    """The indexes of the lines that stand outside of every fenced block, and the fence left open at the end, or None."""
    outside, opened = [], None
    for at, line in enumerate(lines):
        if opened:
            if _closes(line, opened):
                opened = None
        else:
            opened = _opening(line)
            if not opened:
                outside.append(at)
    return outside, opened


def _opening(line):
    """(its indent, its run of ``` or ~~~) of a line that opens a fenced block, or None."""
    indent, run, rest = _FENCE_LINE.match(line).groups()
    if not run or (run[0] == "`" and "`" in rest):      # ```a``` is inline code, not a fence
        return None
    return len(indent), run


def _closes(line, opened):
    indent, run, rest = _FENCE_LINE.match(line).groups()
    return run.startswith(opened[1]) and not rest.strip() and len(indent) <= opened[0] + 3
