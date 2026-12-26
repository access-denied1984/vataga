"""What the engine needs from the outside: a tracker (tasks), a code host (branches' PRs, checks, merge), and the facts
it reads from them before every decision.

Nothing is kept between decisions: `read_facts` asks again each time. Every action that changes the outside first
looks whether it is already done (a status already set, a PR already open, a PR already merged at that head).
"""
from dataclasses import dataclass
from typing import Callable, Protocol

from ..ports.tracker import TrackerError

CHECKS = ("passed", "failed", "pending", "none")
PURE = {"closing_reference", "supports"}      # port methods answered from what the adapter holds: no request, so a busy account does not matter


class MissingLabels(TrackerError):
    """`Tracker.split` or `Tracker.create_task` wanted labels the repository lacks (`names`, in the order asked); nothing was created, no label either."""
    write = "none"

    def __init__(self, names):
        self.names = list(names)
        super().__init__("the repository lacks the labels " + ", ".join(repr(name) for name in self.names))


class StaleHead(Exception):
    """A merge was asked for a head that is no longer the PR's head; nothing was merged."""


class IncompleteRead(Exception):
    """A paged read could not be finished: what was read is not the whole, so no decision is made on it. `rate_limited_until`: the time the
    source named when a refusal for the rate cut the read (epoch seconds), else None."""
    rate_limited_until = None


class NotFetched(Exception):
    """A git call without a fetch wanted a commit or a branch the local refs do not hold; `ref` is what a fetch must bring."""

    def __init__(self, ref, message=""):
        super().__init__(message or f"{ref} is not fetched")
        self.ref = ref


class RemoteMoved(Exception):
    """A push was asked over a remote head that is not the expected one; nothing was pushed."""
    write = "none"


class PushRefused(Exception):
    """The remote refuses the push though its head is the expected one (a protected branch, a hook); nothing was pushed."""
    write = "none"


class PushContentRefused(PushRefused):
    """The remote refuses the push for what its commits hold, such as a secret: only writing them anew helps."""


class PushUnknown(Exception):
    """A push failed with no rejection from the remote (a lost connection or answer): the remote may or may not hold it."""
    write = "unknown"


class LockTimeout(Exception):
    """The integration lock stayed held for the whole wait; nothing was done."""


@dataclass(frozen=True)
class Task:
    number: int
    title: str
    state: str                  # open | closed
    status: str | None          # the tracker status of an open task (e.g. ready), None when it has none
    url: str = ""
    body: str = ""              # the task's text
    updated: str = ""           # the tracker's last-change mark of the task, as the list of the queue gives it ("" when it has none)
    labels: tuple = ()          # all the label names of the task
    created: str = ""           # ISO time the task was created ("" when the tracker does not say)
    open_blockers: int | None = None    # open issues blocking it; None: the tracker does not say
    blockers_total: int | None = None   # all blocked-by edges, open or closed; changes when an edge is added or removed
    subtasks: int | None = None         # sub-issues it holds; > 0: an epic; None: the tracker does not say


@dataclass(frozen=True)
class Epic:
    id: str                     # the tracker's name of the epic: a reference's id, so it never holds `/` and never starts with `.`
    title: str
    state: str                  # open | closed
    status: str | None          # the tracker status of an open epic, None when it has none
    url: str = ""
    body: str = ""              # the epic's text
    updated: str = ""           # the tracker's last-change mark of the epic, as the list of the queue gives it ("" when it has none)
    labels: tuple = ()          # all the label names of the epic


@dataclass(frozen=True)
class QueueEntry:
    kind: str                   # "task" | "epic": a task's number and an epic's id never collide
    task: "Task | None" = None
    epic: "Epic | None" = None


def subject_id(subject) -> str:
    """The number of a task or the id of an epic, as the text of a reference's id."""
    return subject.id if isinstance(subject, Epic) else str(subject.number)


@dataclass(frozen=True)
class Pr:
    number: int
    state: str                  # open | closed | merged
    head: str                   # the head commit
    base: str                   # the base branch
    branch: str
    url: str = ""
    title: str = ""
    author: str = ""
    draft: bool = False
    head_repo: str = ""         # owner/name of the repository the head branch lives in ("" when it is gone)
    updated: str = ""           # the code host's last-change mark of the PR
    requested: tuple = ()       # logins of the requested reviewers (teams are not counted)
    merge_commit: str = ""      # the commit a merged PR left on its base ("" while it is not merged or the host does not say)
    commits: int = 0            # how many commits the PR has (0: not read)
    body: str | None = None     # the PR's text ("" when it has none); None when the host does not say


