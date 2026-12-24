"""The forbidden words in the commit messages of a run (vataga/engine/guard.py), through the engine's steps."""
from vataga import shipped
from vataga.engine import guard, run, settings
from tests.engine import test_run as base

PLACE = "the message of commit 1 to push, newest first"


def test_a_commit_message_that_holds_a_word_goes_back_to_the_worker(tmp_path, monkeypatch):
    listed = tmp_path / "deny_terms.txt"
    listed.write_text("quuxbert\n")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(listed))
    machine = base.no_skills_machine()
    with open(machine.parent / "engine.toml", "a") as engine_settings:
        engine_settings.write(f'[repositories.{base.REPOSITORY}]\npublic = true\n')
    world, agent, engine = base.build(tmp_path, {"worker": [("done", {}), ("done", {})]})
    engine.loaded = settings.load(None, machine_file=machine, shipped=shipped.DIR)
    messages = ["fix the Quuxbert case"]
    engine.git.outgoing = lambda folder, remote: [world.branch, *messages]
    guard.protect(engine)

    base.drive(engine, 4)                                   # take, branch, the replaced PR, the worker starts
    assert base.label(base.engine_step(engine)) == ("worker", "forbidden word")
    given = base.journal(tmp_path).read()[-1]
    assert given["data"]["places"] == [{"place": PLACE, "term": 0}]
    assert "quuxbert" not in str(base.journal(tmp_path).read()).lower() and world.remote.get(world.branch) is None

    assert base.label(base.engine_step(engine)) == ("worker", "started")
    assert PLACE in agent.started[-1]["prompt"] and '"quuxbert"' in agent.started[-1]["prompt"]
    messages[:] = ["fix the case"]                          # the commit is written anew
    assert base.label(base.engine_step(engine)) == ("worker", "done")
