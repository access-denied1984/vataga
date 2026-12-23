"""What is spent from an account's budget, and what a refusal makes of the account (`docs/adr/0016-a-source-reads-within-its-budget.md`
decisions 3 and 7). Nothing waits: a request with no room is refused with the time it may come again."""
from vataga.intake.domain.budget import Budget, RateLimited, source_of


def room(store, account: str, budget: Budget | None, kind: str, now: float, rate_reserve: int = 0) -> float:
    """0 when a request of `kind` may go now, else the time it may: the account is busy (refused), the window is full, or, for a read, GitHub
    reports fewer requests left than `rate_reserve`. Nothing is spent."""
    busy = store.busy(account)
    if busy is not None and busy.until > now:
        return busy.until
    if kind == "read" and rate_reserve > 0:
        told = store.reserve(account)
        if told is not None and told.remaining < rate_reserve and told.reset > now:
            return told.reset
    if budget is None:
        return 0.0
    return budget.room(store.spent(account, now - budget.window), kind, now)


def spend(store, account: str, budget: Budget | None, kind: str, now: float, rate_reserve: int = 0) -> None:
    """One request of `kind` spent from `account` now, or `RateLimited(until)` with nothing spent. An account with no budget is counted not at all."""
    with store.budget_lock:
        until = room(store, account, budget, kind, now, rate_reserve)
        if until:
            raise RateLimited(source_of(account), until)
        if budget is not None:
            store.add_spent(account, now, now - budget.window)


def make_busy(store, account: str, until: float, now: float) -> None:
    """The source refused `account` for the rate: it takes no request until `until`. The time it became busy stays while the busy goes on."""
    held = store.busy(account)
    since = held.since if held is not None and held.until > now else now
    store.set_busy(account, until, since, "refused")


def note_reserve(store, account: str, remaining: int, reset: float, now: float) -> None:
    """GitHub's last word on how many requests of the token are left and when they come back."""
    store.set_reserve(account, remaining, reset, now)


def long_busy(store, notice_after: int) -> list:
    """The accounts that stay busy longer than `notice_after` seconds, from the time they were refused to the time the source names: the owner is told
    (a shorter busy is one log line). A busy that has run out is still one until the account has read again."""
    return [busy for busy in store.all_busy() if busy.until - busy.since > notice_after]
