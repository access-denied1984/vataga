import tomllib
from pathlib import Path

import pytest


@pytest.mark.parametrize(('workflow', 'result', 'role'), [
    ('task', 'failed', 'worker'),
    ('task local', 'failed', 'worker'),
    ('task local', 'changed', 'worker'),
    ('pr comments', 'failed', 'fixer'),
    ('pr comments', 'changed', 'fixer'),
])
def test_checks_return_edges_count_the_returned_role(workflow, result, role):
    defaults = tomllib.loads(Path('vataga/shipped/defaults.toml').read_text())
    edge = defaults['workflows'][workflow]['edges'][f'checks: {result}']
    assert edge['to'] == role
    assert edge['limit_of'] == role


def _decide(workflow, entries):
    from vataga.engine import journal_facts  # noqa: F401  (registers the facts)
    from vataga.engine import settings
    from vataga.engine.interpret import decide
    from vataga.engine.ports import Facts, Task
    from tests.engine import test_run as base
    scheme = base.LOADED.scheme(base.REPOSITORY, workflow)
    facts = Facts(task=Task(1, "a task", "open", None), head="h1", base="master", pr=None, checks="none", closed=False)
    return decide(scheme, facts, entries, settings.SettingsLive(base.LOADED, base.REPOSITORY))


def _entry(step, result):
    return {"step": step, "result": result}


@pytest.mark.parametrize(('workflow', 'role', 'first', 'between'), [
    ('task local', 'worker', [_entry('take task', 'ok'), _entry('merge base', 'ok')], [_entry('reviewer', 'go')]),
    ('pr comments', 'fixer', [_entry('merge base', 'ok')], [_entry('reviewer', 'go'), _entry('checks gate', 'ok')]),
])
def test_changed_checks_stop_at_the_round_limit_of_the_returned_role(workflow, role, first, between):
    from vataga.engine.decisions import Ask, Step
    journal, rounds = list(first), None
    for round_ in range(1, 10):
        journal += [_entry(role, 'ok'), *between, _entry('checks', 'changed')]
        decision = _decide(workflow, journal)
        if not decision == [Step(role)]:
            rounds = round_
            break
    assert rounds == 3
    assert isinstance(decision[0], Ask) and decision[0].step == f'{role}: round limit'
