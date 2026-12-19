"""The pure part of the rules check (vataga/engine/rules.py): the paths, the reading of a `.feature`, the problems of a head."""
import re

import pytest

from vataga.engine import rules

OWN = {"@task-12"}
TARGET = "@target"

FEATURE = """\
@area
Feature: Area
  What the area is.

  Background:
    Given a thing

  @target @task-12
  Scenario: Own
    Given one
    Then two

  @target @task-7
  Scenario: Other
    Given three

  Rule: Built
    The text of the rule.

    @target @task-12
    Scenario Outline: Many
      Given <a>

      @target @task-12
      Examples: first
        | a |
        | 1 |

      Examples: second
        | a |
        | 2 |
"""


def changed(old, new, own=OWN, path="product/a.feature"):
    return rules.problems(own, TARGET, {path: old}, {path: new})


def test_under_takes_a_folder_a_file_and_a_glob():
    paths = ["product/", "docs/README.md", "spec/**/*.feature"]
    assert rules.under("product/a/b.feature", paths) and rules.under("docs/README.md", paths) and rules.under("spec/x/y.feature", paths)
    assert not rules.under("docs/README.md.bak", paths) and not rules.under("products/a", paths) and not rules.under("spec/x.txt", paths)


def test_own_tags_fills_the_number():
    assert rules.own_tags("@issue-{number}", [3, 4]) == {"@issue-3", "@issue-4"}


def test_parse_reads_examples_with_the_tags_they_inherit_and_one_per_examples_block():
    examples, frames = rules.parse(FEATURE)
    assert ("Area", "", "Own", "") in examples and examples[("Area", "", "Own", "")].tags == {"@area", "@target", "@task-12"}
    first, second = examples[("Area", "Built", "Many", "0")], examples[("Area", "Built", "Many", "1")]
    assert first.tags == {"@area", "@target", "@task-12"} and second.tags == {"@area", "@target", "@task-12"}
    assert first.line == 25 and first.body != second.body
    assert set(frames) == {("feature", "Area"), ("background", "Area", ""), ("rule", "Area", "Built")}
    assert frames[("feature", "Area")].tags == {"@area"} and frames[("rule", "Area", "Built")].body == ("The text of the rule.",)


@pytest.mark.parametrize("text", ["Feature: A\n  Scenario: x\n    Given a\n    and not a step\n",
                                  "Feature: A\n  Scenario: x\n    Given a\n  Scenario: x\n    Given b\n",
                                  "Feature: A\n  Rule: r\n    Scenario: x\n      Given a\n    Scenario: x\n      Given b\n",
                                  "Feature: A\nFeature: B\n", "Scenario: x\n  Given a\n", "Feature: A\n  @a junk\n  Scenario: x\n    Given a\n",
                                  "Feature: A\n  Scenario: x\n    Given a\n  @dangling\n"])
def test_parse_refuses_what_gherkin_refuses_and_one_key_twice(text):
    with pytest.raises(rules.Unparsed):
        rules.parse(text)


def test_nothing_changed_is_no_problem():
    assert changed(FEATURE, FEATURE) == []


def test_taking_the_target_tag_out_of_an_example_of_the_task_is_allowed():
    assert changed(FEATURE, FEATURE.replace("  @target @task-12\n  Scenario: Own", "  @task-12\n  Scenario: Own")) == []


def test_a_target_tag_on_a_line_of_its_own_is_turned_on_by_taking_the_line_out():
    old = "Feature: A\n\n  @target\n  @task-12\n  Scenario: x\n    Given a\n"
    assert changed(old, old.replace("  @target\n", "")) == []


def test_one_examples_block_and_a_whole_rule_may_be_turned_on():
    one = FEATURE.replace("      @target @task-12\n      Examples: first", "      @task-12\n      Examples: first")
    assert changed(FEATURE, one) == []
    rule = "Feature: A\n\n  @target @task-12\n  Rule: R\n\n    Scenario: x\n      Given a\n"
    assert changed(rule, rule.replace("@target @task-12", "@task-12")) == []


def test_a_tag_moved_between_a_scenario_and_its_examples_block_is_a_problem():
    old_task = """Feature: A

  @target @task-12
  Scenario Outline: Many
    Given <a>

    @target
    Examples: first
      | a |
      | 1 |
"""
    moved_task = old_task.replace("  @target @task-12\n  Scenario Outline", "  @target\n  Scenario Outline").replace(
        "    @target\n    Examples", "    @target @task-12\n    Examples")
    found = changed(old_task, moved_task)
    assert len(found) == 1 and found[0].endswith(": tags changed"), found
    moved_back = changed(moved_task, old_task)
    assert len(moved_back) == 1 and moved_back[0].endswith(": tags changed"), moved_back

    old_target = """Feature: A

  @target @task-12
  Scenario Outline: Many
    Given <a>

    @task-12
    Examples: first
      | a |
      | 1 |
"""
    moved_target = old_target.replace("  @target @task-12\n  Scenario Outline", "  @task-12\n  Scenario Outline").replace(
        "    @task-12\n    Examples", "    @target @task-12\n    Examples")
    found = changed(old_target, moved_target)
    assert len(found) == 1 and found[0].endswith(": tags changed"), found


