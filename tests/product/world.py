"""The shared fake world: one `World` holds several tasks, their branches and PRs; `Tracker`, `Host`, `Git` and `Agent` are the fakes over it."""
from vataga import shipped
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

from vataga.engine import providers, run, settings
from vataga.engine.adapters import git as adapter
from vataga.engine.adapters.github import statuses_of
from vataga.engine.agent import FINISHED, UNKNOWN
from vataga.engine.decisions import Ask, End, Wait
from vataga.engine.ports import Epic, MergePlan, Pr, Task
from vataga.ports.tracker import TrackerError
from vataga.engine.refs import Ref
from tests.engine.numbered import Numbered


TARGET = "target-1"      # the commit of a target that moved over the lines of a task


@dataclass
class World:
    """Tasks 1 and 2 of one epic 9; 2 is blocked by 1. `prs` {branch: Pr}, `prepared` the bases worktrees started from, `worktrees` {folder: the
    branch it is on}: the fake git keeps branches by name, as the real one does."""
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
    commits: dict = field(default_factory=dict)     # {branch: commits its roles made so far}
    titles: dict = field(default_factory=dict)      # {number or epic id: the title the tracker shows}; renamed by setting it; "task <number>" when absent
    worktrees: dict = field(default_factory=dict)   # {folder: the branch the worktree was made for}
    removed: list = field(default_factory=list)     # (branch, folder) of each `remove`
    started_from: dict = field(default_factory=dict)  # {branch: what its worktree was made from: the remote branch of its name when there is one, else the base}
    asked: list = field(default_factory=list)       # (number, event) of every status the tracker was asked for
    filed: dict = field(default_factory=dict)       # {number: (title, body)} of the tasks `add tasks` created
    parents: dict = field(default_factory=dict)     # {part: the task it is a part of}
    epic_ids: dict = field(default_factory=dict)    # {task: the id of its epic} where the tracker keeps epics apart from tasks
    unreadable_parents: set = field(default_factory=set)    # the tasks whose parent the tracker cannot read now
    rules_base: dict = field(default_factory=dict)  # the files of the rules at the point a head left its target: {path: text}
    rules_head: dict | None = None                  # the files at a head ({path: text}); None: those of the fork
    rules_at: dict = field(default_factory=dict)    # {head: files} for a head of its own
    ancestry: set | None = None  # explicit (ancestor, head) pairs; None keeps the default world
    pushes: dict = field(default_factory=dict)      # {task number or epic branch: pushes so far}
    ignored: list = field(default_factory=list)     # the paths every worktree made by `prepare` ignores (its `.git/info/exclude`)
    command_effects: list = field(default_factory=list)   # f(folder, run) of each command check run: what the command does to the worktree (run 0 the first)
    closed_prs: list = field(default_factory=list)  # (PR number, the comment) of each `close_pr`
    command_run: object = None                      # f(folder, command) -> (exit, output) of each command run; None: exit 0, no output
    command_log: list = field(default_factory=list)    # (folder, command) of each command run
    bodies: dict = field(default_factory=dict)      # {branch: the body its PR was opened with}
    fork_bases: list = field(default_factory=list)  # the base ref of each `fork_point`
    detached: dict = field(default_factory=dict)    # {folder: the ref its detached worktree was made at}
    threads: dict = field(default_factory=dict)     # {PR number: the Thread values of its review threads}
    made: dict = field(default_factory=dict)        # {branch: the commit its worktree made since the last push}; without one the worktree holds the pushed head
    merges: dict = field(default_factory=dict)      # {merge commit `merge_base` made: the commit it was made on}
    task_bodies: dict = field(default_factory=dict)  # {number: the body the tracker shows}; "body" when absent
    task_labels: dict = field(default_factory=dict)  # {number: the labels the tracker shows}; none when absent
    target: str | None = None   # `TARGET` once `move_target` ran: merging it into a head that lacks it conflicts
    behind: set = field(default_factory=set)        # the heads made before the target moved: they lack it
    unresolved: dict = field(default_factory=dict)  # {branch: the head its conflicting merge was left open on}
    resolution: tuple = ("tree", "", "")            # what git says of a resolved conflict: (tree of its own merge, messages, difference)

    def move_target(self):
        """Somebody else delivers into the target, over the lines of the tasks: every head there is now lacks it."""
        self.behind |= {*self.made.values(), *self.local.values(), *self.remote.values()}
        self.target = self.remote["main"] = TARGET

    def holds_target(self, head):
        return head not in self.behind


