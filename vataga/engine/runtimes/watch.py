"""The orphan wrapper: `python -m vataga.engine.runtimes.watch <state> <p> -- <server argv>`.

It runs the model server as its child and looks every `runtimes.watch_interval` seconds at the engine recorded in
`<state>/runtimes/<p>.json` (`engine`: pid and start ticks). When that process is gone, its pid reused, or `engine` is null
for `orphan_after` seconds, the server is stopped. The clock is `time.monotonic`, which does not run while the machine is
suspended, and a living engine resets the count: a laptop that sleeps keeps its model.
"""
import subprocess
import sys
import time

from . import read, system


def engine_alive(state, provider) -> bool:
    engine = read(state, provider)["engine"]
    if not isinstance(engine, dict) or not isinstance(engine.get("pid"), int):
        return False
    started = system._started(engine["pid"])
    return started is not None and started == engine.get("started")


def watch(state, provider, server, orphan_after, interval, *, popen=subprocess.Popen, clock=time.monotonic) -> int:
    """Run `server`; stop it once the engine has been gone for `orphan_after` seconds. Returns the server's exit code."""
    child = popen(server)
    gone = None
    while True:
        try:
            return child.wait(timeout=interval)
        except subprocess.TimeoutExpired:
            pass
        if engine_alive(state, provider):
            gone = None
            continue
        gone = clock() if gone is None else gone
        if clock() - gone >= orphan_after:
            child.terminate()
            try:
                return child.wait(timeout=interval)
            except subprocess.TimeoutExpired:
                child.kill()
                return child.wait()


def main(args) -> int:
    if len(args) < 4 or args[2] != "--":
        print("usage: watch <state> <provider> -- <server argv>", file=sys.stderr)
        return 2
    from vataga import shipped
    from vataga.engine import settings
    state, provider, server = args[0], args[1], args[3:]
    loaded = settings.load(None, None, shipped=shipped.DIR)
    return watch(state, provider, server, loaded.provider_value(provider, "orphan_after"), loaded.value("runtimes.watch_interval"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
