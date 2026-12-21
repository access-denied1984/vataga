"""The coverage collector of `tools/test-affected` (tools/coverage/python) gives every child process its variables and its folder
first in PYTHONPATH, to measure the child too. A test that reads the environment a child was started with reads it without them:
what the code under test gave, whether the suite runs under the tool or not."""
import os
import sys


def as_given(env):
    """`env` (a child's environment as the test saw it) without what the coverage collector added to it."""
    collector = sys.modules.get("test_affected_coverage")
    if collector is None:
        return env
    env = {key: value for key, value in env.items() if not key.startswith("TEST_AFFECTED_COVERAGE")}
    if "PYTHONPATH" in env:
        here = os.path.realpath(collector.HERE)
        env["PYTHONPATH"] = os.pathsep.join(part for part in env["PYTHONPATH"].split(os.pathsep) if os.path.realpath(part) != here)
    return env
