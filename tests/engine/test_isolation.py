"""The boundary adapters (`vataga/engine/isolation.py`): settings, argv, kept environment and a real run."""
import functools
import json
import os
import shlex
import shutil
import subprocess
import tempfile

import pytest

from vataga import shipped
from vataga.engine import isolation, settings

SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"]


def load(tmp_path, text=""):
    return settings.load(None, tmp_path / "machine.toml", text, shipped=shipped.DIR)


def table(**keys):
    return "[isolation]\n" + "".join(f"{name} = {json.dumps(value)}\n" for name, value in keys.items())


def test_shipped_values(tmp_path):
    loaded = load(tmp_path)
    assert loaded.value("isolation.adapter") == "none" and loaded.value("isolation.require") == "shared"
    assert loaded.value("isolation.hide") == ["~/.config/gh", "~/.ssh", "~/.git-credentials", "~/.netrc", "~/.config/git/credentials",
                                              "~/.docker/config.json", "~/.cache/git/credential", "/run/user/{uid}"]
    assert loaded.value("isolation.expose") == [*SYSTEM, "/opt", "/snap", "~/.local", "~/.config", "~/.cache", "~/.claude",
                                                "~/.claude.json", "~/.codex", "~/.hermes", "~/.npm", "~/.nvm", "~/.cargo",
                                                "~/.rustup", "~/.pyenv", "~/.gitconfig"]
    assert loaded.value("isolation.protected_env") == ["GH_*", "GITHUB_*", "GIT_ASKPASS", "SSH_ASKPASS", "SSH_AUTH_SOCK",
                                                       "GIT_CONFIG_*", "*_TOKEN"]
    assert loaded.value("isolation.env") == ["PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE",
                                             "TERM", "TZ", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"]


def test_the_adapter_enum_is_the_registry(tmp_path):
    assert set(settings.SPEC.keys["isolation"].keys["adapter"].enum) == {"none", *isolation.ADAPTERS}
    for name in ("adapter", "require"):
        with pytest.raises(settings.SettingsError):
            load(tmp_path, table(**{name: "other"}))


def test_the_lists_may_be_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))        # no shipped secret file exists there
    loaded = load(tmp_path, table(hide=[], expose=[], env=[], protected_env=[]))
    assert isolation.exposed(loaded) == [] and isolation.hidden(loaded) == []


@pytest.mark.parametrize("key", ["adapter", "hide", "expose", "env", "protected_env"])
def test_machine_keys_are_the_machines_own(key):
    assert settings.is_own(f"isolation.{key}") and settings.SPEC.keys["isolation"].keys[key].machine


def test_require_is_a_fleet_key():
    assert not settings.is_own("isolation.require")


def test_exposed_expands_drops_missing_and_sorts(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "b").mkdir(parents=True)
    (home / "a").write_text("")
    (tmp_path / f"run-{os.getuid()}").mkdir()
    monkeypatch.setenv("HOME", str(home))
    loaded = load(tmp_path, table(expose=["~/b", "~/a", "~/missing", str(tmp_path / "run-{uid}"), "~/a"]))
    assert isolation.exposed(loaded) == sorted([str(home / "a"), str(home / "b"), str(tmp_path / f"run-{os.getuid()}")])


