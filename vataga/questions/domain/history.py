"""What a role run is told of its round (`docs/adr/0003-a-question-reaches-whoever-can-answer-it.md`, decision 7): every answer of the
owner in the round, then what was recorded since the role last handed over its work."""
import json
from dataclasses import dataclass

REFUSED = ("invalid question", "invalid answer")     # a refused result reaches the next prompt of its role through its check, not the history
OWNER = "owner"


@dataclass(frozen=True)
class History:
    owner_answers: tuple[str, ...]    # "- <step>: <option> <text>", cut at answer_max with "(journal entry N)", N its index
    since_hand_over: tuple[str, ...]  # "- <step>: <result> <data>", without the owner's answers already in owner_answers


def _is_owner(entry: dict) -> bool:
    return entry.get("source") == OWNER and bool(entry.get("step")) and entry.get("restart") is not True


def _by_role(entry: dict, role: str, resolve_role=None) -> bool:
    """The entry is a result of `role`: its `role` key, else (a legacy entry) its `step`."""
    if resolve_role is not None:
        return resolve_role(entry) == role
    named = entry.get("role")
    return named == role if isinstance(named, str) and named else entry.get("step") == role


def _handed_over(entry: dict, role: str, passes: list[str], resolve_role=None) -> bool:
    return entry.get("source") not in (OWNER, "engine") and entry.get("result") in passes and _by_role(entry, role, resolve_role)


def _owner_line(index: int, entry: dict, answer_max: int) -> str:
    data = entry.get("data") or {}
    option = entry.get("answer") or entry.get("result") or ""
    text = data.get("text") if isinstance(data.get("text"), str) else json.dumps(data, ensure_ascii=False) if data else ""
    if isinstance(data.get("text"), str) and data.get("option"):
        option = " ".join(str(part) for part in (data["option"], data.get("label")) if part)
    if len(text) > answer_max:
        text = f"{text[:answer_max]}... (journal entry {index})"
    return f"- {entry['step']}: " + " ".join(part for part in (option, text) if part)


def history(round_entries: list[tuple[int, dict]], role: str, passes: list[str], answer_max: int, resolve_role=None) -> History:
    """`round_entries`: the round's entries with their index in the task's journal. The owner's answers of the whole round come first,
    whichever role asked; then the entries since `role`'s last result in `passes` (the whole round when it has none), without the owner's."""
    owner = tuple(_owner_line(index, entry, answer_max) for index, entry in round_entries if _is_owner(entry))
    last = max((n for n, (_, entry) in enumerate(round_entries) if _handed_over(entry, role, passes, resolve_role)), default=-1)
    since = tuple(f"- {entry['step']}: {entry.get('result') or entry.get('answer')} {json.dumps(entry['data'], ensure_ascii=False)}"
                  for _, entry in round_entries[last + 1:]
                  if entry.get("step") and entry.get("data") and not _is_owner(entry) and entry.get("result") not in REFUSED)
    return History(owner, since)
