"""A refusal for the rate met inside a paged read keeps the time it names, so that the account is made busy (ADR 0016 decision 7)."""
import json

import pytest

from vataga.adapters.github.issues_transport import Transport
from vataga.engine.adapters import forgejo, github
from vataga.engine.ports import IncompleteRead

NOW = 1000.0
REFUSED = (429, {"retry-after": "120"}, {"message": "slow down"})


def fetch(*answers):
    left = list(answers)

    def send(method, url, headers, body):
        status, head, rows = left.pop(0)
        return status, head, json.dumps(rows).encode()
    return send


def clocked(http):
    http.stats.clock = lambda: NOW
    return http


def github_host(*answers):
    return github.GitHubCodeHost("o/r", clocked(Transport(lambda: "t0ken", fetch(*answers))), "merge")


def refused_until(call):
    with pytest.raises(IncompleteRead) as raised:
        call()
    return raised.value.rate_limited_until


def test_a_refusal_on_a_later_page_of_a_list_keeps_its_time():
    first = (200, {"link": '<https://api.github.com/l?page=2>; rel="next"'}, [{"id": 1}])
    http = clocked(Transport(lambda: "t0ken", fetch(first, REFUSED)))
    assert refused_until(lambda: http.pages("/l", incomplete=IncompleteRead)) == NOW + 120


def test_a_refusal_on_a_github_threads_read_keeps_its_time():
    threads = (200, {}, {"data": {"repository": {"pullRequest": {"reviewThreads": {
        "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}}}})
    host = github_host(threads, REFUSED)
    assert refused_until(lambda: host.threads(21)) == NOW + 120


def test_a_refusal_on_a_forgejo_threads_read_keeps_its_time():
    http = clocked(forgejo.Transport(lambda: "t0ken", fetch(REFUSED), "https://forgejo.example/api/v1", 50))
    host = forgejo.ForgejoCodeHost("o/r", http, "merge")
    assert refused_until(lambda: host.threads(21)) == NOW + 120


def test_a_threads_read_that_failed_otherwise_names_no_time():
    host = github_host((500, {}, {"message": "boom"}), (500, {}, {}), (500, {}, {}), (500, {}, {}), (500, {}, {}))
    assert refused_until(lambda: host.threads(21)) is None
