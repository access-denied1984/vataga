"""An answer to a question and which answer is valid (`docs/adr/0003-a-question-reaches-whoever-can-answer-it.md`, decision 5).

The answering role is given one open question. Its `answer` names one of the options offered (or none, with words alone) and carries a
text, an answer to the ask of a scheme names one of its options, and an escalation carries a reason (and, for a claim, its evidence).
"""

FAILED, CHANGED = "failed", "changed"


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _evidence_problems(evidence):
    if not isinstance(evidence, dict):
        return ["a claim is escalated only with evidence: the escalation carries `evidence`, the command, its exit code and the tail of its output"]
    missing = [key for key in ("command", "exit", "tail") if key not in evidence or (key == "command" and not evidence[key])]
    return [f"the `evidence` of the escalation lacks `{key}`" for key in missing]


def _answer_problems(data, record):
    data = data if isinstance(data, dict) else {}
    ids = list(record["ids"])
    option = data.get("option")
    problems = []
    if record["scheme"]:
        if option not in ids:
            problems.append(f'{_shown(option)} is none of the options of this question: {", ".join(ids)}')
        return problems
    if option not in (None, ""):
        if option not in ids:
            problems.append(f'{_shown(option)} is none of the options of this question: {", ".join(ids) or "(none)"}')
    if not _text(data.get("text")):
        problems.append("the answer carries no `text`")
    return problems


def _shown(option):
    return f'"{option}"' if isinstance(option, str) else repr(option)


def answer_problems(verdict, data, record) -> list[str]:
    """What makes the result `verdict` with `data` of the answering role no valid answer or escalation; [] when it is one or is neither."""
    if verdict in record["answers"]:
        return _answer_problems(data, record)
    if verdict in record["escalates"]:
        data = data if isinstance(data, dict) else {}
        problems = [] if _text(data.get("reason")) else ["an escalation carries a `reason`"]
        return problems + (_evidence_problems(data.get("evidence")) if record["claim"] else [])
    return []


def owner_note(entry) -> str:
    """What the last result of the answering role (`entry`) says, to show beside the question the owner gets: its reason, its evidence, its
    problems, the error of a `failed`, the change under it."""
    data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
    role = entry.get("role") or entry.get("step") or "role"
    lines = []
    if _text(data.get("reason")):
        lines.append(_text(data["reason"]))
    evidence = data.get("evidence")
    if isinstance(evidence, dict) and evidence.get("command"):
        lines.append("\n".join([f"{evidence['command']}: exit {evidence.get('exit', '?')}", *([str(evidence["tail"])] if evidence.get("tail") else [])]))
    lines += [str(problem) for problem in data.get("problems") or () if str(problem).strip()] if isinstance(data.get("problems"), list) else []
    if not lines and entry.get("result") == FAILED:
        lines.append(f"the {role} left no result")
    if entry.get("result") == CHANGED:
        lines.append(f"the head moved or a tracked file changed under the {role}")
    return "\n".join(lines)