def test_a_tag_moved_from_a_feature_or_a_rule_to_a_scenario_is_a_problem():
    moved_from_feature = changed(
        "@target\nFeature: A\n\n  Scenario: x\n    Given a\n",
        "Feature: A\n\n  @target\n  Scenario: x\n    Given a\n",
    )
    assert len(moved_from_feature) == 1 and moved_from_feature[0].endswith(": tags changed"), moved_from_feature
    moved_from_rule = changed(
        "Feature: A\n\n  @target @task-12\n  Rule: R\n\n    Scenario: x\n      Given a\n",
        "Feature: A\n\n  @task-12\n  Rule: R\n\n    @target\n    Scenario: x\n      Given a\n",
    )
    assert len(moved_from_rule) == 1 and moved_from_rule[0].endswith(": tags changed"), moved_from_rule


def test_taking_the_target_out_of_one_line_of_an_outline_while_it_stays_in_the_other_is_allowed():
    old = """Feature: A

  @target @task-12
  Scenario Outline: Many
    Given <a>

    @target @task-12
    Examples: first
      | a |
      | 1 |
"""
    assert changed(old, old.replace("  @target @task-12\n  Scenario Outline", "  @task-12\n  Scenario Outline")) == []
    assert changed(old, old.replace("    @target @task-12\n    Examples", "    @task-12\n    Examples")) == []


def test_a_rule_turned_on_judges_the_examples_under_it():
    old = "Feature: A\n\n  @target\n  Rule: R\n\n    @task-12\n    Scenario: x\n      Given a\n\n    @task-7\n    Scenario: y\n      Given b\n"
    found = changed(old, old.replace("  @target\n", ""))
    assert [line.split(": ", 1)[1] for line in found] == ["turns on an example of another task"]


@pytest.mark.parametrize("new,said", [
    (FEATURE.replace("@target @task-7\n  Scenario: Other", "@task-7\n  Scenario: Other"), "turns on an example of another task"),
    (FEATURE.replace("  @target @task-12\n  Scenario: Own", "  Scenario: Own"), "tags changed"),
    (FEATURE.replace("@target @task-7\n  Scenario: Other", "@target @task-7 @new\n  Scenario: Other"), "tags changed"),
    (FEATURE.replace("  @target @task-12\n  Scenario: Own", "  @task-12\n  Scenario: Own").replace("@target @task-7", "@task-7"), None),
    (FEATURE.replace("Given three", "Given four"), "example changed"),
    (FEATURE.replace("Then two\n", "Then two\n    And more\n"), "example changed"),
    (FEATURE.replace("| 2 |", "| 3 |"), "example changed"),
    (FEATURE + "\n  Scenario: New\n    Given a\n", "example added"),
    (FEATURE.replace("  @target @task-7\n  Scenario: Other\n    Given three\n\n", ""), "example removed: Other"),
    (FEATURE.replace("What the area is.", "Something else."), "feature changed"),
    (FEATURE.replace("The text of the rule.", "Other text."), "rule changed"),
    (FEATURE.replace("Given a thing", "Given another thing"), "background changed"),
    (FEATURE.replace("@area\n", "@area @target\n"), "feature tags changed"),
    (FEATURE.replace("@area\n", ""), "feature tags changed"),
    (FEATURE.replace("  Rule: Built", "  @doc\n  Rule: Built"), "rule tags changed"),
    (FEATURE.replace("  Rule: Built", "  Rule: Renamed"), "rule removed: Built"),
    (FEATURE.replace("    The text of the rule.\n", "    The text of the rule.\n\n    Background:\n      Given more\n"), "background added"),
    (FEATURE.replace("  Scenario: Own", "  Scenario: Own\n    Given one\n  Scenario: Own", 1), "does not parse"),
])
def test_every_change_but_turning_an_example_on_is_a_problem(new, said):
    found = changed(FEATURE, new)
    if said is None:
        assert found      # two changes at once: the own example is turned on, the other one is not
    else:
        assert any(re.fullmatch(rf"product/a\.feature(:\d+)?: {re.escape(said)}.*", line) for line in found), found


def test_the_target_tag_added_turns_an_example_off():
    old = FEATURE.replace("@target @task-7", "@task-7")
    assert [line.split(": ", 1)[1] for line in changed(old, FEATURE)] == ["turns off an example"]


def test_files_that_are_no_feature_are_compared_whole_and_a_file_there_only_at_one_side_is_added_or_removed():
    both = {"product/glossary.md": "a", "docs/adr/1.md": "x", "docs/adr/2.md": None, "product/same.md": "s"}
    after = {"product/glossary.md": "b", "docs/adr/1.md": None, "docs/adr/2.md": "y", "product/same.md": "s"}
    assert rules.problems(OWN, TARGET, both, after) == ["docs/adr/1.md: removed", "docs/adr/2.md: added", "product/glossary.md: changed"]


def test_a_feature_that_does_not_parse_at_the_head_is_named_with_why_and_one_that_did_not_at_the_fork_is_compared_as_text():
    found = changed(FEATURE, "Feature: A\n  Scenario: x\n    Given a\n    junk\n")
    assert len(found) == 1 and found[0].startswith("product/a.feature: does not parse: line 4")
    broken = "Feature: A\n  Scenario: x\n    Given a\n    junk\n"
    assert changed(broken, broken) == [] and changed(broken, FEATURE) == ["product/a.feature: changed"]


def test_changing_an_outline_to_a_scenario_is_blocked():
    assert changed(FEATURE, FEATURE.replace('Scenario Outline: Many', 'Scenario: Many'))


def test_changing_doc_string_indentation_is_blocked():
    old = 'Feature: A\n  Scenario: x\n    Given a\n      """\n      value\n      """\n'
    assert changed(old, old.replace('      value', '        value'))
