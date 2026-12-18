"""The shipped `agents.<a>.tools.browser` settings: the isolated Playwright MCP server for every client."""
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
def test_check_does_not_download(tmp_path, adapter):
    check = shipped_only(tmp_path).value(f"agents.{adapter}.tools.browser.check")
    words = check.split()
    assert "--no-install" in words and "--yes" not in words and "install" not in words[1:2]
    assert "@playwright/mcp@0.0.87" in words


def test_roles_without_browser_get_no_server(tmp_path):
    loaded = shipped_only(tmp_path)
    assert tools.needed(loaded, "worker", [], "owner/app") == []


@pytest.mark.parametrize("adapter", ["claude", "codex", "hermes"])
def test_shipped_install_uses_pinned_mcp_browser(tmp_path, adapter):
    assert tools.install(shipped_only(tmp_path), adapter, "browser") == "npx --yes @playwright/mcp@0.0.87 install-browser chrome-for-testing"


def test_browser_check_rejects_missing_browser(tmp_path, monkeypatch):
    # The MCP package can be present even when its browser is absent.
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "empty"))
    assert not tools.ready(shipped_only(tmp_path), "claude", "browser", 0, tmp_path / "state")