class Tracker(Numbered):
    def epic_of(self, number):
        if number in self.w.epic_ids:
            return self.w.epic_ids[number]
        return str(self.w.parents[number]) if number in self.w.parents else None

    def __init__(self, w): self.w = w

    def task(self, number):
        return Task(number, self.w.titles.get(number, f"task {number}"), self.w.states.get(number, "open"), self.w.labels.get(number, "queue"), f"https://t/{number}", self.w.task_bodies.get(number, "body"),
                    labels=tuple(self.w.task_labels.get(number, ())))

    def queue_candidates(self):
        parts = [self.task(n) for n in self.w.states if n >= 100
                 and self.w.states[n] == "open" and self.w.labels.get(n) == "queue"]
        if self.w.queued is not None:
            return [self.task(n) for n in self.w.queued if self.w.states[n] == "open"] + parts
        return ([self.task(9)] if self.w.states[9] == "open" else []) + parts

    def blockers(self, number):
        if self.w.unreadable:
            raise RuntimeError(self.w.unreadable)
        return [b for b in self.w.blockers.get(number, []) if self.w.states[b] == "open"]

    def blocking(self, number): return []
    def epic(self, id):
        """An epic by id: a number's title is its task's, an id of letters and digits has the title the world gives it."""
        key = int(id) if str(id).isdigit() else id
        found = self.task(key) if isinstance(key, int) else Task(0, self.w.titles.get(key, f"epic {id}"), "open", "queue", f"https://t/{id}", "body")
        return Epic(str(id), found.title, found.state, found.status, found.url, found.body)

    def mentions(self, me, since): return []
    loaded = staticmethod(lambda: LOADED)      # the settings of the engine over this tracker (`build` points it there)

    @property
    def statuses(self):
        """The statuses the settings map, the one source; `queue` is there also when they map none. An event they do not map shows under its own name."""
        return {"queue": "queue", **statuses_of(self.loaded(), REPOSITORY)}

    def set_status(self, number, event):
        self.w.asked.append((number, event))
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

    def find_marked(self, marker): return [n for n, (title, body) in self.w.filed.items() if marker in body]

    def create_task(self, title, body, labels=()):
        number = 100 + len(self.w.filed)
        self.w.filed[number] = (title, body)
        self.w.states[number], self.w.blockers[number] = "open", []
        return number

    def split(self, number, tasks):
        self.w.created += [(number, t["title"]) for t in tasks]
        return [100 + i for i, _ in enumerate(tasks)]


def _epic_tasks(self, id):
    """The members of an epic by its id, which may be letters and digits (`id_pattern`): not wrapped to a number as the `Numbered` fakes' are."""
    key = int(id) if str(id).isdigit() else id
    if key in self.w.members:
        return self.w.members[key]
    return self.w.members.get(str(key), [])


Tracker.epic_tasks = _epic_tasks


class ParentTracker(Tracker):
    """A tracker that has the optional read `parent_of`."""

    def parent_of(self, number):
        if number in self.w.unreadable_parents:
            raise TrackerError(f"the tracker cannot read #{number}")
        return self.w.parents.get(number)


class ApartTracker(ParentTracker):
    """A tracker whose epics are no tasks: an epic has an id of its own."""


def _epic(self, id):
    return Epic(str(id), f"epic {id}", "open", "queue", f"https://t/{id}", "body")


ApartTracker.epic = _epic
ApartTracker.set_epic_status = lambda self, id, event: True
ApartTracker.close_epic = lambda self, id, reason: True


