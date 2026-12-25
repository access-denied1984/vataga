"""The task parsers vataga ships. `steps`: the plan is the section `## Steps` of the body."""
from ..domain import Filed, listed_steps, plan_of, size_label, without_steps


class StepsParser:
    """The parser `steps` (a `TaskParser`)."""

    fields = {"steps": "int", "size": "string", "unread": "string"}

    def read(self, body, labels, size_labels):
        plan, problems = plan_of(body)
        return Filed(plan, {"steps": listed_steps(body), "size": size_label(labels, size_labels), "unread": "; ".join(problems)}, problems)

    def without_plan(self, body):
        return without_steps(body)
