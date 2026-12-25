"""The owner updates a machine (U1): `POST /api/machines/{m}/update` sends `update <commit>` only when the hub's commit passed its checks."""
from tests.engine.fleet_test_ports import start_hub
import json

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.dispatch.application.ready import record_event
from vataga.dispatch.domain.lease import Lease
from vataga import cli
from vataga.engine import api
from vataga.engine.fleet import channel, store



@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path)
    found.hub = (f'machines = ["alpha", "beta"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
                 f'[hub]\nport = 1\n[daemon]\ncode_repository = "{REPOSITORY}"\n')
    found.set(found.hub)
    return found


def serve(machine):
    store.save_machine(machine.state, store.Machine("alpha", "synthetic-alpha", store.now_text(), store.now_text(), hub=True))
    store.save_machine(machine.state, store.Machine("beta", "synthetic-beta", store.now_text(), store.now_text()))
    daemon = machine.core()
    daemon.fleet.start(daemon)
    found = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(found)
    return found


@pytest.fixture
def server(machine):
    found = serve(machine)
    yield found
    found.stop()
    found.daemon.fleet.stop()


def commit_of(machine):
    """The hub's own commit: its row, which the start of the daemon refreshes from the checkout."""
    return store.machines(machine.state)["alpha"].commit


def update(server, name="beta"):
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "POST", f"/api/machines/{name}/update", {}, headers, b"{}")
    return status, json.loads(content)


def queued(state, name="beta"):
    return [(command.kind, command.args) for command in store.pending(state, name)]


def online(server, monkeypatch, value=True):
    monkeypatch.setattr(channel, "online", lambda row, loaded: value)


def test_passed_checks_enqueue_update(machine, server, monkeypatch):
    online(server, monkeypatch)
    machine.host.checks = lambda head: "passed" if head == commit_of(machine) else "none"
    status, body = update(server)
    assert status == 202 and queued(machine.state) == [("update", {"commit": commit_of(machine)})]
    assert body == {"command": store.pending(machine.state, "beta")[0].id}


@pytest.mark.parametrize("state", ["failed", "pending", "none"])
def test_unpassed_checks_are_refused(machine, server, monkeypatch, state):
    online(server, monkeypatch)
    machine.host.checks = lambda head: state
    assert update(server) == (409, {"error": f"checks of {commit_of(machine)} are {state}"})
    assert queued(machine.state) == []


def test_unreadable_checks_are_refused(machine, server, monkeypatch):
    online(server, monkeypatch)

    def broken(head):
        raise RuntimeError("synthetic outage")
    machine.host.checks = broken
    status, body = update(server)
    assert status == 409 and body["error"].startswith(f"checks of {commit_of(machine)} are unreadable") and queued(machine.state) == []


def test_offline_is_refused(machine, server, monkeypatch):
    online(server, monkeypatch, False)
    machine.host.checks = lambda head: "passed"
    assert update(server)[0] == 409 and queued(machine.state) == []


def test_unknown_machine_is_404(server):
    assert update(server, "nobody")[0] == 404


def test_checks_are_not_read_when_the_setting_is_off(machine, monkeypatch):
    machine.set(machine.hub.replace("[hub]\n", "[hub]\nupdate_requires_checks = false\n"))
    found = serve(machine)
    try:
        online(found, monkeypatch)
        machine.host.checks = lambda head: "failed"
        assert update(found)[0] == 202 and queued(machine.state) == [("update", {"commit": commit_of(machine)})]
    finally:
        found.stop()
        found.daemon.fleet.stop()


def test_cli_posts_update(monkeypatch, capsys, tmp_path):
    calls = []
    monkeypatch.setattr(api, "ask_local", lambda loaded, path, body=None, method=None: calls.append((path, body, method)) or {"command": "abc"})
    assert cli.main(["--config", str(tmp_path / "machine.toml"), "machine", "update", "beta"]) == 0
    assert calls == [("/api/machines/beta/update", {}, None)]


# ---- the runner's side (U2)

import subprocess