class Host:
    def __init__(self, w): self.w = w

    def pr_for_branch(self, branch): return self.w.prs.get(branch)
    def pr(self, number): return next(found for found in self.w.prs.values() if found.number == number)
    def branch_head(self, branch): return self.w.remote.get(branch)
    def default_branch(self): return "main"
    def me(self): return "me"
    def checks(self, head): return self.w.checks_result
    def me(self): return "me"
    def threads(self, pr): return self.w.threads.get(pr, [])
    def open_prs(self): return []
    def reviews_by(self, number, author): return []

    def open_pr(self, branch, base, title, body):
        self.w.bodies[branch] = body
        self.w.prs[branch] = Pr(len(self.w.prs) + 10, "open", self.w.remote[branch], base, branch, "https://pr")
        return self.w.prs[branch]

    def edit_pr(self, pr, body): return True

    def close_pr(self, pr, note):
        for branch, found in self.w.prs.items():
            if found.number == pr and found.state == "open":
                self.w.closed_prs.append((pr, note))
                self.w.prs[branch] = Pr(pr, "closed", found.head, found.base, branch, found.url)
                return True
        return False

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


def commit_name(folder, branch, count):
    """The name of commit `count` of `branch`: a task's first one is short; an epic's worktree is no `sp-`."""
    return f"head-{number_of(folder)}" if count == 1 and str(folder).rsplit("/", 1)[-1].startswith("sp-") else f"head-{branch}-{count}"


