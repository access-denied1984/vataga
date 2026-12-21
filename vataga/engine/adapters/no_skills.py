"""The `Skills` port with no skill set: roles are told no practices and nothing has to be installed."""


class NoSkills:
    def ready(self, agent_adapter, names, words):
        return []

    def check(self, agent_adapter, names, words):
        return [], None

    def prompt(self, names):
        return ""

    def install(self, agent_adapter):
        return ""


def connect(loaded):
    return NoSkills()
