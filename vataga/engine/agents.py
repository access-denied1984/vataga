"""The agent adapters, chosen by settings: `[agent] adapter` names one of `NAMES`, and `[agents.<name>]` holds its settings.

A client is built from the settings by name (`build`): the registry holds names only, so settings validation needs no client
module. The port is vataga/engine/agent.py; a run is described by a `RunSpec` (vataga/agents/protocol.py).
"""
import inspect
import json
import os
import re
import shlex
from pathlib import Path

from . import agent_hooks, answer_schema, machine_file, processes, test_runs
from . import tools as tools_port
from ..agents.protocol import McpServer, RunSpec
from .agent import UNKNOWN, Agent, AgentError

NAMES = ("claude", "codex", "hermes")


def adapter_name(loaded, provider=None):
    """The adapter that runs `provider`'s models: its own `agent`, else `[agent] adapter`."""
    return (provider and loaded.value(f"providers.{provider}.agent")) or loaded.value("agent.adapter", "claude")


def build(loaded, name, state=None) -> Agent:
    """The port over the program of the adapter `name`."""
    from . import adapter_agent        # it imports this module's neighbours
    from .settings import SettingsError
    if name not in NAMES:       # settings.check already refuses it; a Settings built by hand is not checked
        raise SettingsError(f"{loaded.where('agent.adapter')}: agent.adapter must be one of {', '.join(NAMES)}, not {name!r}")
    return adapter_agent.connect(loaded, name, Path(state) if state else None)


def finish_text(verdicts=("done",)) -> str:
    """The last paragraph of a role's prompt: how it hands its result back, as the final JSON object of its last message."""
    return ("When you have finished, end with your result as one JSON object "
            f'{{"verdict": "<one of: {", ".join(verdicts)}>", "data": {{...}}}} and nothing after it.')


def client_of(loaded, model) -> dict[str, str]:
    """`RunSpec.client`: the client table of the model's adapter (a table value as JSON text) with the provider's words laid over it;
    `model` is the client's own name of the model (`agents.<a>.models`, else the model without its provider)."""
    name = adapter_name(loaded, model.partition(":")[0])
    plain = model.partition(":")[2]
    client = {key: value if isinstance(value, str) else json.dumps(value, sort_keys=True) for key, value in loaded.table(f"agents.{name}.client").items()}
    words = words_of(loaded, model)
    if endpoint_of(loaded, model.partition(":")[0]):        # no profile of its own is made for it: `agents.hermes.profiles.<p>` or the client's default
        words["profile"] = loaded.table("agents.hermes.profiles").get(model.partition(":")[0], "")
    return {"hook_wait": str(loaded.value("agents.hook_wait", 20)), **client, **words, "model": loaded.table(f"agents.{name}.models").get(plain, plain)}


def endpoint_of(loaded, provider) -> bool:
    """Whether the agent reaches `provider`'s model at a base URL: its runtime is managed, or it is `external` with `endpoint = true`."""
    from . import runtimes
    return runtimes.managed(loaded, provider) or bool(loaded.provider_value(provider, "endpoint"))


def key_file_of(loaded, provider) -> str | None:
    """The file with `provider`'s bearer key (`~` expanded), or None."""
    path = loaded.value(f"providers.{provider}.key_file")
    return str(Path(path).expanduser()) if path else None


def spec_of(loaded, repository, role, model, folder, prompt, effort, tools=(), kind="role", resume=None, permission=None, endpoint=None, question=None) -> RunSpec:
    """The `RunSpec` of one run of `role` on `model`: every field from the settings, `repository` (None: the probe's, no hooks) and
    what the caller prepared (`folder`, `prompt`, `effort`, `tools`, `endpoint`: where the model is, as `Endpoint`; a chat turn: `kind` "chat", the `resume`d session and its `permission`). A value a run resolves from `{env:}` or `{file:}` is not here:
    it travels only in the stdin payload."""
    provider = model.partition(":")[0]
    name = adapter_name(loaded, provider)
    words = words_of(loaded, model)
    plain = {key: value.format(**words) for key, value in loaded.table(f"agents.{name}.env").items() if not EXTERNAL.fullmatch(value)}
    found = agent_hooks.entries(loaded, repository) if repository else {}
    chat = kind == "chat"
    return RunSpec(
        kind=kind, role=role, model=model, effort=effort, endpoint=endpoint, folder=str(folder), tmpdir="", prompt=prompt, resume=resume,
        verdicts=() if chat else tuple(loaded.value(f"roles.{role}.verdicts", ["done"])),
        result_schema=None if chat else answer_schema.of(loaded, role, question),
        permission=permission or ("write" if loaded.value(f"roles.{role}.writes_code", False) else "read"),
        hooks=tuple(found.values()), gate_data={"test_runs": agent_hooks.forbidden(loaded, repository)} if found else {},
        tool_env={**test_runs.run_env(loaded, repository), **{key: value for key, value in plain.items() if value}},
        tools=tuple(tools),
        mcp_servers={key: McpServer(words[0], tuple(words[1:])) for key, words in tools_port.servers(loaded, name, tools).items()}, client=client_of(loaded, model), title=role,
        question_reply=loaded.value("agents.question_reply", ""), result_retries=loaded.value("agents.result_retries", 1))


