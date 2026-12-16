import io
import json
import signal
import sys
import types

from vataga.agents import cli, protocol
from tests.agents.test_protocol import spec


def client(**more):
    module = types.SimpleNamespace(REQUIRES=(), interrupted=[], **more)
    module.interrupt = lambda: module.interrupted.append(1)
    return module


def test_run_writes_outcome_then_exit(tmp_path):
    protocol.write_run(tmp_path, spec())
    seen = {}
    module = client(run=lambda home, found, secrets: seen.update(spec=found, secrets=secrets) or {"verdict": "done", "data": {"v": "tok-1"}})
    code = cli.main(module, ["run", str(tmp_path)], stdin=io.StringIO(json.dumps({"hidden": ["tok-1"], "secret_env": {"K": "tok-2"}})))
    protocol.hide([])
    assert code == 0 and (tmp_path / "exit").read_text() == "0"
    assert seen["spec"] == spec() and seen["secrets"]["secret_env"] == {"K": "tok-2"}
    assert protocol.read_outcome(tmp_path)["data"] == {"v": "***"}


def test_run_failure_records_exit_and_reason(tmp_path):
    protocol.write_run(tmp_path, spec())
    err = io.StringIO()

    def boom(*_):
        raise RuntimeError("client broke")
    assert cli.main(client(run=boom), ["run", str(tmp_path)], stdin=io.StringIO("{}"), stderr=err) == 1
    assert (tmp_path / "exit").read_text() == "1" and "client broke" in err.getvalue()
    assert protocol.read_outcome(tmp_path) is None


def test_run_installs_sigterm_handler(tmp_path):
    protocol.write_run(tmp_path, spec())
    before = signal.getsignal(signal.SIGTERM)
    module = client()

    def run(*_):
        signal.raise_signal(signal.SIGTERM)
        return {"verdict": "done", "data": {}}
    module.run = run
    try:
        cli.main(module, ["run", str(tmp_path)], stdin=io.StringIO("{}"))
    finally:
        signal.signal(signal.SIGTERM, before)
    assert module.interrupted == [1]


def test_describe_and_limits_print_json():
    out = io.StringIO()
    module = client(describe=lambda found: {"protocol": 1, "seen": found}, limits=lambda found: {"windows": []})
    assert cli.main(module, ["describe", '{"a": "b"}'], stdout=out) == 0
    assert json.loads(out.getvalue()) == {"protocol": 1, "seen": {"a": "b"}}
    out = io.StringIO()
    assert cli.main(module, ["limits", "{}"], stdout=out) == 0 and json.loads(out.getvalue()) == {"windows": []}


def test_missing_module_named(monkeypatch):
    module = client(describe=lambda found: {})
    module.REQUIRES = ("a_package_that_is_not_installed",)
    err = io.StringIO()
    assert cli.main(module, ["describe", "{}"], stderr=err) == 1
    assert err.getvalue().strip() == f"the engine's interpreter lacks a_package_that_is_not_installed ({sys.executable})"


def test_usage_error():
    assert cli.main(client(), ["nope"], stderr=io.StringIO()) == 2
