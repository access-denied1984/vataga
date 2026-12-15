"""The machine's test queue, the tool and a repository's suites config, as the environment of every run (check, setup, agent).

The settings are `tests.queue`, `tests.reserve_mib`, `tests.tool` (machine) and `tests.config` (a repository's own). A run gets them
as the variables of the tool (`tools/test-affected`); what the engine's own environment holds of them is never passed on.
"""
import os
from collections.abc import Mapping
from pathlib import Path

import vataga

QUEUE_VAR = "TEST_AFFECTED_QUEUE"
RESERVE_VAR = "TEST_AFFECTED_RESERVE_MIB"
CONFIG_VAR = "TEST_AFFECTED_CONFIG"
TOOL_VAR = "VATAGA_TEST_AFFECTED"
DROPPED = ("TEST_AFFECTED_", "VATAGA_TEST_AFFECTED", "VATAGA_HOOK_DATA")      # name prefixes the engine's environment never passes on


def engine_tool_path() -> Path:
    return Path(vataga.__file__).resolve().parent.parent / "tools" / "test-affected"


def tool_path(loaded) -> Path:
    """`tests.tool` (`~` expanded), else the tool of the engine's own source tree."""
    return Path(loaded.value("tests.tool", "")).expanduser().absolute() if loaded.value("tests.tool", "") else engine_tool_path()


def queue_path(loaded) -> Path | None:
    queue = loaded.value("tests.queue", "")
    return Path(queue).expanduser() if queue else None


def config_path(loaded, repository: str | None) -> Path | None:
    """The suites config `repository` sets, absolute (a relative path is relative to the machine settings folder)."""
    value = loaded.repository_value(repository, "tests.config") if repository else ""
    return resolve(loaded, value) if value else None


def resolve(loaded, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (Path(loaded.machine_file).parent / path).absolute()


def run_env(loaded, repository: str | None) -> dict[str, str]:
    """The variables a run of `repository` gets: the machine queue and its reserve, the tool, the repository's suites config."""
    env = {}
    queue = queue_path(loaded)
    if queue is not None:
        queue.parent.mkdir(parents=True, exist_ok=True)
        env[QUEUE_VAR] = str(queue)
        env[RESERVE_VAR] = str(loaded.value("tests.reserve_mib", 8192))
    tool = tool_path(loaded)
    if tool.is_file():
        env[TOOL_VAR] = str(tool)
    config = config_path(loaded, repository)
    if config is not None:
        env[CONFIG_VAR] = str(config)
    return env


def inherited(base: Mapping[str, str]) -> dict[str, str]:
    """`base` without the names that start with one of `DROPPED`."""
    return {name: value for name, value in base.items() if not name.startswith(DROPPED)}


def check(loaded):
    """Refuse a relative `tests.queue`, a `tests.tool` that is no executable file, a `tests.config` that is no file."""
    queue = queue_path(loaded)
    if queue is not None and not queue.is_absolute():
        loaded.fail("tests.queue", f"must be an absolute path after `~` is expanded, not {loaded.value('tests.queue')!r}")
    if loaded.value("tests.tool", ""):
        tool = tool_path(loaded)
        if not (tool.is_file() and os.access(tool, os.X_OK)):
            loaded.fail("tests.tool", f"must be an executable file, not {str(tool)!r}")
    paths = ["repository_defaults.tests.config", *(f"repositories.{name}.tests.config" for name in loaded.names("repositories"))]
    for path in paths:
        value = loaded.value(path, "")
        if value and not resolve(loaded, value).is_file():
            loaded.fail(path, f"must name an existing file, not {value!r}")
