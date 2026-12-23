"""A role's question and which question is valid (`docs/adr/0003-a-question-reaches-whoever-can-answer-it.md`, decision 4).

A role writes its question in the free `data` of its result, under whatever keys it chose, as an object or as text that holds one.
"""
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Option:
    id: str
    label: str
    detail: str = ""
    recommended: bool = False


@dataclass(frozen=True)
class Question:
    asker: str                        # the node that asked
    text: str
    options: tuple[Option, ...]
    kind: str = ""
    done: tuple[str, ...] = ()
    not_done: tuple[str, ...] = ()
    scheme: bool = False              # an ask of the scheme: its options are the node's, the rule of a role's question does not apply


@dataclass(frozen=True)
class Limits:
    """The settings a role's question is held to: `inbox.option_id`, the bounds, and `inbox.actions` as `engine_options`."""
    option_id: str
    options_max: int
    question_max: int
    label_max: int
    detail_max: int
    line_max: int
    engine_options: tuple[str, ...]


QUESTION_KEYS = ("question", "text", "ask", "prompt")
OPTIONS_KEYS = ("options", "choices")
ID_KEYS = ("id", "key", "value")
LABEL_KEYS = ("label", "title", "text", "name")
DETAIL_KEYS = ("detail", "description")
NESTED_KEYS = ("data", "metadata", "question", "summary", "text", "ask")     # where a role puts the whole ask


def _first(found, keys):
    return next((found[key] for key in keys if found.get(key) is not None), None)


def _json_in(value):
    """`value`, or the JSON object a text holds (alone, fenced or among prose); None when there is none."""
    if not isinstance(value, str):
        return value if isinstance(value, dict) else None
    for brace in re.finditer(r"\{", value):
        try:
            return json.JSONDecoder().raw_decode(value, brace.start())[0]
        except (ValueError, RecursionError):
            continue
    return None


def _holder(value, depth=3):
    """The object of `value` that has the options, with the question and lines written beside it; None when none has."""
    found = _json_in(value)
    if found is None or any(key in found for key in OPTIONS_KEYS):
        return found
    for key in NESTED_KEYS if depth else ():
        if (inner := _holder(found.get(key), depth - 1)) is not None:
            beside = {k: found[k] for k in ("question", "done", "not_done", "kind", "recommended", "recommendation") if k in found and k != key}
            return {**beside, **inner}
    return None


def raw_options(data):
    """The options `data` names as objects `{id, label, detail, recommended}`, whatever keys and form the role used; None when it names none."""
    ask = _holder(data) or {}
    raw = _first(ask, OPTIONS_KEYS)
    if isinstance(raw, dict):
        raw = [{"id": key, **(one if isinstance(one, dict) else {"label": one})} for key, one in raw.items()]
    if not isinstance(raw, list):
        return None
    named = _first(ask, ("recommended", "recommendation"))
    found = []
    for one in raw:
        if isinstance(one, str):
            one = {"label": one}
        if not isinstance(one, dict):
            found.append({})
            continue
        ident, detail, recommended = _first(one, ID_KEYS), _first(one, DETAIL_KEYS), one.get("recommended", False)
        found.append({"id": ident, "label": _first(one, LABEL_KEYS), "detail": "" if detail is None else detail,
                      "recommended": True if named is not None and named == ident else recommended})
    return found


def _bounded(value, longest, what, problems, setting):
    """`value` when it is a text within `longest`; `setting` names the key of `inbox.*` that holds the bound."""
    setting = f" (inbox.{setting})"
    if not (isinstance(value, str) and value):
        problems.append(f"{what} is not a text")
    elif len(value) > longest:
        problems.append(f"{what} is longer than {longest} characters{setting}")
    else:
        return value
    return ""


def _lines(ask, key, limits, problems):
    """The tuple of lines of a `done` / `not_done` value (absent: none; one text: one line)."""
    value = ask.get(key)
    value = [] if value is None else [value] if isinstance(value, str) else value
    if not isinstance(value, list):
        problems.append(f"`{key}` is not a list of texts")
        return ()
    return tuple(_bounded(line, limits.line_max, f"a line of `{key}`", problems, "line_max") for line in value)


def _option(number, one, limits, problems):
    label = _bounded(one.get("label"), limits.label_max, f"the label of option {number}", problems, "label_max")
    ident = one.get("id")
    if ident is None:       # a bare text: it is its own id when the pattern takes it
        ident = label if re.fullmatch(limits.option_id, label) else f"option-{number}"
    if not (isinstance(ident, str) and re.fullmatch(limits.option_id, ident)):
        problems.append(f"the id of option {number} does not match {limits.option_id} (inbox.option_id)")
        ident = ""
    elif ident in limits.engine_options:
        problems.append(f'"{ident}" is an option of the engine: give the option another id')
    detail, recommended = one.get("detail", ""), one.get("recommended", False)
    if not (isinstance(detail, str) and len(detail) <= limits.detail_max):
        problems.append(f"the detail of option {number} is no text of at most {limits.detail_max} characters (inbox.detail_max)")
    if not isinstance(recommended, bool):
        problems.append(f"`recommended` of option {number} is not true or false")
    return Option(ident, label, detail, recommended is True)


def _read(asker, data, limits):
    """`(question, problems)`; the question is to be used only when `problems` is empty."""
    ask = _holder(data) or _json_in(data) or {}
    problems = []
    text = _first(ask, QUESTION_KEYS)
    if text is None:
        problems.append("the data holds no `question`")
    else:
        text = _bounded(text, limits.question_max, "`question`", problems, "question_max")
    raw = raw_options(ask) or []
    if not raw:
        problems.append("the question has no options: the data holds no `options`")
    if len(raw) > limits.options_max:
        problems.append(f"there are more than {limits.options_max} options (inbox.options_max)")
    options = tuple(_option(number, one, limits, problems) for number, one in enumerate(raw[:limits.options_max], 1))
    ids = [o.id for o in options if o.id]
    if len(set(ids)) != len(ids):
        problems.append("two options have the same id")
    if sum(o.recommended for o in options) > 1:
        problems.append("more than one option is recommended")
    kind = ask.get("kind")
    done, not_done = _lines(ask, "done", limits, problems), _lines(ask, "not_done", limits, problems)
    return Question(asker, text or "", options, kind if isinstance(kind, str) else "", done, not_done), problems


def question_of(asker: str, data, limits: Limits) -> Question | None:
    """The `Question` a role's data holds, or None when it holds no valid one."""
    found, problems = _read(asker, data, limits)
    return None if problems else found


def question_problems(data, limits: Limits) -> list[str]:
    """What makes `data` no valid question; [] when `question_of` gives one."""
    return _read("", data, limits)[1]


def scheme_question(asker: str, text: str, options: list[str]) -> Question:
    """The question of an ask of a scheme: the options are the node's own."""
    return Question(asker, text or asker, tuple(Option(option, option) for option in options), scheme=True)


def is_claim(kind: str, claims) -> bool:
    """Whether a question of `kind` is a claim of fact (a kind `questions.claims` lists): the answering role checks it with evidence. No kind is none."""
    return bool(kind) and kind in claims
