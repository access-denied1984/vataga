"""The transport spends every request from the account's budget where it sends it, and a refusal for the rate carries the time it names
(ADR 0016 decisions 3 and 7)."""
import json

import pytest

from vataga.adapters.github.issues_transport import GitHubError, Transport
from vataga.intake.domain.budget import RateLimited

API = "https://api.github.com"


class Server:
    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, method, url, headers, body):
        self.seen.append((method, url))
        status, head, rows = self.answers.pop(0) if self.answers else (200, {}, [])
        return status, head, json.dumps(rows).encode()


class Meter:
    def __init__(self, refuse_after=None):
        self.calls, self.told, self.refuse_after = [], [], refuse_after
        self.taken_back = []

    def __call__(self, method, reads):
        if self.refuse_after is not None and len(self.calls) >= self.refuse_after:
            raise RateLimited("github", 99.0)
        self.calls.append((method, reads))

    def seen(self, status, headers):
        self.told.append((status, headers))

    def unchanged(self, method, reads):
        self.taken_back.append((method, reads))


def transport(server, meter=None):
    found = Transport(lambda: "t0ken", server)
    found.meter = meter
    return found


def test_every_request_is_metered_before_it_is_sent_with_its_method_and_whether_it_reads():
    server, meter = Server((200, {}, []), (200, {}, {}), (200, {}, {"data": {}})), Meter()
    http = transport(server, meter)
    http.get("/a")
    http.send("PATCH", "/b", {"x": 1})
    http.graphql("query", {})
    assert meter.calls == [("GET", False), ("PATCH", False), ("POST", True)]


def test_each_page_of_a_list_is_metered():
    page = lambda n, more: (200, {"link": f'<{API}/l?page={n + 1}>; rel="next"'} if more else {}, [{"id": n}])
    server, meter = Server(page(1, True), page(2, True), page(3, False)), Meter()
    assert len(transport(server, meter).pages("/l")) == 3
    assert len(meter.calls) == 3


def test_a_refused_request_is_not_sent():
    server, meter = Server(), Meter(refuse_after=0)
    with pytest.raises(RateLimited):
        transport(server, meter).get("/a")
    assert server.seen == []


def test_a_list_cut_by_a_refusal_raises_the_refusal_and_not_a_partial_list():
    page = lambda n: (200, {"link": f'<{API}/l?page={n + 1}>; rel="next"'}, [{"id": n}])
    server, meter = Server(page(1), page(2)), Meter(refuse_after=1)
    with pytest.raises(RateLimited):
        transport(server, meter).pages("/l")


def test_the_meter_is_told_every_answer_with_its_headers():
    server, meter = Server((200, {"x-ratelimit-remaining": "9"}, [])), Meter()
    transport(server, meter).get("/a")
    assert meter.told == [(200, {"x-ratelimit-remaining": "9"})]


def test_no_meter_is_no_limit():
    server = Server()
    transport(server).get("/a")
    assert len(server.seen) == 1


def test_a_429_carries_the_time_retry_after_names():
    http = transport(Server((429, {"retry-after": "120"}, {"message": "slow down"})))
    http.stats.clock = lambda: 1000.0
    with pytest.raises(GitHubError) as raised:
        http.get("/a")
    assert raised.value.reason == "rate_limited" and raised.value.rate_limited_until == 1120.0


def test_a_403_at_the_limit_carries_the_reset():
    http = transport(Server((403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "5000"}, {"message": "API rate limit exceeded"})))
    http.stats.clock = lambda: 1000.0
    with pytest.raises(GitHubError) as raised:
        http.get("/a")
    assert raised.value.rate_limited_until == 5000.0


def test_a_failure_that_is_no_rate_limit_carries_no_time():
    with pytest.raises(GitHubError) as raised:
        transport(Server((404, {}, {"message": "no"}))).get("/a")
    assert raised.value.rate_limited_until is None


def test_a_write_the_source_refused_for_the_rate_wrote_nothing():
    with pytest.raises(GitHubError) as raised:
        transport(Server((429, {}, {"message": "slow"}))).send("PATCH", "/a", {})
    assert raised.value.write == "none" and raised.value.rate_limited_until is not None


@pytest.mark.parametrize("status, back", [(200, []), (404, [("PATCH", False)]), (429, [("PATCH", False)]), (502, [])])
def test_only_an_answer_that_proves_nothing_was_written_is_taken_back(status, back):
    meter = Meter()
    try:
        transport(Server((status, {}, {})), meter).send("PATCH", "/a", {})
    except GitHubError:
        pass
    assert meter.taken_back == back


def test_a_request_with_no_answer_is_not_taken_back():
    def lost(*args):
        raise TimeoutError

    meter = Meter()
    with pytest.raises(GitHubError):
        transport(lost, meter).send("PATCH", "/a", {})
    assert meter.taken_back == []


@pytest.mark.parametrize("headers, errors", [({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "5000"}, [{"message": "limit"}]),
                                             ({"x-ratelimit-reset": "5000", "x-ratelimit-remaining": "0"}, [{"type": "RATE_LIMITED"}])])
def test_a_rate_limit_graphql_answers_inside_a_200_carries_the_time(headers, errors):
    http = transport(Server((200, headers, {"errors": errors})))
    http.stats.clock = lambda: 1000.0
    with pytest.raises(GitHubError) as raised:
        http.graphql("query", {})
    assert raised.value.reason == "rate_limited" and raised.value.rate_limited_until == 5000.0


def test_a_graphql_error_that_is_no_rate_limit_carries_no_time():
    with pytest.raises(GitHubError) as raised:
        transport(Server((200, {"x-ratelimit-remaining": "9"}, {"errors": [{"type": "NOT_FOUND"}]}))).graphql("query", {})
    assert raised.value.reason == "transient" and raised.value.rate_limited_until is None
