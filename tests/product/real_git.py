"""A world whose git is a real one: a bare `origin`, the repository's checkout and the engine's own `Git` adapter over them; the tracker, the agents and
the pull requests stay the fakes of `world.py`. The examples about merges of the target run on it: what a merge commit is made of is git's to say."""
import subprocess
from dataclasses import replace
from pathlib import Path

from vataga.engine.adapters.git import GitAdapter
from vataga.engine.ports import StaleHead
from tests.product.world import Host

SHARED = "shared.txt"       # the file the target and a task both change when they conflict
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")


def git(folder, *args):
    return subprocess.run(["git", *IDENTITY, "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(folder, path, text):
    """`text` written to `path` of the worktree `folder` and committed; a merge left unfinished there is finished by it."""
    (Path(folder) / path).write_text(text)
    git(folder, "add", path)
    git(folder, "commit", "-q", "-m", f"write {path}")


class Repository:
    """`origin` (bare, target `main`), the engine's checkout `work` of it, and `other`, a clone somebody else delivers from."""

    def __init__(self, root):
        self.origin, self.work, self.other, self.moves = root / "origin.git", root / "work", root / "other", 0
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        git(self.origin, "config", "core.logAllRefUpdates", "true")     # the reflog of a branch is its pushes
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.other)], check=True, capture_output=True)
        git(self.other, "checkout", "-q", "-b", "main")
        commit(self.other, SHARED, "first\n")
        git(self.other, "push", "-q", "origin", "main")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)
        self.adapter = GitAdapter(self.work, "main", root / "worktrees", "origin", "sp-{number}")

    def move_target(self, path=None, text="of the target\n"):
        """Somebody else's delivery: a new commit of `main`, in a file of its own unless `path` names one."""
        self.moves += 1
        git(self.other, "pull", "-q", "origin", "main")
        commit(self.other, path or f"delivered-{self.moves}.txt", text)
        git(self.other, "push", "-q", "origin", "main")

    def move_local_target(self):
        """A delivery into the local `main` of the engine's checkout (a workflow with no code host)."""
        self.moves += 1
        commit(self.work, f"delivered-{self.moves}.txt", "of the target\n")

    def head(self, branch, folder=None):
        found = subprocess.run(["git", "-C", str(folder or self.origin), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], capture_output=True, text=True)
        return found.stdout.strip() or None

    def pushes(self, branch):
        return len(git(self.origin, "reflog", "show", "--format=%H", f"refs/heads/{branch}").splitlines())

    def holds(self, head, commit_, folder=None):
        return subprocess.run(["git", "-C", str(folder or self.origin), "merge-base", "--is-ancestor", commit_, head], capture_output=True).returncode == 0


class RealHost(Host):
    """The code host over `origin`: the heads are the branches' own, a merge makes a merge commit of the target. `appeared` False: it shows no checks yet.
    `late`: {branch: the head its pull request still shows}."""

    def __init__(self, world, repository):
        super().__init__(world)
        self.repository, self.appeared, self.late = repository, True, {}

    def branch_head(self, branch): return self.repository.head(branch)
    def checks(self, head): return self.w.checks_result if self.appeared else "none"

    def pr_for_branch(self, branch):
        found = self.w.prs.get(branch)
        if found is not None and found.state == "open":
            found = self.w.prs[branch] = replace(found, head=self.late.get(branch) or self.branch_head(branch))
        return found

    def open_pr(self, branch, base, title, body):
        self.w.remote[branch] = self.branch_head(branch)
        return super().open_pr(branch, base, title, body)

    def edit_pr(self, pr, body):
        self.w.bodies[self.pr(pr).branch] = body
        return True

    def merge(self, pr, head):
        found, origin = self.pr(pr), self.repository.origin
        if self.branch_head(found.branch) != head:
            raise StaleHead(f"the pull request #{pr} is not at {head}")
        old = self.branch_head(found.base)
        tree = git(origin, "merge-tree", "--write-tree", old, head).splitlines()[0]
        made = git(origin, "commit-tree", tree, "-p", old, "-p", head, "-m", f"Merge pull request #{pr}")
        git(origin, "update-ref", f"refs/heads/{found.base}", made, old)
        self.w.prs[found.branch] = replace(found, state="merged", merge_commit=made)
        return True

    def first_parents(self, sha, count):
        return git(self.repository.origin, "rev-list", "--first-parent", f"--max-count={count + 1}", sha).splitlines()[1:]
