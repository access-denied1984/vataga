"""The run protocol between the engine and an adapter program (C1): the files of a run's folder and the shape of its spec.

`<home>/run.json` (mode 0600) is the spec; `events.jsonl` the adapter's masked events; `outcome.json` its result, written
atomically. An adapter never reads vataga settings: what it needs is in `run.json`, the stdin payload, or its arguments.
"""
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Literal

PROTOCOL = 1
RUN_FILE, EVENTS_FILE, OUTCOME_FILE = "run.json", "events.jsonl", "outcome.json"
SESSION_FILE = "session"            # <home>/session: the client's session id, written as soon as it is known
FAILURE_KINDS = ("limit", "unavailable", "auth", "too large", "no result", "client")


class ProtocolError(Exception):
    """A run file of another protocol number, or one that lacks a field."""


@dataclass(frozen=True)
class Endpoint:
    url: str
    key_file: str | None            # a path; the adapter reads the key


@dataclass(frozen=True)
class HookEntry:
    name: str
    event: Literal["before_tool", "after_tool", "prompt"]
    matcher: str
    command: str
    timeout: int


@dataclass(frozen=True)
class McpServer:
    command: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class RunSpec:
    kind: Literal["role", "chat"]
    role: str
    model: str
    effort: str | None
    endpoint: Endpoint | None
    folder: str
    tmpdir: str
    prompt: str
    resume: str | None
    verdicts: tuple[str, ...]
    result_schema: dict | None
    permission: Literal["write", "read"]
    hooks: tuple[HookEntry, ...]
    gate_data: dict
    tool_env: dict[str, str]
    tools: tuple[str, ...]
    mcp_servers: dict[str, McpServer]
    client: dict[str, str]
    title: str
    question_reply: str
    result_retries: int


@dataclass(frozen=True)
class Failure:
    """Why a run ended without a result. The engine reads an unknown kind as client."""
    kind: str                                   # one of FAILURE_KINDS
    scope: Literal["model", "provider"] | None = None   # None reads as "none"
    retry_after: float | None = None            # epoch seconds the failure reopens at
    stage: Literal["resume"] | None = None      # the client refused the session to resume
    detail: str = ""


def write_run(home: Path, spec: RunSpec) -> None:
    path = Path(home) / RUN_FILE
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as out:
        json.dump({"protocol": PROTOCOL, **asdict(spec)}, out)
    os.chmod(path, 0o600)


def _build(cls, value):
    if not isinstance(value, dict):
        raise ProtocolError(f"{cls.__name__} is not an object")
    missing = [f.name for f in fields(cls) if f.name not in value]
    if missing:
        raise ProtocolError(f"{cls.__name__} lacks {', '.join(missing)}")
    return value


def read_run(home: Path) -> RunSpec:
    try:
        raw = json.loads((Path(home) / RUN_FILE).read_text())
    except (OSError, ValueError) as error:
        raise ProtocolError(f"{RUN_FILE} cannot be read: {error}") from None
    if not isinstance(raw, dict) or raw.get("protocol") != PROTOCOL:
        raise ProtocolError(f"{RUN_FILE} is of protocol {raw.get('protocol') if isinstance(raw, dict) else None!r}, not {PROTOCOL}")
    raw = _build(RunSpec, raw)
    endpoint = raw["endpoint"]
    try:
        return RunSpec(**{**{f.name: raw[f.name] for f in fields(RunSpec)},
                          "endpoint": None if endpoint is None else Endpoint(**{f.name: _build(Endpoint, endpoint)[f.name] for f in fields(Endpoint)}),
                          "verdicts": tuple(raw["verdicts"]),
                          "hooks": tuple(HookEntry(**{f.name: _build(HookEntry, h)[f.name] for f in fields(HookEntry)}) for h in raw["hooks"]),
                          "tools": tuple(raw["tools"]),
                          "mcp_servers": {name: McpServer(_build(McpServer, s)["command"], tuple(s["args"]))
                                          for name, s in raw["mcp_servers"].items()}})
    except (TypeError, AttributeError) as error:
        raise ProtocolError(f"{RUN_FILE} is malformed: {error}") from None


_HIDDEN: list[str] = []


def hide(values) -> None:
    """The values every later event and outcome of this process is written without (the C2 `hidden` and the secrets)."""
    _HIDDEN[:] = [text for text in values if isinstance(text, str) and text]


def masked(value):
    from ..engine.settings_view import redact_all
    return redact_all(value, _HIDDEN) if _HIDDEN else value


def append_event(home: Path, event: dict) -> None:
    event = masked(event)
    with (Path(home) / EVENTS_FILE).open("a") as out:
        out.write(json.dumps(event) + "\n")
        out.flush()


def read_events(home: Path) -> list[dict]:
    try:
        lines = (Path(home) / EVENTS_FILE).read_text(errors="replace").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            found.append(event)
    return found


def write_outcome(home: Path, outcome: dict) -> None:
    home = Path(home)
    with tempfile.NamedTemporaryFile("w", dir=home, delete=False, prefix=".outcome") as out:
        json.dump(masked(outcome), out)
    os.replace(out.name, home / OUTCOME_FILE)