@dataclass(frozen=True)
class Comment:
    id: str
    author: str
    body: str
    updated: str
    bot: bool


@dataclass(frozen=True)
class Thread:
    id: str                     # "conversation" is the PR's general comments
    path: str | None
    line: int | None
    resolved: bool
    comments: tuple             # Comment values, oldest first


@dataclass(frozen=True)
class Mention:
    id: str                     # "<where>-<comment id>"
    where: str                  # issue | review
    number: int                 # the issue or PR the comment is on
    author: str
    body: str
    url: str
    updated: str


@dataclass(frozen=True)
class Facts:
    task: Task | None           # None for a reference that is no task (a PR, a mention, an epic)
    head: str | None            # a task's: the commit of its local branch, else the head of the remote one; any other reference's: the head of its PR, else of its branch; None without a branch
    base: str                   # the PR's base branch, else the repository's
    pr: int | None              # the PR's number
    checks: str                 # one of CHECKS, for `head`
    closed: bool                # the task is closed
    base_ahead: int = 0         # commits the base has that the branch has not (0 without git or branch)
    conflict: bool = False      # the branch's worktree holds an unfinished base merge with conflicts
    wanted: str = ""            # the base the task should be on now: the branch of the blocker that holds the others, or the one it began on, else the repository's ("": not read)
    blocked: tuple = ()         # what holds the task back (numbers): blockers with no open PR, or whose open PR the base does not hold or that hold nothing of each other; or why they cannot be read (text)
    threads: tuple = ()         # Thread values of the PR's unresolved threads, all of them
    needs_work: tuple = ()      # sorted (thread id, comment id, updated) of the comments needing work
    reviewed: bool = False      # a review of this head is there already: mine by hand, or the owner's no for it
    commit: str | None = None   # the local HEAD of the reference's worktree (None without one)
    fork: str | None = None     # `git merge-base <base> <head>`: where the head left the base; read when a `per` of the workflow names `change` (None: not read, or unknown)
    title: str = ""              # what the reference is called (the task's title)
    url: str = ""                # where to see it
    mention: "Mention | None" = None    # the comment a mention reference is about (None once it is deleted)
    finding: str = ""           # the text form of the finding a finding reference is about (findings.text)
    remainder: str = ""         # the text of the remainder a remainder reference is about
    target: str = ""            # the repository's target for this task: the branch its step `branch` journalled ("": not resolved yet, or not read)
    checkout_busy: bool = False     # the checkout a local merge updates is not on the target or has changes (read only for a workflow with a step that waits on it)
    changed_paths: tuple = ()       # the paths the head changes against the base (`git diff --name-only base...head`; read only for a workflow whose expressions name `touched`)
    epic: str | None = None         # the id of the epic in the queue (and not delivered) whose branch the task is delivered into, when the setting `epic_branch` is on
    in_epic_branch: bool = False    # the task is delivered into its epic's branch (the epic has chosen it): its statuses and closing wait for the epic
    epic_branch_ready: bool = False     # the epic's branch exists where the workflow reads its base from
    earlier_members_pending: bool = False   # an earlier member of the task's epic (blockers first, ties by number) is open and not in the epic branch
    members_open: tuple = ()        # an epic: the numbers of its open tasks
    members_in: tuple = ()          # an epic: the numbers of the tasks delivered into its branch (read from their journals), open or not
    scenario_tags: tuple = ()       # the effective tags of the selected scenarios (filled only while surfaces are chosen; empty elsewhere)
    members_set: str = ""           # an epic: `<number>:<state>,…` of all its tasks, open or closed, sorted by number
    wait_note: str = ""             # why a wait on a fact of `waits` is held, for the row that shows it (an epic: the tasks it waits for)
    no_setup: bool = True           # the repository has no `setup` command (or the workflow lists no step `setup`): the step counts done
    setup_mark: str = ""            # the sha256 of the current `setup` command when the worktree's marker holds exactly that, else ""
    origin: int | None = None       # the number of the task a reference that is no task came from (a remainder's source task, the task whose role gave a finding); None otherwise
    origin_epic: str | None = None  # the epic of the origin task when the reference recorded it; None: not recorded
    branch: str | None = None       # a task's branch: the journal's name, else a fresh restart's new name, else the title's (`works_on.round_of`); None for a reference that is no task
    folder: str | None = None       # the folder of the task's worktree for the round it is in (`Git.folder(number, n)`); None for a reference that is no task
    remote_head: str | None = None      # the head of a task's remote branch; None with none (and for a local workflow)
    steps_left: int = 0         # steps of the task's plan not done (0 without a plan)
    step_tries: int = 0         # worker runs given the current step in this round since its last passed step tests
    steps_bound: bool = False   # the round's uncounted visits of the worker are below the plan's steps times `steps.tries`
    steps_tries: int = 0        # the setting `steps.tries` (read for a workflow that names a fact of steps)
    pr_open: bool = False          # the PR of `pr` is open (`pr` also names a merged or a closed one)
    engine_commit: str = ""    # the commit of the code the serving process runs (set by `run.read`; "" outside a daemon or a core)
    now: str = ""                # when the facts were read, ISO (set by `run.read`)
    filing_problems: tuple = ()     # the `says` of each rule of the filing contract the task breaks (read only for a workflow that names a fact of it)
    subject: "Task | Epic | None" = None    # what the reference works on: its task or its epic (the task when not given); what the shared consumers read

    def __post_init__(self):
        if self.subject is None and self.task is not None:
            object.__setattr__(self, "subject", self.task)

    @property
    def members_pending(self) -> tuple:
        return tuple(n for n in self.members_open if n not in self.members_in)

    @property
    def members_not_ready(self) -> bool:
        """An epic is not ready while one of its open tasks is not in its branch, and while no task is."""
        return bool(self.members_pending) or not self.members_in

    @property
    def checks_pending(self) -> bool:
        return self.checks == "pending"

    @property
    def unreviewed(self) -> bool:
        return not self.reviewed