def test_hidden_adds_the_file_leaves(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    for name in ("hub-token", "bot", "key", "account", "repository"):
        (tmp_path / name).write_text("synthetic")
    (home / "tilde").write_text("synthetic")
    monkeypatch.setenv("HOME", str(home))
    loaded = load(tmp_path, table(hide=["~/.ssh", "~/missing"])
                  + '[telegram]\ntoken_file = "bot"\n[webhooks]\nsecret_file = "~/tilde"\n'
                  + f'[providers.local]\nkey_file = "{tmp_path / "key"}"\ntoken_file = "account"\n'
                  + '[repositories."o/r.x"]\ntoken_file = "repository"\n')
    # `hub-token` is the shipped value of `hub.token_file`: a shipped secret is hidden as well
    assert isolation.hidden(loaded) == sorted([str(home / ".ssh"), str(home / "tilde"),
                                               *(str(tmp_path / name) for name in ("account", "bot", "hub-token", "key", "repository"))])


def test_kept_env(tmp_path):
    loaded = load(tmp_path)
    env = {"PATH": "/usr/bin", "HOME": "/h", "OTHER": "x", "GH_TOKEN": "synthetic", "SSH_AUTH_SOCK": "/s", "TERM": "dumb"}
    launch = {"VATAGA_RUN": "r1", "GH_TOKEN": "synthetic", "TERM": "xterm", "MY_TOKEN": "synthetic", "GIT_CONFIG_GLOBAL": "/g"}
    assert isolation.kept_env(loaded, env, launch) == {"HOME": "/h", "PATH": "/usr/bin", "TERM": "xterm", "VATAGA_RUN": "r1"}


def test_kept_env_matches_case(tmp_path):
    assert isolation.kept_env(load(tmp_path), {}, {"gh_token": "v"}) == {"gh_token": "v"}


@pytest.mark.parametrize("require, machines, expected", [
    ("shared", None, False), ("shared", [], False), ("shared", ["a"], False), ("shared", ["a", "a"], False),
    ("shared", ["a", "b"], True), ("all", None, True), ("all", ["a"], True)])
def test_required(tmp_path, require, machines, expected):
    text = table(require=require) + ('[repositories."o/r"]\n' + (f"machines = {json.dumps(machines)}\n" if machines is not None else ""))
    assert isolation.required(load(tmp_path, text), "o/r") is expected


ENV = {"PATH": "/usr/bin", "VATAGA_RUN": "a b", "GH_TOKEN": "synthetic"}
ARGV = ["agent", "-p", "a b"]


def golden(tmp_path, adapter):
    return load(tmp_path, table(adapter=adapter, expose=["/usr", "/etc"], hide=["/etc/passwd", "/usr/share", "/var/log"]))


def test_no_adapter_changes_nothing(tmp_path):
    assert isolation.wrap(load(tmp_path), ARGV, ENV, ["/var/tmp"]) == (ARGV, ENV)


def test_bwrap_argv(tmp_path):
    """The adapter's program is the path `shutil.which` finds: the one the availability check saw (`isolation._resolved`)."""
    argv, env = isolation.wrap(golden(tmp_path, "bwrap"), ARGV, ENV, ["/var/tmp"])
    assert env == {"PATH": "/usr/bin", "VATAGA_RUN": "a b"}
    assert argv == [shutil.which("bwrap") or "bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--dev", "/dev", "--proc", "/proc",
                    "--tmpfs", "/tmp",
                    "--ro-bind", "/etc", "/etc", "--ro-bind", "/usr", "/usr",
                    "--dir", "/var", "--bind", "/var/tmp", "/var/tmp",
                    "--ro-bind", "/dev/null", "/etc/passwd", "--tmpfs", "/usr/share",
                    "--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "VATAGA_RUN", "a b",
                    "--", *ARGV]


def test_bwrap_does_not_mount_inside_a_mounted_folder(tmp_path):
    """A read-only path under one already mounted read-only shows through it: bwrap refuses to mount over what the folder holds
    (an interpreter behind a symlinked folder, #1330: `Can't mount on symlink destination .../alias/python`)."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "python").symlink_to("/usr/bin/env")
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    loaded = load(tmp_path, table(adapter="bwrap", expose=[], hide=[]))
    command = isolation._bwrap(loaded, ARGV, ENV, [], readable=[str(alias), str(alias / "python"), str(real / "python")])
    binds = [command[i + 1] for i, word in enumerate(command) if word == "--ro-bind"]
    assert binds == [str(alias), str(real / "python")]


def test_unshare_argv(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", "/var/my state")
    monkeypatch.setattr(os, "getpid", lambda: 42)
    monkeypatch.setattr(os, "getuid", lambda: 1001)
    monkeypatch.setattr(os, "getgid", lambda: 1002)
    argv, env = isolation.wrap(golden(tmp_path, "unshare"), ARGV, ENV, ["/var/tmp"])
    assert env == {"PATH": "/usr/bin", "VATAGA_RUN": "a b"}
    assert argv[:11] == [shutil.which("unshare") or "unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--mount-proc", "--propagation",
                         "private", "--kill-child", "sh"]
    assert argv[11] == "-c" and argv[13:] == ["sh", *ARGV]
    assert argv[12].splitlines() == [
        "set -eu",
        "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
        "cwd=$PWD",
        "root='/var/my state/vataga/isolation/root-42'",
        'mkdir -p "$root"',
        'mount -t tmpfs -o mode=0755 tmpfs "$root"',
        'mount --make-unbindable "$root"',
        'mkdir "$root/tmp" "$root/dev" "$root/proc"',
        'mount -t tmpfs -o mode=1777 tmpfs "$root/tmp"',
        'mount --rbind /dev "$root/dev"',
        'if [ -d "$root/dev/shm" ]; then mount -t tmpfs -o mode=1777 tmpfs "$root/dev/shm"; fi',
        'mount --rbind /proc "$root/proc"',
        'ro() { mounts=$(findmnt -Rnlo TARGET "$1"); printf \'%s\\n\' "$mounts" | while IFS= read -r m; do mount -o remount,ro,bind "$m"; done; }',
        'mkdir -p "$root"/etc', 'mount --rbind /etc "$root"/etc', 'ro "$root"/etc',
        'mkdir -p "$root"/usr', 'mount --rbind /usr "$root"/usr', 'ro "$root"/usr',
        'mkdir -p "$root"/var/tmp', 'mount --rbind /var/tmp "$root"/var/tmp',
        'mount --bind /dev/null "$root"/etc/passwd',
        'mount -t tmpfs tmpfs "$root"/usr/share',
        'cd "$root"', "pivot_root . .", "umount -l .", 'cd "$cwd" 2>/dev/null || cd /',
        "exec unshare --user --map-user=1001 --map-group=1002 -- env -i PATH=/usr/bin " + shlex.quote("VATAGA_RUN=a b") + ' "$@"']


def test_masks_follow_links_and_drop_what_a_mask_covers(tmp_path):
    for folder in ("work/secret", "vault", "shut"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "work" / "secret" / "key").write_text("synthetic")
    (tmp_path / "vault" / "token").write_text("synthetic")
    (tmp_path / "link").symlink_to(tmp_path / "vault" / "token")          # a hidden link to a file of a mounted folder
    (tmp_path / "alias").symlink_to(tmp_path / "vault")                   # a second name of a mounted folder
    loaded = load(tmp_path, table(adapter="bwrap", expose=[str(tmp_path / name) for name in ("alias", "vault", "shut", "work/secret")],
                                  hide=[str(tmp_path / name) for name in ("work/secret", "work/secret/key", "link", "shut")]))
    argv, _ = isolation.wrap(loaded, ["true"], {}, [str(tmp_path / "work")])
    masked = [argv[i + 2] for i, word in enumerate(argv) if word == "--ro-bind" and argv[i + 1] == "/dev/null"]
    assert masked == [str(tmp_path / "alias" / "token"), str(tmp_path / "vault" / "token")]
    assert [argv[i + 1] for i, word in enumerate(argv) if word == "--tmpfs"] == ["/tmp", str(tmp_path / "work" / "secret")]
    # a hidden path is not exposed, and nothing is mounted over a writable folder
    assert [argv[i + 1] for i, word in enumerate(argv) if word == "--ro-bind" and argv[i + 1] != "/dev/null"] == \
        [str(tmp_path / "alias"), str(tmp_path / "vault")]


def test_unshare_does_not_mask_what_the_fresh_shm_does_not_hold(tmp_path, monkeypatch):
    real = os.path.realpath
    hide = "/dev/shm/synthetic-key"
    monkeypatch.setattr(isolation, "hidden", lambda loaded: [hide])
    argv, _ = isolation.wrap(load(tmp_path, table(adapter="unshare", expose=["/usr"])), ["true"], {}, [])
    assert hide not in argv[argv.index("-c") + 1]
    assert real(hide) == hide


@functools.cache
def available(adapter):
    probe = {"bwrap": ["bwrap", "--ro-bind", "/", "/", "true"],
             "unshare": ["unshare", "--user", "--map-root-user", "--mount", "true"]}[adapter]
    return bool(shutil.which(probe[0])) and subprocess.run(probe, capture_output=True).returncode == 0


@pytest.fixture(params=sorted(isolation.ADAPTERS))
def boundary(request, tmp_path, monkeypatch):
    """Run a shell script inside the real boundary. The state folder is inside an exposed folder, as `~/.local` is."""
    if not available(request.param):
        pytest.skip(f"{request.param} does not work on this machine")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "shown" / "state"))
    for folder in ("shown/state", "also shown", "private", "work/sub"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "shown" / "vault").mkdir()
    for name in ("shown/file", "shown/token", "shown/vault/key", "also shown/token", "private/file", "work/token"):
        (tmp_path / name).write_text("synthetic\n")
    loaded = load(tmp_path, table(adapter=request.param, expose=[*SYSTEM, str(tmp_path / "shown"), str(tmp_path / "also shown")],
                                  hide=[str(tmp_path / name) for name in ("also shown/token", "shown/token", "shown/vault", "work/token")]))

    def run(script):
        argv, env = isolation.wrap(loaded, ["sh", "-c", script], isolation.kept_env(loaded, os.environ, {"VATAGA_RUN": "r"}),
                                   [str(tmp_path / "work")])
        return subprocess.run(argv, env=env, capture_output=True, text=True, cwd=tmp_path / "work" / "sub", timeout=60)

    return run


def test_real_filesystem(boundary, tmp_path):
    done = boundary(f"""cd '{tmp_path}'
test ! -e private/file && echo invisible
cat shown/file
(echo x > shown/file) 2>/dev/null || echo read-only
(echo x > shown/new) 2>/dev/null || echo no-new
echo written > work/out && echo writable
touch /tmp/scratch && echo tmp""")
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["invisible", "synthetic", "read-only", "no-new", "writable", "tmp"]
    assert (tmp_path / "work" / "out").read_text() == "written\n" and (tmp_path / "shown" / "file").read_text() == "synthetic\n"


def test_real_hidden_files_stay_hidden(boundary, tmp_path):
    names = " ".join(f"'{tmp_path / name}'" for name in ("also shown/token", "shown/token", "work/token"))
    done = boundary(f"""umount {names} 2>/dev/null
unshare --user --map-root-user --mount sh -c 'umount "$@"' sh {names} 2>/dev/null
cat {names} 2>/dev/null
find '{tmp_path}' -name token -type f -size +0c
echo end""")
    assert done.stdout == "end\n", done.stderr


def test_real_hidden_folder_is_empty(boundary, tmp_path):
    done = boundary(f"ls -A '{tmp_path / 'shown' / 'vault'}' && echo end")
    assert done.stdout == "end\n", done.stderr


def test_real_host_shared_memory_is_not_visible(boundary):
    with tempfile.NamedTemporaryFile(dir="/dev/shm") as file:
        done = boundary(f"test ! -e '{file.name}' && echo invisible")
    assert done.stdout == "invisible\n", done.stderr


def test_real_environment_folder_and_exit(boundary, tmp_path):
    done = boundary('echo "$VATAGA_RUN ${GH_TOKEN-unset} $PWD"; id -u; exit 7')
    assert done.returncode == 7, done.stderr
    assert done.stdout.split() == ["r", "unset", str(tmp_path / "work" / "sub"), str(os.getuid())]


def test_program_paths_show_the_base_interpreter(tmp_path, monkeypatch):
    """The interpreter that runs an adapter program or the output capture is visible inside, wherever it is installed
    (CI's `/opt/hostedtoolcache`, uv's `~/.local/share/uv`), with or without a venv over it."""
    base = tmp_path / "python"
    venv = tmp_path / "venv"
    base.mkdir()
    venv.mkdir()
    monkeypatch.setattr(isolation.sys, "base_prefix", str(base))
    monkeypatch.setattr(isolation.sys, "prefix", str(base))
    assert str(base) in isolation.program_paths()
    monkeypatch.setattr(isolation.sys, "prefix", str(venv))
    assert {str(base), str(venv)} <= set(isolation.program_paths())


def test_program_paths_follow_interpreter_parent_symlinks_without_exposing_siblings(tmp_path, monkeypatch):
    real = tmp_path / 'real'
    real.mkdir()
    interpreter = real / 'python'
    interpreter.write_text('interpreter')
    alias = tmp_path / 'alias'
    alias.symlink_to(real, target_is_directory=True)
    venv = tmp_path / 'venv'
    venv.mkdir()
    executable = venv / 'python'
    executable.symlink_to(alias / 'python')
    monkeypatch.setattr(isolation.sys, 'executable', str(executable))
    monkeypatch.setattr(isolation.sys, 'prefix', str(venv))
    monkeypatch.setattr(isolation.sys, 'base_prefix', str(venv))
    paths = isolation.program_paths()
    assert str(interpreter) in paths
    assert str(real) not in paths and str(tmp_path) not in paths


def test_provider_key_file_content_is_a_protected_value(tmp_path, monkeypatch):
    """A keyed endpoint provider's key is a credential: it is masked inside, and a launch that holds it is refused."""
    (tmp_path / "key").write_text("synthetic-endpoint-key\n")
    loaded = load(tmp_path, f'[providers.box]\nkind = "local"\nruntime = "external"\nurl = "http://127.0.0.1:9"\nendpoint = true\nkey_file = "{tmp_path / "key"}"\n')
    monkeypatch.setattr(isolation, "_outside", lambda *args, **kwargs: "")
    assert "synthetic-endpoint-key" in isolation.credential_values(loaded)
    assert str(tmp_path / "key") in isolation.hidden(loaded)
    assert isolation.holding(loaded, {"A": "x", "B": "pre synthetic-endpoint-key post"}) == "B"
