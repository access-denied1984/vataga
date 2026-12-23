"""The result check `answer`: the answering role's answer names an option that was offered, and its escalation carries a reason (the registry entry in `.checks`).

The check is held only for a run that answers a question (its start has `answers`); the orchestrator of a finding answers none and is not checked.
`roles.<r>.answers` and `roles.<r>.escalates` are the verdicts that answer and pass the question to the owner; the rule is the context `questions`. The start
journals the question's option ids with them, so the answer is held to what the role was given.
"""
from ..questions import application as questions
from . import entries as entries_module

NAME = "answer"
NONE = "no question given"        # never returned: `refusal` refuses nothing, so the role is always started
INVALID = "invalid answer"        # the answer or the escalation is not valid
SETTINGS = {}
TEMPLATES = {}


def open_question(ctx):
    """`(the asker, the question)` the answering role is run for, None for a run that answers none. The question is None when the asker's
    result holds no valid one."""
    asker = getattr(ctx, "answers", "")
    if not asker:
        return None
    node = ctx.flow.scheme.nodes[asker]
    if node.kind == "ask":
        return asker, questions.scheme_question(asker, node.text, list(node.options))
    data = next((e.get("data") for e in reversed(ctx.round) if e.get("step") == asker and "result" in e), None)
    return asker, questions.question_of(asker, data, ctx.loaded)


def asked(ctx):
    """`(option ids, whether it is an ask of the scheme)` of the open question the run answers, None for a run that answers none."""
    found = open_question(ctx)
    if found is None:
        return None
    question = found[1]
    return ([o.id for o in question.options], question.scheme) if question else ([], False)


def select(ctx, role, folder):
    found = open_question(ctx)
    if found is None:
        return None
    asker, question = found
    kind = question.kind if question else ""
    claims = ctx.loaded.repository_value(ctx.engine.repository, "questions.claims") or []
    return {"role": role, "asker": asker, "text": question.text if question else "", "ids": [o.id for o in question.options] if question else [],
            "kind": kind, "scheme": bool(question and question.scheme), "claim": questions.is_claim(kind, claims),
            "answers": list(ctx.loaded.value(f"roles.{role}.answers", [])), "escalates": list(ctx.loaded.value(f"roles.{role}.escalates", []))}


def refusal(ctx, selection):
    return []


def prompt(ctx, selection, last_checks, tail_lines):
    """The problems of the role's last result, when the check refused it."""
    roles, renames = ctx.loaded.names("roles"), entries_module.renames(ctx.entries)
    last = next((entry for entry in reversed(ctx.round) if "result" in entry and entries_module.is_role_source(entry)
                 and entries_module.role_of(entry, roles, renames) == selection["role"]), None)
    if last is None or last["result"] != INVALID:
        return ""
    lines = "\n".join(f"- {problem}" for problem in last["data"]["problems"])
    return f"\nYour last result was refused, it is no valid answer to the question. Answer it in a valid form, or escalate it with a reason:\n{lines}\n"


def record(selection, mask):
    return selection


def problems(verdict, data, record):
    return questions.answer_problems(verdict, data, record)
