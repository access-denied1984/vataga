"""What a test of the orphan watcher runs it with: a clock the test sets and the stop whose pause is a handshake, never a wait of time."""
import threading


class Time:
    """A clock the test sets; its sleep passes the time it is asked to sleep, so no test waits."""

    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Pace(threading.Event):
    """The `stop` of a watcher: its pause between two looks (`wait`) hands over to the test, which asks for the next look with `look`."""

    def __init__(self):
        super().__init__()
        self.looked, self.go = threading.Event(), threading.Event()

    def wait(self, timeout=None):
        self.looked.set()
        assert self.go.wait(10)
        self.go.clear()
        return self.is_set()

    def look(self):
        """Let the watcher look once more; returns when it has."""
        self.looked.clear()
        self.go.set()
        assert self.looked.wait(10)

    def end(self, thread):
        self.set()
        self.go.set()
        thread.join(10)
        assert not thread.is_alive()
