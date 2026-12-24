"""The `{include: <path>}` lines of a role's instruction: which files they name and the text with those files put in. No I/O."""
import re
from pathlib import PurePosixPath

LINE = re.compile(r"^[ \t]*\{include:([^{}\n]*)\}[ \t]*$", re.MULTILINE)


class IncludeError(Exception):
    """A role's instruction cannot be put together: the message names the instruction and the file."""


def names(text, instruction):
    """The paths the lines of `text` name, as written. A path that may leave the folder of `instruction` is refused."""
    found = [match.group(1).strip() for match in LINE.finditer(text)]
    for name in found:
        path = PurePosixPath(name)
        if not path.parts or path.is_absolute() or ".." in path.parts:
            raise IncludeError(f"{instruction}: {{include: {name}}} is refused: the path must stay in the folder of the instruction")
    return found


def expand(text, texts, instruction):
    """`text` with each of its lines replaced by `texts[<path>]`, without that text's last newline. A text with a line of its own is refused."""
    for name, included in texts.items():
        if LINE.search(included):
            raise IncludeError(f"{instruction}: {name} is refused: an included file may hold no {{include: ...}} line")
    return LINE.sub(lambda match: texts[match.group(1).strip()].removesuffix("\n"), text)
