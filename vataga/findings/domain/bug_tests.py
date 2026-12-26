"""The test of a bug: the rules that say where it may stand (`refusal`) and whether a run of it shows the bug (`unshown`), and its
section `## Test` in a text of the tracker, written by `write` and read back by `read`; `given` tells a text with no section from
one whose section cannot be read."""
import re
from pathlib import PurePosixPath

HEADING = "## Test"
_FENCE_LINE = re.compile(r"(\s*)(`{3,}|~{3,}|)(.*)")
_FILE_LINE = re.compile(r"File: `([^`]+)`")
_TEST_NAME = re.compile(r"test_[^.]*\.\w+|.+_test\.\w+|.+\.(test|spec)\.\w+")
NO_TEST = "it has no test"
EXISTS = "it exists already"
IN_A_FILE = "it is no test file: a file stands in its path"
PASSES = "it passes without the change"
NOT_REPORTED = "it was not reported when it was run on the target"
UNREADABLE = "the section `## Test` of the text of the task cannot be read"


def outside(folder):
    return f"it is outside of {folder.rstrip('/')}/"


def refusal(path, folder):
    """Why no new test of the folder `folder` can be written at `path` (of the repository's root), or None. Whether the file
    exists already is the caller's to see."""
    parts, root = path.split("/"), PurePosixPath(folder).parts
    if path.startswith("/") or any(part in ("", ".", "..") for part in parts) or len(parts) <= len(root) or tuple(parts[:len(root)]) != root:
        return outside(folder)
    return None if _TEST_NAME.fullmatch(parts[-1]) else "it is no test file"


def unshown(path, outcomes, output):
    """Why the output of a run does not show the bug of the test file `path`, or None: every test of the file has to be reported,
    and as failed. `outcomes` is `{id: outcome}` as read from `output`; a test that was skipped or expected to fail did not run to a failure."""
    found = [outcome for test, outcome in outcomes.items() if test == path or test.startswith(path + "::")]
    skipped = re.search(rf"^(SKIPPED \[\d+\]|XFAIL|XPASS) {re.escape(path)}(?=:|\s|$)", output, re.MULTILINE)
    if not found or skipped or "error" in found:
        return NOT_REPORTED
    return PASSES if "passed" in found else None


def held(given, before, after):
    """What a head may do with the file of the test `given` (`{"path", "text"}`): `before` is that file where the head
    forked and `after` in the head, None where there is none. Returns `(problems, settled)`: unless `settled`, the rules
    have their own say on the file, which was there with another text and is changed."""
    if after != given["text"]:
        return [f"{given['path']}: it is not the test the task gives"], True
    return [], before in (None, after)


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
    shown, _ = _walk(lines)
    for at in reversed(shown):
        if lines[at].rstrip() == HEADING and (found := _section(lines[at + 1:])):
            return found
    return None


def given(body):
    """The test the text `body` of a task gives: what `read` returns, `{"problem"}` when it has the heading of a section that
    cannot be read, None when it has no such heading."""
    lines = (body or "").replace("\r\n", "\n").split("\n")
    if not any(lines[at].rstrip() == HEADING for at in _walk(lines)[0]):
        return None
    return read(body) or {"problem": UNREADABLE}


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
