"""Whether the service failed or refused one thing: the `reason` of the adapters' errors, and the wait of a step that met a failure."""
import subprocess
from http.client import IncompleteRead

import pytest

from vataga.adapters.github import git_tools
from vataga.adapters.github.issues_transport import GitHubError, Transport
from vataga.engine import daemon
from vataga.engine.adapters.git import rejection
from vataga.engine.ports import PushUnknown


def answering(status, body=b"{}", headers=None):
    return lambda *args: (status, headers or {}, body)


def raising(error):
    def fetch(*args):
        raise error
    return fetch


def failure(fetch, method="PUT"):
    with pytest.raises(GitHubError) as raised:
        Transport(lambda: "t", fetch=fetch).send(method, "/x", {})
    return raised.value


@pytest.mark.parametrize("status, reason", [(500, "transient"), (503, "transient"), (408, "transient"), (429, "rate_limited"), (401, "login"),
                                            (403, "scope"), (404, "missing"), (405, "conflict"), (409, "conflict"), (422, "invalid"),
                                            (413, "unknown")])
def test_a_status_says_whether_the_service_failed(status, reason):
    error = failure(answering(status))
    assert error.reason == reason
    assert (daemon.transient_reason(error) is not None) == (reason in ("transient", "rate_limited", "login"))


@pytest.mark.parametrize("error", [ConnectionRefusedError(), TimeoutError(), IncompleteRead(b"")])
def test_no_answer_is_a_failure_of_the_service(error):
    assert failure(raising(error)).reason == "transient"


def test_what_the_transport_cannot_tell_is_a_failure_of_the_task():
    assert failure(raising(ValueError())).reason == "invalid"
    assert failure(answering(200, b"<html>"), "GET").reason == "unknown"
    assert GitHubError("the answer is incomplete").reason == "unknown"


@pytest.mark.parametrize("errors, reason", [([{"type": "FORBIDDEN"}], "unknown"), ([{"type": "RATE_LIMITED"}], "rate_limited"),
                                            ([{"message": "Something went wrong while executing your query."}], "transient")])
def test_a_graphql_answer_with_errors(errors, reason):
    import json
    with pytest.raises(GitHubError) as raised:
        Transport(lambda: "t", fetch=answering(200, json.dumps({"errors": errors}).encode())).graphql("q", {})
    assert raised.value.reason == reason


def failed_git(monkeypatch, stderr, command="push"):
    def run(args, **kwargs):
        raise subprocess.CalledProcessError(128, args, "", stderr)
    monkeypatch.setattr(git_tools.subprocess, "run", run)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        git_tools.git("/repo", command, "origin")
    return raised.value


@pytest.mark.parametrize("stderr, reason, write", [
    ("fatal: unable to access 'https://h/r/': Could not resolve host: h", "transient", "none"),
    ("fatal: unable to access 'https://h/r/': Failed to connect to h port 443 after 2 ms: Couldn't connect to server", "transient", "none"),
    ("ssh: connect to host h port 22: Connection timed out\nfatal: Could not read from remote repository.", "transient", "none"),
    ("error: RPC failed; curl 56 Recv failure: Connection reset by peer", "transient", "unknown"),
    ("error: RPC failed; HTTP 502 curl 22 The requested URL returned error: 502", "transient", "unknown"),
    ("fatal: unable to access 'https://h/r/': The requested URL returned error: 429", "rate_limited", "none"),
    ("remote: Internal Server Error\n ! [remote rejected] a -> a (Internal Server Error)", "transient", "unknown"),
    ("fatal: Authentication failed for 'https://h/r/'", "login", "none"),
    ("git@h: Permission denied (publickey).\nfatal: Could not read from remote repository.", "login", "none"),
])
def test_a_git_call_says_that_the_remote_failed(monkeypatch, stderr, reason, write):
    error = failed_git(monkeypatch, stderr)
    assert (error.reason, error.write) == (reason, write)
    assert daemon.transient_reason(error) == reason


@pytest.mark.parametrize("stderr", [
    "fatal: unable to access 'https://h/r/': The requested URL returned error: 403",
    "error: RPC failed; HTTP 413 curl 22\nfatal: the remote end hung up unexpectedly",
    "remote: error: GH006: Protected branch update failed\n ! [remote rejected] a -> a (protected branch hook declined)",
    "remote: test failed: Connection refused\n ! [remote rejected] a -> a (pre-receive hook declined)",
    "tests: Connection refused\nerror: failed to push some refs to 'h'",
    "fatal: not a git repository",
])
def test_what_git_cannot_tell_is_a_failure_of_the_task(monkeypatch, stderr):
    assert daemon.transient_reason(failed_git(monkeypatch, stderr)) is None


def test_a_read_that_is_cut_off_wrote_nothing(monkeypatch):
    assert failed_git(monkeypatch, "fatal: read error: Connection reset by peer", "ls-remote").write == "none"


def test_a_push_that_was_not_sent_is_not_unknown(monkeypatch):
    error = failed_git(monkeypatch, "fatal: unable to access 'u': Could not resolve host: h")
    with pytest.raises(PushUnknown) as raised:
        rejection("a", error)
    assert raised.value.write == "none" and daemon.transient_reason(raised.value) == "transient"


def test_a_push_cut_off_is_unknown_and_a_failure_of_the_service(monkeypatch):
    error = failed_git(monkeypatch, "remote: Internal Server Error\n ! [remote rejected] a -> a (Internal Server Error)")
    with pytest.raises(PushUnknown) as raised:
        rejection("a", error)
    assert daemon.transient_reason(raised.value) == "transient"


def test_the_wait_of_a_service_backs_off_and_names_the_source():
    error = GitHubError("down", 503, "transient")
    first, at = daemon.service_wait([], error, "push", "", now=1000, poll=10, reset=0)
    assert first == {"waiting": "push", "reason": "github does not answer", "transient": True} and at == 1010
    second, at = daemon.service_wait([first], error, "push", "t", now=1000, poll=10, reset=0)
    assert at == 1010       # another branch's waits are its own
    second, at = daemon.service_wait([first], error, "push", "", now=1000, poll=10, reset=0)
    assert at == 1020


def test_a_rate_limit_is_waited_for_until_its_time():
    entry, at = daemon.service_wait([], GitHubError("limit", 429, "rate_limited"), "push", "", now=1000, poll=10, reset=5000)
    assert at == 5000 and entry["reason"].startswith("source github busy until ")


def test_an_error_of_the_task_is_no_wait():
    assert daemon.service_wait([], GitHubError("no", 403, "scope"), "push", "", now=0, poll=10, reset=0) is None
