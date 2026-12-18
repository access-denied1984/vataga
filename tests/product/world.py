"""The shared fake world: one `World` holds several tasks, their branches and PRs; `Tracker`, `Host`, `Git` and `Agent` are the fakes over it."""
from vataga import shipped
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from vataga.engine import providers, run, settings
from vataga.engine.agent import FINISHED, UNKNOWN
from vataga.engine.decisions import Ask, End, Wait
from vataga.engine.ports import Pr, Task
from vataga.engine.refs import Ref
from tests.engine.numbered import Numbered


@dataclass
class World:
    """Tasks 1 and 2 of one epic 9; 2 is blocked by 1. `prs` {branch: Pr}, `prepared` the bases worktrees started from."""
    states: dict = field(default_factory=lambda: {1: "open", 2: "open", 9: "open"})
    blockers: dict = field(default_factory=lambda: {1: [], 2: [1], 9: []})
    members: dict = field(default_factory=lambda: {9: [1, 2]})
    remote: dict = field(default_factory=dict)
    prs: dict = field(default_factory=dict)
    prepared: list = field(default_factory=list)
    merged_bases: list = field(default_factory=list)
    retargets: list = field(default_factory=list)
    created: list = field(default_factory=list)
    ahead: dict = field(default_factory=dict)
    queued: list | None = None      # the plain queue; None: the epic 9 alone
    unreadable: str = ""            # the blockers cannot be read: why
    checks_result: str = "passed"
    labels: dict = field(default_factory=dict)      # {number: the status the tracker shows}; "queue" when absent
    local: dict = field(default_factory=dict)       # {branch: the commit the worktree holds}; `local-<branch>` when absent


class Tracker(Numbered):
    def epic_of(self, number): return None

    def __init__(self, w): self.w = w

    def task(self, number):
        return Task(number, f"task {number}", self.w.states.get(number, "open"), self.w.labels.get(number, "queue"), f"https://t/{number}", "body")

    def queue_candidates(self):
        parts = [self.task(n) for n in self.w.states if n >= 100
                 and self.w.states[n] == "open" and self.w.labels.get(n) == "queue"]
        if self.w.queued is not None:
            return [self.task(n) for n in self.w.queued if self.w.states[n] == "open"] + parts
        return ([self.task(9)] if self.w.states[9] == "open" else []) + parts

    def blockers(self, number):
        if self.w.unreadable:
            raise RuntimeError(self.w.unreadable)
        return [b for b in self.w.blockers[number] if self.w.states[b] == "open"]

    def blocking(self, number): return []
    def epic_tasks(self, number): return self.w.members.get(number, [])
    def mentions(self, me, since): return []
    statuses = {"queue": "queue"}

    def set_status(self, number, event):
        self.w.states.setdefault(number, "open")
        self.w.blockers.setdefault(number, [])
        self.w.labels[number] = self.statuses.get(event, event)
        return True
    def add_blocker(self, number, blocker):
        self.w.blockers.setdefault(number, []).append(blocker)
        self.w.states.setdefault(number, "open")
        return True

    def closing_reference(self, number): return f"Closes #{number}"

    def close(self, number, reason):
        self.w.states[number] = "closed"
        return True

    def split(self, number, tasks):
        self.w.created += [(number, t["title"]) for t in tasks]
        return [100 + i for i, _ in enumerate(tasks)]


class Host:
    def __init__(self, w): self.w = w

    def pr_for_branch(self, branch): return self.w.prs.get(branch)
    def pr(self, number): return next(found for found in self.w.prs.values() if found.number == number)
    def branch_head(self, branch): return self.w.remote.get(branch)
    def default_branch(self): return "main"
    def me(self): return "me"
    def checks(self, head): return self.w.checks_result
    def me(self): return "me"
    def threads(self, pr): return []
    def open_prs(self): return []

    def open_pr(self, branch, base, title, body):
        self.w.prs[branch] = Pr(len(self.w.prs) + 10, "open", self.w.remote[branch], base, branch, "https://pr")
        return self.w.prs[branch]

    def edit_pr(self, pr, body): return True

    def retarget(self, pr, base):
        for branch, found in self.w.prs.items():
            if found.number == pr:
                self.w.retargets.append((pr, base))
                self.w.prs[branch] = Pr(pr, found.state, found.head, base, branch, found.url)
        return True

    def merge(self, pr, head):
        for branch, found in self.w.prs.items():
            if found.number == pr:
                self.w.prs[branch] = Pr(pr, "merged", found.head, found.base, branch, found.url)
        return True