@dataclass(frozen=True)
class MergePlan:
    """What `Git.prepare_merge` found under the integration lock."""
    old: str                    # the target head read under the lock
    new: str | None             # the built merge commit (None unless `outcome` is "ready")
    outcome: str                # ready | already | behind | conflict | busy


@dataclass(frozen=True)
class Kept:
    """What `Git.keep_work` made of the files a run left in no commit."""
    commit: str | None                    # None when only new files were left
    paths: int                            # how many files the commit changes
    left: tuple[str, ...]                 # the new files that are in `ref`
    ref: str | None


class KeepFailed(Exception):
    """`Git.keep_work` could not commit: nothing was committed and the files stay where they are; `why` is the reason."""

    def __init__(self, why):
        super().__init__(why)
        self.why = why


class NotifyError(Exception):
    """A notification was not sent; the message says why. Nothing is marked sent."""


@dataclass(frozen=True)
class Tap:
    qid: str
    option: str
    user: int


class Notify(Protocol):
    def send(self, item: dict, open_url: str) -> list[dict]: ...      # item: ItemJson; [{chat, message}] per owner; NotifyError when it fails
    def taps(self, timeout: int) -> list[Tap]: ...                    # the owner's button taps; [] for an adapter without taps
    def close(self, qid: str, sent: list[dict], text: str) -> None: ...   # remove the buttons of the messages `sent`, show `text`