class Git:
    """A git that keeps its worktrees by branch name: a folder holds the branch it was prepared for, and a push publishes that branch."""

    def __init__(self, w, tmp): self.w, self.tmp = w, tmp

    def folder(self, number, n=1): return str(self.tmp / f"sp-{number}") + (f"-r{n}" if n > 1 else "")
    def exists(self, branch): return branch in self.w.remote
    def conflict(self, branch): return branch in self.w.unresolved and self.w.unresolved[branch] == self.commit(branch)     # open until a commit ends it
    def remove(self, branch, folder):
        self.w.removed.append((branch, folder))
        self.w.worktrees.pop(str(folder), None)
        if branch is None:      # a detached worktree is gone with its folder
            shutil.rmtree(folder, ignore_errors=True)
    def outgoing(self, folder, expected_remote_head): return []
    def base_ahead(self, branch, base=None, *_): return self.w.ahead.get((branch, base), 0) or int(not self.w.holds_target(self.commit(branch)))
    def resolution(self, of, base_commit, commit): return self.w.resolution
    def commit(self, branch): return self.w.local.get(branch) or self.w.made.get(branch) or self.w.remote.get(branch) or f"local-{branch}"
    def status_outside(self, folder, keep): return adapter.status_outside(folder, keep)
    def clean(self, folder, keep): return adapter.clean(folder, keep)
    def keep_work(self, folder, branch, message, ref):      # the fake's folder is a repository of its own, on its first branch
        own = subprocess.run(["git", "-C", folder, "branch", "--show-current"], check=True, capture_output=True, text=True).stdout.strip()
        return adapter.keep_work(folder, own, message, ref)

    def discard(self, folder, found=()): return adapter.discard(folder, found)

    def integration_lock(self, wait):
        import contextlib
        return contextlib.nullcontext()

    def ensure_branch(self, name, start, publish):
        """The branch `name` on the remote when it is missing; True when it was made."""
        made = name not in self.w.remote
        self.w.remote.setdefault(name, f"head-{name}")
        return made

    def prepare(self, branch, folder, base=None, *_):
        self.w.prepared.append((number_of(folder), base))
        self.w.started_from.setdefault(branch, branch if self.exists(branch) else base)
        self.w.worktrees[folder] = branch
        Path(folder).mkdir(exist_ok=True)
        import subprocess
        subprocess.run(["git", "init", "-q", folder], check=True)
        if subprocess.run(["git", "-C", folder, "rev-parse", "--verify", "-q", "HEAD"], capture_output=True).returncode:   # a first commit holds README.md
            (Path(folder) / "README.md").write_text("demo\n")
            subprocess.run(["git", "-C", folder, "add", "README.md"], check=True)
            subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "first"], check=True)
        (Path(folder) / ".git" / "info").mkdir(exist_ok=True)
        with (Path(folder) / ".git" / "info" / "exclude").open("a") as out:      # the engine's own folder is never listed
            out.write("".join(f"{path}\n" for path in [".vataga", *self.w.ignored]))
        return folder

    def checkout_detached(self, start, folder, fetch=True):
        self.w.detached[str(self.tmp / folder)] = self.w.fork_bases[-1] if start == "fork" and self.w.fork_bases else start
        (self.tmp / folder).mkdir(exist_ok=True)
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.tmp / folder)], check=True)
        return str(self.tmp / folder), "c0"

    def merge_base(self, folder, base=None, *_):
        self.w.merged_bases.append((folder.rsplit("/", 1)[1], base))
        if Path(folder, ".git").exists():      # git refuses a merge over changes of tracked files
            changed = subprocess.run(["git", "-C", folder, "status", "--porcelain", "--untracked-files=no"], check=True, capture_output=True, text=True).stdout
            assert not changed, f"merge base over a dirty worktree: {changed}"
        branch = self.w.worktrees.get(str(folder))
        if branch and not self.w.holds_target(self.commit(branch)):
            self.w.unresolved[branch] = self.commit(branch)
            return "conflict"
        if self.w.ahead.get((branch, base)):        # a base that has nothing new makes no commit
            made = f"merge-{len(self.w.merges) + 1}"
            self.w.merges[made] = self.commit(branch)
            self.w.made[branch] = made
        self.w.ahead = {key: 0 for key in self.w.ahead}
        return "merged"

    def changed_lines(self, base_ref, head, path): return []

    def push(self, folder, expected_remote_head):
        branch = self.w.worktrees.get(str(folder))
        if branch is None:
            branch = f"feat/sp-{number_of(folder)}/x"
        made, held = self.w.made.pop(branch, None), self.w.local.pop(branch, None)      # what was made is published: the worktree holds the remote head again
        count = self.w.pushes[branch] = self.w.pushes.get(branch, 0) + 1
        head = held or made or commit_name(folder, branch, count)      # a push publishes the commit it holds, under the same name
        self.w.remote[branch] = head
        if (pull := self.w.prs.get(branch)) is not None and pull.state == "open":       # its pull request shows the head pushed
            self.w.prs[branch] = replace(pull, head=head)
        return True

    # the files of the rules: `rev` is the fork, a target (`origin/main`) or a head
    def files(self, rev):
        if rev == "fork" or not rev.startswith("head-"):
            return self.w.rules_base
        return self.w.rules_at.get(rev, self.w.rules_head if self.w.rules_head is not None else self.w.rules_base)

    # what an epic's own steps need: its branch, its worktree, the lock of the integration
    def worktree(self, branch, folder, start, fetch=True):
        folder = Path(folder) if Path(folder).is_absolute() else self.tmp / folder      # never in the directory the tests run from
        self.w.worktrees[str(folder)] = branch
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(folder)], check=True)
        return str(folder)

    # a local merge: into the main checkout
    def main_checkout(self): return str(self.tmp / "checkout")
    def checkout_busy(self, target, checkout): return False
    def prepare_merge(self, target, head, message, up_to_date, checkout): return MergePlan("old-target", "new-target", "ready")
    def apply_merge(self, target, old, new, checkout): return "applied"

    def worktree_of(self, branch): return next((folder for folder, made in self.w.worktrees.items() if made == branch), None)
    def contains(self, ancestor, head, fetch=False):
        if ancestor == self.w.target:
            return self.w.holds_target(head)
        return ancestor == head or self.w.ancestry is None or (ancestor, head) in self.w.ancestry
    def sync_branch(self, folder, branch, fetch): return "current"
    def take_in(self, folder, branch, last): return "current", self.w.remote.get(branch)

    def branch_head(self, branch, source="remote"):
        if source != "local":
            return self.w.remote.get(branch)
        kept = branch in self.w.made or branch in self.w.local or branch in self.w.worktrees.values()       # there is a local branch
        return self.commit(branch) if kept else self.w.remote.get(branch)
    def local_head(self, branch): return self.branch_head(branch, "local")
    def unpushed(self, branch): return bool(self.w.made.get(branch) or self.w.local.get(branch))
    def holds(self, commit): return True
    def fetch(self, *refs): pass
    def clean_merge(self, commit, first, second): return self.w.merges.get(commit) == first
    def fork_point(self, base, head):
        self.w.fork_bases.append(base)
        return self.w.target if self.w.target and self.w.holds_target(head) else "fork"
    def text_at(self, rev, path): return self.files(rev).get(path)
    def paths_at(self, rev): return sorted(self.files(rev))

    def changed_paths(self, base, head, renames=True):
        before, after = self.files(base), self.files(head)
        return sorted(path for path in {*before, *after} if before.get(path) != after.get(path))


