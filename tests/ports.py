"""The port a test gives to a server that another process, or a later line, starts."""
import random
import socket
from pathlib import Path

HELD = []       # the names this process holds, one socket per port, until it ends


def candidates():
    """The ports outside the range the system takes from for an outgoing connection or a bind to port 0, in a random order."""
    low, high = map(int, Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split())
    every = range(24000, 65536)
    found = [port for port in every if not low <= port <= high] or list(every)
    random.SystemRandom().shuffle(found)
    return found


def free_port():
    """A port nothing listens on, given to no other caller while this process lives: its name is held as an abstract unix socket,
    which the kernel gives to one process and frees when that ends."""
    for port in candidates():
        name = socket.socket(socket.AF_UNIX)
        try:
            name.bind(f"\0vataga-test-port-{port}")
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", port))
        except OSError:
            name.close()
            continue
        HELD.append(name)
        return port
    raise RuntimeError("no free port")
