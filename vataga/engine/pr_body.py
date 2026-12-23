"""The body of the engine's PR: the setting `pr_body` filled from the journal of the current head.

Fields: `{summary}` (the last worker result's `data.summary`; of a task worked step by step, the round's steps' and the last one's), `{checks}` (the checks result of the head: the command, its
exit and the last `pr_body_check_lines` lines of `data.tail`), `{review}` (the reviewer's verdict on the head, or on its change, and its
findings that do not block), `{check_notes}` (the flaky tests and the base failures of the checks of the head, `docs/adr/0012`; empty when
there are none), `{task_url}`, `{closing}` and `{title}`. A field with nothing to say reads `none`.
"""
import hashlib
import re

from .flow import tagged
from .rounds import last_ended

NONE = "none"
FIELDS = ("summary", "checks", "check_notes", "review", "task_url", "closing", "title")
PLACEHOLDER = re.compile(r"\{(" + "|".join(FIELDS) + r")\}")


def last(flow, entries, tag, head=None, change=None):
    """The latest entry of a node tagged `tag` (for `head` when it is given), or {}. `change` (ADR 0018): the review counts for the change of the task,
    which a clean merge of the target into its head leaves as it was, so the entry that recorded it is the one."""
    found = [e for e in tagged(flow, entries, tag) if (head is None or e.get("head") == head) and (change is None or (e.get("per") or {}).get("change") == change)]
    return found[-1] if found else {}


def _summary(entry):
    text = (entry.get("data") or {}).get("summary")
    return text.strip() if isinstance(text, str) else ""


def summary_of(flow, entries):
    """The summary of the last worker result; of a task worked step by step, those of the round's `step` results and of its last `done`, in order."""
    found = tagged(flow, entries[last_ended(entries) + 1:], "pr_summary")
    steps = [entry for entry in found if entry.get("result") == "step"]
    if not steps:
        return _summary(last(flow, entries, "pr_summary")) or NONE
    done = next((entry for entry in reversed(found) if entry.get("result") == "done"), None)
    said = [_summary(entry) for entry in found if entry in steps or entry is done]
    return "\n\n".join(text for text in said if text) or NONE


def checks_of(flow, entries, head, lines):
    entry = last(flow, entries, "pr_checks", head)
    if not entry:
        return NONE
    data = entry.get("data") or {}
    command = f"`{data['command']}`: " if data.get("command") else ""
    code = f" (exit {data['exit']})" if data.get("exit") is not None else ""
    text = f"{command}{entry.get('result')}{code}"
    tail = str(data.get("tail") or "").splitlines()[-lines:]
    return f"{text}\n```\n" + "\n".join(tail) + "\n```" if any(line.strip() for line in tail) else text


def notes_of(flow, entries, head):
    """The flaky tests and the base failures the checks of `head` found, one line each; "" when there are none."""
    tests = ((last(flow, entries, "pr_checks", head).get("data") or {}).get("tests") or {})
    lines = [f"- base failure `{test}`: it fails without the change of the task" for test in tests.get("base") or []]
    return "\n".join(lines + [f"- flaky `{test}`: it passed when run again" for test in tests.get("flaky") or []])


def review_of(flow, entries, head, change=None):
    entry = last(flow, entries, "pr_review", None if change is not None else head, change)
    if not entry:
        return NONE
    notes = []
    for item in (entry.get("data") or {}).get("findings") or []:
        if not isinstance(item, dict) or item.get("severity") == "must":
            continue
        where = f" ({item['file']}:{item['line']})" if item.get("file") and item.get("line") else ""
        notes.append(f"- {item.get('severity') or 'nit'}: {item.get('summary') or ''}{where}")
    return "\n".join([str(entry.get("result")), *notes])


def local_paths_out(text, folder, home):
    """`text` without local paths: the worktree `folder` becomes `.`, the `home` folder `~`, the longest first."""
    for path, mark in sorted(((str(folder or "").rstrip("/"), "."), (str(home or "").rstrip("/"), "~")), key=lambda p: -len(p[0])):
        if path:
            text = re.sub(re.escape(path) + r"(?![\w.-])", lambda _: mark, text)
    return text


def render(template, entries, head, task, closing, lines, folder, home, flow, change=None):
    """The PR body for `task` at `head` (`change`: the value of the fact `change` now, where the workflow reads it): no placeholder is left in it, no local path in the journal's text."""
    clean = lambda text: local_paths_out(text, folder, home)
    notes = notes_of(flow, entries, head)
    values = {"summary": clean(summary_of(flow, entries)), "checks": clean(checks_of(flow, entries, head, lines)),
              "check_notes": f"\n{notes}\n" if notes else "",
              "review": clean(review_of(flow, entries, head, change)),
              "task_url": task.url, "closing": closing or "", "title": task.title}
    return PLACEHOLDER.sub(lambda found: values[found.group(1)], template).rstrip() + "\n"


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()
