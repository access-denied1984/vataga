"""The shipped `agents.<a>.tools.browser` settings: the isolated Playwright MCP server for every client."""
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import settings, tools

SERVER = ["npx", "--yes", "@playwright/mcp@0.0.87", "--browser", "chromium", "--headless", "--isolated", "--output-dir",
          "{run_dir}/browser", "--secrets", "{secrets_file}", "--image-responses", "omit"]


def shipped_only(tmp_path):
    return settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)


@pytest.mark.parametrize("adapter", ["claude", "codex", "hermes"])
def test_browser_server_shipped_for_three_clients(tmp_path, adapter):
    loaded = shipped_only(tmp_path)
    assert tools.server(loaded, adapter, "browser") == SERVER
    assert (adapter, "browser") in tools.configured(loaded)
    assert tools.install(loaded, adapter, "browser")
    assert loaded.value(f"agents.{adapter}.tools.browser.check")


@pytest.mark.parametrize("adapter", ["claude", "codex", "hermes"])
def test_check_runs_browser_probe_without_download(tmp_path, adapter):
    check = shipped_only(tmp_path).value(f"agents.{adapter}.tools.browser.check")
    assert check.split() == ["{python}", "-P", "-m", "vataga.engine.browser_check"]


def test_roles_without_browser_get_no_server(tmp_path):
    loaded = shipped_only(tmp_path)
    assert tools.needed(loaded, "worker", [], "owner/app") == []


@pytest.mark.parametrize("adapter", ["claude", "codex", "hermes"])
def test_shipped_install_uses_pinned_mcp_browser(tmp_path, adapter):
    assert tools.install(shipped_only(tmp_path), adapter, "browser") == "npx --yes @playwright/mcp@0.0.87 install-browser chrome-for-testing"


FAKE_NPX = """#!/usr/bin/env python3
import json, sys
assert "--no-install" in sys.argv
for line in sys.stdin:
    message = json.loads(line)
    if message.get("id") == 2:
        result = {"isError": %s, "content": []}
        print(json.dumps({"jsonrpc": "2.0", "id": 2, "result": result}), flush=True)
        break
"""


def fake_npx(tmp_path, monkeypatch, is_error):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "npx"
    script.write_text(FAKE_NPX % ("True" if is_error else "False"))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[2]))  # the checkout under test, not an installed copy


def test_browser_check_ready_when_page_opens(tmp_path, monkeypatch):
    fake_npx(tmp_path, monkeypatch, False)
    assert tools.ready(shipped_only(tmp_path), "claude", "browser", 0, tmp_path / "state")


def test_browser_check_fails_when_browser_missing(tmp_path, monkeypatch):
    # The server starts, but the tool call answers that the browser is not installed.
    fake_npx(tmp_path, monkeypatch, True)
    assert not tools.ready(shipped_only(tmp_path), "claude", "browser", 0, tmp_path / "state")


def test_browser_check_reads_coalesced_responses(tmp_path, monkeypatch):
    fake_npx(tmp_path, monkeypatch, False)
    script = tmp_path / 'bin' / 'npx'
    script.write_text('''#!/usr/bin/env python3
import sys, time
for line in sys.stdin:
    if '"id": 2' in line:
        print('{"id": 1, "result": {}}\\n{"id": 2, "result": {}}', flush=True)
        time.sleep(10)
''')
    loaded = shipped_only(tmp_path)
    loaded.values['tools.check_timeout'] = (1, None)
    assert tools.ready(loaded, 'claude', 'browser', 0, tmp_path / 'state')


def test_browser_check_timeout_kills_server(tmp_path, monkeypatch):
    import os
    import time
    fake_npx(tmp_path, monkeypatch, False)
    pidfile = tmp_path / 'pid'
    script = tmp_path / 'bin' / 'npx'
    script.write_text(f'''#!/usr/bin/env python3
import os, time
open({str(pidfile)!r}, 'w').write(str(os.getpid()))
time.sleep(30)
''')
    loaded = shipped_only(tmp_path)
    loaded.values['tools.check_timeout'] = (1, None)
    assert not tools.ready(loaded, 'claude', 'browser', 0, tmp_path / 'state')
    pid = int(pidfile.read_text())
    try:
        for _ in range(50):
            stat = Path(f'/proc/{pid}/stat')
            if not stat.exists() or stat.read_text().split()[2] == 'Z':
                break
            time.sleep(.02)
        else:
            pytest.fail('browser server survived readiness timeout')
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass

@pytest.mark.parametrize('respond', [True, False])
def test_browser_check_cleans_up_detached_browser(tmp_path, monkeypatch, respond):
    import os
    import time
    fake_npx(tmp_path, monkeypatch, False)
    pidfile = tmp_path / 'browser_pid'
    script = tmp_path / 'bin' / 'npx'
    script.write_text(f'''#!/usr/bin/env python3
import json, os, signal, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
open({str(pidfile)!r}, 'w').write(str(child.pid))
def cleanup(*args):
    child.terminate()
    child.wait()
    sys.exit(0)
signal.signal(signal.SIGTERM, cleanup)
for line in sys.stdin:
    if json.loads(line).get('id') == 2:
        if {respond!r}:
            print('{{"id": 2, "result": {{}}}}', flush=True)
        time.sleep(30)
''')
    loaded = shipped_only(tmp_path)
    loaded.values['tools.check_timeout'] = (1, None)
    try:
        assert tools.ready(loaded, 'claude', 'browser', 0, tmp_path / 'state') is respond
        pid = int(pidfile.read_text())
        for _ in range(100):
            stat = Path(f'/proc/{pid}/stat')
            if not stat.exists() or stat.read_text().split()[2] == 'Z':
                break
            time.sleep(.02)
        else:
            pytest.fail('detached browser survived readiness check')
    finally:
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), 9)
            except ProcessLookupError:
                pass
