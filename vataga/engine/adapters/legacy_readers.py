"""The output parsers of the clients that still run on their command line (ledger C0, deleted by P15): `ProcessAgent.result` reads
a home that carries no `adapter` mark with the pair of its client, `session_of(lines)` and `usage_of(lines)`."""
from .. import processes


def _claude_session(lines):
    """The session id of claude's stream: the last event that names one (every event of the run carries it)."""
    session = None
    for event in processes.json_events(lines):
        if isinstance(event.get("session_id"), str) and event["session_id"]:
            session = event["session_id"]
    return session


def _claude_usage(lines):
    """The tokens of the last `result` event with `usage`; thinking tokens are already inside `output`, so `reasoning` is only a part of it."""
    usage = None
    for event in processes.json_events(lines):
        if event.get("type") == "result" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
    if usage is None:
        return None
    details = usage.get("output_tokens_details")
    return {"input": processes.count(usage.get("input_tokens")), "output": processes.count(usage.get("output_tokens")),
            "cache_read": processes.count(usage.get("cache_read_input_tokens")),
            "cache_write": processes.count(usage.get("cache_creation_input_tokens")),
            "reasoning": processes.count(details.get("thinking_tokens") if isinstance(details, dict) else None)}


def _codex_session(lines):
    """The thread id of the `thread.started` event of codex's JSON lines: the id `codex exec resume` takes."""
    for event in processes.json_events(lines):
        if event.get("type") == "thread.started" and isinstance(event.get("thread_id"), str) and event["thread_id"]:
            return event["thread_id"]
    return None


def _codex_usage(lines):
    """The tokens summed over the `turn.completed` events; cached input is not input, reasoning is part of output and is not added to it."""
    total, seen = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0}, False
    for event in processes.json_events(lines):
        usage = event.get("usage")
        if event.get("type") != "turn.completed" or not isinstance(usage, dict):
            continue
        seen = True
        cached = processes.count(usage.get("cached_input_tokens"))
        total["input"] += max(processes.count(usage.get("input_tokens")) - cached, 0)
        total["cache_read"] += cached
        total["cache_write"] += processes.count(usage.get("cache_write_input_tokens"))
        total["output"] += processes.count(usage.get("output_tokens"))
        total["reasoning"] += processes.count(usage.get("reasoning_output_tokens"))
    return total if seen else None


def _hermes_usage(lines):
    """Hermes reports no token usage."""
    return None


READERS = {"claude": (_claude_session, _claude_usage), "codex": (_codex_session, _codex_usage),
           "hermes": (_claude_session, _hermes_usage)}      # Hermes's stream names its session the way claude's does


def readers_of(name):
    """`(session_of, usage_of)` of the client `name`."""
    return READERS[name]


def session_of(name, lines):
    return READERS[name][0](lines)


def usage_of(name, lines):
    return READERS[name][1](lines)
