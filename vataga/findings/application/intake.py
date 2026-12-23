"""The use cases of an item a role noticed (docs/adr/0014-a-finding-is-entered-once-per-place.md)."""
from ..domain.cover import Known, cover
from ..domain.place import Place, digest_of, place_of, place_of_test
from ..domain.restated import restated_test


def restates(path: str, text_seen: str | None, line: int, seen: str, why: str, failed: list[str], patterns: list[str],
             test_place_from: str) -> str | None:
    """The id of the failed test that the finding at `path:line` restates, or None. `text_seen` is the file as the role saw it (None: not read)."""
    place = place_of(path, text_seen, line, patterns)
    return restated_test(place, seen, why, {test: place_of_test(test, test_place_from) for test in failed})


def covered_by(place: Place, text_target: str | None, known: list[Known], patterns: list[str], for_engine_test: bool = False) -> Known | None:
    """The finding of `known` that covers `place`: the digest of the place on the target (`text_target`), then `cover`."""
    return cover(digest_of(place.file, text_target, place, patterns), known, for_engine_test)
