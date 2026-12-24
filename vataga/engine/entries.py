"""What a journal entry says about who wrote it: its role and its token."""
from typing import Iterable


ROLE = "role"      # the `source` of a result of a role that is not the answering one
RENAMED = "role_renamed"      # the key of a migration's mapping entry: `{old role name: new}`


def source_of(role: str, answering: str | None = None) -> str:
    """The `source` of a result of `role`: its own name for the role that answers questions before the owner (`questions.answered_by`:
    the task page and the report show who decided), else `role`."""
    return role if answering and role == answering else ROLE


def is_role_source(entry: dict) -> bool:
    """Whether the `source` of an entry is a role's: `role`, or the name of the role it carries (the answering role's own)."""
    source = entry.get("source")
    return source == ROLE or (isinstance(source, str) and role_of(entry, [source]) == source)


def answered_by_role(entry: dict) -> bool:
    """Whether the entry is the `answer` of the role that answers questions before the owner: its `source` is that role's name."""
    return entry.get("result") == "answer" and entry.get("source") != ROLE and is_role_source(entry)


def renames(entries: Iterable[dict]) -> dict:
    """`{old role name: new}` of the mapping entries of a journal (`migrations.py`): how its earlier entries are read."""
    return {old: new for entry in entries if isinstance(entry.get(RENAMED), dict) for old, new in entry[RENAMED].items()}


def role_of(entry: dict, roles: Iterable[str], renamed: dict | None = None) -> str | None:
    """The role of a journal entry: its `role` key; else, for a legacy entry whose `step` or `started` is a role name, that name; else None.
    `renamed` is the journal's mapping (`renames`): an old name is read as the new one."""
    renamed = renamed or {}
    if isinstance(entry.get("role"), str) and entry["role"]:
        return renamed.get(entry["role"], entry["role"])
    roles = set(roles)
    roles |= {old for old, new in renamed.items() if new in roles}
    found = next((name for name in (entry.get("step"), entry.get("started")) if isinstance(name, str) and name in roles), None)
    return renamed.get(found, found)


def token_of(entry: dict) -> str:
    """The token an entry belongs to: `""` is the main token."""
    return entry["token"] if isinstance(entry.get("token"), str) else ""


def refused_last(entries: list, token: str, role: str, refused: str, roles: Iterable[str], renamed: dict) -> dict | None:
    """The result of `role` that its check refused with the verdict `refused`, while it is the latest step result of `token`: the role is run
    again at once. None after anything else: another step, or the owner's answer or retry. The daemon's notices and the entries of no step
    (a model server's start) are no step result."""
    last = next((e for e in reversed(entries) if "step" in e and "result" in e and e.get("source") != "daemon" and closing_token(e) == token), None)
    if last is None or last["result"] != refused or not is_role_source(last) or role_of(last, roles, renamed) != role:
        return None
    return last


def keeps_question(entry: dict) -> bool:
    """Whether a `step` or `started` entry leaves the open question open: a run of the answering role for it (`answers`) that has not
    answered it, so the owner may still answer first."""
    return "answers" in entry and ("started" in entry or entry.get("result") != "answer")


def closing_token(entry: dict) -> str:
    """The token whose question a `step` or `started` entry closes: its own, or `of`, which an owner's retry (it has no token) names."""
    return entry["of"] if isinstance(entry.get("of"), str) else token_of(entry)
