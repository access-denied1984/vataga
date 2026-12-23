"""The use cases of an item a role noticed (docs/adr/0014-a-finding-is-entered-once-per-place.md)."""
from ..domain.place import place_of, place_of_test
from ..domain.restated import restated_test


def restates(path: str, text_seen: str | None, line: int, seen: str, why: str, failed: list[str], patterns: list[str],
             test_place_from: str) -> str | None:
    """The id of the failed test that the finding at `path:line` restates, or None. `text_seen` is the file as the role saw it (None: not read)."""
    place = place_of(path, text_seen, line, patterns)
    return restated_test(place, seen, why, {test: place_of_test(test, test_place_from) for test in failed})
