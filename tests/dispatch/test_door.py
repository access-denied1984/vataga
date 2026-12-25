"""The front door of the core."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from vataga.dispatch.adapters import serve
from vataga.dispatch.adapters.door import Door
from vataga.engine import daemon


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


def machine(tmp_path):
    file = tmp_path / "machine.toml"
    file.write_text("")
    (tmp_path / "engine.toml").write_text('[skills]\nadapter = "none"\n'
                                          + "".join(f'[repositories.{name}]\nengine = "new"\ntracker = "fake:{name}"\nbase = "main"\n'
                                                    for name in ("a", "b")))
    return file


def alone_core(tmp_path, **front):
    """A core whose door is open, with `front` as what the door's daemon says of an update."""
    said = SimpleNamespace(**{"exit_code": None, "moved_to": None, "update_asked": None, **front})

    class Stub:
        def __init__(self, core):
            self.front = said

        def turn(self, now):
            pass

        def close(self):
            pass

    head = ["old"]
    core = serve.Core(machine(tmp_path), state=tmp_path / "state", door=Stub, pool=ThreadPoolExecutor(max_workers=1), log=lambda text: None,
                      checkout=SimpleNamespace(head=lambda: head[0]))
    core.tend_door(0)
    return core, said, head


@pytest.mark.parametrize("front, held", [({}, False), ({"moved_to": "new"}, True), ({"update_asked": "new"}, True)])
def test_no_step_starts_while_the_door_has_an_update_due(tmp_path, front, held):
    core, _, _ = alone_core(tmp_path, **front)
    assert core.holds_for_update() is held


@pytest.mark.parametrize("front", [{"moved_to": "new"}, {"update_asked": "new"}])
def test_the_core_exits_when_the_door_updated_the_code_past_its_wait_with_a_step_in_flight(tmp_path, front):
    core, said, head = alone_core(tmp_path, **front)
    core.flights["a#1"] = object()
    head[0], said.exit_code = "new", daemon.RESTART_CODE
    core.tend_door(1)
    assert core.exit_code == daemon.RESTART_CODE


def test_a_restart_the_door_asks_waits_for_the_steps_when_the_code_was_moved_by_another(tmp_path):
    core, said, head = alone_core(tmp_path)
    core.flights["a#1"] = object()
    head[0], said.exit_code = "new", daemon.RESTART_CODE
    core.tend_door(1)
    assert core.exit_code is None


@pytest.mark.parametrize("flights, left", [({"a#1": None}, [75]), ({}, [])])
def test_the_command_of_the_core_does_not_wait_for_a_step_an_update_cuts_off(monkeypatch, tmp_path, flights, left):
    exits = []

    class Stub:
        state, exit_code = tmp_path / "state", daemon.RESTART_CODE

        def __init__(self, machine_file, **kwargs):
            self.flights = flights

        def start(self):
            pass

        async def serve(self, stop):
            pass

        def shutdown(self):
            pass

        def log(self, text):
            pass

    monkeypatch.setattr(serve, "Core", Stub)
    monkeypatch.setattr(serve.signal, "signal", lambda *args: None)
    monkeypatch.setattr(serve.os, "_exit", exits.append)
    assert serve.run_core(tmp_path / "machine.toml") == 75 and exits == left
