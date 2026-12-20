import json
import sys

import pytest

from vataga import shipped
from vataga.engine import describe, settings
from vataga.engine.journal import state_root

ANSWER = {"protocol": 1, "capabilities": {"isolates": False, "endpoint": False, "mcp": False, "usage": False, "limits": False, "events": []},
          "skills": [], "plugin": None, "hook_timeout": None, "version": "1"}


def loaded(tmp_path, script, ttl=3600):
    path = tmp_path / "program.py"
    path.write_text(script)
    body = f'[agents]\ndescribe_ttl = {ttl}\n[agents.claude]\nprogram = ["{{python}}", {json.dumps(str(path))}]\n'
    return settings.load(None, tmp_path / "machine.toml", body, shipped=shipped.DIR)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def counting(tmp_path):
    return (f"import json, sys\nopen({str(tmp_path / 'calls')!r}, 'a').write('x')\n"
            f"print(json.dumps({{**{ANSWER!r}, 'version': sys.argv[2]}}))\n")


def test_cached_until_ttl(tmp_path):
    found = loaded(tmp_path, counting(tmp_path), ttl=100)
    client = {"binary": "c"}
    first = describe.of(found, "claude", client, 1000.0)
    assert first["version"] == json.dumps(client, sort_keys=True) and first["capabilities"]["mcp"] is False
    assert describe.of(found, "claude", client, 1099.0) == first
    assert (tmp_path / "calls").read_text() == "x"
    describe.of(found, "claude", client, 1101.0)
    assert (tmp_path / "calls").read_text() == "xx"
    describe.of(found, "claude", {"binary": "other"}, 1101.0)        # another client table, another cache file
    assert (tmp_path / "calls").read_text() == "xxx"
    names = sorted(p.name for p in (state_root() / "describe").iterdir())
    assert len(names) == 2 and all(n.startswith("claude-") and len(n) == len("claude-") + 12 + 5 for n in names)
    assert "at" in json.loads((state_root() / "describe" / names[0]).read_text())


def test_failure_is_reason(tmp_path):
    found = loaded(tmp_path, "import sys\nprint('the client binary is gone', file=sys.stderr)\nsys.exit(1)\n")
    assert describe.of(found, "claude", {}, 1.0) == "the client binary is gone"
    assert not (state_root() / "describe").exists()          # a failure is not kept


def test_missing_module_named(tmp_path):
    script = ("import sys\nfrom vataga.agents import cli\n"
              "class M: REQUIRES = ('no_such_package_here',)\n"
              "raise SystemExit(cli.main(M, sys.argv[1:]))\n")
    reason = describe.of(loaded(tmp_path, script), "claude", {}, 1.0)
    assert reason == f"the engine's interpreter lacks no_such_package_here ({sys.executable})"


def test_not_json_is_reason(tmp_path):
    assert "no JSON" in describe.of(loaded(tmp_path, "print('hello')"), "claude", {}, 1.0)
