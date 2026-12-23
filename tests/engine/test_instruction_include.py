"""A line `{include: <path>}` of a role's instruction is replaced by the text of that file in the role's prompt."""
import pytest

from vataga.engine import api, includes, probe
from tests.engine import test_live_check as live

LINE = "{include: common/architecture.md}"


def instruction(tmp_path, text, **files):
    """The settings of a worker whose instruction is `text`, in a folder that also holds `common/<name>.md` of each of `files`."""
    common = tmp_path / "roles" / "common"
    common.mkdir(parents=True)
    for name, content in files.items():
        (common / f"{name}.md").write_text(content)
    (tmp_path / "roles" / "worker.md").write_text(text)
    return f'[roles.worker]\ninstruction = "{tmp_path / "roles" / "worker.md"}"\n'


def brief(tmp_path, text, **files):
    return probe.brief_text("worker", live.machine(tmp_path, instruction(tmp_path, text, **files)))


def refusal(tmp_path, text, **files):
    with pytest.raises(includes.IncludeError) as error:
        brief(tmp_path, text, **files)
    message = str(error.value)
    assert str(tmp_path / "roles" / "worker.md") in message
    return message


def test_the_line_is_replaced_by_the_text_of_the_file(tmp_path):
    assert brief(tmp_path, f"Before.\n{LINE}\nAfter.\n", architecture="# Architecture\nRules.\n") == "Before.\n# Architecture\nRules.\nAfter.\n"


def test_every_line_is_replaced_also_the_last_one_and_one_with_spaces_around(tmp_path):
    assert brief(tmp_path, f"  {LINE}  \n{{include: common/b.md}}", architecture="A\n", b="B\n") == "A\nB"


@pytest.mark.parametrize("text", ["Plain text.\n\n", "Say {include: common/a.md} in a sentence.\n", "{live_check}\n{ \"a\": 1 }\n{includes: x}\n"])
def test_an_instruction_without_the_line_is_unchanged(tmp_path, text):
    assert brief(tmp_path, text) == text


def test_other_braces_of_the_included_file_stay(tmp_path):
    assert brief(tmp_path, LINE, architecture='{"verdict": "done"} {x}\n') == '{"verdict": "done"} {x}'


def test_a_missing_file_is_refused_by_name(tmp_path):
    assert "common/architecture.md" in refusal(tmp_path, LINE)


def test_a_file_that_cannot_be_read_as_text_is_refused(tmp_path):
    text = instruction(tmp_path, LINE)
    (tmp_path / "roles" / "common" / "architecture.md").write_bytes(b"\xff\xfe")
    with pytest.raises(includes.IncludeError, match="common/architecture.md"):
        probe.brief_text("worker", live.machine(tmp_path, text))


@pytest.mark.parametrize("path", ["../secret.md", "common/../../secret.md", "common/../common/a.md", "/etc/hostname", ""])
def test_a_path_that_may_leave_the_folder_is_refused_by_name(tmp_path, path):
    (tmp_path / "secret.md").write_text("secret\n")
    assert f"{{include: {path}}}" in refusal(tmp_path, f"{{include: {path}}}\n", a="A\n")


def test_a_link_that_leaves_the_folder_is_refused(tmp_path):
    (tmp_path / "secret.md").write_text("secret\n")
    text = instruction(tmp_path, LINE)
    (tmp_path / "roles" / "common" / "architecture.md").symlink_to(tmp_path / "secret.md")
    with pytest.raises(includes.IncludeError, match="common/architecture.md"):
        probe.brief_text("worker", live.machine(tmp_path, text))


def test_a_nested_line_is_refused_by_name(tmp_path):
    message = refusal(tmp_path, LINE, architecture="Text.\n{include: common/b.md}\n", b="B\n")
    assert "common/architecture.md" in message


def test_a_role_does_not_start_on_a_part_of_its_instructions(tmp_path):
    found, agent = live.engine(tmp_path, instruction(tmp_path, LINE))
    outcome = live.until_started(found, "worker")
    assert outcome.result == "failed" and agent.started == []
    assert "common/architecture.md" in live.json_reason(tmp_path)


def test_the_role_gets_the_text_in_its_prompt(tmp_path):
    found, agent = live.engine(tmp_path, instruction(tmp_path, LINE, architecture="Keep the layers.\n"))
    live.until_started(found, "worker")
    assert "Keep the layers." in agent.started[0]["prompt"] and LINE not in agent.started[0]["prompt"]


def test_the_probe_starts_no_agent_on_a_refused_line(tmp_path, monkeypatch):
    loaded = live.machine(tmp_path, instruction(tmp_path, LINE))

    class Agent:
        def start(self, *args, **kwargs):
            raise AssertionError("an agent was started")

    monkeypatch.setattr(probe.agents, "connect", lambda *args, **kwargs: Agent())
    said = []
    assert probe.run("worker", "claude:sonnet", tmp_path, loaded, out=said.append) == 1
    assert "common/architecture.md" in said[-1]


def test_the_api_reads_the_instruction_as_it_is_written(tmp_path):
    loaded = live.machine(tmp_path, instruction(tmp_path, LINE, architecture="A\n"))
    assert api.instruction_of(tmp_path / "machine.toml", loaded, "worker")[2] == LINE.encode()
