"""When a need of the machine is checked again and when its command that mends may run (ADR 0025). Pure.

A need is anything with a `name`, a `check`, a `fix` command ("": only told) and `every` seconds between two checks.
"""


def check_due(checked_at, every, now):
    """Whether the need was never checked, or `every` seconds ago or longer."""
    return checked_at is None or now - checked_at >= every


def may_fix(tried, every, now, commit):
    """Whether the command that mends may run. `tried`: `(at, commit)` of its last run, None when there was none. It runs once, and
    again after `every` seconds or on another commit of the engine."""
    return tried is None or now - tried[0] >= every or tried[1] != commit


def applies(condition, told):
    """Whether a run may need a need of the condition `for`. `told()`: whether the condition holds, None when it cannot be told from what
    is known of the run, which counts as true."""
    return not condition or told() is not False


def told_without_a_need(need):
    """Whether the machine check already tells of what `need` checks, and nothing mends it."""
    return need.check in ("disk", "check program") and not need.fix


def blocking(needs, down, mending, may_need, uses_skills, repository=None, only=None):
    """`(name, why)` of the first need a step waits for, None when there is none; `why` is None when it is only being mended.
    `down`: `{name: why}` of the unmet ones; `may_need(need)`: whether the step's run may need it; `only`: `{name: repositories}` of the
    unmet ones found so in some repositories, which stop the steps of those alone. An unmet `skills` need stops no step
    here: the role's own skills are asked for when it starts."""
    for need in needs:
        if not may_need(need) or need.check == "skills" and not uses_skills:
            continue
        if need.name in down and need.check != "skills" and repository in (only or {}).get(need.name, (repository,)):
            return need.name, down[need.name]
        if need.name in mending:
            return need.name, None
    return None


def in_use(need, runs, may_need):
    """Whether one of the `runs` under way (what is known of each) may need `need`."""
    return any(may_need(need, run) for run in runs)
