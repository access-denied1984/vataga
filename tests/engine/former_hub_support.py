"""Helpers of the former-hub tests, shared by the engine tests and the product steps."""
import hashlib
import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import settings
from vataga.engine.fleet import hub as hub_, store


TOKEN = {"alpha": "synthetic-token-of-alpha-0001", "beta": "synthetic-token-of-beta-0001", "gamma": "synthetic-token-of-gamma-0001"}
HERE = Path(__file__).parent


def sha(name):
    return hashlib.sha256(TOKEN[name].encode()).hexdigest()


def load(folder):
    return settings.load(None, folder / "machine.toml", shipped=shipped.DIR)


def old_hub(folder, port=None):
    """alpha: a hub that has a leaf only a hub decides (`hub.lease_ttl`) and the rows of beta and gamma."""
    folder.mkdir(parents=True)
    (folder / "alpha.token").write_text(TOKEN["alpha"] + "\n")
    (folder / "engine.toml").write_text(
        f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{folder / "api.token"}"\n'
        f'[hub]\nport = {port or 0}\nlisten_url = "http://alpha.example:1"\nlease_ttl = 77\ntoken_file = "{folder / "alpha.token"}"\n')
    state = folder / "state"
    store.set_term(state, 3, "alpha", "http://alpha.example:1")
    for name in ("beta", "gamma"):
        store.save_machine(state, store.Machine(name, sha(name), store.now_text(), None))
    return state


def free_port():
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]




def call(url, route, token, body):
    request = urllib.request.Request(f"{url}/api/hub/{route}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": f"Machine {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def promoted(folder, url, term=(4, "beta")):
    """beta: the hub that replaced alpha; its record of the hub to tell is what `promote` leaves."""
    folder.mkdir(parents=True)
    (folder / "beta.token").write_text(TOKEN["beta"] + "\n")
    (folder / "engine.toml").write_text(f'[machine]\nname = "beta"\n[hub]\nport = 1\nlisten_url = "https://beta.example:2"\ntoken_file = "{folder / "beta.token"}"\n'
                                        f'retry_wait = 1\n')
    state = folder / "state"
    store.set_term(state, *term, "https://beta.example:2")
    root = store.folder(state)
    store.write(root, hub_.FORMER_FILE, {"term": list(term), "url": url})
    hub = hub_.Hub(load(folder), state, folder / "machine.toml")
    return hub, state, SimpleNamespace(log=lambda *a: None)
