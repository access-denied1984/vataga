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
