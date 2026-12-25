"""The `system` runtime (runtimes/system.py): fakes of `systemd-run`, `systemctl`, `/proc` and `/sys` copy tests/engine/data/systemd_recorded.txt."""
import os
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import runtimes, settings
from vataga.engine.runtimes import Failed, Ready, system, watch

RECORDED = (Path(__file__).parent / "data" / "systemd_recorded.txt").read_text()
UNIT = "vataga-model-box-box"       # machine.name "box", provider "box"
REAL_HEALTH = system.health


def section(title):
    body = RECORDED.split(f"## {title}", 1)[1].split("\n## ", 1)[0].strip("\n").splitlines()
    return [line for line in body if line.strip()]


def later(seconds=30):
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)


class Clock:
    """`system._now` that stands still until the test passes the deadline: a test of what happens at the deadline does not race
    a deadline some milliseconds away, which a slow machine passes before the unit is even started."""

    def __init__(self, monkeypatch):
        self.now = datetime.now(timezone.utc)
        self.deadline = self.now + timedelta(seconds=30)
        monkeypatch.setattr(system, "_now", lambda: self.now)

    def pass_deadline(self):
        self.now = self.deadline + timedelta(seconds=1)


class Machine:
    """What `run` sees: one unit that `systemd-run` starts and `systemctl stop` ends, as recorded."""

    def __init__(self, tmp_path, monkeypatch):
        self.calls, self.active, self.pid, self.fail_run = [], False, 4242, False
        self.proc, self.sys = tmp_path / "proc", tmp_path / "sys"
        (self.proc / str(self.pid)).mkdir(parents=True)
        self.me = os.getpid()
        (self.proc / str(self.me)).mkdir(parents=True, exist_ok=True)
        (self.proc / str(self.me) / "stat").write_text(f"{self.me} (python) S " + " ".join(["0"] * 18 + ["31415"] + ["0"] * 5))
        (self.proc / "meminfo").write_text("\n".join(section("head -3 /proc/meminfo")) + "\n")
        self.healthy, self.polls = True, []
        monkeypatch.setattr(system, "run", self.run)
        monkeypatch.setattr(system, "PROC", self.proc)
        monkeypatch.setattr(system, "SYS", self.sys)
        monkeypatch.setattr(system, "health", lambda url, timeout: (self.polls.append(url), self.healthy)[1])
        monkeypatch.setattr(system, "sleep", lambda seconds: self.slept.append(seconds))
        self.slept = []

    def other_server(self, pid=777, comm="llama-server"):
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "comm").write_text(comm + "\n")

    def gtt(self, used, total):
        card = self.sys / "class" / "drm" / "card0" / "device"
        card.mkdir(parents=True, exist_ok=True)
        (card / "mem_info_gtt_used").write_text(f"{used}\n")
        (card / "mem_info_gtt_total").write_text(f"{total}\n")

    def started(self):
        return [call for call in self.calls if call[0] == "systemd-run"]

    def run(self, argv, timeout):
        self.calls.append(list(argv))
        done = lambda out="", rc=0, err="": subprocess.CompletedProcess(argv, rc, out, err)
        if argv[0] == "systemd-run":
            if self.fail_run:
                return done(rc=1, err="Failed to start transient service")
            self.active = True
            return done(section("systemd-run --user --unit=vataga-probe-l2a --property=Type=exec --collect --setenv=PYTHONPATH=/x --setenv=PATH=/usr/bin:/bin -- sleep 5")[0])
        if argv[:3] == ["systemctl", "--user", "show"]:
            return done("\n".join([f"MainPID={self.pid if self.active else 0}", "ActiveState=" + ("active" if self.active else "inactive"),
                                   "SubState=" + ("running" if self.active else "dead")]))
        if argv[:3] == ["systemctl", "--user", "stop"]:
            self.active = False
            return done()
        raise AssertionError(f"unexpected command {argv}")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    return Machine(tmp_path, monkeypatch)