from tests.engine.test_fleet_runner import FakeHub, REPOSITORY as APP, World
from vataga.engine.journal import Journal
from vataga.engine import daemon as daemon_
from vataga.engine.daemon import CannotUpdate, Checkout
from vataga.engine.fleet import runner as runner_


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def commit_file(folder, name, text):
    (folder / name).write_text(text)
    git(folder, "add", name)
    git(folder, "commit", "-m", name)
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path):
    """`origin` (the hub's checkout) and `clone` (the machine's installed code), both with a tracked `__init__.py`."""
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-b", "main")
    (origin / "engine").mkdir()
    (origin / "engine" / "settings.py").write_text("def load(*args, **kwargs): pass\n")
    (origin / "vataga" / "engine").mkdir(parents=True)
    (origin / "vataga" / "__init__.py").write_text("")
    (origin / "vataga" / "shipped.py").write_text("DIR = None\n")
    (origin / "vataga" / "engine" / "__init__.py").write_text("")
    (origin / "vataga" / "engine" / "settings.py").write_text("def load(*args, **kwargs): pass\n")
    git(origin, "add", "engine", "vataga")
    first = commit_file(origin, "__init__.py", "")
    subprocess.run(["git", "clone", str(origin), str(clone)], capture_output=True, check=True)
    return origin, clone, first


def test_checkout_fast_forwards_to_a_commit(repos):
    origin, clone, first = repos
    second = commit_file(origin, "a.txt", "a")
    assert Checkout(clone).update_to("origin", second) is True
    assert git(clone, "rev-parse", "HEAD") == second
    assert Checkout(clone).update_to("origin", second) is False       # already there: nothing moves


def test_checkout_refuses_a_dirty_tree(repos):
    origin, clone, first = repos
    second = commit_file(origin, "a.txt", "a")
    (clone / "__init__.py").write_text("changed")
    with pytest.raises(CannotUpdate, match="uncommitted"):
        Checkout(clone).update_to("origin", second)
    assert git(clone, "rev-parse", "HEAD") == first


def test_checkout_refuses_a_diverged_head_and_one_ahead(repos):
    origin, clone, first = repos
    second = commit_file(origin, "a.txt", "a")
    own = commit_file(clone, "own.txt", "own")
    with pytest.raises(CannotUpdate, match="fast-forward"):
        Checkout(clone).update_to("origin", second)
    assert git(clone, "rev-parse", "HEAD") == own
    git(clone, "reset", "--hard", first)
    git(origin, "reset", "--hard", first)
    git(clone, "pull", "-q", "origin", "main")
    ahead = commit_file(clone, "more.txt", "m")
    with pytest.raises(CannotUpdate, match="ahead"):
        Checkout(clone).update_to("origin", first)
    assert git(clone, "rev-parse", "HEAD") == ahead


def test_a_folder_that_is_not_a_checkout_is_never_touched(tmp_path):
    (tmp_path / "installed").mkdir()
    (tmp_path / "installed" / "__init__.py").write_text("")
    with pytest.raises(CannotUpdate, match="not run from a git checkout"):
        Checkout(tmp_path / "installed").update_to("origin", "a" * 40)
    assert not (tmp_path / "installed" / ".git").exists()


@pytest.fixture
def world(tmp_path, monkeypatch, repos):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    hub = FakeHub()
    found = World(tmp_path, hub)
    found.machine.engine_file.write_text(found.machine.engine_file.read_text() + f'[daemon]\ncode_repository = "{APP}"\n')
    found.repos = repos
    yield found
    found.stop()
    hub.close()


def updating(world):
    _, clone, first = world.repos
    daemon = world.daemon()
    daemon.checkout, daemon.started_at = Checkout(clone), first
    return daemon


def send(daemon, commit, id="c-1"):
    daemon.fleet.run_command(daemon, id, "update", {"commit": commit, "command_id": id})


def results(daemon):
    return [(row["id"], row["outcome"], row["detail"]) for row in daemon.fleet.results]


def update_file(daemon):
    return store.read(store.folder(daemon.fleet.state), "update.json", None)


