"""The git calls of the engine's code host, and whether a failed one says the remote failed (`reason`, as `GitHubError` says it)."""
import re
import subprocess

# what GitHub writes when it does not take a push for what its commits hold (a secret, a file too large), not for where it goes
CONTENT_REFUSALS = ("Push cannot contain secrets", "error: GH001:")
# only what git and ssh say themselves: what a hook or a server prints may quote any of the phrases below
OWN_LINES = re.compile(r"^(fatal:|error: RPC failed|ssh:|kex_exchange_identification:|client_loop:|Connection (closed|reset) by |Connection timed out during banner|"
                       r"Connection to \S+ port \d+ timed out|Connection to \S+ closed by remote host|Timeout, server \S+ not responding|\S+: Permission denied \(publickey)")
RULES = ("protected branch", "GH006", "hook declined")      # the remote's own rule refused the one push
NOT_SENT = ("Could not resolve host", "Failed to connect to", "Couldn't connect to server", "Connection refused", "ssh: connect to host",
            "Network is unreachable", "No route to host", "Could not resolve proxy", "Resolving timed out", "SSL connection timeout",
            "timed out during banner exchange")
CUT_OFF = ("Connection timed out", "Operation timed out", "Connection reset by", "Connection closed by", "closed by remote host",
           "SSL_ERROR_SYSCALL",
           "TLS connection was non-properly terminated", "unexpected eof while reading", "Empty reply from server", "Operation too slow",
           "was not closed cleanly", "transfer closed with", "Broken pipe", "not responding")
LOGIN = ("Authentication failed", "Permission denied (publickey", "could not read Username")
READS = ("ls-remote", "fetch")


class GitError(subprocess.CalledProcessError):
    """A git call the remote service failed: `reason` is `transient`, `rate_limited` or `login`, `write` whether it may have written."""

    source = "git"

    def __init__(self, error, reason, write):
        super().__init__(error.returncode, error.cmd, error.stdout, error.stderr)
        self.reason, self.write = reason, write


def failure_of(stderr):
    """`(reason, sent)` when `stderr` says the service failed, else None: what cannot be told is a failure of the task."""
    if any(rule in stderr for rule in RULES):
        return None
    if "remote: Internal Server Error" in stderr:
        return "transient", True
    own = "\n".join(line for line in stderr.splitlines() if OWN_LINES.match(line))
    if "rate limit" in own.lower():
        return "rate_limited", False
    if status := re.search(r"(?:returned error:|RPC failed; HTTP) (\d{3})", own):
        code = int(status[1])
        if code >= 500:
            return "transient", True
        reason = {401: "login", 408: "transient", 429: "rate_limited"}.get(code)
        return (reason, False) if reason else None
    for phrases, reason, sent in ((LOGIN, "login", False), (NOT_SENT, "transient", False), (CUT_OFF, "transient", True)):
        if any(phrase in own for phrase in phrases):
            return reason, sent
    return None


def classified(error, command):
    """`error` (of `git <command>`) as a `GitError` when its stderr says the service failed, else as it is."""
    if (found := failure_of(error.stderr or "")) is None:
        return error
    reason, sent = found
    return GitError(error, reason, "unknown" if sent and command not in READS else "none")


def git(cwd, *args):
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()
    except subprocess.CalledProcessError as error:
        raise classified(error, args[0]) from None
