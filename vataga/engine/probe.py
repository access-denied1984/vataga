"""`vataga engine role-probe`: run one role once through the agent port and print what it decided."""
import json
import time

from . import agents, answer_schema, includes, languages, settings, skills
from .agent import FINISHED

PROMPT = """{brief}
{languages}

You are run by a probe, not by a task: there is no card and no diff. Check that you can work as this role and
answer.
{finish}"""


def brief_text(role, loaded):
    """The text of the role's instruction with its included files put in; `includes.IncludeError` when a part of it cannot be had."""
    path = settings.instruction_path(loaded.value(f"roles.{role}.instruction"), loaded.repo, shipped=loaded.shipped)
    if not path.is_file():
        return f"You are the {role} role."
    text = path.read_text()
    return includes.expand(text, {name: read_included(path, name) for name in includes.names(text, path)}, path)


def read_included(instruction, name):
    """The text of the file `name` beside `instruction`; a link that leads out of that folder is refused."""
    try:
        file = (instruction.parent / name).resolve()
        if not file.is_relative_to(instruction.parent.resolve()):
            raise includes.IncludeError(f"{instruction}: {name} is refused: it leads out of the folder of the instruction")
        return file.read_text()
    except (OSError, RuntimeError, UnicodeDecodeError) as error:
        raise includes.IncludeError(f"{instruction}: cannot read {name}: {error.__class__.__name__}") from None


def report_skills(role, model, loaded):
    """The practices the role gets and whether the agent that runs `model` has them installed: `(report line, prompt lines)`."""
    port, names = skills.connect(loaded), loaded.value(f"roles.{role}.skills", [])
    agent = agents.adapter_name(loaded, model.partition(":")[0])
    words = agents.client_of(loaded, model)
    missing, failed = port.check(agent, names, words)
    shown = ", ".join(f"{name} {'MISSING' if name in missing else 'installed'}" for name in names) or "none"
    if failed:
        shown += f" (listing failed: {failed})"
    return f"skills {role} ({loaded.value('skills.adapter', 'superpowers')}, {agent}): {shown}", port.prompt(names)


def run(role, model, folder, loaded, effort=None, state=None, timeout=900, out=print):
    adapter = agents.connect(loaded, state=state)
    line, practices = report_skills(role, model, loaded)
    out(line)
    verdicts = loaded.value(f"roles.{role}.verdicts", ["done"])
    try:
        brief = brief_text(role, loaded)
    except includes.IncludeError as error:      # nothing is started: the role would run on a part of its instructions
        out(str(error))
        return 1
    prompt = PROMPT.format(brief=brief + "\n" + practices, languages=languages.prompt_line(loaded, None),
                           finish=answer_schema.text(answer_schema.of(loaded, role)) + agents.finish_text(verdicts))
    handle = adapter.start(agents.spec_of(loaded, None, role, model, folder, prompt, effort or loaded.value(f"roles.{role}.effort")))
    out(f"agent {handle} started")
    deadline = time.monotonic() + timeout
    while adapter.poll(handle) != FINISHED:
        if time.monotonic() > deadline:
            out(f"agent {handle} still running after {timeout}s; read it later with its handle")
            return 1
        time.sleep(1)
    result = adapter.result(handle)
    out(json.dumps(result, indent=2))
    return 0 if result["verdict"] not in ("failed", "lost") else 1
