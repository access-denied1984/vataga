"""A plugin that is refused for the rate says `rate_limited` with the time it may ask again: the bridge raises its port's error carrying
`rate_limited_until` (ADR 0016 decision 7). No program runs: the line the process answered is parsed by `Process._request`'s error branch."""
import json
import threading
from types import SimpleNamespace

import pytest

from vataga.engine import bridge
from vataga.engine.ports import StaleHead
from vataga.ports.tracker import TrackerError


def process():
    found = bridge.Process.__new__(bridge.Process)
    found.name, found.hidden = "tracko", set()
    return found


def test_rate_limited_is_a_kind_of_the_protocol():
    assert "rate_limited" in bridge.KINDS


def test_the_tracker_raises_its_error_with_the_time_the_adapter_named():
    raised = process().error("tracker", bridge.AdapterError("slow down", "rate_limited", "tracko", until=500.0))
    assert isinstance(raised, TrackerError) and raised.kind == "rate_limited" and raised.rate_limited_until == 500.0


def test_the_host_raises_its_error_with_the_time_too():
    raised = process().error("host", bridge.AdapterError("slow down", "rate_limited", "tracko", until=500.0))
    assert isinstance(raised, bridge.HostError) and raised.rate_limited_until == 500.0


def test_an_adapter_that_names_no_time_is_busy_a_minute(monkeypatch):
    monkeypatch.setattr(bridge.time, "time", lambda: 1000.0)
    assert process().error("tracker", bridge.AdapterError("slow", "rate_limited", "tracko")).rate_limited_until == 1060.0


def test_another_kind_carries_no_time():
    assert not hasattr(process().error("tracker", bridge.AdapterError("x", "transient", "tracko")), "rate_limited_until")


def test_the_error_line_of_the_process_is_parsed_with_its_until():
    line = {"id": 1, "error": {"message": "429", "data": {"kind": "rate_limited", "until": 777.5}}}
    error = bridge.adapter_error("tracker.queue", line["error"], "tracko")
    assert (error.kind, error.until) == ("rate_limited", 777.5)


@pytest.mark.parametrize("until", ["soon", None, True, -1])
def test_an_until_that_is_no_time_is_left_out(until):
    error = bridge.adapter_error("tracker.queue", {"message": "429", "data": {"kind": "rate_limited", "until": until}}, "tracko")
    assert error.until is None
