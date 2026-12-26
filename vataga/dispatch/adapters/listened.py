"""A tracker port as a discovery pass calls it, keeping what the tracker itself answered."""
from vataga.engine import ports


class Listened:
    """`port` with each call that asks the tracker noted: `answered` once one returned, `failed` the error the last failed one raised."""

    def __init__(self, port):
        self._port, self.answered, self.failed = port, False, None

    def __getattr__(self, name):
        found = getattr(self._port, name)
        if not callable(found) or name in ports.PURE or not (hasattr(ports.Tracker, name) or name in self._listed()):      # the rest is the adapter's own: no request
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

    def _listed(self) -> set[str]:
        """The list methods the tracker names beside those of `ports.Tracker` (`Answers.lists`)."""
        lists = getattr(self._port, "lists", None)
        return {method for method, _ in lists()} if lists is not None else set()
