"""A tracker port as a discovery pass calls it, keeping what the tracker itself answered."""
from vataga.engine import ports
from vataga.intake.adapters.cached import PURE


class Listened:
    """`port` with each call that asks the tracker noted: `answered` once one returned, `failed` the error the last failed one raised."""

    def __init__(self, port):
        self._port, self.answered, self.failed = port, False, None

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found) or name in PURE or not hasattr(ports.Tracker, name):      # the rest is the adapter's own: no request
            return found

        def asked(*args, **kwargs):
            try:
                value = found(*args, **kwargs)
            except Exception as error:
                self.failed = error
                raise
            self.answered = True
            return value
        return asked