def load(tmp_path, extra="", provider_extra="", command=True):
    model = tmp_path / "model.gguf"
    model.write_text("x")
    program = tmp_path / "server"
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    text = (f'[providers.box]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "{model}"\nwindow = 1000\nport = 8123\n'
            + (f'command = "{program} --port {{port}} --model {{model_path}} --alias {{model_id}} --ctx-size {{context}}"\n' if command else "")
            + provider_extra + '[roles.worker]\nmodels = ["box:m"]\n[model_tiers]\nm = "local"\n' + extra)
    return settings.load(None, tmp_path / "machine.toml", text, shipped=shipped.DIR)


def test_check_failed_without_model_file(tmp_path, machine):
    loaded = load(tmp_path)
    (tmp_path / "model.gguf").unlink()
    found = system.System().check(loaded, "box", tmp_path / "state")
    assert (found.state, found.reason) == ("failed", f"model file not found: {tmp_path / 'model.gguf'}")
    assert machine.calls == []


def test_check_failed_without_program(tmp_path, machine):
    loaded = load(tmp_path)
    (tmp_path / "server").unlink()
    found = system.System().check(loaded, "box", tmp_path / "state")
    assert found.state == "failed" and found.reason == f"program not found: {tmp_path / 'server'}"
    assert machine.calls == []


def test_check_bounded_by_timeout(tmp_path, machine, monkeypatch):
    monkeypatch.setattr(system, "health", REAL_HEALTH)         # the real poll, against a socket that never answers
    machine.active = True
    hung = socket.socket()
    hung.bind(("127.0.0.1", 0))
    hung.listen(1)
    loaded = load(tmp_path, provider_extra="check_timeout = 1\n")
    state = tmp_path / "state"
    runtimes.update(state, "box", lambda found: {**found, "state": "ready", "url": f"http://127.0.0.1:{hung.getsockname()[1]}"})
    began = time.monotonic()
    found = system.System().check(loaded, "box", state)
    hung.close()
    assert found.state == "failed" and time.monotonic() - began < 3


