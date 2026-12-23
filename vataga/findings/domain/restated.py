"""Whether a finding restates a failed test of its task's checks (docs/adr/0014, decision 1)."""
import re

from .place import Place


def _whole_word(word: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) is not None


def _name_of(test_id: str, place: Place | None) -> str:
    """The name of a test: the last part of its place's name, else of its id after the last `::` without `[...]`."""
    if place is not None and place.name:
        return place.name.rsplit(".", 1)[-1]
    return re.sub(r"\[.*$", "", test_id.rsplit("::", 1)[-1])


def restated_test(place: Place, seen: str, why: str, failed: dict[str, Place | None]) -> str | None:
    """The id among `failed` (id -> its place) that a finding at `place` saying `seen` and `why` restates: its place is the finding's, or its id or
    its name is a whole word of `seen` or `why`; None when it restates none."""
    for test_id, test_place in failed.items():
        if test_place is not None and test_place.key() == place.key():
            return test_id
        name = _name_of(test_id, test_place)
        if any(word and _whole_word(word, text) for word in (test_id, name) for text in (seen, why)):
            return test_id
    return None