class Command:
    """The command check runner over the worktree: a run does what the world's `command_effects` say to the folder and exits 0, at once."""

    def __init__(self, w): self.w, self.runs, self.done, self.texts = w, 0, {}, {}

    def start(self, handle, folder, command, isolate=False):
        for effect in self.w.command_effects:
            effect(folder, self.runs)
        self.runs += 1
        self.w.command_log.append((str(folder), command))
        code, text = self.w.command_run(str(folder), command) if self.w.command_run else (0, "")
        self.done[handle] = {"exit": code, "head": "", "tail": text[-3000:]}
        self.texts[handle] = text
        return handle

    def output(self, handle): return self.texts[handle]

    def poll(self, handle): return FINISHED if handle in self.done else UNKNOWN
    def result(self, handle): return self.done[handle]
    def stop(self, handle, force=False): return "gone"
    def kill(self, handle): return "gone"
    def age(self, handle): return 0


def number_of(folder):
    """The task number of a worktree folder `.../sp-<number>[-r<n>]`; None for a folder that is no task."""
    found = re.search(r"sp-(\d+)(?:-r\d+)?$", str(folder))
    return int(found.group(1)) if found else None


class Agent:
    """A role answers from `verdicts`: `{(role, subject): (verdict, data)}` for every run, or a list of them, one per run, the last one repeating.
    The subject is the task number, "finding" for a role that runs in a finding's folder, or `pr-<number>` for a role of `pr comments`. `effects` `{(role, subject, run): f(world)}` is what
    a run changes in the world as it starts (run 0 is the first); `prompts` keeps what each run was told."""

    def __init__(self, w, verdicts=None):
        self.w, self.done, self.verdicts = w, {}, verdicts or {}
        self.starts = []        # (role, subject, handle), one per start
        self.prompts = []       # (role, subject, prompt), one per start
        self.models = []        # (role, subject, model), one per start
        self.failures = {}      # {(role, subject, run): the failure of a run that ends `failed`}; a model's `by_model` below says it for that model only
        self.by_model = {}      # {(role, subject, model): (verdict, data, failure)}: every run of the role on that model ends so
        self.prompts_by_handle = {}    # {handle: the prompt of that start}
        self.resumes = []       # (role, subject, the session the start was to resume), one per start
        self.sessions = {}      # {(role, subject, model): the session a run on that model names}; "s" for any other
        self.refuses = set()    # sessions the client will not resume: a run told to resume one ends `failed` at the stage `resume`
        self.gone = {}          # {(role, subject, run): the session of a run whose process is gone with no exit code}
        self.lost_handles = set()
        self.effects = {}       # {(role, subject, run): f(world)} applied as the run starts, run 0 the first
        self.acts = {}          # {(role, subject): [f(folder, run)]} done in the worktree by every run of the role, run 0 the first

    def runs(self, role, subject):
        return len([start for start in self.starts if start[:2] == (role, subject)])

    def answer_of(self, role, subject, run):
        given = self.verdicts.get((role, subject), ("done" if role == "worker" else "go", {}))
        return given if isinstance(given, tuple) else given[min(run, len(given) - 1)]

    def start(self, spec, handle=None):
        role, folder, prompt = spec.role, spec.folder, spec.prompt
        name = folder.rsplit("/", 1)[-1]
        subject = number_of(folder)
        if subject is None and name.startswith("finding-"):
            subject = "finding"
        if subject is None and re.fullmatch(r"pr-\d+", name):
            subject = name      # a role of `pr comments`: the subject is the reference's name
        run = self.runs(role, subject)
        self.starts.append((role, subject, handle))
        self.prompts.append((role, subject, prompt))
        self.models.append((role, subject, spec.model))
        self.resumes.append((role, subject, spec.resume))
        verdict, data = self.answer_of(role, subject, run)
        failure = self.failures.get((role, subject, run))
        if (role, subject, spec.model) in self.by_model:
            verdict, data, failure = self.by_model[(role, subject, spec.model)]
        if spec.resume in self.refuses:
            verdict, data = "failed", {"reason": "the client refused the session"}
            failure = {"kind": "client", "scope": None, "retry_after": None, "stage": "resume", "detail": "no such session"}
        if verdict == "done" and (branch := self.w.worktrees.get(str(folder))):       # a role that hands its work over has committed it
            count = self.w.commits[branch] = self.w.commits.get(branch, 0) + 1
            self.w.made[branch] = commit_name(folder, branch, count)
        if effect := self.effects.get((role, subject, run)):
            effect(self.w)
        if Path(folder).is_dir():       # a role's own files, as a real one leaves them: the engine's folder, outside what it is blamed for
            (Path(folder) / ".vataga").mkdir(exist_ok=True)
            (Path(folder) / ".vataga" / "result.json").write_text("{}")
        for act in self.acts.get((role, subject), ()):
            act(folder, run)
        self.done[handle] = {"verdict": verdict, "data": data, "session": self.sessions.get((role, subject, spec.model), "s"),
                             **({"failure": failure} if failure else {})}
        if (role, subject, run) in self.gone:       # the process is gone with no exit code: the run is lost
            self.lost_handles.add(handle)
            self.done[handle] = {"verdict": "lost", "data": {"reason": "process gone", "exit": None}, "session": self.gone[(role, subject, run)],
                                 "failure": {"kind": "lost", "scope": None, "retry_after": None, "stage": None, "detail": "process gone"}}
        self.prompt = self.prompts_by_handle[handle] = prompt

    def poll(self, handle): return FINISHED if handle in self.done else UNKNOWN
    def result(self, handle): return self.done[handle]
    def lost(self, handle): return "process gone" if handle in self.lost_handles else None
    def stop(self, handle, force=False): return "gone"


