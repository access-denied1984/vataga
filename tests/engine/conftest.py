"""Every reply an engine test receives from the HTTP API is checked against `vataga/engine/api.schema.json` (C5), however
it is asked for: a handler through `api.ROUTES` or by its name in the module, `api.health`, `api.open_session`, and
`api.public`, `api.dispatch` and `api.route` (with the listeners' own refusals). A route a test registers for itself, and
the event stream, have no schema and are not checked."""
import functools
import hashlib
import ctypes
import json
import os
from pathlib import Path

import jsonschema
import pytest

from vataga.engine import api, processes

SCHEMA_FILE = api.WEB.parent / "engine" / "api.schema.json"


@functools.cache
def schema():
    return json.loads(SCHEMA_FILE.read_text())


@functools.cache
def validator(section, name, status=None):
    found = schema()[section][name]
    if status is not None:
        found = found[status]
    return jsonschema.Draft202012Validator({**found, "$defs": schema()["$defs"]})


_CHECKED = {}       # (key, status, digest of the answer) -> its problems


def problems(key, status, body):
    """What is wrong with the answer `status` with `body` (as it goes over the wire) of the route `key`; [] when nothing is.
    One answer is checked once: each layer it passes (handler, `dispatch`, `public`, `route`) asks again, and a settings answer is
    a few MB that takes seconds to check."""
    if str(status) not in schema()["routes"].get(key, {}):
        return [f"{key} {status}: no schema"]
    seen = (key, str(status), hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest())
    if seen not in _CHECKED:
        _CHECKED[seen] = [f"{key} {status} at {error.json_path}: {error.message[:300]}"
                          for error in validator("routes", key, str(status)).iter_errors(body)]
    return list(_CHECKED[seen])


@pytest.fixture(autouse=True)
def engine_state_home(monkeypatch, tmp_path_factory):
    """The engine's state root (TMPDIR of the runs, the setup markers) is a folder of the test, never the user's."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("xdg-state")))


@pytest.fixture(autouse=True)
def api_contract(monkeypatch):
    """Yields the violations found so far; the test fails at its end when any is left. They are collected, not raised: a raise
    in the server's thread would only turn into a 500."""
    found = []
    covered = {f"{method} {path}" for method, path in api.ROUTES if path != "/api/events"} | {"GET /health", "POST /api/session"}

    def checked(key, handler):
        @functools.wraps(handler)
        def wrapped(server, query, headers, body):
            status, answer = handler(server, query, headers, body)
            found.extend(problems(key, status, json.loads(json.dumps(answer))))
            return status, answer
        return wrapped

    installed = {}

    def own(key):
        """False when the test put a handler of its own in the route's place: that answer is the test's, not the API's."""
        return key not in installed or api.ROUTES.get(tuple(key.split(" ", 1))) is installed[key]

    for (method, path), handler in list(api.ROUTES.items()):
        key = f"{method} {path}"
        if key in covered:
            wrapper = installed[key] = checked(key, handler)
            monkeypatch.setitem(api.ROUTES, (method, path), wrapper)
            if getattr(api, handler.__name__, None) is handler:       # a route of another module is reached through the table only
                monkeypatch.setattr(api, handler.__name__, wrapper)

    def replying(function, key_of):
        """`function` returns (status, headers, body); `key_of` names the route its arguments ask for."""
        def wrapped(*args):
            status, out, content = function(*args)
            key = key_of(*args)
            if key in covered and own(key) and isinstance(content, bytes):
                found.extend(problems(key, status, json.loads(content)))
            return status, out, content
        return wrapped

    def asked(method, path):
        return f"{method} {next((template for pattern, template in api.NAMED_ROUTES if pattern.fullmatch(path)), path)}"

    for name, key_of in (("health", lambda server: "GET /health"),
                         ("open_session", lambda server, headers: "POST /api/session"),
                         ("public", lambda server, method, path, *rest: asked(method, path)),
                         ("dispatch", lambda server, method, path, *rest: asked(method, path)),
                         ("route", lambda listener, method, path, *rest: asked(method, path))):
        monkeypatch.setattr(api, name, replying(getattr(api, name), key_of))
    yield found
    assert not found, "\n".join(found)


def _is_descendant(pid, ancestor):
    """Whether `pid` is a descendant of `ancestor` by the parent chain (an orphan counts through the subreaper that adopted it)."""
    for _ in range(4096):
        if pid == ancestor:
            return True
        if pid <= 1:
            return False
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            pid = int(stat[stat.rindex(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            return False
    return False


@pytest.fixture(autouse=True)
def scan_sees_only_its_own_processes():
    """The scan of `processes.owned` runs over every process of the user, and one it cannot read, started after the run, makes a
    stop `unknown` (production's rule: doubt is `unknown`). A test must not depend on what else the host starts meanwhile (the
    sshd-session of a new login): a process that is not a descendant of the test and whose environ cannot be read is taken as
    holding no token. Pytest is a child subreaper, so a setsid child whose leader died (reparented) is still the test's own."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(36, 1)           # PR_SET_CHILD_SUBREAPER
    real, me = processes.environ_of, os.getpid()

    def environ_of(pid):
        try:
            return real(pid)
        except OSError:
            if _is_descendant(pid, me):
                raise
            return b""
    patch = pytest.MonkeyPatch()        # its own: a test's `monkeypatch.undo()` must not lift the isolation
    patch.setattr(processes, "environ_of", environ_of)
    yield
    patch.undo()
    libc.prctl(36, 0)
