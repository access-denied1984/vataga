"""Start test hub listeners on a port chosen by the kernel."""


class EphemeralPort(int):
    def __bool__(self):
        return True


def start_hub(server):
    loaded = server.loaded
    value = loaded.value
    loaded.value = lambda key: EphemeralPort(0) if key == "hub.port" else value(key)
    try:
        server.start()
    finally:
        loaded.value = value
