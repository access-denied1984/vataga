"""Who serves the machine: the daemon, or the core alone."""


def alone(served, pulled) -> bool:
    """The core serves alone when there are served repositories and it pulls every one of them."""
    return bool(served) and set(served) <= set(pulled)