def test_idle_machine_updates_and_exits_with_the_restart_code(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = updating(world)
    send(daemon, second)
    assert daemon.exit_code == daemon_.RESTART_CODE and git(clone, "rev-parse", "HEAD") == second
    assert results(daemon) == [] and update_file(daemon) == {"id": "c-1", "commit": second, "state": "waiting"}


def leased(world, daemon, number):
    """The hub leased task `number` to this machine, and something happened to it: its core is to step it."""
    world.machine.tracker.add(number)
    core, reference = daemon.core, f"{APP}#{number}"
    with core.store.transaction() as tx:
        tx.put_lease(Lease(reference, core.executor, (1, "alpha", number), core.clock(), 10.0 ** 12))
    record_event(core.store, "retry", APP, reference, {}, core.clock())


def test_no_new_step_starts_after_the_command_and_the_update_does_not_wait_for_a_run(world):
    origin, clone, first = world.repos
    daemon = updating(world)
    leased(world, daemon, 1)
    daemon.tick()                   # the step of task 1 is in flight
    assert list(daemon.busy) == [f"{APP}#1"]
    leased(world, daemon, 2)
    second = commit_file(origin, "a.txt", "a")
    send(daemon, second)
    assert daemon.exit_code is None and git(clone, "rev-parse", "HEAD") == first
    assert daemon.fleet.waiting["c-1"][0] == "update" and results(daemon) == []
    for _ in range(10):      # once the step in flight ends the update goes on: a run is not waited for
        world.pool.release()
        daemon.tick()
        if daemon.exit_code:
            break
    assert not Journal(APP, 2, world.machine.state).read()
    assert daemon.exit_code == daemon_.RESTART_CODE and git(clone, "rev-parse", "HEAD") == second


def test_dirty_and_diverged_checkouts_answer_cannot_update_at_once(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = updating(world)
    (clone / "__init__.py").write_text("changed")
    send(daemon, second, "dirty")
    git(clone, "checkout", "--", "__init__.py")
    commit_file(clone, "own.txt", "own")
    daemon.started_at = git(clone, "rev-parse", "HEAD")
    send(daemon, second, "diverged")
    assert [(i, o) for i, o, _ in results(daemon)] == [("dirty", "cannot update"), ("diverged", "cannot update")]
    assert "uncommitted" in results(daemon)[0][2]["reason"] and "fast-forward" in results(daemon)[1][2]["reason"]
    assert daemon.exit_code is None and daemon.update_asked is None and update_file(daemon) is None


def test_a_malformed_command_is_refused(world):
    daemon = updating(world)
    send(daemon, "not-a-commit")
    assert results(daemon)[0][1] == "refused" and update_file(daemon) is None


def restarted(world, daemon):
    """A new process of the same machine: its code is at the checkout's HEAD."""
    _, clone, _ = world.repos
    again = world.daemon()
    again.checkout, again.started_at = Checkout(clone), git(clone, "rev-parse", "HEAD")
    again.fleet.finish_update(again)
    return again


def test_after_the_restart_the_result_is_updated_and_the_file_goes(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    send(updating(world), second)
    again = restarted(world, None)
    assert results(again) == [("c-1", "updated", {"commit": second})] and update_file(again) is None


def test_a_restart_at_another_commit_reports_cannot_update(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = updating(world)
    store.write(store.folder(daemon.fleet.state) if store.folder(daemon.fleet.state).mkdir(parents=True, exist_ok=True) is None else None,
                "update.json", {"id": "c-9", "commit": second, "state": "waiting"})
    again = restarted(world, daemon)
    [(id, outcome, detail)] = results(again)
    assert (id, outcome) == ("c-9", "cannot update") and "not " + second[:12] in detail["reason"] and update_file(again) is None


def test_a_lost_answer_after_the_restart_resends_the_stored_result_once(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    send(updating(world), second)
    again = restarted(world, None)
    again.fleet.apply(again, {"commands": [{"id": "c-1", "kind": "update", "args": {"commit": second}}]})    # the hub sends it again
    assert results(again) == [("c-1", "updated", {"commit": second})]                    # stored once, the command not run again
    third = restarted(world, None)                                                        # a second restart before the ack
    assert results(third) == [("c-1", "updated", {"commit": second})]


def following(world, on=True):
    if on:
        world.machine.engine_file.write_text(world.machine.engine_file.read_text().replace("poll_wait = 1", "follow = true\npoll_wait = 1", 1))
    return updating(world)


def test_follow_on_updates_to_the_hub_commit_as_an_update_command(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world)
    daemon.fleet.apply(daemon, {"hub_commit": second})
    assert daemon.exit_code == daemon_.RESTART_CODE and git(clone, "rev-parse", "HEAD") == second
    assert update_file(daemon) == {"id": f"follow-{second}", "commit": second, "state": "waiting"}


def test_follow_off_does_nothing(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world, on=False)
    daemon.fleet.apply(daemon, {"hub_commit": second})
    assert daemon.exit_code is None and git(clone, "rev-parse", "HEAD") == first and update_file(daemon) is None


def test_the_same_commit_or_none_starts_nothing(world):
    daemon = following(world)
    daemon.fleet.apply(daemon, {"hub_commit": daemon.started_at})
    daemon.fleet.apply(daemon, {"hub_commit": ""})
    daemon.fleet.apply(daemon, {})
    assert daemon.exit_code is None and update_file(daemon) is None and results(daemon) == []


def test_a_refused_commit_is_not_retried_until_the_hub_commit_changes(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world)
    (clone / "__init__.py").write_text("changed")           # a dirty tree: cannot update
    daemon.fleet.apply(daemon, {"hub_commit": second})
    assert [(i, o) for i, o, _ in results(daemon)] == [(f"follow-{second}", "cannot update")]
    git(clone, "checkout", "--", "__init__.py")             # the tree is clean again, the hub's commit is the same
    daemon.fleet.apply(daemon, {"hub_commit": second})
    assert daemon.exit_code is None and git(clone, "rev-parse", "HEAD") == first
    third = commit_file(origin, "b.txt", "b")               # the hub's commit changed
    daemon.fleet.apply(daemon, {"hub_commit": third})
    assert daemon.exit_code == daemon_.RESTART_CODE and git(clone, "rev-parse", "HEAD") == third


def test_a_refused_commit_is_tried_again_after_the_hub_commit_moved_away_and_back(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world)
    (clone / "__init__.py").write_text("changed")
    daemon.fleet.apply(daemon, {"hub_commit": second})
    git(clone, "checkout", "--", "__init__.py")
    daemon.fleet.apply(daemon, {"hub_commit": daemon.started_at})     # the hub's commit changed (to this runner's own)
    daemon.fleet.apply(daemon, {"hub_commit": second})                # and came back
    assert daemon.exit_code == daemon_.RESTART_CODE and git(clone, "rev-parse", "HEAD") == second


def test_a_refusal_after_a_wait_is_not_retried(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world)
    id = f"follow-{second}"
    daemon.fleet.waiting[id] = ("update", {"commit": second, "command_id": id})      # waiting for a safe point
    (clone / "__init__.py").write_text("changed")
    daemon.fleet.run_command(daemon, id, "update", daemon.fleet.waiting[id][1])      # the tick loop runs it again: refused
    assert [(i, o) for i, o, _ in results(daemon)] == [(id, "cannot update")] and id not in daemon.fleet.waiting
    git(clone, "checkout", "--", "__init__.py")
    daemon.fleet.apply(daemon, {"hub_commit": second})
    assert daemon.exit_code is None and git(clone, "rev-parse", "HEAD") == first and update_file(daemon) is None


def test_a_followed_restart_at_another_commit_is_not_followed_again(world):
    origin, clone, first = world.repos
    second = commit_file(origin, "a.txt", "a")
    daemon = following(world)
    store.folder(daemon.fleet.state).mkdir(parents=True, exist_ok=True)
    store.write(store.folder(daemon.fleet.state), "update.json", {"id": f"follow-{second}", "commit": second, "state": "waiting"})
    again = restarted(world, daemon)                          # the code runs at the checkout's HEAD: still the first commit
    assert results(again)[0][1] == "cannot update"
    again.fleet.apply(again, {"hub_commit": second})
    assert again.exit_code is None and update_file(again) is None
