"""The guard of #1298: the daemon's loop is refused to every test that is not on `engine/loop_left.toml`."""
import functools
import tomllib
from pathlib import Path

from vataga.engine import daemon

LOOP = ("tick", "poll", "dispatch", "harvest", "serve", "record_first")
GUARDED = ("engine", "dispatch", "product")          # the folders of tests the guard holds for
TESTS = Path(__file__).resolve().parent
LIST = TESTS / "engine" / "loop_left.toml"


class LoopRefused(AssertionError):
    pass


@functools.cache
def listed():
    return frozenset(entry for part in tomllib.loads(LIST.read_text()).values() for entry in part)


def holds_for(path, name):
    """Whether the test function `name` of the file `path` may not drive the loop."""
    path = Path(path)
    if not path.is_relative_to(TESTS) or path.relative_to(TESTS).parts[0] not in GUARDED:
        return False
    return f"tests/{path.relative_to(TESTS).as_posix()}::{name}" not in listed()


def refuse(patch, calls, loop=daemon.Daemon):
    """Make every method of the loop raise, and note its name in `calls`: a caller may swallow what was raised. Returns what lifts the
    refusal. A lifted one passes the call on: a test's `monkeypatch`, undone later, puts the refusing function it saw back on the class."""
    held = [True]
    for name in LOOP:
        def refused(*args, _name=name, _method=getattr(loop, name), **kwargs):
            if not held:
                return _method(*args, **kwargs)
            calls.append(_name)
            raise LoopRefused(f"Daemon.{_name} is refused: the daemon's loop goes (#1298), drive the core")
        patch.setattr(loop, name, refused)

    def lift():
        held.clear()
        patch.undo()
    return lift
