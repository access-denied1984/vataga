"""Which failed reads of a task's facts are failures of the task (ADR 0021, decision 8)."""
import pytest

from vataga.dispatch.application import failures


@pytest.mark.parametrize("transient, limited_until, refused_token, counted", [
    (None, None, None, True), ("transient", None, None, False), ("rate_limited", None, None, False),
    (None, 100.0, None, False), (None, None, "the token is refused", False)])
def test_a_failure_of_a_service_is_no_failure_of_the_task(transient, limited_until, refused_token, counted):
    assert failures.counts_unread(transient, limited_until, refused_token) is counted