class Git:
    def __init__(self, w, tmp): self.w, self.tmp = w, tmp

    def branch(self, task): return f"feat/sp-{task.number}/x"
    def folder(self, task): return str(self.tmp / f"sp-{task.number}")
    def conflict(self, branch): return False
    def cleanup(self, task): pass
    def outgoing(self, folder, expected_remote_head): return []
    def base_ahead(self, branch, base=None, *_): return self.w.ahead.get((branch, base), 0)
    def commit(self, branch): return self.w.local.get(branch, f"local-{branch}")
    def status_outside(self, folder, keep): return []

    def prepare(self, task, base=None, *_):
        self.w.prepared.append((task.number, base))
        (self.tmp / f"sp-{task.number}").mkdir(exist_ok=True)
        import subprocess
        subprocess.run(["git", "init", "-q", self.folder(task)], check=True)
        return self.folder(task)

    def merge_base(self, folder, base=None, *_):
        self.w.merged_bases.append((folder.rsplit("/", 1)[1], base))
        self.w.ahead = {key: 0 for key in self.w.ahead}
        return "merged"

    def checkout_detached(self, start, folder, fetch=True):
        """The folder a finding's roles read in: a repository of its own, named after the finding, not after a task."""
        import subprocess
        path = self.tmp / folder
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        return str(path), "c0"

    def remove(self, branch, folder): pass
    def changed_lines(self, base_ref, head, path): return []

    def push(self, folder, expected_remote_head):
        number = int(folder.rsplit("sp-", 1)[1])
        self.w.remote[f"feat/sp-{number}/x"] = f"head-{number}"
        return True


class Agent:
    """A role answers from `verdicts`: `{(role, subject): (verdict, data)}` for every run, or a list of them, one per run, the last one repeating.
    The subject is the task number, or "finding" for a role that runs in a finding's folder. `effects` `{(role, subject, run): f(world)}` is what
    a run changes in the world as it starts (run 0 is the first); `prompts` keeps what each run was told."""

    def __init__(self, w, verdicts=None):
        self.w, self.done, self.verdicts = w, {}, verdicts or {}
        self.starts = []        # (role, subject, handle), one per start
        self.prompts = []       # (role, subject, prompt), one per start
        self.effects = {}

    def runs(self, role, subject):
        return len([start for start in self.starts if start[:2] == (role, subject)])

    def answer_of(self, role, subject, run):
        given = self.verdicts.get((role, subject), ("done" if role == "worker" else "go", {}))
        return given if isinstance(given, tuple) else given[min(run, len(given) - 1)]

    def start(self, spec, handle=None):
        role, folder, prompt = spec.role, spec.folder, spec.prompt
        name = folder.rsplit("/", 1)[1]
        subject = int(name[3:]) if name.startswith("sp-") else "finding"
        run = self.runs(role, subject)
        self.starts.append((role, subject, handle))
        self.prompts.append((role, subject, prompt))
        verdict, data = self.answer_of(role, subject, run)
        if effect := self.effects.get((role, subject, run)):
            effect(self.w)
        self.done[handle] = {"verdict": verdict, "data": data, "session": "s"}
        self.prompt = prompt

    def poll(self, handle): return FINISHED if handle in self.done else UNKNOWN
    def result(self, handle): return self.done[handle]


REPOSITORY = "demo"
REF1 = Ref(REPOSITORY, "task", "1", "")


def no_skills_machine():
    """A machine file whose engine.toml turns the skill set off: these tests do not depend on what this machine has installed."""
    folder = Path(tempfile.mkdtemp(prefix="engine-test-"))
    (folder / "engine.toml").write_text('[skills]\nadapter = "none"\n')
    return folder / "machine.toml"


LOADED = settings.load(None, machine_file=no_skills_machine(), shipped=shipped.DIR)


def build(tmp_path, verdicts=None, loaded=LOADED):
    world = World()
    engine = run.Engine(loaded, REPOSITORY, Tracker(world), Host(world), Git(world, tmp_path), Agent(world, verdicts),
                        state=tmp_path / "state", choose=lambda role, loaded, now, **_: providers.Pick("claude:sonnet"))
    return world, engine


def go(engine, number, until):
    """Step task `number` until the step named `until` has run (or the engine waits/asks); the steps seen."""
    seen = []
    for _ in range(40):
        outcome = run.step(engine, Ref(engine.repository, 'task', str(number), ''))
        seen.append(run.render(outcome))
        if outcome.decision in (Wait("owner yes on merge"),) or (isinstance(outcome.decision, (Wait, Ask, End))):
            break
        if until and seen[-1].startswith(f"step {until}: ") and "started" not in seen[-1]:
            break
    return seen
