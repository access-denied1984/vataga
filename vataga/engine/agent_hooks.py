"""The hooks an agent run of a repository gets: which (`repository_defaults.hooks`, `repositories.<r>.hooks`) and what the gate
forbids (`tests.forbid`); the adapter runs them (docs/engine-settings.md, "`hooks` and `tests.forbid`").
"""
import shlex

from . import test_runs
from ..agents.protocol import HookEntry
from ..client import command_gate, hooks as client_hooks

TOOL_WORD = "{tool}"          # `program` of a forbid entry: the test tool (`tests.tool`), whatever its name
HOOK_KEYS = ("event", "command", "timeout")
EVENTS = {"PreToolUse": "before_tool", "PostToolUse": "after_tool", "UserPromptSubmit": "prompt"}      # the client words that were refused
MATCHERS = {"Bash": "shell", "Read": "read", "Edit": "edit"}
NEUTRAL_EVENTS = ("before_tool", "after_tool", "prompt")
NEUTRAL_MATCHERS = ("shell", "read", "edit", "")


def table_of(loaded, repository: str | None, table: str) -> dict[str, dict]:
    """The entries of `<table>.<name>.<key>` of `repository_defaults` with those of `repositories.<repository>` laid over them, leaf by
    leaf: `{name: {key: (value, path)}}`; a `path` is the settings path of the leaf, for an error."""
    heads = [("repository_defaults",)] + ([("repositories", repository)] if repository else [])
    words = tuple(table.split("."))
    found: dict[str, dict] = {}
    for head in heads:
        size = len(head) + len(words)
        for path, parts in loaded.segments.items():
            if len(parts) == size + 2 and parts[:len(head)] == head and parts[len(head):size] == words:
                found.setdefault(parts[-2], {})[parts[-1]] = (loaded.values[path][0], path)
    return found


def entries(loaded, repository: str) -> dict[str, HookEntry]:
    """The hooks of `repository`: name -> its `HookEntry`; `event` and `matcher` are the neutral words (`before_tool`, `shell`)."""
    found = {name: {"matcher": "", **{key: value for key, (value, _) in leaves.items()}}
             for name, leaves in sorted(table_of(loaded, repository, "hooks").items())}
    return {name: HookEntry(name, entry["event"], entry["matcher"], entry["command"], entry["timeout"]) for name, entry in found.items()}


def forbidden(loaded, repository: str) -> dict[str, dict]:
    """The `tests.forbid` entries of `repository`, `{tool}` replaced by the name of the test tool."""
    tool = test_runs.tool_path(loaded).name
    found = {}
    for name, leaves in sorted(table_of(loaded, repository, "tests.forbid").items()):
        entry = {key: value for key, (value, _) in leaves.items()}
        if entry.get("program") == TOOL_WORD:
            entry["program"] = tool
        found[name] = entry
    return found


def check(loaded):
    """Refuse a hook that lacks a key or whose words its own check refuses, and a forbid entry the gate could not use; the error names the key."""
    for repository in ["", *loaded.names("repositories")]:
        scope = repository or None
        for name, leaves in table_of(loaded, scope, "hooks").items():
            where = next(path for _, path in leaves.values())
            for key in HOOK_KEYS:
                if key not in leaves:
                    loaded.fail(where, f"hook {name!r} has no {key}")
            event, event_path = leaves["event"]
            if event not in NEUTRAL_EVENTS:
                loaded.fail(event_path, f"is {event!r}: an event is one of {', '.join(NEUTRAL_EVENTS)}" + (f" ({event!r} is now {EVENTS[event]!r})" if event in EVENTS else ""))
            if "matcher" in leaves and leaves["matcher"][0] not in NEUTRAL_MATCHERS:
                matcher, matcher_path = leaves["matcher"]
                loaded.fail(matcher_path, f"is {matcher!r}: a matcher is one of shell, read, edit or empty" + (f" ({matcher!r} is now {MATCHERS[matcher]!r})" if matcher in MATCHERS else ""))
            value, path = leaves["command"]
            words = shlex.split(value) if value.strip() else []
            if not words or words[0] not in client_hooks.HOOKS:
                loaded.fail(path, f"names {words[0] if words else 'no hook'!r}, which is not a client hook (known: {', '.join(client_hooks.HOOKS)})")
            problems = client_hooks.ARGUMENTS[words[0]](words[1:]) if words[0] in client_hooks.ARGUMENTS else []
            if problems:
                loaded.fail(path, f"is refused by the hook: {'; '.join(problems)}")
        tool = test_runs.tool_path(loaded).name
        for name, leaves in table_of(loaded, scope, "tests.forbid").items():
            entry = {key: value for key, (value, _) in leaves.items()}
            if entry.get("program") == TOOL_WORD:
                entry["program"] = tool
            problems = command_gate.entry_problems(name, entry)
            if problems:
                loaded.fail(next(path for _, path in leaves.values()), f"is not a usable test-run entry: {'; '.join(problems)}")
