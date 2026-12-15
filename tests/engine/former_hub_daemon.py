"""A former hub as a process of its own: `python former_hub_daemon.py <folder>` serves the real runner listener over the
state and machine file in <folder> until <folder>/stop exists, then writes <folder>/exit-code with the daemon's exit code."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import api, settings

def main():
    folder = Path(sys.argv[1])
    loaded = settings.load(None, folder / "machine.toml", shipped=shipped.DIR)
    daemon = SimpleNamespace(state=folder / "state", machine_file=folder / "machine.toml", exit_code=None, log=lambda *a: None)
    server = api.Server(daemon, loaded, ports=(0, 0))
    server.start()
    (folder / "port").write_text(str(server.hub_port))
    while not (folder / "stop").exists():
        time.sleep(0.05)
    (folder / "exit-code").write_text(str(daemon.exit_code))
    server.stop()


if __name__ == "__main__":
    main()
