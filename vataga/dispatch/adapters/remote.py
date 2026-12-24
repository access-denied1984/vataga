"""A runner's connection to its hub's leases: `POST /api/hub/take`, `renew` and `done`, with the machine's token."""
import http.client
import json
import urllib.error
import urllib.request

from vataga.dispatch.domain.lease import call_timeout
from vataga.engine import settings


class Unreachable(Exception):
    """The hub gave no answer that can be read."""


def client(current, machine_file):
    """`(what, body) -> (status, answer)`; `current()` gives the settings the machine has now (`hub.url` moves with the hub's term).
    The core's turn waits for each call and renews nothing meanwhile, so a call is cut off well within a lease."""
    granted = []        # the `ttl` of the leases the hub last answered with
    def post(what: str, body: dict) -> tuple[int, dict]:
        loaded = current()
        try:
            token = settings.path_of(loaded, "hub.token_file", machine_file).read_text(encoding="utf-8").strip()
            request = urllib.request.Request(f"{loaded.value('hub.url').rstrip('/')}/api/hub/{what}", data=json.dumps(body).encode("utf-8"),
                                             method="POST", headers={"Authorization": f"Machine {token}", "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=call_timeout(loaded.value("hub.request_timeout"), [loaded.value("lease.ttl"), *granted])) as reply:
                status, content = reply.status, reply.read()
        except urllib.error.HTTPError as error:
            status, content = error.code, error.read()
        except (OSError, http.client.HTTPException) as error:
            raise Unreachable(f"{type(error).__name__}") from None
        try:
            answer = json.loads(content.decode("utf-8"))
        except ValueError:
            raise Unreachable(f"HTTP {status} without an answer") from None
        if status not in (200, 409) or not isinstance(answer, dict):
            raise Unreachable(f"HTTP {status}")
        if rows := [*(answer.get("leases") or []), *(answer.get("renewed") or [])]:
            granted[:] = [min(row["ttl"] for row in rows)]
        return status, answer
    return post
