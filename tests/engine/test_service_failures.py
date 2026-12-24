"""Whether the service failed or refused one thing: the `reason` of the adapters' errors, and the wait of a step that met a failure."""
import subprocess
from http.client import IncompleteRead
from types import SimpleNamespace

import pytest

from vataga.adapters.github import git_tools
from vataga.adapters.github.issues_transport import GitHubError, Transport
from vataga.engine import daemon, run
from vataga.engine.adapters.git import GitAdapter, rejection
from vataga.engine.ports import PushUnknown


def answering(status, body=b"{}", headers=None):
    return lambda *args: (status, headers or {}, body)


def raising(error):
    def fetch(*args):
        raise error
    return fetch


def reason_of(error):
    """The reason of the failure of a service that `error` is, else None."""
    found = run.service_error(error)
    return None if found is None else found.reason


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
    assert (reason_of(error) is not None) == (reason in ("transient", "rate_limited", "login"))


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
    ("fatal: unable to access 'https://h/r/': SSL connection timeout", "transient", "none"),
    ("fatal: unable to access 'https://h/r/': Resolving timed out after 5000 milliseconds", "transient", "none"),
    ("fatal: unable to access 'https://h/r/': Could not resolve proxy: p", "transient", "none"),
    ("Connection timed out during banner exchange\nConnection to 192.0.2.1 port 22 timed out\nfatal: Could not read from remote repository.", "transient", "none"),
    ("fatal: unable to access 'https://h/r/': Empty reply from server", "transient", "unknown"),
    ("fatal: unable to access 'https://h/r/': Operation too slow. Less than 1000 bytes/sec transferred the last 60 seconds", "transient", "unknown"),
    ("error: RPC failed; curl 92 HTTP/2 stream 0 was not closed cleanly: CANCEL (err 8)", "transient", "unknown"),
    ("error: RPC failed; curl 18 transfer closed with outstanding read data remaining", "transient", "unknown"),
    ("error: RPC failed; curl 56 OpenSSL SSL_read: error:0A000126:SSL routines::unexpected eof while reading", "transient", "unknown"),
    ("error: RPC failed; curl 55 Send failure: Broken pipe", "transient", "unknown"),
    ("Timeout, server h not responding.\nfatal: Could not read from remote repository.", "transient", "unknown"),
    ("client_loop: send disconnect: Broken pipe\nfatal: Could not read from remote repository.", "transient", "unknown"),
    ("Connection to h closed by remote host.\nfatal: the remote end hung up unexpectedly", "transient", "unknown"),
])
def test_a_git_call_says_that_the_remote_failed(monkeypatch, stderr, reason, write):
    error = failed_git(monkeypatch, stderr)
    assert (error.reason, error.write) == (reason, write)
    assert reason_of(error) == reason


@pytest.mark.parametrize("stderr", [
    "fatal: unable to access 'https://h/r/': The requested URL returned error: 403",
    "error: RPC failed; HTTP 413 curl 22\nfatal: the remote end hung up unexpectedly",
    "remote: error: GH006: Protected branch update failed\n ! [remote rejected] a -> a (protected branch hook declined)",
    "remote: test failed: Connection refused\n ! [remote rejected] a -> a (pre-receive hook declined)",
    "tests: Connection refused\nerror: failed to push some refs to 'h'",
    "fatal: not a git repository",
])
def test_what_git_cannot_tell_is_a_failure_of_the_task(monkeypatch, stderr):
    assert reason_of(failed_git(monkeypatch, stderr)) is None


def test_a_read_that_is_cut_off_wrote_nothing(monkeypatch):
    assert failed_git(monkeypatch, "fatal: read error: Connection reset by peer", "ls-remote").write == "none"


def test_a_push_that_was_not_sent_is_not_unknown(monkeypatch):
    error = failed_git(monkeypatch, "fatal: unable to access 'u': Could not resolve host: h")
    with pytest.raises(PushUnknown) as raised:
        rejection("a", error)
    assert raised.value.write == "none" and reason_of(raised.value) == "transient"


def test_a_push_cut_off_is_unknown_and_a_failure_of_the_service(monkeypatch):
    error = failed_git(monkeypatch, "remote: Internal Server Error\n ! [remote rejected] a -> a (Internal Server Error)")
    with pytest.raises(PushUnknown) as raised:
        rejection("a", error)
    assert reason_of(raised.value) == "transient"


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


@pytest.mark.parametrize("source", ["git", "forgejo"])
def test_the_reset_of_github_is_no_time_for_another_service(source):
    error = GitHubError("limit", 429, "rate_limited")
    error.source = source
    entry, at = daemon.service_wait([], error, "push", "", now=1000, poll=10, reset=5000)
    assert (at, entry["reason"]) == (1010, f"{source} does not answer")


def test_a_failed_read_after_a_rejected_push_is_a_failure_of_the_service(monkeypatch):
    def run_git(args, **kwargs):
        return subprocess.CompletedProcess(args, 128, "", "fatal: unable to access 'u': Could not resolve host: h")
    monkeypatch.setattr(git_tools.subprocess, "run", run_git)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        GitAdapter._rejected(SimpleNamespace(remote="origin"), "/repo", "a", "abc", "! [rejected] a -> a (stale info)")
    assert (reason_of(raised.value), raised.value.write) == ("transient", "none")


def test_an_error_of_the_task_is_no_wait():
    assert daemon.service_wait([], GitHubError("no", 403, "scope"), "push", "", now=0, poll=10, reset=0) is None


@pytest.mark.parametrize("error, raised", [(GitHubError("down", 502, "transient"), True), (GitHubError("no", 403, "scope"), False)])
def test_what_failed_is_not_read_while_the_host_is_down(error, raised):
    def failed_checks(head):
        raise error
    ctx = SimpleNamespace(host=SimpleNamespace(failed_checks=failed_checks))
    if raised:
        with pytest.raises(GitHubError):
            run.host_failures(ctx, "abc")
    else:
        assert "what failed was not read" in run.host_failures(ctx, "abc")["reason"]