def test_ensure_starts_one_unit(tmp_path, machine, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/clone")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    loaded = load(tmp_path, '[machine]\nname = "box"\n')
    result = system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert result == Ready("http://127.0.0.1:8123", "m", result.seconds)
    (call,) = machine.started()
    server = str(tmp_path / "server")
    assert call == ["systemd-run", "--user", f"--unit={UNIT}", "--property=Type=exec", "--collect", "--setenv=PYTHONPATH=/clone",
                    "--setenv=PATH=/usr/bin:/bin", "--", sys.executable, "-m", "vataga.engine.runtimes.watch",
                    str(tmp_path / "state"), "box", "900", "30", "--", server, "--port", "8123", "--model", str(tmp_path / "model.gguf"), "--alias", "m",
                    "--ctx-size", "1000"]
    kept = runtimes.read(tmp_path / "state", "box")
    assert (kept["state"], kept["url"], kept["unit"], kept["starting"]) == ("ready", "http://127.0.0.1:8123", UNIT, {})
    assert kept["engine"] == {"pid": os.getpid(), "started": 31415.0} and kept["attempt"]["result"] == "ready"


def test_ensure_argv_carries_pythonpath_and_path(tmp_path):
    loaded = load(tmp_path, '[machine]\nname = "box"\n')
    argv = system.argv(loaded, "box", 9, {"PYTHONPATH": "/a:/b", "PATH": "/p"}, tmp_path)
    assert argv[:7] == ["systemd-run", "--user", f"--unit={UNIT}", "--property=Type=exec", "--collect", "--setenv=PYTHONPATH=/a:/b", "--setenv=PATH=/p"]
    assert argv[7:13] == ["--", sys.executable, "-m", "vataga.engine.runtimes.watch", str(tmp_path), "box"] and argv[15] == "--" and "9" in argv
    assert argv[13:15] == [str(loaded.provider_value("box", "orphan_after")), str(loaded.value("runtimes.watch_interval"))]
    assert system.unit_name(load(tmp_path), "box") == "vataga-model-local-box"


def test_ensure_joins_start_in_progress(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    both_polling = threading.Barrier(2, timeout=5)
    release = threading.Event()

    def health(url, timeout):
        both_polling.wait()
        assert release.wait(5)
        return True

    monkeypatch.setattr(system, "health", health)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(system.System().ensure, loaded, "box", state, later())
        second = pool.submit(system.System().ensure, loaded, "box", state, later())
        # Both calls must reach health before either can finish.
        for _ in range(500):
            if len(runtimes.read(state, "box")["starting"]) == 2:
                break
            time.sleep(0.01)
        assert len(runtimes.read(state, "box")["starting"]) == 2
        release.set()
        results = [first.result(timeout=5), second.result(timeout=5)]
    assert all(isinstance(result, Ready) for result in results)
    assert len(machine.started()) == 1
    assert runtimes.read(state, "box")["state"] == "ready"


def test_ensure_refuses_when_other_server_runs(tmp_path, machine):
    machine.other_server(777)
    result = system.System().ensure(load(tmp_path), "box", tmp_path / "state", later())
    assert result == Failed("another model server runs: pid 777", result.seconds)
    assert machine.started() == []


def test_ensure_refuses_low_memory(tmp_path, machine):
    result = system.System().ensure(load(tmp_path, provider_extra=f"min_memory = {64 * 2 ** 30}\n"), "box", tmp_path / "state", later())
    assert isinstance(result, Failed) and result.reason == "24.6 GiB available, box needs 64.0 GiB"
    assert machine.started() == []


def test_ensure_refuses_gtt_over_max(tmp_path, machine):
    machine.gtt(1073741824, 17179869184)
    loaded = load(tmp_path, "[runtimes.system.guard]\ngtt_max = 0.05\n")
    result = system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert isinstance(result, Failed) and result.reason == "GPU memory 6% used" and machine.started() == []
    assert isinstance(system.System().ensure(load(tmp_path, "[runtimes.system.guard]\ngtt_max = 0.5\n"), "box", tmp_path / "state", later()), Ready)


def test_guard_off_by_default_for_memory(tmp_path, machine):
    (machine.proc / "meminfo").write_text("MemAvailable:       1 kB\n")
    machine.gtt(99, 100)
    assert isinstance(system.System().ensure(load(tmp_path), "box", tmp_path / "state", later()), Ready)
    machine.active = False
    machine.other_server()
    assert isinstance(system.System().ensure(load(tmp_path), "box", tmp_path / "state", later()), Failed)


def test_port_zero_picks_free_and_records(tmp_path, machine):
    load(tmp_path)                    # makes the model file and the program
    zero = settings.load(None, tmp_path / "machine.toml", f'[providers.box]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "{tmp_path / "model.gguf"}"\nwindow = 5\n'
                         f'command = "{tmp_path / "server"} {{port}}"\n[roles.worker]\nmodels = ["box:m"]\n[model_tiers]\nm = "local"\n', shipped=shipped.DIR)
    result = system.System().ensure(zero, "box", tmp_path / "state", later())
    port = int(result.url.rsplit(":", 1)[1])
    assert port > 0 and runtimes.read(tmp_path / "state", "box")["port"] == port
    assert machine.started()[0][-1] == str(port)


def test_key_args_only_with_key_file(tmp_path):
    assert "--api-key-file" not in system.argv(load(tmp_path), "box", 1, {}, tmp_path)
    keyed = system.argv(load(tmp_path, provider_extra=f'key_file = "{tmp_path}/k"\n'), "box", 1, {}, tmp_path)
    assert keyed[-2:] == ["--api-key-file", f"{tmp_path}/k"]


def test_shipped_command_has_no_sleep_idle(tmp_path):
    command = load(tmp_path).value("runtimes.system.command")
    assert "llama-server" in command and "--sleep-idle-seconds" not in command and "--models-autoload" not in command


def test_health_polled_every_health_interval(tmp_path, machine, monkeypatch):
    polls = iter([False, False, True])
    monkeypatch.setattr(system, "health", lambda url, timeout: next(polls))
    loaded = load(tmp_path, "[runtimes]\nhealth_interval = 0.25\n")
    assert isinstance(system.System().ensure(loaded, "box", tmp_path / "state", later()), Ready)
    assert machine.slept == [0.25, 0.25]


def test_unload_stops_unit(tmp_path, machine):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    system.System().ensure(loaded, "box", state, later())
    system.System().unload(loaded, "box", state)
    assert ["systemctl", "--user", "stop", "vataga-model-local-box"] in machine.calls and not machine.active
    assert runtimes.read(state, "box")["state"] == "stopped" and runtimes.read(state, "box")["url"] is None


def test_ensure_fails_when_unit_does_not_start(tmp_path, machine):
    machine.fail_run = True
    result = system.System().ensure(load(tmp_path), "box", tmp_path / "state", later())
    assert isinstance(result, Failed) and result.reason.startswith("systemd-run failed")


def test_settings_system_needs_and_refuses(tmp_path):
    with pytest.raises(settings.SettingsError, match="window"):
        settings.load(None, tmp_path / "m.toml", '[providers.b]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x"\n[roles.worker]\nmodels = ["b:m"]\n[model_tiers]\nm = "local"\n', shipped=shipped.DIR)
    with pytest.raises(settings.SettingsError, match="url"):
        load(tmp_path, provider_extra='url = "http://x/v1"\n')
    with pytest.raises(settings.SettingsError, match="gtt_max"):
        load(tmp_path, "[runtimes.system.guard]\ngtt_max = 2\n")
    with pytest.raises(settings.SettingsError, match="health_interval"):
        load(tmp_path, "[runtimes]\nhealth_interval = 0\n")


def test_run_turns_a_hung_or_absent_command_into_a_failed_result(monkeypatch):
    def hung(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", hung)
    assert system.run(["systemctl", "x"], 1).returncode == 124
    monkeypatch.setattr(subprocess, "run", lambda argv, **kwargs: (_ for _ in ()).throw(FileNotFoundError("systemctl")))
    assert system.run(["systemctl", "x"], 1).returncode == 127


def test_unload_raises_runtime_error_when_systemctl_is_absent(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    system.System().ensure(loaded, "box", state, later())
    monkeypatch.setattr(system, "run", lambda argv, timeout: subprocess.CompletedProcess(argv, 127, "", "cannot run") if argv[0] == "systemctl" else None)
    with pytest.raises(RuntimeError):
        system.System().unload(loaded, "box", state)
    assert system.read(state, "box")["state"] != "stopped"


def test_unload_raises_when_stop_and_show_hang(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    system.System().ensure(loaded, "box", state, later())
    monkeypatch.setattr(system, "run", lambda argv, timeout: subprocess.CompletedProcess(argv, 124, "", "did not finish"))
    with pytest.raises(RuntimeError):
        system.System().unload(loaded, "box", state)
    assert system.read(state, "box")["state"] != "stopped"


def test_check_fails_when_show_hangs(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    system.System().ensure(loaded, "box", state, later())
    monkeypatch.setattr(system, "run", lambda argv, timeout: subprocess.CompletedProcess(argv, 124, "", "did not finish"))
    assert system.System().check(loaded, "box", state).state == "failed"


def test_server_argv_expands_home_in_model_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "m.gguf").write_text("x")
    loaded = load(tmp_path, provider_extra="")
    text = (tmp_path / "machine.toml")
    loaded = settings.load(None, text, f'[providers.box]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "~/m.gguf"\nwindow = 1000\nport = 8123\ncommand = "{tmp_path / "server"} --model {{model_path}}"\n[roles.worker]\nmodels = ["box:m"]\n[model_tiers]\nm = "local"\n', shipped=shipped.DIR)
    assert system._server_argv(loaded, "box", 8123)[-1] == str(tmp_path / "m.gguf")


def test_guard_refusal_leaves_an_attempt_record(tmp_path, machine):
    machine.other_server()
    state = tmp_path / "state"
    system.System().ensure(load(tmp_path), "box", state, later())
    assert runtimes.read(state, "box")["attempt"]["result"] == "failed"


def test_unload_during_health_does_not_restore_ready(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    runtime = system.System()

    def unload_during_health(url, timeout):
        runtime.unload(loaded, "box", state)
        return True

    monkeypatch.setattr(system, "health", unload_during_health)
    result = runtime.ensure(loaded, "box", state, later())
    assert isinstance(result, Failed)
    assert runtimes.read(state, "box")["state"] == "stopped"


def test_starter_timeout_keeps_unit_for_other_waiter(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"

    def other_waiter(url, timeout):
        def add(found):
            found["starting"]["other"] = {"since": datetime.now(timezone.utc).isoformat(), "waiter": True}
            return found
        runtimes.update(state, "box", add, loaded)
        clock.pass_deadline()
        return False

    clock = Clock(monkeypatch)
    monkeypatch.setattr(system, "health", other_waiter)
    result = system.System().ensure(loaded, "box", state, clock.deadline)
    assert isinstance(result, Failed)
    assert machine.active
    assert runtimes.read(state, "box")["state"] == "starting"


def test_guard_refuses_when_one_gpu_has_unreadable_telemetry(tmp_path, machine):
    machine.gtt(1, 100)
    (machine.sys / "class" / "drm" / "card1" / "device").mkdir(parents=True)
    loaded = load(tmp_path, "[runtimes.system.guard]\ngtt_max = 0.5\n")
    result = system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert isinstance(result, Failed) and result.reason == "GPU memory is unreadable"
    assert machine.started() == []


def test_expired_deadline_does_not_start_unit(tmp_path, machine):
    result = system.System().ensure(load(tmp_path), "box", tmp_path / "state", later(-1))
    assert isinstance(result, Failed)
    assert machine.started() == []


def test_expired_handle_stops_timed_out_unit(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path, provider_extra="start_timeout = 1\n")
    state = tmp_path / "state"

    def expired(url, timeout):
        def age(found):
            for entry in found["starting"].values():
                entry["since"] = later(-10).isoformat()
            return found
        runtimes.update(state, "box", age)
        clock.pass_deadline()
        return False

    clock = Clock(monkeypatch)
    monkeypatch.setattr(system, "health", expired)
    result = system.System().ensure(loaded, "box", state, clock.deadline)
    assert isinstance(result, Failed)
    assert not machine.active
    assert runtimes.read(state, "box")["state"] == "failed"


def test_failed_timeout_stop_preserves_unit(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    real_run = machine.run
    def run(argv, timeout):
        if argv[:3] == ["systemctl", "--user", "stop"]:
            return subprocess.CompletedProcess(argv, 1, "", "stop failed")
        return real_run(argv, timeout)
    monkeypatch.setattr(system, "run", run)
    clock = Clock(monkeypatch)
    monkeypatch.setattr(system, "health", lambda url, timeout: clock.pass_deadline() or False)
    result = system.System().ensure(loaded, "box", state, clock.deadline)
    found = runtimes.read(state, "box")
    assert isinstance(result, Failed)
    assert machine.active and found["unit"] and found["engine"]


def test_health_cannot_succeed_after_deadline(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    clock = Clock(monkeypatch)
    def late_health(url, timeout):
        clock.pass_deadline()
        return True
    monkeypatch.setattr(system, "health", late_health)
    result = system.System().ensure(loaded, "box", tmp_path / "state", clock.deadline)
    assert isinstance(result, Failed)
    assert not machine.active


def test_check_shares_timeout_between_show_and_health(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path, provider_extra="check_timeout = 1\n")
    state = tmp_path / "state"
    runtimes.update(state, "box", lambda found: {**found, "state": "ready", "url": "http://127.0.0.1:1"})
    def slow_show(argv, timeout):
        time.sleep(timeout)
        return subprocess.CompletedProcess(argv, 0, "MainPID=42\nActiveState=active\nSubState=running\n", "")
    monkeypatch.setattr(system, "run", slow_show)
    monkeypatch.setattr(system, "health", lambda url, timeout: (time.sleep(timeout), False)[1])
    start = time.monotonic()
    result = system.System().check(loaded, "box", state)
    assert result.state == "failed"
    assert time.monotonic() - start < 1.07


def test_concurrent_providers_cannot_pass_guard_together(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    original_value = loaded.value
    original_provider_value = loaded.provider_value
    monkeypatch.setattr(loaded, "value", lambda key, *args: original_value(key.replace("providers.other.", "providers.box."), *args))
    monkeypatch.setattr(loaded, "provider_value", lambda p, key: original_provider_value("box", key))
    original_guard = system._guard
    first_entered = threading.Event()
    second_entered = threading.Event()
    def guard(loaded, provider, pid):
        if not first_entered.is_set():
            first_entered.set()
            second_entered.wait(0.3)
        else:
            second_entered.set()
        return original_guard(loaded, provider, pid)
    original_run = machine.run
    def run(argv, timeout):
        if argv[0] == "systemd-run":
            (machine.proc / str(machine.pid) / "comm").write_text("llama-server\n")
        if argv[:3] == ["systemctl", "--user", "show"] and "other" in argv[3]:
            return subprocess.CompletedProcess(argv, 0, "MainPID=0\nActiveState=inactive\nSubState=dead\n", "")
        return original_run(argv, timeout)
    monkeypatch.setattr(system, "_guard", guard)
    monkeypatch.setattr(system, "run", run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(system.System().ensure, loaded, "box", tmp_path / "state", later())
        if not first_entered.wait(2):
            a.result(timeout=1)
            pytest.fail("first guard was not reached")
        b = pool.submit(system.System().ensure, loaded, "other", tmp_path / "state", later())
        results = [a.result(timeout=5), b.result(timeout=5)]
    assert sum(isinstance(result, Ready) for result in results) == 1
    assert len(machine.started()) == 1


def test_untracked_live_unit_stop_failure_does_not_start_another(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    machine.active = True
    real_run = machine.run
    def run(argv, timeout):
        if argv[:3] == ["systemctl", "--user", "stop"]:
            return subprocess.CompletedProcess(argv, 1, "", "stop failed")
        return real_run(argv, timeout)
    monkeypatch.setattr(system, "run", run)
    result = system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert isinstance(result, Failed)
    assert machine.active and machine.started() == []


def test_shipped_command_uses_published_llama_flags(tmp_path):
    published = {line.split()[0].split(",")[-1] if not line.startswith("-a,") else "--alias"
                 for line in section("contract: llama-server flags") if line.startswith("-")}
    command = load(tmp_path).value("runtimes.system.command").split()
    assert {word for word in command if word.startswith("--")} - {"--model", "--ctx-size", "--parallel"} <= published
    assert "--api-key-file" in published


def test_gtt_files_follow_published_contract(tmp_path, machine):
    counts = dict(line.split(": ") for line in section("contract: amdgpu mem_info_gtt") if not line.startswith("#"))
    machine.gtt(int(counts["mem_info_gtt_used"]), int(counts["mem_info_gtt_total"]))
    loaded = load(tmp_path, "[runtimes.system.guard]\ngtt_max = 0.05\n")
    failed = system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert isinstance(failed, Failed) and "GPU memory 6" in failed.reason


def test_argv_wraps_server(tmp_path):
    loaded = load(tmp_path, '[machine]\nname = "box"\n')
    words = system.argv(loaded, "box", 9, {}, tmp_path / "state")
    assert words[words.index("--") + 1:] == [sys.executable, "-m", "vataga.engine.runtimes.watch", str(tmp_path / "state"), "box",
                                              str(loaded.provider_value("box", "orphan_after")), str(loaded.value("runtimes.watch_interval")), "--",
                                              *system._server_argv(loaded, "box", 9)]


def test_ensure_records_caller_as_engine(tmp_path, machine):
    loaded = load(tmp_path)
    system.System().ensure(loaded, "box", tmp_path / "state", later())
    assert runtimes.read(tmp_path / "state", "box")["engine"] == {"pid": os.getpid(), "started": 31415.0}


def test_engine_replaced_when_stale_before_start(tmp_path, machine):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    runtimes.own(state, "box", 999999, 1.0)
    system.System().ensure(loaded, "box", state, later())
    assert runtimes.read(state, "box")["engine"] == {"pid": os.getpid(), "started": 31415.0} and len(machine.started()) == 1
    assert watch.engine_alive(state, "box")


def test_engine_replaced_when_joining(tmp_path, machine):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    system.System().ensure(loaded, "box", state, later())
    runtimes.own(state, "box", 999999, 1.0)
    system.System().ensure(loaded, "box", state, later())
    assert runtimes.read(state, "box")["engine"]["pid"] == os.getpid() and len(machine.started()) == 1


def test_timeout_stops_with_caller_reservation(tmp_path, machine, monkeypatch):
    loaded = load(tmp_path)
    state = tmp_path / "state"
    runtimes.starting(loaded, state, "box", "caller")
    clock = Clock(monkeypatch)
    monkeypatch.setattr(system, "health", lambda url, timeout: clock.pass_deadline() or False)
    result = system.System().ensure(loaded, "box", state, clock.deadline)
    assert isinstance(result, Failed)
    assert not machine.active