class RoutedAgent:
    """The port over several adapters: a model is run by the adapter of its provider; a handle is read by the adapter that
    started it (the state folder names the model). One adapter is built at first use."""

    def __init__(self, loaded, state=None, repository=None):
        self.loaded, self.state, self.repository, self.built = loaded, state, repository, {}

    def adapter(self, name):
        if name not in self.built:
            self.built[name] = build(self.loaded, name, self.state)
        return self.built[name]

    def home(self, handle):
        return Path(self.state) / handle if self.state else processes.STATE / handle

    def start(self, spec, handle=None, env=None, isolate=False):
        return self.adapter(adapter_name(self.loaded, spec.model.partition(":")[0])).start(spec, handle, env, isolate)

    def hooks_of(self, model):
        """The hooks a run of `model` carries: the names of the repository's entries, or `none: <why>`."""
        found = agent_hooks.entries(self.loaded, self.repository) if self.repository else {}
        return list(found) if found else "none: the repository has no hooks"

    def of(self, handle):
        try:
            if not (self.home(handle) / "agent.json").exists():
                return None
            info = processes.read_launch(self.home(handle))
        except (OSError, ValueError):
            return None
        if info is None:        # a newer release's run: its adapter may be unknown here, and any of them takes it as running
            return self.adapter(adapter_name(self.loaded))
        # a home without the `adapter` mark was left by a removed agent path: any adapter supervises it and reads it as failed
        return self.adapter(info.get("adapter") or adapter_name(self.loaded, info.get("model", "").partition(":")[0]))

    def poll(self, handle):
        agent = self.of(handle)
        return UNKNOWN if agent is None else agent.poll(handle)

    def result(self, handle, hidden=()):
        agent = self.of(handle)
        if agent is None:
            raise RuntimeError(f"agent {handle} was never started")
        if not hidden:
            return agent.result(handle)
        if "hidden" not in inspect.signature(agent.result).parameters:
            raise AgentError("hidden not supported")
        return agent.result(handle, hidden=hidden)

    def lost(self, handle):
        agent = self.of(handle)
        lost = getattr(agent, "lost", None)
        return None if lost is None else lost(handle)

    def leftover(self, handle):
        leftover = getattr(self.of(handle), "leftover", None)
        return None if leftover is None else leftover(handle)

    def scrub(self, handle, hidden=None):
        """The adapter's scrub of the agent folder (see `AdapterAgent.scrub`); an adapter without one has nothing to scrub."""
        agent = self.of(handle)
        scrub = getattr(agent, "scrub", None)
        return True if scrub is None else scrub(handle, hidden)

    def pending_scrubs(self):
        return processes.unscrubbed(Path(self.state) if self.state else processes.STATE)

    def stop(self, handle, force=False):
        agent = self.of(handle)
        return "gone" if agent is None else agent.stop(handle, force)


def connect(loaded, state=None, repository=None) -> Agent:
    """The agent the settings choose: each provider's models run on its adapter (`[agent] adapter` unless it names one). `repository`:
    whose runs these are (`hooks_of` names its hooks)."""
    return RoutedAgent(loaded, state=state, repository=repository)


def words_of(loaded, model, **more):
    """The words a chat command of the chosen adapter is formatted with: the provider's (`profile` of Hermes, `config_dir`)."""
    provider = model.partition(":")[0]
    name = adapter_name(loaded, provider)
    config_dir = loaded.value(f"providers.{provider}.config_dir")
    return {"provider": provider, "model": model.partition(":")[2],
            "profile": loaded.table("agents.hermes.profiles").get(provider, provider),
            "config_dir": str(Path(config_dir).expanduser()) if config_dir else "", **more}


def chat_argv(loaded, model, session):
    """The command that opens `session` of the chosen adapter for the owner (`chat`). A message to it is a turn of the adapter's program."""
    command = loaded.value(f"agents.{adapter_name(loaded, model.partition(':')[0])}.chat")
    words = words_of(loaded, model, session=session, text="")
    return [word.format(**words) for word in shlex.split(command)]


EXTERNAL = re.compile(r"\{(env|file):([^{}]+)\}")      # a value that is exactly `{env:NAME}` or `{file:PATH}`


def env_value(adapter, key, value, words):
    """One `env` value: `{env:NAME}` and `{file:PATH}` give the variable's or the stripped file's text, passed verbatim (braces
    in it stay); any other value is formatted with `words`. A missing variable or file is a `SettingsError` naming the key."""
    found = EXTERNAL.fullmatch(value)
    if found is None:
        return value.format(**words)
    kind, name = found.groups()
    from .settings import SettingsError        # settings imports this module
    path = f"agents.{adapter}.env.{key}"
    toml = machine_file.key_text(("agents", adapter, "env", key))
    if kind == "env":
        if name not in os.environ:
            raise SettingsError(f"{path}: the environment variable {name} is not set", path, toml)
        return os.environ[name]
    try:
        return Path(name).expanduser().read_text().strip()
    except (OSError, UnicodeDecodeError) as error:
        raise SettingsError(f"{path}: cannot read {name}: {error.__class__.__name__}", path, toml) from None


def agent_env(loaded, model):
    """The variables the chosen adapter adds to its environment for `model`'s provider (`env`; empty values left out)."""
    words = words_of(loaded, model)
    adapter = adapter_name(loaded, model.partition(":")[0])
    found = {key: env_value(adapter, key, value, words) for key, value in loaded.table(f"agents.{adapter}.env").items()}
    return {key: value for key, value in found.items() if value}


def secret_env(loaded, model):
    """The `agents.<a>.env` values of `model`'s adapter given as `{env:NAME}` or `{file:PATH}`, resolved: they travel to a run only in the
    stdin payload (C2). A missing variable or file is a `SettingsError` naming the key."""
    words = words_of(loaded, model)
    adapter = adapter_name(loaded, model.partition(":")[0])
    found = {key: env_value(adapter, key, value, words) for key, value in loaded.table(f"agents.{adapter}.env").items() if EXTERNAL.fullmatch(value)}
    return {key: value for key, value in found.items() if value}
