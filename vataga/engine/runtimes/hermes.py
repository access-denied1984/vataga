"""The `hermes` runtime: a known name that load refuses, so the setting is explained instead of reported as unknown.

Recorded in tests/engine/data/hermes_runtime_recorded.txt: Hermes' own router sets its own window and retries failed
loads until GPU memory runs out, so no provider may use it.
"""
from . import RuntimeState


class Hermes:
    name = "hermes"
    can: frozenset = frozenset({"idle_unload"})
    needs: tuple = ()
    refuses: tuple = ()
    unusable = "the stock router sets its own window and retries failed loads until GPU memory runs out"

    def check(self, loaded, provider, state):
        raise RuntimeError(f"hermes cannot be used: {self.unusable}")

    def ensure(self, loaded, provider, state, deadline):
        raise RuntimeError(f"hermes cannot be used: {self.unusable}")

    def unload(self, loaded, provider, state):
        raise RuntimeError(f"hermes cannot be used: {self.unusable}")
