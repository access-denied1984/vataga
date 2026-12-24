"""The front door of a core that serves alone, and the daemon that yields to it."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from vataga.dispatch.adapters import serve
from vataga.dispatch.adapters.door import Door
from vataga.dispatch.domain.serving import alone
from vataga.engine import api, daemon


def test_the_core_serves_alone_only_when_every_served_repository_is_pulled():
    assert alone(["a", "b"], ["a", "b"])
    assert not alone(["a", "b"], ["a"])
    assert not alone([], [])


def test_the_command_of_the_core_has_the_front_door(monkeypatch, tmp_path):
    made = {}

    def core(machine_file, **kwargs):
        made.update(kwargs)
        raise serve.AlreadyRunning("stop here")

    monkeypatch.setattr(serve, "Core", core)
    try:
        serve.run_core(tmp_path / "machine.toml")
    except serve.AlreadyRunning:
        pass
    assert made["door"] is Door


def machine(tmp_path, core_b='core = "pull"\n'):
    file = tmp_path / "machine.toml"
    file.write_text("")
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n'
                                          + "".join(f'[repositories.{name}]\nengine = "new"\ntracker = "fake:{name}"\nbase = "main"\n{core}'
                                                    for name, core in (("a", 'core = "pull"\n'), ("b", core_b))))
    return file


def served_once(tmp_path, monkeypatch, file, during=lambda: None):
    """`Daemon.serve` until its first tick: what it started, and the exit it asked."""
    started = []
    monkeypatch.setattr(api.Server, "start", lambda self: started.append("api"))
    monkeypatch.setattr(api.Server, "stop", lambda self: None)
    found = daemon.Daemon(file, state=tmp_path / "state", log=lambda text: None, pool=ThreadPoolExecutor(max_workers=1),
                          checkout=SimpleNamespace(head=lambda: None))
    monkeypatch.setattr(found.fleet, "start", lambda _: started.append("fleet"))
    stop = threading.Event()

    def tick():
        during()
        found.kick.set()
        ticks.append(1)
        if len(ticks) > 1:
            stop.set()

    ticks = []
    monkeypatch.setattr(found, "tick", tick)
    found.serve(stop)
    stop.set()
    return started, found.exit_code


def test_a_daemon_with_no_repository_left_starts_no_front_door(monkeypatch, tmp_path):
    assert served_once(tmp_path, monkeypatch, machine(tmp_path)) == ([], None)


def test_a_daemon_with_a_repository_of_its_own_keeps_the_front_door(monkeypatch, tmp_path):
    assert served_once(tmp_path, monkeypatch, machine(tmp_path, core_b="")) == (["api", "fleet"], None)


def test_a_daemon_whose_last_repository_is_handed_to_the_core_starts_again(monkeypatch, tmp_path):
    file = machine(tmp_path, core_b="")

    def hand_over():
        machine(tmp_path)
        daemons[0].reload(force=True)

    daemons = []
    made = daemon.Daemon.__init__
    monkeypatch.setattr(daemon.Daemon, "__init__", lambda self, *a, **kw: (daemons.append(self), made(self, *a, **kw))[1])
    assert served_once(tmp_path, monkeypatch, file, hand_over)[1] == daemon.RESTART_CODE


def test_the_core_opens_the_door_while_it_serves_alone_and_closes_it_when_it_does_not(tmp_path):
    done = []

    class Stub:
        front = SimpleNamespace(exit_code=None)

        def __init__(self, core):
            done.append("opened")

        def turn(self, now):
            done.append("turned")

        def close(self):
            done.append("closed")

    file = machine(tmp_path)
    core = serve.Core(file, state=tmp_path / "state", door=Stub, pool=ThreadPoolExecutor(max_workers=1), log=lambda text: None,
                      checkout=SimpleNamespace(head=lambda: None))
    core.tend_door(0)
    core.tend_door(1)
    machine(tmp_path, core_b="")
    core.loaded = core.load(None, file)
    core.tend_door(2)
    core.tend_door(3)
    assert done == ["opened", "turned", "turned", "closed"]
