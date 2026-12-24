"""The `Skills` port on the superpowers skill set: whether a skill is available is what the client itself lists (`describe`, C3).

A name is available when the listing holds it, or holds `<set>:<name>`. How the set is installed for an agent (`install`) is the
setting `skills.superpowers.<agent>.install`.
"""
import time

PROMPT = ("Working practices: before you start, load each skill below with your agent's skill mechanism and follow it "
          "for the whole task (a skill not found by its name is listed as `superpowers:<name>`):\n{lines}\n")


class Superpowers:
    def __init__(self, loaded, install_of=lambda agent: ""):
        self.loaded, self.install_of = loaded, install_of

    def listing(self, agent, words):
        """What the client of `agent` (its `client` words) lists as skills, or the reason the listing failed."""
        from .. import describe
        found = describe.of(self.loaded, agent, dict(words), time.time())
        return found if isinstance(found, str) else list(found.get("skills") or [])

    def check(self, agent_adapter, names, words):
        """Return missing names and the reason if the client's listing failed."""
        if not names:
            return [], None
        listed = self.listing(agent_adapter, words)
        if isinstance(listed, str):
            return list(names), listed
        return [name for name in names if not any(entry == name or entry.endswith(f":{name}") for entry in listed)], None

    def ready(self, agent_adapter, names, words):
        return self.check(agent_adapter, names, words)[0]

    def prompt(self, names):
        return PROMPT.format(lines="\n".join(f"- `{name}`" for name in names)) if names else ""

    def install(self, agent_adapter):
        return self.install_of(agent_adapter)


def connect(loaded):
    return Superpowers(loaded, lambda agent: loaded.value(f"skills.superpowers.{agent}.install", ""))
