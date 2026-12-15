"""The `external` runtime: a model server somebody else runs; the engine only checks its `url` (providers.py)."""
from datetime import datetime, timezone

from . import Failed, Ready, RuntimeState


class External:
    name = "external"
    can: frozenset = frozenset()
    needs = ("url",)
    refuses = ("model_path", "model_id")

    def check(self, loaded, provider, state):
        return RuntimeState("ready", loaded.value(f"providers.{provider}.url"), None, datetime.now(timezone.utc).isoformat())

    def ensure(self, loaded, provider, state, deadline):
        url = loaded.value(f"providers.{provider}.url")
        return Ready(url, "", 0.0) if url else Failed(f"providers.{provider}.url is not set", 0.0)

    def unload(self, loaded, provider, state):
        return None