class Tracker(Protocol):
    def task(self, number: int) -> Task: ...
    def queue(self) -> list[QueueEntry]: ...                         # the tracker's queue in its own order, tasks and epics typed
    def set_status(self, number: int, event: str) -> bool: ...       # to the status the settings map `event` to; False when already there
    def blockers(self, number: int) -> list[int]: ...                # the numbers of the tasks that still block this one
    def add_blocker(self, number: int, blocker: int) -> bool: ...    # `blocker` blocks `number`; False when the edge is there already (a write is read back)
    def blocking(self, number: int) -> list[int]: ...                # the numbers of the open tasks that `number` blocks
    def close(self, number: int, reason: str) -> bool: ...           # close the task with `reason` (the setting close_reason), read back; False when already closed
    def closing_reference(self, number: int) -> str: ...             # the words for a PR body that make the tracker close the task on merge ("" when it has none)
    def epic(self, id: str) -> Epic: ...                              # TrackerError when it cannot be read
    def epic_tasks(self, id: str) -> list[int]: ...                  # the numbers of the tasks an epic groups, open or closed; [] for an id that is no epic
    def epic_members(self, id: str) -> list[Task]: ...               # the tasks an epic groups, open or closed, in the tracker's order, with the row counts it gives; [] for an id that is no epic; TrackerError on a failed read
    def epic_of(self, number: int) -> str | None: ...                # the id of the epic the task is a sub-task of; None for a task in none; TrackerError on a failed read
    def parent_of(self, number: int) -> int | None: ...              # optional: the task this one is a part of; None for none; TrackerError on a failed read
    def set_epic_status(self, id: str, event: str) -> bool: ...      # as `set_status`, for an epic
    def close_epic(self, id: str, reason: str) -> bool: ...          # as `close`, for an epic
    def split(self, number: int, tasks: list[dict]) -> list[int]: ...   # create `tasks` ({title, body, labels?: [name]}) as sub-tasks of `number`; one already there (same title) is not made again; their numbers; MissingLabels(names) before anything is made when the repository lacks a wanted label (one read of its labels; none is created)
    def create_task(self, title: str, body: str, labels: tuple = ()) -> int: ...   # create a task with these label names, whatever tasks have this title; its number; MissingLabels(names) before anything is made when the repository lacks a wanted label; TrackerError on failure
    def attach(self, parent: int | str, child: int) -> bool: ...           # make `child` a sub-task of `parent`; False when it is one already; TrackerError on failure
    def mentions(self, me: str, since: str) -> list[Mention]: ...     # the comments changed since `since` that name `@me`, not mine, not bots'
    def mention(self, id: str) -> Mention | None: ...                 # None when deleted; TrackerError on a failed read
    def open_labelled(self, label: str) -> list[Task]: ...            # the open issues (no PRs) that carry the label, all pages; TrackerError on a failed read
    def comment(self, number: int, text: str) -> int: ...             # post `text` on the task and read it back; the id of the comment; TrackerError when it is not there
    def find_marked(self, marker: str) -> list[int]: ...              # the numbers of the open or closed issues whose body holds `marker`, created by the engine's account; TrackerError on a failed read


class Answers(Protocol):
    """Optional on a tracker or a host: what a list read answers of the single reads."""
    def lists(self) -> list[tuple[str, tuple]]: ...                 # list methods a pass calls besides the workflows' (a plugin's board, relations)
    def answers(self, method: str, args: tuple, result) -> dict[tuple[str, tuple], object]: ...
                                                                     # the single reads `method(*args)` having answered `result` answers: `{(method, args): value}`


class Metered(Protocol):
    """Optional on a tracker or a host whose transport counts its own requests; one that is not is spent per port call."""
    def set_meter(self, meter: "Meter") -> None: ...                  # the transport reports every request it makes to `meter`


class Meter(Protocol):
    """What a `Metered` transport calls, `method` the HTTP method and `reads` whether the request only reads."""
    def __call__(self, method: str, reads: bool) -> None: ...       # before each request: returns, or raises `RateLimited` and the request is not sent; never waits
    def seen(self, status: int, headers: dict) -> None: ...         # after each answer, header names in lower case: keeps what is left of the rate, ends a busy
    def unchanged(self, method: str, reads: bool) -> None: ...      # after an answer that proves the request wrote nothing (a 4xx, a refusal for the rate) and only
                                                                     # then: with no answer or a 5xx the request stays counted as a change of its write


class CodeHost(Protocol):
    def pr_for_branch(self, branch: str) -> Pr | None: ...
    def open_pr(self, branch: str, base: str, title: str, body: str) -> Pr: ...   # the open PR of the branch; created only when there is none
    def edit_pr(self, pr: int, body: str) -> bool: ...                # set the PR's body; False when it has this text already
    def merge(self, pr: int, head: str) -> bool: ...   # only if the PR's head is `head` (else StaleHead); False when merged at it already
    def retarget(self, pr: int, base: str) -> bool: ...                # move the PR onto `base`; False when it is there already
    def close_pr(self, pr: int, note: str) -> bool: ...              # comment `note`, close, read back; False when it was closed already
    def checks(self, head: str) -> str: ...
    def branch_head(self, branch: str) -> str | None: ...
    def default_branch(self) -> str: ...
    def me(self) -> str: ...                                          # the login the engine acts as
    def pr(self, number: int) -> Pr: ...
    def open_prs(self) -> list[Pr]: ...
    def threads(self, pr: int) -> list[Thread]: ...                   # IncompleteRead on any page failure
    def reviews_by(self, pr: int, me: str) -> list[dict]: ...         # [{id, commit, body, state}] of my reviews, all pages
    def post_review(self, pr: int, head: str, draft: dict, marker: str) -> str: ...   # the review id; my review holding `marker` is returned without posting; ValueError for an invalid draft before any call
    def reply(self, pr: int, thread_id: str, body: str, marker: str) -> str: ...   # the new comment's id; my comment holding `marker` already in the thread is returned without posting
    def resolve(self, pr: int, thread_id: str) -> bool: ...           # False when the thread is resolved already (nothing is called)
    def first_parents(self, sha: str, count: int) -> list[str]: ...  # the first parents after `sha` (not `sha` itself), oldest last, `count` of them at most (the host's history: no fetch needed)
    def supports(self) -> frozenset[str]: ...                         # the names of the methods above the host implements (GitHub: all); a step or fact that needs one the host lacks cannot be enabled


