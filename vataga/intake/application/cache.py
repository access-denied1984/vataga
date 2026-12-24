"""What a write does to the cache, and what the API shows of a pulled task."""
from vataga.intake.domain.cache import Key

TRACKER_LISTS = ("queue", "open_labelled", "mentions")


def touched(key: Key, scope: str) -> bool:
    """Whether a write whose scope is `scope` (`issue:<n>`, `epic:<id>`, `pr:<n>`, `branch:<name>`, `new-issues`, `merges`; `writes/scopes.py`) changes
    what `key` read."""
    if scope == "repo":
        return True
    kind, _, name = scope.partition(":")
    named = key.args[:1] and str(key.args[0]) == name
    if key.port == "tracker":
        if kind in ("issue", "epic"):
            return key.method in TRACKER_LISTS or bool(named)
        return scope == "new-issues" and key.method in TRACKER_LISTS
    if key.port == "host":
        if kind == "pr":
            return key.method == "open_prs" or (key.method in ("pr", "threads", "reviews_by") and bool(named))
        if kind == "branch":
            return key.method == "open_prs" or (key.method in ("pr_for_branch", "branch_head") and bool(named))
        return (scope == "merges" and key.method in ("open_prs", "branch_head")) or (
            scope == "pushes" and key.method in ("open_prs", "branch_head", "pr_for_branch"))
    return False


def mark_written(store, source: str, scopes: list[str], repository: str = "") -> None:
    """The entries of `source` a write of these scopes to `repository` touched are stale: the next pass reads them."""
    store.mark_stale([key for key in store.keys(source, repository) if any(touched(key, scope) for scope in scopes) or answers_for(store, key, scopes)])


def answers_for(store, key: Key, scopes: list[str]) -> bool:
    """Whether `key` holds a pull request the scopes name from the other side: a write to a PR changes what its branch shows
    (`pr_for_branch`), and a write to a branch changes the pull request it heads (`pr`)."""
    if key.port != "host" or key.method not in ("pr_for_branch", "pr"):
        return False
    entry = store.entry(key)
    value = entry.value if entry is not None else None
    number = getattr(value, "number", None)
    if key.method == "pr_for_branch":
        return number is not None and f"pr:{number}" in scopes
    branch = getattr(value, "branch", None)
    return bool(branch) and f"branch:{branch}" in scopes


def facts_of(store, reference: str) -> dict | None:
    """What the cache holds of the entries a task read, `{key text: value}`; None when it has read nothing."""
    keys = store.read_by(reference)
    if not keys:
        return None
    return {key.text(): entry.value for key in keys if (entry := store.entry(key)) is not None}


def task_of(store, repository: str, number: int):
    """What the cache holds of the task `number` of the tracker of `repository`, however old; None when it was not read."""
    entry = store.entry(Key("tracker", "task", (number,), repository))
    return None if entry is None else entry.value
