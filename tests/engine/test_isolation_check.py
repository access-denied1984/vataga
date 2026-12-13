"""When the boundary may be used (`vataga/engine/isolation.py`): the credential values, the scan, `check` and the probe.
Every secret here is synthetic, and `gh` and `git` are fakes on `PATH`."""
import json
import os
import shutil

import pytest

from vataga import cli, shipped
from vataga.engine import isolation, processes, settings
from vataga.engine.adapters import command_check

SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"]
GH = "synthetic-gh-token-0001"
GIT = "synthetic-git-password-0002"
FILE = "synthetic-file-secret-0003"
REPOSITORY = '[repositories."o/r"]\nengine = "new"\n'


def program(folder, name, script):
    path = folder / name
    path.write_text("#!/bin/sh\n" + script)
    path.chmod(0o755)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A home of its own, with `gh` and `git` that know a credential there and none inside the boundary."""
    home, tools, work = tmp_path / "home", tmp_path / "tools", tmp_path / "work"
    for folder in (home / "shown", home / "hidden", tools, work, tmp_path / "runs"):
        folder.mkdir(parents=True)
    (tmp_path / "outside").write_text("")        # not exposed: its absence tells a fake that it runs inside
    program(tools, "gh", f"[ -e '{tmp_path}/outside' ] || exit 1\necho {GH}\n")
    program(tools, "git", f"cat >/dev/null\n[ -e '{tmp_path}/outside' ] || exit 128\nprintf 'username=u\\npassword={GIT}\\n'\n")
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "PYTHONPATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "state"))
    folders = [str(tools), "/usr/bin", "/bin"]
    if found := shutil.which("bwrap"):
        folders.append(os.path.dirname(found))         # installed outside the system folders
    monkeypatch.setenv("PATH", os.pathsep.join(folders))
    monkeypatch.setattr(processes, "STATE", tmp_path / "runs" / "agents")
    monkeypatch.setattr(command_check, "STATE", tmp_path / "runs" / "checks")
    monkeypatch.setattr(isolation, "_SELF_TESTED", set())
    return tmp_path


def load(world, adapter="none", text=REPOSITORY, **keys):
    table = {"adapter": adapter, "expose": [*SYSTEM, str(world / "tools"), "~/shown", "~/state"], "hide": ["~/hidden"], **keys}
    body = "[isolation]\n" + "".join(f"{name} = {json.dumps(value)}\n" for name, value in table.items())
    return settings.load(None, world / "machine.toml", body + text, shipped=shipped.DIR)


def test_credential_values(world):
    (world / "bot").write_text(FILE + "\n")
    (world / "short").write_text("abc\n")
    loaded = load(world, text=REPOSITORY + '[telegram]\ntoken_file = "bot"\n[webhooks]\nsecret_file = "short"\n')
    assert sorted(isolation.credential_values(loaded)) == sorted([FILE, GH, GIT])


def test_git_is_asked_for_each_served_code_host(world):
    program(world / "tools", "git", f"cat >> '{world}/asked'\necho \"$GIT_TERMINAL_PROMPT\" >> '{world}/asked'\n")
    text = (REPOSITORY + '[repositories."o/f"]\nengine = "new"\ncode_host = "forgejo"\nhost_url = "https://forge.example:3000/x"\n'
            + '[repositories."o/old"]\ncode_host = "forgejo"\nhost_url = "https://unserved.example"\n')
    isolation.credential_values(load(world, text=text))
    asked = (world / "asked").read_text().split()
    assert sorted(word for word in asked if word.startswith(("protocol=", "host="))) == \
        ["host=forge.example:3000", "host=github.com", "protocol=https", "protocol=https"]
    assert asked.count("0") == 2


def test_an_unreadable_credential_file_is_not_passed_over(world):
    if os.getuid() == 0:
        pytest.skip("root reads everything")
    (world / "bot").write_text(FILE)
    (world / "bot").chmod(0)
    loaded = load(world, text=REPOSITORY + '[telegram]\ntoken_file = "bot"\n')
    with pytest.raises(isolation.IsolationUnavailable, match="cannot read .*bot"):
        isolation.credential_values(loaded)


def test_scan_finds_values_and_prints_none(world, capsys):
    home, work, run = world / "home", world / "work", world / "runs" / "agents" / "h"
    run.mkdir(parents=True)
    (work / "in-worktree").write_text(f"a {GH} b")
    with (work / "large").open("wb") as out:
        out.seek(20 * 1024 * 1024)
        out.write(GIT.encode())
    (work / "across").write_bytes(b"x" * (isolation.CHUNK - 5) + GH.encode() + b"y" * 10)
    (home / "shown" / "exposed").write_text(GIT)
    (run / "out.jsonl").write_text(GH)
    (work / "clean").write_text("nothing here")
    found = isolation.scan(load(world), [str(work), str(home / "shown"), str(run)])
    assert found == sorted(str(path) for path in (work / "in-worktree", work / "large", work / "across",
                                                  home / "shown" / "exposed", run / "out.jsonl"))
    printed = capsys.readouterr()
    cache = (home / "state" / "vataga" / "isolation" / "scan.json").read_text()
    assert not any(value in printed.out + printed.err + cache for value in (GH, GIT))


def test_scan_skips_hidden_paths_links_and_pipes(world):
    home, work = world / "home", world / "work"
    (home / "hidden" / "key").write_text(GH)
    (world / "elsewhere").write_text(GH)
    (work / "link").symlink_to(world / "elsewhere")
    os.mkfifo(work / "pipe")
    assert isolation.scan(load(world), [str(home), str(work), str(world / "missing")]) == []


def test_scan_follows_a_root_that_is_a_link(world):
    (world / "work" / "file").write_text(GH)
    (world / "alias").symlink_to(world / "work")
    assert isolation.scan(load(world), [str(world / "alias")]) == [str(world / "work" / "file")]


def test_scan_rereads_only_a_changed_file(world, monkeypatch):
    work = world / "work"
    (work / "a").write_text(GH)
    (work / "b").write_text("clean")
    read, real = [], isolation._holds
    monkeypatch.setattr(isolation, "_holds", lambda path, needles: read.append(os.path.basename(path)) or real(path, needles))
    loaded = load(world)
    assert isolation.scan(loaded, [str(work)]) == [str(work / "a")] and sorted(read) == ["a", "b"]
    read.clear()
    assert isolation.scan(loaded, [str(work)]) == [str(work / "a")] and read == []
    (work / "b").write_text(f"now {GH}")
    assert isolation.scan(loaded, [str(work)]) == [str(work / "a"), str(work / "b")] and read == ["b"]


def test_a_new_credential_value_drops_the_cache(world):
    (world / "work" / "a").write_text("a-rotated-synthetic-token")
    loaded = load(world)
    assert isolation.scan(loaded, [str(world / "work")]) == []
    program(world / "tools", "gh", "echo a-rotated-synthetic-token\n")
    assert isolation.scan(loaded, [str(world / "work")]) == [str(world / "work" / "a")]


@pytest.mark.parametrize("what", ["file", "folder"])
def test_scan_refuses_what_it_cannot_read(world, what):
    if os.getuid() == 0:
        pytest.skip("root reads everything")
    closed = world / "work" / "closed"
    closed.write_text("x") if what == "file" else closed.mkdir()
    closed.chmod(0)
    try:
        with pytest.raises(isolation.IsolationUnavailable, match=f"^cannot scan {closed}$"):
            isolation.scan(load(world), [str(world / "work")])
    finally:
        closed.chmod(0o700)


def test_check_without_an_adapter(world):
    assert isolation.check(load(world)) == "isolation.adapter is none"


def test_check_without_the_binary(world, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    assert isolation.check(load(world, "bwrap")) == "bwrap not found"


def test_check_says_the_first_line_of_a_failing_adapter(world):
    program(world / "tools", "bwrap", "echo 'bwrap: no user namespaces' >&2\necho second >&2\nexit 1\n")
    assert isolation.check(load(world, "bwrap")) == "bwrap: no user namespaces"


@pytest.fixture(params=sorted(isolation.ADAPTERS))
def adapter(request, world):
    """An adapter that works on this machine. Only one that cannot run `true` is skipped: what `check` says about one that
    can is what the tests are about."""
    if not shutil.which(request.param):
        pytest.skip(f"{request.param} not found")
    done = isolation._run_inside(load(world, request.param), ["true"], {})
    if done.returncode:
        pytest.skip(done.stderr.strip() or f"{request.param} exited {done.returncode}")
    return request.param


def test_check_passes(world, adapter):
    assert isolation.check(load(world, adapter), str(world / "work")) is None


def test_check_refuses_git_that_answers_inside(world, adapter):
    program(world / "tools", "git", f"cat >/dev/null\necho password={GIT}\n")
    assert isolation.check(load(world, adapter)) == "credential reachable inside the boundary: git credential fill for github.com"


def test_check_refuses_gh_that_answers_inside(world, adapter):
    program(world / "tools", "gh", f"echo {GH}\n")
    assert isolation.check(load(world, adapter)) == "credential reachable inside the boundary: gh auth token"


def test_the_self_test_runs_once_for_an_adapter(world, adapter):
    loaded = load(world, adapter)
    assert isolation.check(loaded) is None
    program(world / "tools", "gh", f"echo {GH}\n")
    assert isolation.check(loaded) is None
    isolation._SELF_TESTED.clear()                  # as at the next start of the daemon
    assert "gh auth token" in isolation.check(loaded)


def test_check_refuses_a_kept_variable(world, adapter, monkeypatch):
    monkeypatch.setenv("LANG", f"x-{GH}")
    assert isolation.check(load(world, adapter)) == "credential value in variable LANG"


def test_check_refuses_a_variable_of_the_agent(world, adapter):
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{GH}"\n'
    assert isolation.check(load(world, adapter, text=text)) == "credential value in variable PLAIN"


@pytest.mark.parametrize("reference", ["{env:GH_PAT}", "{file:~/pat}"])
def test_check_reads_what_a_variable_of_the_agent_refers_to(world, adapter, monkeypatch, reference):
    monkeypatch.setenv("GH_PAT", GH)
    (world / "home" / "pat").write_text(GH + "\n")
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{reference}"\n'
    assert isolation.check(load(world, adapter, text=text)) == "credential value in variable PLAIN"


def test_check_reads_each_agent_that_sets_a_name(world, adapter):
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{GH}"\n[agents.codex.env]\nPLAIN = "clean"\n'
    assert isolation.check(load(world, adapter, text=text)) == "credential value in variable PLAIN"


def test_check_reads_the_variable_an_agent_replaces_for_itself_only(world, adapter, monkeypatch):
    monkeypatch.setenv("LANG", f"x-{GH}")           # the launches of the other agents still get this one
    text = REPOSITORY + '[agents.claude.env]\nLANG = "clean"\n'
    assert isolation.check(load(world, adapter, text=text)) == "credential value in variable LANG"


def test_check_refuses_a_reference_that_cannot_be_resolved(world, adapter, monkeypatch):
    monkeypatch.delenv("GH_PAT", raising=False)
    text = REPOSITORY + '[agents.claude.env]\nPLAIN = "{env:GH_PAT}"\n'
    reason = isolation.check(load(world, adapter, text=text))
    assert "agents.claude.env.PLAIN" in reason and "GH_PAT is not set" in reason


@pytest.mark.parametrize("value", ["{folder}/target", "{role}", "{effort}", "{prompt}"])
def test_check_takes_a_variable_with_a_word_of_a_role_launch(world, adapter, value):
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{value}"\n'
    assert isolation.check(load(world, adapter, text=text), str(world / "work")) is None


@pytest.mark.parametrize("value", [f"{{folder}}/{GH}", f"{{role}}{GH}{{effort}}{{prompt}}"])
def test_check_finds_a_credential_in_a_variable_with_launch_words(world, adapter, value):
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{value}"\n'
    assert isolation.check(load(world, adapter, text=text)) == "credential value in variable PLAIN"


def test_check_formats_the_folder_as_the_worktree(world, adapter):
    worktree = world / GH                  # the value is in the variable only when `{folder}` is the worktree
    worktree.mkdir()
    text = REPOSITORY + '[agents.claude.env]\nPLAIN = "{folder}/target"\n'
    assert isolation.check(load(world, adapter, text=text), str(worktree)) == "credential value in variable PLAIN"


@pytest.mark.parametrize("value", ["{unknown}", "open{", "close}", "{}", "{0}", "{role.name}", "{role[name]}"])
def test_check_gives_a_reason_for_a_variable_that_cannot_be_formatted(world, adapter, value):
    text = REPOSITORY + f'[agents.claude.env]\nPLAIN = "{GH}{value}"\n'
    assert isolation.check(load(world, adapter, text=text)) == "agents.claude.env.PLAIN: cannot be formatted"


def test_the_probe_reports_a_variable_that_cannot_be_formatted(world, adapter):
    text = REPOSITORY + '[agents.claude.env]\nPLAIN = "{unknown}"\n'
    found = isolation.probe(load(world, adapter, text=text))
    assert found["ok"] is False and found["reason"] == "agents.claude.env.PLAIN: cannot be formatted"


def test_check_ignores_an_agent_that_runs_no_provider(world, adapter, monkeypatch):
    monkeypatch.delenv("GH_PAT", raising=False)
    text = REPOSITORY + '[agents.hermes.env]\nPLAIN = "{env:GH_PAT}"\n'
    assert isolation.check(load(world, adapter, text=text)) is None


@pytest.mark.parametrize("place", ["home/shown/file", "work/file", "runs/agents/h/out.jsonl", "runs/checks/h/out.txt"])
def test_check_refuses_a_file(world, adapter, place):
    path = world / place
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(GH)
    assert isolation.check(load(world, adapter), str(world / "work")) == f"credential value in {path}"


def test_check_scans_only_the_exposed_home(world, adapter):
    (world / "home" / "private").write_text(GH)             # not exposed
    (world / "tools" / "notes").write_text(GH)              # exposed, but outside the home
    assert isolation.check(load(world, adapter)) is None


def test_check_refuses_an_unreadable_exposed_file(world, adapter):
    if os.getuid() == 0:
        pytest.skip("root reads everything")
    closed = world / "home" / "shown" / "closed"
    closed.write_text("x")
    closed.chmod(0)
    assert isolation.check(load(world, adapter)) == f"cannot scan {closed}"


CHECKS = ["hidden", "umount", "processes", "daemon_environ", "environment", "protected_variable", "loopback", "writable",
          "grandchild", "check"]


def test_probe(world, adapter):
    found = isolation.probe(load(world, adapter))
    assert found == {"adapter": adapter, "ok": True, "reason": None, "checks": dict.fromkeys(CHECKS, True)}
    assert not list((world / "home" / "state" / "vataga" / "isolation").glob("probe-*"))


def test_probe_fails_with_check(world, adapter):
    program(world / "tools", "gh", f"echo {GH}\n")
    found = isolation.probe(load(world, adapter))
    assert not found["ok"] and found["reason"] == "credential reachable inside the boundary: gh auth token"
    assert [name for name, passed in found["checks"].items() if not passed] == ["check"]


def test_probe_fails_when_the_marker_is_not_masked(world, adapter, monkeypatch):
    monkeypatch.setattr(isolation, "_masks", lambda loaded, mounts: [])
    found = isolation.probe(load(world, adapter))
    assert not found["ok"] and not found["checks"]["hidden"] and not found["checks"]["grandchild"]


def test_probe_says_why_an_adapter_cannot_be_run(world):
    program(world / "tools", "bwrap", "")
    (world / "tools" / "bwrap").write_text("not a program")        # exec format error
    found = isolation.probe(load(world, "bwrap"))
    assert not found["ok"] and found["checks"] == {} and "Exec format error" in found["reason"]


def test_probe_command(world, capsys):
    config = world / "machine.toml"
    (world / "engine.toml").write_text("")
    assert cli.main(["--config", str(config), "engine", "isolation", "probe"]) == 1
    assert json.loads(capsys.readouterr().out) == {"adapter": "none", "ok": False, "reason": "isolation.adapter is none", "checks": {}}


def test_check_scans_an_exposed_home_folder_that_is_a_link(world, adapter):
    (world / "data").mkdir()
    (world / "data" / "token").write_text(GH)
    (world / "home" / "linked").symlink_to(world / "data")          # leads out of the home
    loaded = load(world, adapter, expose=[*SYSTEM, str(world / "tools"), "~/linked", "~/state"])
    assert isolation.check(loaded) == f"credential value in {world / 'data' / 'token'}"


def test_check_returns_a_reason_when_a_command_cannot_be_run(world, adapter, monkeypatch):
    real = isolation.credential_values

    def broken(loaded):
        program(world / "tools", "gh", "")
        (world / "tools" / "gh").write_text("not a program")        # exec format error
        return real(loaded)

    monkeypatch.setattr(isolation, "credential_values", broken)
    reason = isolation.check(load(world, adapter))
    assert "gh" in reason and "Exec format error" in reason


def test_check_returns_a_reason_when_the_cache_cannot_be_written(world, adapter, monkeypatch):
    def full(path, value):
        raise OSError(28, "No space left on device", str(path))

    monkeypatch.setattr(processes, "write_json", full)
    reason = isolation.check(load(world, adapter))
    assert "scan.json" in reason and "No space left on device" in reason


def test_scan_forgets_the_files_of_a_removed_folder(world):
    gone, work = world / "gone", world / "work"
    gone.mkdir()
    (gone / "a").write_text("clean")
    (work / "b").write_text("clean")
    loaded = load(world)
    isolation.scan(loaded, [str(gone)])
    shutil.rmtree(gone)
    isolation.scan(loaded, [str(work)])
    cache = json.loads((world / "home" / "state" / "vataga" / "isolation" / "scan.json").read_text())
    assert list(cache["files"]) == [str(work / "b")]