def host_methods():
    """The names of the methods of the `CodeHost` port (`supports` itself not counted)."""
    return tuple(name for name in vars(CodeHost) if not name.startswith("_") and name != "supports" and callable(vars(CodeHost)[name]))


def supports_of(host):
    """What `host` implements: its `supports()`, every method of the port for a host that does not say."""
    say = getattr(host, "supports", None)
    return frozenset(say()) if callable(say) else frozenset(host_methods())


class Git(Protocol):
    def folder(self, number: int, n: int = 1) -> str: ...             # the folder of the task's worktree: the folder template for `n` = 1, with "-r{n}" after it for a fresh round
    def exists(self, branch: str) -> bool: ...        # the branch is on the remote
    def holds(self, commit: str) -> bool: ...         # the local repository holds the commit (no request)
    def tracked(self, branch: str) -> bool: ...       # the branch is among the remote-tracking refs the last fetch left (no request)
    def prepare(self, branch: str, folder: str, base: str | None = None, base_from: str = "remote", fetch: bool = True) -> str: ...   # the folder of the worktree of `branch` (made at `folder`, started from `base`; `base_from` remote | local; `git fetch` only when `fetch`); created only when missing
    def branches(self, pattern: str, where: str, fetch: bool) -> list[tuple[str, int]]: ...   # (name, commit unix time) of the branches matching `pattern` on the remote or the local ones
    def branch_head(self, branch: str, where: str) -> str | None: ...   # the commit of a local or remote-tracking branch, no worktree involved
    def local_head(self, branch: str) -> str | None: ...              # the commit of the local branch of a task, its head; None without the branch
    def worktree_of(self, branch: str) -> str | None: ...             # the folder of the branch's worktree; None without one
    def worktree(self, branch: str, folder: str, start: str, fetch: bool = True) -> str: ...   # the folder of the branch's worktree, made at `folder` from `start` when missing
    def checkout_detached(self, start: str, folder: str, fetch: bool = True) -> tuple[str, str]: ...   # `(folder, commit)`: a detached worktree at the head of the ref `start`
    def sync_branch(self, folder: str, branch: str, fetch: bool) -> str: ...      # the worktree `folder` (no tracked file changed) fast-forwarded to the remote `branch`: synced | current | diverged | missing
    def take_in(self, folder: str, branch: str, last: str | None) -> tuple[str, str | None]: ...   # fetches the remote branch and takes it into the worktree; `last` is the head the engine pushed last, None before its first push; ("missing" | "current" | "forward" | "merged" | "conflict" | "rewritten" | "dropped", the remote head it read)
    def ensure_branch(self, name: str, start: str, publish: bool) -> bool: ...   # the epic branch at `start` when missing (`publish`: on the remote, which is then the source of truth); True when made. The caller holds the integration lock
    def commit(self, branch: str) -> str | None: ...                  # the local HEAD of the branch's worktree; None without a worktree
    def status_outside(self, folder: str, keep: str) -> list[str]: ...   # the paths `git status --porcelain --untracked-files=all` lists outside the directory `keep`
    def keep_work(self, folder: str, branch: str, message: str, ref: str) -> Kept | None: ...
    # None when HEAD is not `branch`. Commits, with the engine's identity, the changes of tracked files and what is staged, and ends an open merge. Writes the other new files
    # (ignored ones and `.vataga/` aside) as a commit into the local `ref` and leaves them in the folder. A new folder that is a repository of its own is not kept.
    # Raises KeepFailed(why) with nothing committed: an unmerged file, a file git cannot read, an added line that starts with `<<<<<<<` or `>>>>>>>`, a hook
    def discard(self, folder: str, found: list[str] = ()) -> int: ...      # restores the tracked files and removes the untracked ones, `.vataga/` and ignored files aside; the `found` paths, dirty before the run, stay; how many paths
    def clean(self, folder: str, keep: list[str]) -> list[str]: ...   # removes the untracked, not ignored files of `folder` outside the paths `keep` (git clean -fd); the paths removed
    def base_ahead(self, branch: str, base: str | None = None, base_from: str = "remote", fetch: bool = True) -> int: ...   # how many commits the base has that `branch` has not
    def commits_ahead(self, branch: str, base: str | None = None, base_from: str = "remote") -> int | None: ...   # commits of `branch` not on its remote branch (without one: since `base`, on no remote branch); None without a worktree; no fetch
    def merge_base(self, folder: str, base: str | None = None, base_from: str = "remote", fetch: bool = True) -> str: ...   # merged | conflict (the conflict is left in the folder for an agent)
    def clean_merge(self, commit: str, first: str, second: str) -> bool: ...   # `commit` has exactly these parents in this order, and the tree of `git merge-tree --write-tree first second`
    def resolution(self, of: str, base_commit: str, commit: str) -> tuple[str, str, str]: ...   # (the tree git merges `of` and `base_commit` into by itself, its conflict messages, `git diff tree commit`)
    def unpushed(self, branch: str) -> bool: ...     # the local `branch` has a commit the remote lacks (False without the branch); no worktree needed, no fetch
    def push(self, folder: str, expected_remote_head: str | None) -> bool: ...   # never forces; RemoteMoved when the remote head differs, PushRefused when the remote refuses over the expected head, PushUnknown
    def remove(self, branch: str | None, folder: str) -> None: ...    # removes the worktree of `branch` (else at `folder`) and the local branch; a detached worktree has `branch` None
    def conflict(self, branch: str) -> bool: ...                      # a merge is open in the branch's worktree (`MERGE_HEAD`), resolved or not
    def outgoing(self, folder: str, expected_remote_head: str | None) -> list[str]: ...   # the texts a push would publish (branch, commit messages)
    def main_checkout(self) -> str: ...                               # the repository's own checkout: where a local merge into the target is shown
    def integration_lock(self, wait: float): ...                      # a context manager: the lock of every write to a target (LockTimeout after `wait` seconds)
    def checkout_busy(self, target: str, checkout: str) -> bool: ...  # `checkout` is not on `target` or has changes
    def prepare_merge(self, target: str, head: str, message: str, up_to_date: bool, checkout: str) -> MergePlan: ...   # under the lock; writes no ref
    def apply_merge(self, target: str, old: str, new: str, checkout: str) -> str: ...      # applied | moved | checkout not updated
    def recover_merge(self, target: str, old: str, new: str, checkout: str) -> str: ...    # applied | not applied | checkout not updated
    def checkout_state(self, target: str, checkout: str) -> bool | None: ...   # None: `checkout` is not on `target`; else whether its files are the target's head
    def contains(self, ancestor: str, head: str, fetch: bool) -> bool: ...       # `head` has the commit `ancestor` in its history (`git fetch` first only when `fetch`)
    def changed_paths(self, base: str, head: str, renames: bool = True) -> list[str]: ...   # `git diff --name-only <base>...<head>`: the paths `head` changes since it left `base`; `renames=False` (`--no-renames`): a moved file is its old path and its new path
    def paths_at(self, rev: str) -> list[str]: ...                    # the paths of the files at the commit `rev`; fails on a commit that is not held
    def text_at(self, rev: str, path: str) -> str | None: ...         # `git show <rev>:<path>`; None when no file is there
    def fork_point(self, base: str, head: str) -> str: ...            # `git merge-base <base> <head>`
    def changed_lines(self, base: str, head: str, path: str) -> list[tuple[int, int]]: ...   # `git diff -U0 <base>...<head> -- <path>`: the `(first, last)` lines `head` changes, as numbered in `base` and as numbered in `head` (both kinds in one list)
    def fetch(self, *refs: str) -> None: ...                          # `git fetch <remote> <refs>`
    def checkout_commit(self, fetch_ref: str, commit: str, folder: str, fetch: bool = True) -> str: ...   # a detached worktree at exactly `commit`; with `fetch` False the commit is checked against `refs/vataga/fetched/<fetch_ref>` and NotFetched is raised when it is not held
    def build_merge(self, base: str, head: str, message: str) -> str | None: ...   # a merge commit of exactly `base` and `head`, written to no ref; None on conflict
    def push_merge(self, target: str, expected: str, new: str) -> bool: ...   # `new` over the remote `target` that holds exactly `expected`; RemoteMoved, PushRefused, PushUnknown
    def push_branch(self, name: str, source: str, expected: str | None) -> bool: ...   # the commit `source` as the remote branch `name`, over exactly `expected`; False when it is there; RemoteMoved, PushRefused, PushUnknown
    def merge_outgoing(self, target: str, new: str) -> list[str]: ...         # the texts `push_merge` would publish (branch, messages of the commits the remote lacks)


