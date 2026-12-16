"""The `Agent` port on Hermes: one `hermes chat` process per role, apart from the engine (vataga/engine/processes.py)."""
import fcntl
import hashlib
import json
import os
import shlex
import subprocess
import tomllib
import time
from pathlib import Path

from ... import shipped
from .. import processes
from ..agent import AgentError

DEFAULTS = shipped.DIR / "defaults.toml"


def default_command():
    with DEFAULTS.open("rb") as handle:
        return tomllib.load(handle)["agents"]["hermes"]["command"]


def session_of(lines):
    """The session id of the stream: the last event that names one (the `init` event may carry it empty)."""
    session = None
    for event in processes.json_events(lines):
        if isinstance(event.get("session_id"), str) and event["session_id"]:
            session = event["session_id"]
    return session


def usage_of(lines):
    """Hermes reports no token usage."""
    return None


KEY_VARIABLE = "VATAGA_MODEL_KEY"      # the variable of the profile's `.env` that `model.key_env` names (recording P-L5)
MARKER = "vataga_endpoint.json"        # in the profile's folder: the url and the key's hash the profile was last written for


def ensure_profile(loaded, provider, name, run=subprocess.run, url=None):
    """The Hermes profile `name` of an endpoint `provider`: created when missing (with the adapter's skill install run under it), and for a
    keyed provider (`key_file`) set to reach `url` (default: the provider's own) with the key read from its `.env`, not from argv. The
    config and the `.env` are rewritten when the url or the key file's content changes. `AgentError` (stderr tail) on a failed step."""
    lock_dir = Path.home() / ".hermes" / ".vataga-locks"
    timeout = loaded.value("agents.hermes.profile_timeout", 120)
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        with (lock_dir / hashlib.sha256(name.encode()).hexdigest()).open("a") as lock:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AgentError("Hermes profile lock timed out") from None
                    time.sleep(min(loaded.value("agents.hermes.profile_lock_poll", 1), remaining))
            _ensure_profile(loaded, provider, name, run, url)
    except OSError as error:
        raise AgentError(f"cannot lock Hermes profile: {error.__class__.__name__}") from None


def _ensure_profile(loaded, provider, name, run, url):
    timeout = loaded.value("agents.hermes.profile_timeout", 120)

    def call(*words):
        try:
            done = run(["hermes", *words], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AgentError("Hermes profile command timed out") from None
        except OSError as error:
            raise AgentError(f"cannot run hermes: {error.__class__.__name__}") from None
        if done.returncode:
            output = (done.stderr or "").strip() or (done.stdout or "").strip() or f"hermes {words[0]} failed"
            raise AgentError(output.splitlines()[-1][:300])
        return done

    try:
        shown = run(["hermes", "profile", "show", name], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise AgentError("Hermes profile command timed out") from None
    except OSError as error:
        raise AgentError(f"cannot run hermes: {error.__class__.__name__}") from None
    if shown.returncode:
        missing = f"Error: Profile '{name}' does not exist."
        if shown.returncode != 1 or (shown.stderr or "").strip() != missing:
            output = (shown.stderr or "").strip() or (shown.stdout or "").strip() or "hermes profile failed"
            raise AgentError(output.splitlines()[-1][:300])
        call("profile", "create", name)
    install = shlex.split(loaded.value("skills.superpowers.hermes.install") or "")
    if install and call("-p", name, "plugins", "list").stdout.find("superpowers") < 0:      # also retries an install that failed before
        if install[0] != "hermes":
            raise AgentError("skills.superpowers.hermes.install is not a hermes command")
        call("-p", name, *install[1:])
    key_file = loaded.value(f"providers.{provider}.key_file")
    url = url or loaded.value(f"providers.{provider}.url")
    key = None
    if key_file:
        try:
            key = Path(key_file).expanduser().read_text().strip()
        except (OSError, UnicodeDecodeError) as error:
            raise AgentError(f"cannot read the key file of provider {provider}: {error.__class__.__name__}") from None
    env = Path(call("-p", name, "config", "env-path").stdout.strip())
    marker = env.parent / MARKER
    wanted = {"url": url, "key": hashlib.sha256(key.encode()).hexdigest() if key else None}
    try:
        kept_lines = env.read_text().splitlines() if env.exists() else []
        known = None
        try:
            known = json.loads(marker.read_text())
        except (OSError, ValueError):
            pass
        stale = any(line.startswith(f"{KEY_VARIABLE}=") for line in kept_lines)
        if known == wanted and (key or not stale):
            return
        if not key and known is None and not stale:
            return                      # never keyed: nothing of a previous key to clear
        marker.unlink(missing_ok=True)  # An interrupted rewrite must never validate the old state.
        kept = [line for line in kept_lines if not line.startswith(f"{KEY_VARIABLE}=")]
    except (OSError, UnicodeError) as error:
        raise AgentError(f"cannot write Hermes profile: {error.__class__.__name__}") from None
    # An unkeyed provider drops the key variable and the profile's key name, so a stale credential is never sent.
    for setting, value in (("model.provider", "custom"), ("model.base_url", url), ("model.key_env", KEY_VARIABLE if key else "")):
        call("-p", name, "config", "set", setting, value)
    try:
        write_private(env, "\n".join([*kept, *([f"{KEY_VARIABLE}={key}"] if key else [])]) + ("\n" if kept or key else ""))
        write_private(marker, json.dumps(wanted))
    except (OSError, UnicodeError) as error:
        raise AgentError(f"cannot write Hermes profile: {error.__class__.__name__}") from None


def write_private(path, text):
    """`text` into `path`, readable by the owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
    except BaseException:
        os.close(descriptor)
        raise
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)


class HermesAgent(processes.ProcessAgent):
    def __init__(self, profile_of=lambda provider: provider, command=None, state=None, **options):
        """`profile_of(provider)` is the Hermes profile of a provider; `command` is the command line as settings data
        (default: `shipped/defaults.toml`)."""
        self.profile_of = profile_of
        super().__init__(command or default_command(), session_of, usage_of, state=state,
                         context=lambda provider: {"profile": profile_of(provider)}, **options)

    def start(self, role, model, folder, prompt, effort="medium", handle=None, env=None, tools=(), isolate=False, endpoint=None):
        if endpoint:        # the provider's own profile exists (and holds its key) before the process
            provider = model.partition(":")[0]
            ensure_profile(self.loaded, provider, self.profile_of(provider), url=endpoint["url"])
        return super().start(role, model, folder, prompt, effort, handle, env, tools, isolate, endpoint)


def connect(loaded, state=None, repository=None):
    profiles = loaded.table("agents.hermes.profiles")
    return HermesAgent(profile_of=lambda provider: profiles.get(provider, provider),
                       command=loaded.value("agents.hermes.command"), state=state, loaded=loaded,
                       **processes.agent_options(loaded, "hermes", repository),
                       writes_code=lambda role: bool(loaded.value(f"roles.{role}.writes_code", False)),
                       launch_wait=loaded.value("daemon.launch_wait", processes.LAUNCH_WAIT),
                       launch_grace=loaded.value("daemon.launch_grace", processes.LAUNCH_GRACE))
