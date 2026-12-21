"""The result check `question`: a role whose verdict asks something gives a valid question (the registry entry in `.checks`).

`roles.<r>.asks` are the verdicts that ask; the rule of a question is the context `questions`. The start journals the verdicts and the
limits, so the answer is held to what the role was started with.
"""
from ..questions import application as questions
from . import entries as entries_module

NAME = "question"
NONE = "no question asked"        # never returned: `refusal` refuses nothing, so the role is always started
INVALID = "invalid question"      # the data of an asking verdict is no valid question
SETTINGS = {}
TEMPLATES = {}


def select(ctx, role, folder):
    return {"role": role, "asks": list(ctx.loaded.value(f"roles.{role}.asks", [])), "limits": questions.recorded_limits(ctx.loaded)}


def refusal(ctx, selection):
    return []


def _last_result(ctx, role):
    """The latest result of `role` in the round, or None."""
    roles, renames = ctx.loaded.names("roles"), entries_module.renames(ctx.entries)
    return next((entry for entry in reversed(ctx.round) if "result" in entry and entries_module.is_role_source(entry)
                 and entries_module.role_of(entry, roles, renames) == role), None)


def prompt(ctx, selection, last_checks, tail_lines):
    """The problems of the role's last result, when the check refused it."""
    last = _last_result(ctx, selection["role"])
    if last is None or last["result"] != INVALID:
        return ""
    lines = "\n".join(f"- {problem}" for problem in last["data"]["problems"])
    return f"\nYour last result was refused, its question is not valid. Ask it again in a valid form, or finish:\n{lines}\n"


def record(selection, mask):
    return {"asks": selection["asks"], "limits": selection["limits"]}


def problems(verdict, data, record):
    """What makes `data` of a role that answered `verdict` invalid; [] when the verdict asks nothing or the question is valid."""
    return questions.check_recorded_question(data, record["limits"]) if verdict in record["asks"] else []
