"""`task_filing.contract`: the rules a repository says a task has to hold, as the settings give them and refuse them."""
import pytest

from vataga.engine import settings
from tests.engine.test_settings import home  # noqa: F401  (fixture)

DEFAULTS, OWN = "repository_defaults", 'repositories."o/r"'


def rule(table, name, holds="steps > 0", says="the task has no plan", more=""):
    lines = [f'[{table}.task_filing.contract."{name}"]', *([f'holds = "{holds}"'] if holds else []), *([f'says = "{says}"'] if says else []), more]
    return "\n".join(lines) + "\n"


def planned(text):
    """`text` in settings that name the parser `steps` for every repository."""
    return f'[{DEFAULTS}.task_filing]\nparser = "steps"\n' + text


def names_of(loaded, repository="o/r"):
    return [one.name for one in loaded.filing_contract(repository)]


def test_without_a_contract_nothing_is_asked(home):
    assert home.load().filing_contract("o/r") == ()


def test_the_rules_are_those_of_every_layer_in_the_order_of_the_settings(home):
    home.repository_layer(planned(rule(DEFAULTS, "z plan") + rule(DEFAULTS, "a small plan", "steps <= 4", "{steps} steps") + rule(OWN, "one.size", "size != ''", "no size")))
    home.machine_layer(f'[{OWN}.task_filing.contract."z plan"]\nsays = "file a plan"\n')
    loaded = home.load()
    assert loaded.filing_contract("o/r") == (
        ("z plan", "steps > 0", "file a plan"), ("a small plan", "steps <= 4", "{steps} steps"), ("one.size", "size != ''", "no size"))
    assert names_of(loaded, "o/other") == ["z plan", "a small plan"]


def test_a_disabled_rule_is_not_asked(home):
    home.repository_layer(planned(rule(DEFAULTS, "a plan") + rule(DEFAULTS, "a size", "size != ''") + f'[{OWN}.task_filing.contract."a plan"]\ndisabled = true\n'))
    loaded = home.load()
    assert names_of(loaded) == ["a size"]
    assert names_of(loaded, "o/other") == ["a plan", "a size"]


def test_a_higher_layer_drops_a_rule_of_a_lower_file(home):
    home.repository_layer(rule(OWN, "a plan", "estimate > 0"))
    home.machine_layer(f'[{OWN}.task_filing.contract."a plan"]\ndisabled = true\n')
    assert home.load().filing_contract("o/r") == ()


def test_a_rule_may_read_the_labels(home):
    home.repository_layer(planned(rule(OWN, "no draft", "!('draft' in labels)", "{labels}")))
    assert names_of(home.load()) == ["no draft"]


@pytest.mark.parametrize("table", [DEFAULTS, OWN])
@pytest.mark.parametrize("fields, problem", [
    ({"holds": "estimate > 0"}, "holds .*unknown name estimate"),
    ({"says": "{estimate} is missing"}, "says .*unknown name estimate"),
    ({"says": "{steps.real} is missing"}, "says .*unknown name steps.real"),
    ({"says": "{} is missing"}, "says .*unknown name"),
    ({"says": "{steps:x} is missing"}, "says .*only `{name}`"),
    ({"says": "{steps is missing"}, "says .*not a valid template"),
    ({"holds": "steps >"}, "holds cannot be used"),
    ({"holds": "steps"}, "holds .*expected bool"),
    ({"holds": "setting('cards.confirm') == 'none'"}, "holds .*unknown function setting"),
    ({"holds": ""}, "has no holds"),
    ({"says": ""}, "has no says"),
])
def test_a_rule_that_cannot_be_answered_is_refused(home, table, fields, problem):
    home.repository_layer(planned(rule(table, "a plan", **fields)))
    with pytest.raises(settings.SettingsError, match=problem):
        home.load()


@pytest.mark.parametrize("parser_table, rule_table", [(DEFAULTS, DEFAULTS), (OWN, OWN), (OWN, DEFAULTS), (DEFAULTS, OWN)])
def test_a_rule_without_a_parser_is_refused(home, parser_table, rule_table):
    home.repository_layer(f'[{parser_table}.task_filing]\nparser = ""\n' + rule(rule_table, "a plan", "true", "no"))
    with pytest.raises(settings.SettingsError, match="names no parser"):
        home.load()


def test_a_default_rule_holds_for_repositories_that_each_name_their_parser(home):
    home.repository_layer(f'[{DEFAULTS}.task_filing]\nparser = ""\n[{OWN}.task_filing]\nparser = "steps"\n' + rule(DEFAULTS, "a plan"))
    assert names_of(home.load()) == ["a plan"]


def test_no_parser_is_shipped(home):
    """With nothing but the shipped layer to name one, a repository has no parser: a plan is read only where the settings say so."""
    loaded = home.load()
    assert loaded.repository_value("o/r", "task_filing.parser") == ""
    assert loaded.layer("repository_defaults.task_filing.parser") == "shipped"
