"""How the dispatcher gets its intake: the cache opened at a path, with the wrapper that fills and reads it.

It sits at the root of the module, not in a layer: it joins the adapters, and the layer rules (`product/contexts.md`) let other
contexts use only the application layer.
"""
from vataga.intake.adapters.store import FactStore
from vataga.intake.adapters.wrapped import Intake


def open_intake(path, clock, log) -> Intake:
    """The intake over the fact store at `path`."""
    return Intake(FactStore(path), clock, log)