def stacking(tracker, host, git, number, default, stack=True, wait=True, epic=None, stack_in_epic=False, branch_of=None, begun_on=None, fetch=False):
    """(wanted, blocked): the base wanted and the blockers held; `_stack` without the read flag.

    `default`: the target branch (the epic's branch when `epic` has one). `stack`: base on the open blocker whose head
    holds the other open blockers' heads (`git.contains`); `wait`: name the blockers held (no open PR, or not held by the
    base). `epic`, `stack_in_epic`, `branch_of`: members of an epic stack on the branch `branch_of(blocker)` gives.
    `begun_on`: the base a begun round keeps. `fetch`: read ancestry after a `git fetch`.
    """
    return _stack(tracker, host, git, number, default, stack, wait, epic, stack_in_epic, branch_of, begun_on, fetch)[:2]


def _stack(tracker, host, git, number, default, stack=True, wait=True, epic=None, stack_in_epic=False, branch_of=None, begun_on=None, fetch=False):
    """(wanted, blocked, read): `read` is False when a read failed. Choose an open blocker whose current head contains all the other open blockers.

    A begun round keeps its base (`begun_on`: the target, or the branch of a blocker
    while that PR is open; a PR that is closed, not gone, sends it back to the target) and still reads its blockers: it names as held each one
    whose code that base does not hold. Ancestry is read from the local commits
    unless `fetch`: a head not fetched yet is not held. A failed read never chooses
    a guessed base: a task begun on a blocker keeps `begun_on`.
    """
    if epic is not None and epic.branch:
        default = epic.branch
    if not stack and not wait and epic is None:
        return default, (), True
    base, base_head, base_closed = default, None, False
    kept = begun_on if stack and begun_on and begun_on != default else default
    try:
        if stack and begun_on and begun_on != default:
            pr = host.pr_for_branch(begun_on)
            if pr is not None and pr.state == "open":
                base, base_head = begun_on, pr.head
            elif pr is not None:        # closed or merged, not gone: it never re-stacks on another blocker
                base_closed = True
        blockers = sorted(tracker.blockers(number))
        branch_of = branch_of or (lambda blocker: None)
        offered, held = {}, []
        undelivered = [b for b in blockers if epic is not None and epic.member(b) and not epic.delivered(b)]
        for blocker in blockers:
            if epic is not None and epic.member(blocker):
                if blocker in undelivered:
                    name = branch_of(blocker) if stack_in_epic and stack and not epic.local else None
                    pr = host.pr_for_branch(name) if name else None
                    if pr is not None and pr.state == "open":
                        offered[blocker] = pr
                    else:
                        held.append(blocker)
            elif epic is not None and epic.local:
                if not epic.done(blocker):
                    held.append(blocker)
            else:
                name = branch_of(blocker)
                pr = host.pr_for_branch(name) if name else None
                if pr is not None and pr.state == "open":
                    offered[blocker] = pr
                else:
                    held.append(blocker)
    except Exception as error:      # an unreadable blocker (another repository, a failed read) is not "no blocker"
        return kept, ((f"blockers unreadable: {error}",) if wait else ()), False
    chosen = base
    if stack and offered:
        try:
            if base_head is not None:       # begun on a blocker: its PR holds the other's head, or that code is missing
                held.extend(blocker for blocker, pr in offered.items() if pr.branch != base and not git.contains(pr.head, base_head, fetch))
            elif begun_on == default or base_closed:       # begun on the target, or on a blocker whose PR is closed: it holds the code of no open PR
                held.extend(offered)
            else:
                holder = next((candidate for candidate in offered.values()
                               if all(other is candidate or git.contains(other.head, candidate.head, fetch) for other in offered.values())), None)
                if holder is None:
                    held.extend(offered)
                else:
                    chosen = holder.branch
        except Exception as error:
            return kept, ((f"blockers unreadable: {error}",) if wait else ()), False
    return chosen, (tuple(sorted(held)) if wait else ()), True


