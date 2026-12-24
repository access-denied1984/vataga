"""When a need of the machine is checked again and when its command that mends may run (ADR 0025). Pure.

A need is anything with a `name`, a `fix` command ("": only told) and `every` seconds between two checks.
"""


def check_due(checked_at, every, now):
    """Whether the need was never checked, or `every` seconds ago or longer."""
    return checked_at is None or now - checked_at >= every


def may_fix(tried, every, now, commit):
    """Whether the command that mends may run. `tried`: `(at, commit)` of its last run, None when there was none. It runs once, and
    again after `every` seconds or on another commit of the engine."""
    return tried is None or now - tried[0] >= every or tried[1] != commit
