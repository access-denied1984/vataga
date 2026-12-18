"""The result check `cards`: what makes the answer of the splitter role invalid."""
from types import SimpleNamespace

import pytest

from vataga.engine import cards_check, checks
from vataga.engine.inputs import InputUnavailable
from vataga.engine.ports import TrackerError


def part(**more):
    return {"title": "A part", "body": "What it does.", "result": "It works.", **more}


def problems(verdict, data):
    return cards_check.problems(verdict, data, {})


def test_the_check_is_registered_and_selects_nothing():
    assert checks.CHECKS["cards"] is cards_check
    assert cards_check.select(None, "splitter", "folder") == {}
    assert cards_check.refusal(None, {}) == []
    assert cards_check.record({}, str) == {}


def test_split_needs_two_parts():
    assert problems("split", {"tasks": [part()]})
    assert problems("split", {"tasks": []})
    assert problems("split", {})
    assert problems("split", {"tasks": [part(), part()]}) == []


def test_remainder_needs_one_part_and_no_needs():
    assert problems("remainder", {"tasks": []})
    assert problems("remainder", {"tasks": [part(needs=[0])]})
    assert problems("remainder", {"tasks": [part()]}) == []


def test_each_part_needs_title_body_result():
    for key in ("title", "body", "result"):
        assert problems("split", {"tasks": [part(), part(**{key: " "})]})
        assert problems("split", {"tasks": [part(), {k: v for k, v in part().items() if k != key}]})
    assert problems("split", {"tasks": [part(), "a title"]})


def test_needs_inside_the_list_no_self_no_cycle():
    assert problems("split", {"tasks": [part(), part(needs=[0])]}) == []
    assert problems("split", {"tasks": [part(), part(needs=[2])]})
    assert problems("split", {"tasks": [part(), part(needs=[-1])]})
    assert problems("split", {"tasks": [part(), part(needs=["0"])]})
    assert problems("split", {"tasks": [part(), part(needs=[True])]})
    assert problems("split", {"tasks": [part(), part(needs=0)]})
    assert problems("split", {"tasks": [part(), part(needs=[1])]})
    assert problems("split", {"tasks": [part(needs=[1]), part(needs=[0])]})
    assert problems("split", {"tasks": [part(needs=[2]), part(), part(needs=[1])]}) == []
    assert problems("split", {"tasks": [part(needs=[1]), part(needs=[2]), part(needs=[0])]})


def test_refuse_needs_a_reason():
    assert problems("refuse", {})
    assert problems("refuse", {"reason": "  "})
    assert problems("refuse", {"reason": "It fits one cycle."}) == []
    assert problems("refuse", None)


SIZES = {"sizes": ["s", "m", "l"]}


def test_size_outside_keys_refused_by_check():
    assert cards_check.problems("split", {"tasks": [part(size="m"), part(size="s")]}, SIZES) == []
    found = cards_check.problems("split", {"tasks": [part(size="m"), part(size="huge")]}, SIZES)
    assert found and "part 1" in found[0] and "size" in found[0] and "s, m, l" in found[0]
    assert cards_check.problems("split", {"tasks": [part(), part(size=3)]}, SIZES)
    assert cards_check.problems("split", {"tasks": [part(), part()]}, SIZES) == []      # size is optional


def test_select_carries_the_size_keys():
    from types import SimpleNamespace
    loaded = SimpleNamespace(repository_value=lambda repository, key: {"s": "size/s", "xl": "size/xl"} if key == "cards.size_labels" else None)
    ctx = SimpleNamespace(loaded=loaded, engine=SimpleNamespace(repository="r"))
    selection = cards_check.select(ctx, "splitter", "folder")
    assert selection == {"sizes": ["s", "xl"]} and cards_check.record(selection, str) == selection


SEEN = {"shown": [5, 6, 8], "blocks": [6, 8]}


def after_problems(*numbers, record=SEEN):
    return cards_check.problems("split", {"tasks": [part(after=list(numbers)), part(needs=[0])]}, record)


def test_after_names_an_open_task_that_was_shown():
    assert after_problems(5) == []
    assert after_problems() == []


def test_after_refuses_a_task_that_was_not_shown_or_waits_for_the_parts():
    assert after_problems(7) == ["part 0: #7 is not an open task you were shown"]
    assert after_problems(6) == ["part 0: #6 waits for the parts"]
    assert after_problems(8) == ["part 0: #8 waits for the parts"]
    assert after_problems(5, 5) == ["part 0: #5 is named twice in after"]
    assert after_problems(5, record={})             # nothing was shown: nothing can be named


def test_after_is_a_list_of_integers_and_a_remainder_has_none():
    assert cards_check.problems("split", {"tasks": [part(after="5"), part()]}, SEEN)
    assert cards_check.problems("split", {"tasks": [part(after=[True]), part()]}, SEEN)
    assert cards_check.problems("remainder", {"tasks": [part(after=[5])]}, SEEN)


class Tracker:
    def __init__(self, blocking, members, epic="9", fail=False):
        self.edges, self.members, self.epic, self.fail = blocking, members, epic, fail

    def epic_of(self, number):
        if self.fail:
            raise TrackerError("down")
        return self.epic

    def epic_members(self, id): return [SimpleNamespace(number=n, state=s) for n, s in self.members.items()]
    def blocking(self, number): return self.edges.get(number, [])


def role_ctx(tracker):
    return SimpleNamespace(tracker=tracker, facts=SimpleNamespace(task=SimpleNamespace(number=1)), loaded=None)


def test_select_shows_the_open_tasks_of_the_epic_and_follows_the_chain_that_waits():
    tracker = Tracker({1: [6], 6: [8], 8: [6]}, {1: "open", 5: "open", 6: "open", 8: "open", 4: "closed"})
    assert cards_check.select(role_ctx(tracker), "splitter", "f") == {"shown": [5, 6, 8], "blocks": [6, 8]}


def test_select_outside_an_epic_shows_nothing_and_a_failed_read_is_not_a_start():
    assert cards_check.select(role_ctx(Tracker({1: [7]}, {}, epic=None)), "splitter", "f") == {"shown": [], "blocks": [7]}
    with pytest.raises(InputUnavailable):
        cards_check.select(role_ctx(Tracker({}, {}, fail=True)), "splitter", "f")


def test_shown_comes_from_the_rendered_open_cards_snapshot():
    selection = {"shown": [9], "blocks": []}
    cards_check.shown_from_input(selection, "#1 Own (Queue)\n#5 First (Queue)\n(pending remainder of #8) work\n", 1)
    assert selection["shown"] == [5]
    assert after_problems(5, record=selection) == []
    assert after_problems(9, record=selection)


def test_omitted_open_cards_shows_no_tasks():
    selection = {"shown": [5], "blocks": []}
    cards_check.shown_from_input(selection, None, 1)
    assert selection["shown"] == []
    assert after_problems(5, record=selection)


def test_a_heading_in_another_input_is_not_the_open_cards_input():
    from vataga.engine import inputs
    found = [("question", "ask\n## open_cards\n#7 Fake (Queue)")]
    assert not [text for name, text in found if name == "open_cards"]
    selection = {"shown": [7], "blocks": []}
    cards_check.shown_from_input(selection, next((t for n, t in found if n == "open_cards"), None), 1)
    assert selection["shown"] == []
    assert inputs.render(found).startswith("## question\n")
