"""Select the daemon's fleet implementation."""
from .hub import Hub
from .runner import Runner
from .solo import Solo

REGISTRY = {"solo": Solo, "runner": Runner, "hub": Hub}


def kind(loaded):
    if loaded.value("hub.url"):
        return "runner"
    return "hub" if loaded.value("hub.port") > 0 else "solo"


def connect(loaded, state, machine_file):
    return REGISTRY[kind(loaded)](loaded, state, machine_file)
