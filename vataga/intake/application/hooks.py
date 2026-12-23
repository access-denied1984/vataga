"""What an event of a source does to the cache: it marks stale what it touched and names the tasks that read it. It reads nothing
(`docs/adr/0016-a-source-reads-within-its-budget.md` decision 5)."""
from vataga.intake.application.cache import answers_for, touched


def record_hook(store, sources: list[str], scopes: list[str], heads: tuple = ()) -> list[str]:
    """The entries of `sources` that an event of these `scopes` (as a write names them, `cache.touched`) or about these head commits changed
    are stale: the next pass reads them. Returns the tasks that read an entry marked, sorted."""
    marked = []
    for source in dict.fromkeys(sources):
        for key in store.keys(source):
            if any(touched(key, scope) for scope in scopes) or answers_for(store, key, scopes) or on_head(store, key, heads):
                marked.append(key)
    store.mark_stale(marked)
    return sorted({reference for key in marked for reference in store.readers(key)})


def on_head(store, key, heads: tuple) -> bool:
    """Whether `key` is the checks of one of the commits, or a pull request whose head is one of them."""
    if not heads or key.port != "host":
        return False
    if key.method == "checks":
        return bool(key.args) and key.args[0] in heads
    if key.method in ("pr", "pr_for_branch"):
        entry = store.entry(key)
        return entry is not None and getattr(entry.value, "head", None) in heads
    return False
