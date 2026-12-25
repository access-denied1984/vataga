"""The task parsers by name. vataga ships `steps` (the plan is the section `## Steps` of the body) and `""` (there is no plan); any other name is
an entry point of the group `vataga.plan.parsers`."""
from importlib import metadata

from ..domain import Filed, TaskParser, listed_steps, plan_of, size_label, without_steps

GROUP = "vataga.plan.parsers"


class StepsParser:
    """The parser `steps` (a `TaskParser`)."""

    fields = {"steps": "int", "size": "string", "unread": "string"}

    def read(self, body, labels, size_labels):
        plan, problems = plan_of(body)
        return Filed(plan, {"steps": listed_steps(body), "size": size_label(labels, size_labels), "unread": "; ".join(problems)}, problems)

    def without_plan(self, body):
        return without_steps(body)


class NoParser:
    """The parser `""`: it finds no plan and has no fields."""

    fields = {}

    def read(self, body, labels, size_labels):
        return Filed(None, {})

    def without_plan(self, body):
        return body


SHIPPED = {"": NoParser, "steps": StepsParser}


def entry_points_of():
    """The parsers the installed packages register (tests replace this)."""
    return list(metadata.entry_points(group=GROUP))


def parser_named(name: str) -> TaskParser:
    """The parser `name`. LookupError when no package or more than one registers it, or what it registers cannot be loaded or made."""
    if name in SHIPPED:
        return SHIPPED[name]()
    found = [entry for entry in entry_points_of() if entry.name == name]
    if len(found) != 1:
        why = f"registered {len(found)} times" if found else "not registered"
        raise LookupError(f"no parser {name!r}: {why} in the entry-point group {GROUP}")
    try:
        return found[0].load()()
    except Exception as error:      # the package's own code: whatever it raises, there is no parser
        raise LookupError(f"no parser {name!r}: {type(error).__name__}: {error}") from error
