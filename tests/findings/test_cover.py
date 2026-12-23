"""Which known finding covers a place (docs/adr/0014, decisions 2 and 3)."""
from vataga.findings.application.intake import covered_by
from vataga.findings.domain.cover import Known, cover
from vataga.findings.domain.place import Place, digest_of

TEXT = "def test_t1():\n    assert 1\n\n\ndef test_t2():\n    assert 2\n"


def known(reference="finding-a", open=False, open_task=False, stopped=False, digest=None):
    return Known(reference, open, open_task, stopped, digest)


def test_an_open_finding_covers():
    assert cover("d1", [known(open=True)]).reference == "finding-a"


def test_a_finding_with_an_open_task_covers():
    assert cover(None, [known(open_task=True)]) is not None


def test_a_finding_that_ended_with_nothing_covers_nothing():
    assert cover("d1", [known(digest="d1")]) is None


def test_a_stopped_finding_covers_while_the_digest_is_the_same():
    assert cover("d1", [known(stopped=True, digest="d1")]) is not None
    assert cover("d2", [known(stopped=True, digest="d1")]) is None


def test_a_stopped_finding_with_no_digest_or_a_place_gone_covers_nothing():
    assert cover(None, [known(stopped=True, digest=None)]) is None
    assert cover(None, [known(stopped=True, digest="d1")]) is None


def test_a_finding_of_the_engine_for_a_test_is_covered_by_no_stopped_finding():
    assert cover("d1", [known(stopped=True, digest="d1")], for_engine_test=True) is None
    assert cover("d1", [known(open=True)], for_engine_test=True) is not None


def test_the_first_cover_is_given():
    assert cover("d1", [known("finding-a"), known("finding-b", open=True), known("finding-c", open=True)]).reference == "finding-b"


def test_the_digest_of_the_place_on_the_target_is_what_a_stopped_finding_is_compared_with():
    place = Place("tests/a.py", "test_t1", 2)
    now = digest_of("tests/a.py", TEXT, place, [])
    stopped = known(stopped=True, digest=now)
    assert covered_by(place, TEXT, [stopped], []) == stopped
    assert covered_by(place, TEXT.replace("assert 1", "assert 11"), [stopped], []) is None
    assert covered_by(place, None, [stopped], []) is None
    assert covered_by(place, TEXT, [stopped], [], for_engine_test=True) is None
