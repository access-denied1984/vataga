"""GitHub's HTTP transport for the issue tracker client: authenticated reads, Link pagination and the error classes.

`fetch(method, url, headers, body) -> (status, headers, bytes)` is the one call that touches the network (tests give
their own); the default goes through `urllib`. A list read is complete or it fails: a page that repeats, a `next`
link to another host or more pages than `MAX_PAGES` raise instead of returning what was read so far.
"""
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, deque

from ...intake.domain.budget import until_of
from ...ports.tracker import TrackerError

API = "https://api.github.com"
MAX_PAGES = 500
TIMEOUT_SECONDS = 30
CACHE_ENTRIES = 2000        # `daemon.http_cache_entries`
HOUR = 3600
REASONS = ("missing", "scope", "invalid", "rate_limited", "transient", "login", "unsupported", "conflict", "unknown")
SERVICE_REASONS = ("rate_limited", "transient", "login")      # the service failed; any other reason is about the one thing asked


class GitHubError(TrackerError):
    """A provider failure with its class (`reason`, one of `REASONS`) and whether it may have written (`write`). A refusal for the rate
    (`rate_limited`) carries `rate_limited_until`, the time the source takes requests again (epoch seconds): never slept on.
    `source` names the service in the wait of a step. A failure nobody can tell is `unknown`: it is the task's."""

    source = "github"

    def __init__(self, message, status=None, reason="unknown", write="none", rate_limited_until=None):
        super().__init__(message, status)
        assert reason in REASONS, reason
        self.reason, self.write, self.rate_limited_until = reason, write, rate_limited_until


def urlopen_fetch(method, url, headers, body):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


def message_of(raw):
    try:
        text = json.loads(raw).get("message")
    except (ValueError, AttributeError):
        return ""
    return text if isinstance(text, str) else ""


def classify(status, headers, detail):
    """The reason class of an HTTP failure; 404 is `missing` here and is turned into `scope` by the caller that
    has not confirmed repository access."""
    if status == 429 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers
                                            or "rate limit" in detail.lower())):
        return "rate_limited"
    if status == 401:
        return "login"
    if status == 403:
        return "scope"
    if status in (404, 410):
        return "missing"
    if status in (405, 409):        # 405: a merge the repository does not allow
        return "conflict"
    if status in (400, 422):
        return "invalid"
    if status == 408 or status >= 500:
        return "transient"
    return "unknown"


def unsure(method, reads=False):
    """The effect of a write that got no usable answer: unknown (a read, a GET or a GraphQL query, changes nothing)."""
    return "none" if reads or method == "GET" else "unknown"


class Stats:
    """What the transports asked, shared by every transport of one token: the outcome of each request of the last hour (`200`,
    `304`, `error`) and the last `X-RateLimit-Remaining` with the time GitHub resets it (`X-RateLimit-Reset`, epoch seconds)."""

    def __init__(self, clock=time.time):
        self.clock, self.lock = clock, threading.Lock()
        self.events, self.remaining, self.reset = deque(), None, 0

    def record(self, outcome, headers=None):
        headers = headers or {}
        with self.lock:
            self.events.append((self.clock(), outcome))
            for key, attribute in (("x-ratelimit-remaining", "remaining"), ("x-ratelimit-reset", "reset")):
                try:
                    setattr(self, attribute, int(headers[key]))
                except (KeyError, ValueError):
                    pass

    def counts(self):
        """`{outcome: how many}` of the last hour."""
        with self.lock:
            self.trim()
            found = {}
            for _, outcome in self.events:
                found[outcome] = found.get(outcome, 0) + 1
            return found

    def trim(self):
        while self.events and self.events[0][0] <= self.clock() - HOUR:
            self.events.popleft()

    def report(self):
        counts = self.counts()
        return {"requests_last_hour": sum(counts.values()), "not_modified_last_hour": counts.get("304", 0), "remaining": self.remaining}

    def paused_until(self, reserve):
        """The reset time (epoch seconds) while `remaining` is under `reserve` and the reset is still to come, else None."""
        with self.lock:
            if self.remaining is not None and self.remaining < reserve and self.reset > self.clock():
                return self.reset
        return None


def graphql_reason(errors):
    """The reason of a GraphQL answer with errors: `transient` when GitHub says it failed itself, else nobody can tell."""
    failed = errors and all(isinstance(error, dict) and str(error.get("message", "")).startswith("Something went wrong") for error in errors)
    return "transient" if failed else "unknown"