def remote_head_of(host, pr, branch):
    """The head of the remote branch `branch` whose pull request is `pr`, None with none. An open or merged pull request names it (a merged one also when
    the branch is deleted); a closed one stays at the head it was closed on, so the branch is read."""
    if pr is not None and pr.state in ("open", "merged"):
        return pr.head
    return host.branch_head(branch) if branch else None


def read_facts(tracker, host, number, branch, base=None, git=None, stack=False, host_checks=True, wait=None,
               target=None, base_from="remote", fetch=True, epic=None, subject=None, stack_in_epic=False, branch_of=None, begun_on=None, local_head=False):
    """The facts of task `number` and of the PR of `branch` (None: the task has no branch yet), read now. `stack`: a task
    not begun yet is based on the branch of the blocker whose open PR holds the heads of the other blockers' open PRs; a begun one
    keeps its base (the setting `stack_on_blockers`); `wait` (default: as `stack`)
    holds a task back while a blocker has no open PR (the setting `wait_for_blockers`). `target`: the task's target branch as its
    journal holds it ("" when not resolved yet); None reads the repository's `base`, else the code host's default branch as before.
    `base_from` and `fetch` go to every git call that reads the base (not to the ancestry read of stacking: a head not fetched yet is not held). `epic`: the task is delivered into its epic's branch (epics.Route).
    `subject`: an epic read already (a reference to an epic: `number` is not asked of the tracker's tasks).
    `stack_in_epic`: a member of an epic is based on the branch of its blocker whose open PR holds the heads of the PRs of its other open blockers (it waits when none holds the others; a blocker without a PR is waited for but does not move the member off the open member blocker's branch).
    `branch_of`: the name of a blocker's branch (see `stacking`). `local_head`: the head is the commit of the local branch where there is one (a task's),
    and the checks are asked for only once that commit is pushed."""
    task = subject if subject is not None else tracker.task(number)
    if base_from == "local":
        return local_facts(tracker, task, branch, base, git, target, epic, stack if wait is None else wait)
    pr = host.pr_for_branch(branch) if branch else None
    remote = remote_head_of(host, pr, branch)
    head = pr.head if pr else remote
    if local_head and branch:
        head = (git.local_head(branch) if git else None) or remote or head
    default = target if target is not None else (base or host.default_branch())
    if epic is not None and epic.target:
        default = epic.target
    wanted, blocked, read = _stack(tracker, host, git, number, default, stack, stack if wait is None else wait, epic, stack_in_epic, branch_of, begun_on) \
        if (stack or wait or epic is not None) and git is not None else (default, (), True)
    if not read and pr:             # a failed read never moves a PR that exists
        wanted = pr.base
    own = pr.base if pr else wanted
    return Facts(task=task if isinstance(task, Task) else None, subject=task, head=head, base=own,
                 pr=pr.number if pr else None, pr_open=bool(pr and pr.state == "open"), checks=host.checks(head) if head and host_checks and (not local_head or head == remote) else "none", remote_head=remote,
                 closed=task.state == "closed",
                 base_ahead=git.base_ahead(branch, own, base_from, fetch) if git and branch and own else 0,
                 conflict=git.conflict(branch) if git and branch else False, wanted=wanted, blocked=blocked,
                 commit=git.commit(branch) if git and branch else None, target=default or "")


