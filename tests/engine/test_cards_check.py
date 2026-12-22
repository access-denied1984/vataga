"""The result check `cards`: what makes the answer of the splitter role invalid."""
from vataga.engine import cards_check, checks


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


def test_select_carries_the_number_of_the_split_task():
    from types import SimpleNamespace
    loaded = SimpleNamespace(repository_value=lambda repository, key: None)
    ctx = SimpleNamespace(loaded=loaded, engine=SimpleNamespace(repository="r"), task=SimpleNamespace(number=1058))
    assert cards_check.select(ctx, "splitter", "folder")["task"] == 1058


def test_after_naming_the_split_task_itself_is_refused():
    found = cards_check.problems("split", {"tasks": [part(), part(after=[7])]}, {"task": 7})
    assert found and "part 1" in found[0] and "#7" in found[0]
    assert cards_check.problems("split", {"tasks": [part(), part(after=[8])]}, {"task": 7}) == []


def test_after_is_a_list_of_task_numbers():
    assert problems("split", {"tasks": [part(after=[314]), part(after=[])]}) == []
    assert problems("split", {"tasks": [part(), part(after=["314"])]})
    assert problems("split", {"tasks": [part(), part(after=[True])]})
    assert problems("split", {"tasks": [part(), part(after=[0])]})
    assert problems("split", {"tasks": [part(), part(after=314)]})


def test_a_remainders_part_has_no_after():
    assert problems("remainder", {"tasks": [part(after=[314])]})