class Transport:
    page_key = "per_page"       # the query key that sets the size of a page (a Forgejo transport says `limit`)
    source = GitHubError.source

    def __init__(self, token, fetch=None, api=API, size=100, cache_entries=CACHE_ENTRIES, stats=None):
        self.token, self.fetch, self.api, self.size = token, fetch or urlopen_fetch, api.rstrip("/"), size
        self.cache_entries, self.stats = cache_entries, stats or Stats()
        self.cache, self.cache_lock = OrderedDict(), threading.Lock()       # url -> (etag, body, headers): the last answer of each GET
        self.meter = None       # `meter(method, reads)` is called before each request and may raise `RateLimited`; `meter.seen(status, headers)` after it, `meter.unchanged(method, reads)` on a 4xx

    def redact(self, text):
        token = self.token()
        return text.replace(token, "<token>") if token else text

    def request_headers(self):
        return {"Authorization": f"Bearer {self.token()}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "vataga"}

    def failure(self, text, status=None, reason="unknown", write="none", until=None):
        error = GitHubError(self.redact(text), status, reason, write, until)
        error.source = self.source
        return error

    def send(self, method, path, body=None, query=None, reads=False):
        url = path if path.startswith("https://") else self.api + path
        if query:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(query)
        if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(self.api).netloc:
            raise self.failure(f"{method} {path}: a link to another host is refused", reason="invalid")
        headers = self.request_headers()
        data = None if body is None else json.dumps(body).encode()
        cached = self.cached(url) if method == "GET" else None
        if cached:
            headers["If-None-Match"] = cached[0]
        if self.meter is not None:
            self.meter(method, reads)       # a request the budget has no room for is not sent: `RateLimited`
        try:
            status, reply, raw = self.fetch(method, url, headers, data)
        except (OSError, ValueError, http.client.HTTPException) as error:
            self.stats.record("error")
            raise self.failure(f"{method} {path}: the server is not reachable ({type(error).__name__})",
                               reason="invalid" if isinstance(error, ValueError) and not isinstance(error, OSError) else "transient",
                               write=unsure(method, reads)) from None
        if self.meter is not None and getattr(self.meter, "seen", None) is not None:
            self.meter.seen(status, reply)
        if status == 304 and cached:
            self.stats.record("304", reply)
            return (json.loads(cached[1]) if cached[1] else None), {**cached[2], **reply}      # a 304 may leave out the `Link` of the page
        self.stats.record("200" if 200 <= status < 300 else "error", reply)
        if not 200 <= status < 300:
            detail = message_of(raw)
            reason = classify(status, reply, detail)
            if status < 500 and self.meter is not None and getattr(self.meter, "unchanged", None) is not None:
                self.meter.unchanged(method, reads)
            raise self.failure(f"{method} {path}: HTTP {status}{': ' + detail if detail else ''}", status, reason,
                               unsure(method, reads) if status >= 500 else "none",
                               until_of(status, reply, self.stats.clock()) if reason == "rate_limited" else None)
        try:
            found = (json.loads(raw) if raw else None), reply
        except ValueError:
            raise self.failure(f"{method} {path}: the answer is not JSON", write=unsure(method, reads)) from None
        if method == "GET" and reply.get("etag"):
            self.keep(url, reply["etag"], raw, reply)
        return found

    def cached(self, url):
        with self.cache_lock:
            if url in self.cache:
                self.cache.move_to_end(url)
            return self.cache.get(url)

    def keep(self, url, etag, raw, headers):
        with self.cache_lock:
            self.cache[url] = (etag, raw, headers)
            self.cache.move_to_end(url)
            while len(self.cache) > self.cache_entries:
                self.cache.popitem(last=False)

    def get(self, path, query=None):
        return self.send("GET", path, query=query)[0]

    def pages(self, path, query=None, check=None, incomplete=None):
        """Every row of a list, following `Link: rel="next"`; rows seen twice (repository and number) are kept once.
        `check(row)` judges every row received, before the rows are deduplicated, so a partial row never hides
        behind a complete one of the same number. `incomplete` (an exception class): what a list that stops short raises
        instead of a failure, when a page after the first cannot be read or fewer rows came than `X-Total-Count` says."""
        items, seen, url, query = [], set(), path, {**(query or {}), self.page_key: self.size}
        raw = 0
        for page in range(MAX_PAGES):
            try:
                chunk, headers = self.send("GET", url, query=query)
            except TrackerError as error:
                if incomplete and page:
                    cut = incomplete(f"GET {path}: page {page + 1} cannot be read ({error}); the list is incomplete")
                    cut.rate_limited_until = getattr(error, "rate_limited_until", None)
                    raise cut from error
                raise
            if not isinstance(chunk, list):
                raise self.failure(f"GET {path}: a list was expected")
            if not all(isinstance(row, dict) for row in chunk):
                raise self.failure(f"GET {path}: a row of the list is not an object")
            if check:
                for row in chunk:
                    check(row)
            fresh = [row for row in chunk if (key := (row.get("repository_url"),
                                                     row.get("number", row.get("id", row.get("name"))))) not in seen
                     and not seen.add(key)]
            items += fresh
            raw += len(chunk)
            found = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("link", ""))
            if not found:
                total = headers.get("x-total-count", "")
                if incomplete and total.isdigit() and raw < int(total):
                    raise incomplete(f"GET {path}: {raw} rows of {total}; the list is incomplete")
                return items
            if chunk and not fresh:
                raise self.failure(f"GET {path}: the server returned the same page again; it does not page")
            url, query = found.group(1), None
        raise self.failure(f"GET {path}: more than {MAX_PAGES} pages")

    def graphql(self, query, variables, write=False):
        """The `data` of a GraphQL answer; for a mutation (`write`) every failure has an unknown effect."""
        data, reply = self.send("POST", "/graphql", {"query": query, "variables": variables}, reads=not write)
        if not isinstance(data, dict) or data.get("errors") or not isinstance(data.get("data"), dict):
            errors = data.get("errors") if isinstance(data, dict) else None
            limited = bool(errors) and (reply.get("x-ratelimit-remaining") == "0"        # GitHub answers its GraphQL limit inside a 200
                                        or any(isinstance(error, dict) and error.get("type") == "RATE_LIMITED" for error in errors))
            raise self.failure("POST /graphql: the answer has errors or no data", reason="rate_limited" if limited else graphql_reason(errors),
                               write="unknown" if write else "none", until=until_of(200, reply, self.stats.clock()) if limited else None)
        return data["data"]