def local_facts(tracker, task, branch, base, git, target, epic=None, wait=False):
    """The facts of a task of a workflow with `base_from = "local"`: no code host is asked. The head is the local branch's (None before it exists),
    there is no PR and the checks come from the command; the target is the journalled one, else the repository's `base` ("" when none is known)."""
    default = target if target is not None else (base or "")
    if epic is not None and epic.target:
        default = epic.target
    wanted, blocked = stacking(tracker, None, git, int(subject_id(task)), default, False, wait, epic) if epic is not None else (default, ())
    head = git.branch_head(branch, "local") if branch else None
    return Facts(task=task if isinstance(task, Task) else None, subject=task, head=head, base=wanted, pr=None, checks="none", closed=task.state == "closed",
                 base_ahead=git.base_ahead(branch, wanted, "local", False) if branch and wanted else 0,
                 conflict=git.conflict(branch) if branch else False, wanted=wanted, blocked=blocked,
                 commit=git.commit(branch) if branch else None, target=default)


def blocked_reason(blocked) -> str:
    """The wait of a task held back: `blocked by #1, #2` for blockers, the text itself for a read that failed."""
    numbers = ", ".join(f"#{b}" for b in blocked if isinstance(b, int))
    return "; ".join(([f"blocked by {numbers}"] if numbers else []) + [b for b in blocked if isinstance(b, str)])