REPOSITORY = "demo"
REF1 = Ref(REPOSITORY, "task", "1", "")


def no_skills_machine():
    """A machine file whose engine.toml turns the skill set off: these tests do not depend on what this machine has installed."""
    folder = Path(tempfile.mkdtemp(prefix="engine-test-"))
    (folder / "engine.toml").write_text('[skills]\nadapter = "none"\n[repository_defaults.task_filing]\nparser = "steps"\n')
    return folder / "machine.toml"


LOADED = settings.load(None, machine_file=no_skills_machine(), shipped=shipped.DIR)


# What the workflow `finding` needs to file a task: the command that runs one test, and a test that it sees fail.
RERUN = 'rerun = "rerun {tests}"\n'      # a key of the repository's table


def bug(number):
    """The test of the task `number` of one verdict of `triage`."""
    return {"path": f"tests/bugs/test_bug_{number}.py", "text": "def test_bug():\n    assert False\n"}


def bug_tests_fail(world):
    """Every test of a bug that a command of `world` names fails."""
    world.command_run = lambda folder, command: (1, "".join(f"FAILED {word}::test_bug - boom\n" for word in command.split() if word.startswith("tests/bugs/")))


def build(tmp_path, verdicts=None, loaded=LOADED, titles=None, world=None, parents=True, apart=False):
    """An engine over a world: a fresh one, or `world` shared with the engines of other machines (each has its own folder and state).
    `parents`: the tracker has the optional read `parent_of`; `apart`: its epics are no tasks."""
    world = world if world is not None else World()
    world.titles.update(titles or {})
    tracker = (ApartTracker if apart else ParentTracker if parents else Tracker)(world)
    engine = run.Engine(loaded, REPOSITORY, tracker, Host(world), Git(world, tmp_path), Agent(world, verdicts),
                        state=tmp_path / "state", choose=lambda role, loaded, now, **_: providers.Pick("claude:sonnet"))
    engine.command = Command(world)
    tracker.loaded = lambda: engine.loaded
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