"""The application layer: what the engine can be asked to do, as plain functions over a context, the daemon's `server` object the
API handlers receive. Each calls what its handler calls and returns the same JSON; where the handler answers an error status, it raises:
`api.UnknownRepository` (404), `ValueError` (400), `inbox.AnswerError` or its `inbox.BadOption` (409).
"""
import json

from . import api, api_json, inbox, journal, run
from .fleet import relay
from .decisions import Wait


def list_tasks(ctx) -> list[dict]:
    """`GET /api/tasks`: the Now and Done rows."""
    return [api_json.task(row) for row in api.listed_rows(ctx)]


def show_queue(ctx) -> dict:
    """`GET /api/queue`."""
    return api.get_queue(ctx, {}, {}, b"")[1]


def list_inbox(ctx) -> list[dict]:
    """`GET /api/inbox`."""
    return api.get_inbox(ctx, {}, {}, b"")[1]


def _asked_engine(ctx, qid):
    inbox.refuse_remote(qid)
    repository = inbox.parse_qid(qid)[0]       # not `api.locate`: journal 0 (notices) is no reference
    engine = ctx.daemon.engines().get(repository)
    if engine is None and inbox.parse_qid(qid)[1] == journal.NOTICES:       # the notice of a repository that does not load
        engine = ctx.daemon.answering(repository)
    if engine is None:
        raise api.UnknownRepository(f"unknown repository {repository!r}")
    return engine


def _answer(ctx, qid, args):
    """As `post_answer`: a question of another machine is relayed to it (`{queued, command}` while it is offline)."""
    if relayed := relay.answer(ctx.daemon, qid, args):
        status, found = relayed
        if status == 409 and "options" in found:
            raise inbox.BadOption(found["error"], found["options"])
        return _raised(status, found)
    return {"ok": True, **inbox.apply_answer(_asked_engine(ctx, qid), qid, args)}


def _raised(status, found):
    """The body of a handler's answer; its error status raised."""
    if status in (400, 404, 409):
        raise {400: ValueError, 404: api.UnknownRepository, 409: inbox.AnswerError}[status](found["error"])
    return found


def answer_option(ctx, qid: str, option: str, text: str | None) -> dict:
    """`POST /api/answer {qid, option, text?}`: an option of the engine's question."""
    return _answer(ctx, qid, {"option": option, "text": text})


def answer_choice(ctx, qid: str, choice: str | None, text: str | None) -> dict:
    """`POST /api/answer {qid, choice}`: an option of a role's own question, or the owner's text."""
    return _answer(ctx, qid, {"choice": choice, "text": text})


def _task_action(ctx, handler, ref: str, **given) -> dict:
    """The handler's own answer: a task another machine holds is relayed to it (`{command, state: sent}` when it has not answered)."""
    status, found = handler(ctx, {}, {}, json.dumps({"ref": ref, **given}).encode())
    return _raised(status, found)


def stop_task(ctx, ref: str) -> dict:
    """`POST /api/task/stop`."""
    return _task_action(ctx, api.post_stop, ref)


def restart_task(ctx, ref: str, keep_branch: bool = False) -> dict:
    """`POST /api/task/restart`."""
    return _task_action(ctx, api.post_restart, ref, **({"keep_branch": True} if keep_branch else {}))


def report(ctx, week: str | None = None, since: str | None = None, until: str | None = None) -> dict:
    """`GET /api/report`: ISO week `week` (default: this one), or `[since, until)` in `YYYY-MM-DD`."""
    status, found = api.get_report(ctx, {"week": week, "from": since, "to": until}, {}, b"")
    if status != 200:
        raise ValueError(found["error"])
    return found


def task_history(ctx, ref: str) -> dict:
    """`GET /api/task`."""
    status, found = api.get_task(ctx, {"ref": ref}, {}, b"")
    if status != 200:
        raise (api.UnknownRepository if status == 404 else ValueError)(found["error"])
    return found


def step_task(ctx, ref: str) -> dict:
    """One decision and step of the task, as `vataga engine step` does: `{"entries": [...]}`, the entries the journal gained during
    the call (an owner's answer recorded meanwhile is among them); none when another step of the task is running."""
    engine, found = api.locate(ctx, ref)
    journal = inbox.journal_of(engine, found)
    before = len(journal.read())
    if run.step(engine, found).decision == Wait("busy"):       # what the journal gained is the other step's
        return {"entries": []}
    return {"entries": journal.read()[before:]}
