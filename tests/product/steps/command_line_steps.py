"""Steps of `product/inbox/command-line.feature`: the owner's commands run through `vataga.cli.main`, over the fake world of the scene.

The engine the command connects to is the scene's; the daemon "runs" when the test holds its lock and answers the local API from the scene's context.
"""
import pytest
from pytest_bdd import given, parsers, then, when

from vataga import cli
from vataga.dispatch.adapters import serve
from vataga.engine import api, application, daemon, run as engine_run
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal


def prepared(scene, monkeypatch):
    """What a command needs of the machine: the settings of the scene, its state where the command looks, the scene's engine to connect to."""
    ctx = ctx_of(scene)
    xdg = scene.tmp / "xdg"
    xdg.mkdir(exist_ok=True)
    if not (xdg / "vataga").exists():
        (xdg / "vataga").symlink_to(ctx.folder / "state", target_is_directory=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg))
    monkeypatch.setattr(engine_run, "connect", lambda loaded, repository: ctx.engine)
    return ctx


def command(scene, monkeypatch, capsys, *words):
    ctx = prepared(scene, monkeypatch)
    scene.code = cli.main(["--config", str(ctx.folder / "machine.toml"), "engine", *words])
    captured = capsys.readouterr()
    scene.output, scene.errors = captured.out, captured.err


@given("the daemon runs")
def _daemon_runs(scene, monkeypatch, request):
    ctx = prepared(scene, monkeypatch)
    lock = serve.serving(ctx.engine.state)
    lock.__enter__()
    request.addfinalizer(lambda: lock.__exit__(None, None, None))

    def local(loaded, path, body=None, method=None):
        assert path == "/api/inbox" and body is None, path
        return application.list_inbox(ctx)
    monkeypatch.setattr(api, "ask_local", local)


@when("the owner reads the inbox on the command line")
def _reads(scene, monkeypatch, capsys):
    command(scene, monkeypatch, capsys, "inbox")
    assert scene.code == 0, scene.errors


def lines_of_task_1(scene):
    lines = scene.output.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{REFERENCE}  "))
    return [line for line in lines[start + 1:start + 1 + next((i for i, l in enumerate(lines[start + 1:]) if not l.startswith(" ")), len(lines))]]


@then(parsers.parse('the lines of task 1 show the question "{text}"'))
def _shows(scene, text):
    assert f"  asks: {text}" in lines_of_task_1(scene), scene.output


@then(parsers.parse('they list the options of the role "{first}" and "{second}"'))
def _role_options(scene, first, second):
    line = next(l for l in lines_of_task_1(scene) if l.startswith("  options of the role: "))
    assert [o.removesuffix(" (recommended)") for o in line.removeprefix("  options of the role: ").split(", ")] == [first, second], line


@then(parsers.parse('they mark "{option}" as recommended'))
def _marked(scene, option):
    assert any(l.startswith("  options of the role: ") and f"{option} (recommended)" in l for l in lines_of_task_1(scene)), scene.output


@then(parsers.parse('they list the options of the engine "{first}" and "{second}"'))
def _engine_options(scene, first, second):
    assert f"  options of the engine: {first}, {second}" in lines_of_task_1(scene), scene.output


@when(parsers.parse('the owner answers task 1 on the command line with "{option}"'))
def _answers(scene, monkeypatch, capsys, option):
    command(scene, monkeypatch, capsys, "answer", REFERENCE, option)


@when(parsers.parse('the owner answers task 1 on the command line with the words "{words}"'))
def _answers_words(scene, monkeypatch, capsys, words):
    command(scene, monkeypatch, capsys, "answer", REFERENCE, "--words", words)
    assert scene.code == 0, scene.errors


@then(parsers.parse("the journal of task 1 ends with the owner's words \"{words}\""))
def _words_journalled(scene, words):
    owner = [e for e in journal(scene.ctx, 1).read() if e.get("source") == "owner"]       # the step after an offline answer ends the journal
    assert owner[-1]["data"] == {"text": words}


@then(parsers.re(r'the command line refuses it with the exit code (?P<code>\d+) and names (?P<names>.+)'))
def _refused(scene, code, names):
    assert scene.code == int(code), scene.output
    for name in names.replace(" and ", ", ").split(", "):
        assert name in scene.errors, scene.errors


@then(parsers.parse('the inbox still holds the question "{text}" of task 1'))
def _still_holds(scene, text):
    held = [(item["ref"], item["question"]["text"]) for item in application.list_inbox(scene.ctx) if item["question"]]
    assert held == [(f"{getattr(scene.ctx, 'repository', REFERENCE.partition('#')[0])}#1", text)], held