def read_outcome(home: Path) -> dict | None:
    try:
        value = json.loads((Path(home) / OUTCOME_FILE).read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_session(home: Path, session_id: str) -> None:
    """The client's session id, written as soon as it is known, so a run killed before its
    outcome still names its session."""
    home = Path(home)
    with tempfile.NamedTemporaryFile("w", dir=home, delete=False, prefix=".session") as out:
        out.write(session_id)
    os.replace(out.name, home / SESSION_FILE)


def read_session(home: Path) -> str | None:
    try:
        value = (Path(home) / SESSION_FILE).read_text().strip()
    except OSError:
        return None
    return value or None


def failure(kind: str, scope=None, retry_after=None, stage=None, detail: str = "") -> dict:
    """A `Failure` as the dict an outcome carries."""
    return failure_of(Failure(kind, scope, retry_after, stage, detail))


def failure_of(value) -> dict | None:
    """The failure of an outcome as a dict; an unknown kind reads as client, absent keys as None."""
    if isinstance(value, Failure):
        value = {"kind": value.kind, "scope": value.scope, "retry_after": value.retry_after,
                 "stage": value.stage, "detail": value.detail}
    if not isinstance(value, dict):
        return None
    kind = value.get("kind")
    if kind not in FAILURE_KINDS:
        kind = "client"
    return {"kind": kind, "scope": value.get("scope"), "retry_after": value.get("retry_after"),
            "stage": value.get("stage"), "detail": (value.get("detail") or "")[:500]}


# the words of JSON Schema a table of one schema for all verdicts holds; a table by verdict is keyed by verdicts, none of which is one of these
SCHEMA_WORDS = frozenset(("$schema", "$id", "$ref", "$defs", "$comment", "type", "title", "description", "required", "properties",
                          "additionalProperties", "patternProperties", "propertyNames", "minProperties", "maxProperties", "dependentRequired",
                          "dependentSchemas", "unevaluatedProperties", "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "enum", "const"))


def by_verdict(table) -> bool:
    """Whether a `result_schema` holds a schema for each verdict, not one schema for all."""
    return bool(table) and not SCHEMA_WORDS & set(table) and all(isinstance(own, dict) for own in table.values())


def _union(owns: list) -> dict:
    """One schema of `data` that takes what any of `owns` takes by its names; None in `owns`: a verdict whose `data` is any object."""
    held: dict = {}
    for own in filter(None, owns):
        for name, one in own.get("properties", {}).items():
            if one not in held.setdefault(name, []):
                held[name].append(one)
    found: dict = {"type": "object"}
    if held:
        found["properties"] = {name: ones[0] if len(ones) == 1 else {"anyOf": ones} for name, ones in held.items()}
    required = [name for name in (owns[0] or {}).get("required", ()) if all(own and name in own.get("required", ()) for own in owns)] if owns else []
    if required:
        found["required"] = required
    if owns and all(own and own.get("additionalProperties") is False for own in owns):
        found["additionalProperties"] = False
    return found


def _schema(verdicts, data: dict) -> dict:
    return {"type": "object", "required": ["verdict", "data"], "properties": {"verdict": {"enum": list(verdicts)}, "data": data}}


def result_schema(spec: RunSpec) -> dict:
    """The schema a client is given. With a schema for each verdict it is the union of their fields: a client's tool schema takes no
    `oneOf` at its top. `validate` holds the answer to the schema of its own verdict."""
    table = spec.result_schema
    data = _union([table.get(verdict) for verdict in spec.verdicts]) if by_verdict(table) else {"type": "object", **(table or {})}
    return _schema(spec.verdicts, data)


def validate(spec: RunSpec, value) -> list[str]:
    """The errors of `value` as text, `data` held to the schema of its verdict; empty when it is valid."""
    import jsonschema
    table = spec.result_schema
    if by_verdict(table):
        verdict = value.get("verdict") if isinstance(value, dict) else None
        table = table.get(verdict) if isinstance(verdict, str) else None
    validator = jsonschema.Draft202012Validator(_schema(spec.verdicts, {"type": "object", **(table or {})}))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<result>'}: {e.message}" for e in sorted(validator.iter_errors(value), key=lambda e: list(map(str, e.path)))]


def sha256(text) -> str | None:
    """The sha256 of a tool's output text, or None when it has none (the `output_sha` of a `tool` event)."""
    import hashlib
    return None if text is None else hashlib.sha256(str(text).encode()).hexdigest()


def json_of(text: str):
    """The JSON value of a final message: the whole text, or its fenced block; `ValueError` when there is none."""
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    if text.startswith("```"):
        body = text.split("\n", 1)[1] if "\n" in text else ""
        return json.loads(body.rsplit("```", 1)[0])
    raise ValueError("the final message is not a JSON object")


def _selftest() -> int:
    """What the boundary probe runs (`tests/agents/data/boundary_recorded.txt`): which packages import and whether `TMPDIR` is writable."""
    import importlib.util
    tmp = Path(os.environ["TMPDIR"])
    probe = tmp / ".selftest"
    probe.write_text("x")
    probe.unlink()
    print(json.dumps({"package": str(Path(__file__).resolve().parent), "python": sys.version.split()[0], "tmp_writable": True,
                      "imports": {name: importlib.util.find_spec(name) is not None for name in ("jsonschema", "websockets")}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(_selftest() if sys.argv[1:] == ["--selftest"] else 2)
