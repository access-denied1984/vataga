"""Keeping the machine ready (ADR 0025): what is unmet is mended once, and what cannot be mended is one problem of the machine.

One `Keeper` runs one pass at a time, so no two commands that mend run together.
"""
from dataclasses import dataclass, field
from typing import Protocol

from vataga.dispatch.application import problems
from vataga.dispatch.domain import needs as rules
from vataga.dispatch.domain.needs import applies, blocking, in_use, told_without_a_need

__all__ = ["KIND", "Keeper", "Machine", "applies", "blocking", "in_use", "key", "told_without_a_need"]

KIND = "machine"


def key(name):
    return f"need:{name}"


class Machine(Protocol):
    def unmet(self, names: list[str]) -> dict[str, str]:
        """Why each need of `names` that its check finds unmet is not met."""
        ...

    def fix(self, need) -> str:
        """Run the command that mends `need`; what it said."""
        ...

    def in_use(self, need) -> bool:
        """Whether a run uses the need now."""
        ...

    def tried(self, name: str) -> tuple[float, str, str] | None:
        """`(at, commit, output)` of the last run of the command that mends."""
        ...

    def record(self, name: str, at: float, commit: str, output: str) -> None:
        ...

    def hold(self, names: set[str]) -> None:
        """No run of a task that needs one of `names` starts: they are being mended, or wait to be."""
        ...


@dataclass
class Keeper:
    checked: dict = field(default_factory=dict)        # name -> when it was last checked
    asked: dict = field(default_factory=dict)          # name -> when a step's report last had it checked at once
    unmet: dict = field(default_factory=dict)          # name -> why, as the last check found it
    deferred: set = field(default_factory=set)         # to be mended once no run uses them

    def due(self, needs, store: problems.Store, in_use, now):
        """The needs to check now: never checked or checked `every` ago, waiting for the runs that use them to end, and those a step
        reported missing though the last check did not find them so (once in `every`)."""
        reported = {problem.name for problem in problems.open_problems(store) if problem.kind == KIND} - set(self.unmet)
        found = []
        for need in needs:
            asked = need.name in reported and rules.check_due(self.asked.get(need.name), need.every, now)
            if asked:
                self.asked[need.name] = now
            if asked or rules.check_due(self.checked.get(need.name), need.every, now) or need.name in self.deferred and not in_use(need):
                found.append(need)
        return found

    def before(self, due, machine: Machine):
        """Before the pass over `due` starts: no run of a task that needs one never checked starts until it is."""
        machine.hold(self.deferred | {need.name for need in due if need.name not in self.checked})

    def keep(self, due, known, machine: Machine, store: problems.Store, now, commit):
        """Check `due`, mend what may be mended and keep the problems. `known`: the names of every need of the settings.
        The tasks whose need is met now."""
        at = now.timestamp()
        self.checked.update({need.name: at for need in due})
        by_name = {need.name: need for need in due}
        why = machine.unmet(list(by_name))
        ready = set()
        for problem in problems.open_problems(store):
            if problem.kind == KIND and problem.name not in known and problem.name not in why:      # no longer in the settings
                ready |= self._met(problem.name, store, now)
        pending = set(why) & set(by_name)       # unmet and not yet seen to: held while another one is mended
        for name in dict.fromkeys([*by_name, *why]):
            need, reason = by_name.get(name), why.get(name)
            if reason is not None and need is not None and need.fix:
                last = machine.tried(name)
                if rules.may_fix(last and last[:2], need.every, at, commit):
                    machine.hold(self.deferred | pending)       # held before the look, so that no run starts in between
                    if machine.in_use(need):
                        self.deferred.add(name)
                        continue
                    machine.record(name, at, commit, "")      # tried, also when the engine dies during it
                    machine.record(name, at, commit, machine.fix(need))
                    reason = machine.unmet([name]).get(name)
                if reason is not None and (last := machine.tried(name)) and last[2]:
                    reason = f"{reason}\n{last[2]}"
            pending.discard(name)
            if reason is None:
                ready |= self._met(name, store, now)
                continue
            self.deferred.discard(name)
            self.unmet[name] = reason
            problems.wait(store, key(name), KIND, name, reason, None, now, 0)
        machine.hold(set(self.deferred))
        return ready

    def _met(self, name, store, now):
        self.unmet.pop(name, None)
        self.deferred.discard(name)
        return set(problems.answered(store, key(name), now))
