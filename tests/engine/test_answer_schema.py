"""The schema of a role's answer as the settings hold it (docs/adr/0026-a-role-answers-by-a-schema.md)."""
import json
import re
from pathlib import Path

import pytest

from vataga import shipped
from vataga.agents import protocol
from vataga.engine import answer_schema, settings

from tests.agents.specs import spec

ROLES = Path(shipped.DIR) / "roles"
NAMES = ("worker", "reviewer", "orchestrator", "triage", "fixer", "qa", "splitter", "pr reviewer")


def load(tmp_path, machine="", repository=""):
    (tmp_path / "cfg" / "engine").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cfg" / "engine" / "demo.toml").write_text(repository)
    (tmp_path / "machine.toml").write_text(f'config_repo = "{tmp_path / "cfg"}"\n')
    (tmp_path / "engine.toml").write_text(machine)
    return settings.load("demo", machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    return load(tmp_path_factory.mktemp("shipped"))


def errors(loaded, role, verdict, data, question=None):
    one = spec(verdicts=tuple(loaded.value(f"roles.{role}.verdicts")), result_schema=answer_schema.of(loaded, role, question))
    return protocol.validate(one, {"verdict": verdict, "data": data})


@pytest.mark.parametrize("role", NAMES)
def test_every_shipped_role_has_a_closed_schema_for_each_verdict(loaded, role):
    schema = answer_schema.of(loaded, role)
    assert set(schema) == set(loaded.value(f"roles.{role}.verdicts"))
    for own in schema.values():
        assert own["additionalProperties"] is False and "noticed" in own["properties"]


def examples():
    for path in sorted(ROLES.glob("*.md")):
        for block in re.findall(r"```json\n(.*?)```", path.read_text(), re.S):
            value = json.loads(block)
            if "verdict" in value:
                yield path.stem.replace("-", " "), value


@pytest.mark.parametrize("role,value", list(examples()), ids=lambda v: v if isinstance(v, str) else v["verdict"])
def test_the_examples_of_the_instructions_keep_to_the_schemas(loaded, role, value):
    question = None
    if role == "orchestrator":
        question = (["cache"], False)
    if role == "pr reviewer" and value["verdict"] not in loaded.value(f"roles.{role}.verdicts"):
        pytest.skip("a verdict only a repository gives the role")
    assert errors(loaded, role, value["verdict"], value["data"], question) == []


def test_the_options_of_the_question_are_in_the_schema(loaded):
    schema = answer_schema.of(loaded, "orchestrator", (["accept", "stop"], True))
    assert schema["answer"]["properties"]["option"] == {"enum": ["accept", "stop"]}


@pytest.mark.parametrize("question", [None, ([], False)])
def test_no_question_or_no_options_leaves_the_property_out(loaded, question):
    schema = answer_schema.of(loaded, "orchestrator", question)
    assert "option" not in schema["answer"]["properties"] and "option" not in schema["answer"]["required"]


def test_an_ask_of_the_scheme_needs_an_option_and_a_role_question_a_text(loaded):
    ids = ["accept", "stop"]
    assert errors(loaded, "orchestrator", "answer", {"reason": "r"}, (ids, True))
    assert errors(loaded, "orchestrator", "answer", {"reason": "r", "option": "stop"}, (ids, True)) == []
    assert errors(loaded, "orchestrator", "answer", {"reason": "r", "option": "stop"}, (ids, False))
    assert errors(loaded, "orchestrator", "answer", {"reason": "r", "text": "t"}, (ids, False)) == []


def test_an_escalation_of_a_question_needs_a_reason_and_of_a_finding_does_not(loaded):
    asked = {"question": "q", "options": [{"id": "a", "label": "A"}]}
    assert errors(loaded, "orchestrator", "escalate", {}, (["accept"], True))
    assert errors(loaded, "orchestrator", "escalate", asked) == []


@pytest.mark.parametrize("layer", ["machine", "repository"])
def test_a_layer_that_adds_a_field_keeps_the_rest(tmp_path, layer):
    text = '[roles.reviewer.result_schema.go]\nproperties.risk = {type = "string"}\n'
    loaded = load(tmp_path, **{layer: text})
    schema = answer_schema.of(loaded, "reviewer")
    assert {"risk", "findings", "noticed"} <= set(schema["go"]["properties"])
    assert schema["go"]["additionalProperties"] is False
    assert "risk" not in schema["no_go"]["properties"]


def test_two_layers_merge_by_verdict_and_property(tmp_path):
    loaded = load(tmp_path, repository='[roles.reviewer.result_schema.go]\nproperties.risk = {type = "string"}\n',
                  machine='[roles.reviewer.result_schema.go]\nproperties.cost = {type = "integer"}\n')
    assert {"risk", "cost", "findings"} <= set(answer_schema.of(loaded, "reviewer")["go"]["properties"])


def test_one_table_for_all_verdicts_replaces_the_shipped_ones(tmp_path):
    loaded = load(tmp_path, machine='[roles.reviewer.result_schema]\nrequired = ["summary"]\n')
    assert answer_schema.of(loaded, "reviewer") == {"required": ["summary"]}
    assert errors(loaded, "reviewer", "go", {"summary": "s", "more": 1}) == []


def test_the_text_tells_each_verdict_its_fields(loaded):
    told = answer_schema.text(answer_schema.of(loaded, "orchestrator", (["accept", "stop"], True)))
    assert "answer:" in told and "escalate:" in told and '["accept", "stop"]' in told
    assert answer_schema.text(None) == ""
