"""The engine's `Git` port on real git: one branch and one worktree per task, the base merged in by git, a push that
never forces, and cleanup after the task ends.

Names follow the repository's: folder `<root>/sp-<number>`; the branch's name is made by the step `branch` (`branches.py`). Every
action first looks whether it is already done, so a repeated call after a crash changes nothing.
"""
import fcntl
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from ...adapters.github.git_tools import CONTENT_REFUSALS, classified, git as run_git
from .. import targets
from ..ports import KeepFailed, Kept, LockTimeout, MergePlan, NotFetched, PushContentRefused, PushRefused, PushUnknown, RemoteMoved

FETCHED = "refs/vataga/fetched"      # where the git source's pass keeps each ref a step wanted
IDENTITY = ("-c", "user.name=vataga", "-c", "user.email=vataga@localhost")   # only when git has none
# what `git push` writes to stderr when the server took nothing; a failure with none of these may have written
REMOTE_RULES = ("protected branch", "GH006", "hook declined")     # the remote's own rule: refused, wherever its head is
REJECTIONS = ("! [rejected]", "! [remote rejected]", "(non-fast-forward)", "(stale info)", "(fetch first)", *REMOTE_RULES)


def connect(settings, repository, host=None):
    """The `Git` port of `repository`: its path, base (else the code host's default branch), worktree directory, folder
    template and remote, all from the settings (the shipped values are `repository_defaults` in defaults.toml)."""
    key = lambda name: f"repositories.{repository}.{name}"
    path = Path(settings.value(key("path"), ".")).expanduser()
    base = settings.value(key("base"))      # a name, a glob or unset: the target of a task is resolved by `targets` and journalled
    root = settings.value(key("worktrees")) or path.resolve().parent / f"{path.resolve().name}-worktrees"
    return GitAdapter(path, base, Path(root).expanduser(), settings.repository_value(repository, "remote"),
                      settings.repository_value(repository, "folder"))


def status_entries(folder, keep):
    """`(path, source)` of each entry `git status --porcelain --untracked-files=all` lists in `folder` outside the directory `keep`; `source` is the path a
    rename moved it from, else None."""
    out = subprocess.run(["git", "-C", str(folder), "status", "--porcelain", "-z", "--untracked-files=all"],
                         check=True, capture_output=True, text=True).stdout
    entries, found = out.split("\0"), []
    while entries:
        entry = entries.pop(0)
        if len(entry) < 4:
            continue
        source = None
        if "R" in entry[:2] or "C" in entry[:2]:        # a rename or copy is followed by the path it came from
            came_from = entries.pop(0)
            source = came_from if "R" in entry[:2] else None
        found.append((entry[3:], source))
    return [(path, source) for path, source in found if path != keep.rstrip("/") and not path.startswith(keep.rstrip("/") + "/")]


def status_outside(folder, keep):
    """The paths `git status --porcelain --untracked-files=all` lists in `folder` outside the directory `keep` (tracked changes too)."""
    return [path for path, _ in status_entries(folder, keep)]


def under(path, keep):
    """Whether `path` is one of the paths `keep` or inside one of them."""
    return any(path == k.rstrip("/") or path.startswith(k.rstrip("/") + "/") for k in keep)


def clean(folder, keep=()):
    """Removes the untracked, not ignored files of `folder` outside the paths `keep`; the paths removed, sorted. Tracked files, ignored
    files and everything under `keep` stay; a directory left empty is removed too."""
    out = subprocess.run(["git", "-C", str(folder), "ls-files", "--others", "--exclude-standard", "-z"],
                         check=True, capture_output=True, text=True).stdout
    paths = sorted(path for path in out.split("\0") if path and not under(path, keep))
    if paths:
        subprocess.run(["git", "-C", str(folder), "clean", "-fdq", *(f"--exclude=/{k.rstrip('/')}" for k in keep), "--", *paths],
                       check=True, capture_output=True, text=True)
        for path in paths:      # `git clean` with a pathspec leaves the emptied directories
            for parent in Path(path).parents:
                if str(parent) == "." or not (Path(folder) / parent).is_dir() or any((Path(folder) / parent).iterdir()):
                    break
                (Path(folder) / parent).rmdir()
    return paths


def has_identity(folder):
    return subprocess.run(["git", "-C", str(folder), "config", "user.email"], capture_output=True).returncode == 0


def merging(folder):
    """Whether a merge is open in `folder`: `MERGE_HEAD` is there, its files resolved or not."""
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "-q", "--verify", "MERGE_HEAD"], capture_output=True).returncode == 0


def markers(diff):
    """Whether a text of `git diff` adds a line that starts with a conflict marker."""
    return any(line.startswith(("+<<<<<<<", "+>>>>>>>")) for line in diff.splitlines())


def discard(folder, found=(), keep=".vataga"):
    """The module-level `GitAdapter.discard`: see the port."""
    entries = [(path, source) for path, source in status_entries(folder, keep)
               if path not in found and not path.endswith("/")]      # `dir/`: an untracked repository of its own, which stays (as `git clean` leaves it)
    paths = [path for path, _ in entries]
    if not paths:
        return 0
    if not found:
        subprocess.run(["git", "-C", str(folder), "reset", "-q", "--hard"], check=True, capture_output=True, text=True)      # also ends an open merge
        clean(folder, [keep])
        return len(paths)
    sources = [source for _, source in entries if source is not None and source not in found]      # a rename took them away
    for path in paths + sources:      # the paths that were dirty before the run stay as they are
        held = subprocess.run(["git", "-C", str(folder), "cat-file", "-e", f"HEAD:{path}"], capture_output=True).returncode == 0
        if held:
            subprocess.run(["git", "--literal-pathspecs", "-C", str(folder), "checkout", "-q", "HEAD", "--", path], check=True, capture_output=True, text=True)
        else:
            subprocess.run(["git", "--literal-pathspecs", "-C", str(folder), "rm", "-qrf", "--cached", "--ignore-unmatch", "--", path], check=True, capture_output=True, text=True)
            target = Path(folder) / path
            if target.is_symlink() or not target.is_dir():      # a repository the run staged leaves the index; its folder stays
                target.unlink(missing_ok=True)
            for parent in Path(path).parents:
                if str(parent) == "." or not (Path(folder) / parent).is_dir() or any((Path(folder) / parent).iterdir()):
                    break
                (Path(folder) / parent).rmdir()
    return len(paths)


def keep_work(folder, branch, message, ref):
    """The module-level `GitAdapter.keep_work`: see the port."""
    def git(*args, env=None, check=True):
        return subprocess.run(["git", "-C", str(folder), *args], check=check, capture_output=True, text=True, env=env)

    if git("symbolic-ref", "--short", "-q", "HEAD", check=False).stdout.strip() != branch:
        return None
    if git("diff", "--name-only", "--diff-filter=U").stdout.strip():
        raise KeepFailed("a file is unmerged")
    if markers(git("diff", "HEAD", "-U0", "--no-color", "--", ".", ":(exclude).vataga").stdout):
        raise KeepFailed("a conflict marker is left in a file")
    out = git("ls-files", "--others", "--exclude-standard", "-z", "--", ".", ":(exclude).vataga").stdout
    new = sorted(path for path in out.split("\0") if path and not path.endswith("/"))      # a folder that is a repository of its own is listed with a `/`
    tree = None
    if new:
        index = Path(git("rev-parse", "--absolute-git-dir").stdout.strip()) / f"keep-index-{time.monotonic_ns()}"
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        parent = git("rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False).stdout.strip()
        try:
            if parent:
                git("read-tree", parent, env=env)
            added = git("--literal-pathspecs", "add", "--", *new, env=env, check=False)
            if added.returncode:
                raise KeepFailed(f"git cannot read a file: {added.stderr.strip()[-200:]}")
            tree = git("write-tree", env=env).stdout.strip()
        finally:
            index.unlink(missing_ok=True)
    commit, paths = None, 0
    git("add", "-u", "--", ".", ":(exclude).vataga")
    git("reset", "-q", "--", ".vataga", check=False)
    staged = git("diff", "--cached", "--name-only", "-z").stdout.split("\0")
    paths = len([path for path in staged if path])
    if paths or merging(folder):
        made = git(*(() if has_identity(folder) else IDENTITY), "commit", "-q", "--allow-empty", "-m", message, check=False)
        if made.returncode:
            raise KeepFailed(f"git refused the commit: {(made.stderr or made.stdout).strip()[-300:]}")
        commit = git("rev-parse", "HEAD").stdout.strip()
    if tree is None:
        return Kept(commit, paths, (), None)
    args = ["-p", parent] if parent else []
    saved = git(*(() if has_identity(folder) else IDENTITY), "commit-tree", tree, *args, "-m", message).stdout.strip()
    git("update-ref", ref, saved)
    return Kept(commit, paths, tuple(new), ref)


def rejection(name, error):
    """The stderr of the failed push of `name` when the server rejected it; PushUnknown otherwise. A failure of the service is no rejection, and one
    that came before anything was sent says so (`write`)."""
    text = (error.stderr or "").strip()
    if getattr(error, "reason", None) or not any(line in text for line in REJECTIONS):
        unknown = PushUnknown(f"{name}: the push failed, the remote may or may not hold it: {text[-200:]}")
        unknown.write = getattr(error, "write", unknown.write)
        raise unknown from error
    return text


class GitAdapter:
    def __init__(self, repo, base, root, remote, folder):
        self.repo, self.base, self.root, self.remote = Path(repo), base, Path(root), remote
        self.folder_template = folder

    def folder(self, number, n=1):
        """The folder of a task's worktree: the template for the first round, with `-r{n}` after it for a fresh round `n` (2 and up)."""
        return str(self.root / (self.folder_template.format(number=number) + (f"-r{n}" if n > 1 else "")))

    def exists(self, branch):
        """Whether the remote holds the branch `branch` now (`ls-remote`)."""
        return bool(run_git(self.repo, "ls-remote", self.remote, f"refs/heads/{branch}").strip())

    def holds(self, commit):
        """Whether the local repository holds the commit `commit`; no request is made."""
        return self._exists(f"{commit}^{{commit}}")

    def tracked(self, branch):
        """Whether the remote-tracking refs the last fetch left hold `branch`; no request is made."""
        return self._exists(f"refs/remotes/{self.remote}/{branch}")

    def _worktrees(self):
        found, current = {}, None
        for line in run_git(self.repo, "worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                current = line[9:]
            elif line.startswith("branch refs/heads/") and current:
                found[line[len("branch refs/heads/"):]] = current
        return found

    def _exists(self, ref):
        return subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--verify", "-q", ref],
                              capture_output=True).returncode == 0

    def _folder_of(self, folder):
        """`folder` as a path: a relative one is under the worktrees directory."""
        path = Path(folder)
        return path if path.is_absolute() else self.root / path

    def ref_of(self, target, base_from="remote"):
        """The ref `target` is read from: `<remote>/<target>` for `remote`, the local branch for `local`."""
        return targets.ref_of(self.remote, target, base_from)

    def branches(self, pattern, where, fetch):
        """`[(name, commit unix time)]` of the branches matching `pattern` on the remote (`where = "remote"`, the remote's name
        stripped) or the local ones; `git fetch` first only when `fetch`."""
        if fetch:
            run_git(self.repo, "fetch", self.remote)
        prefix = f"refs/remotes/{self.remote}/" if where == "remote" else "refs/heads/"
        rows = run_git(self.repo, "for-each-ref", "--format=%(refname)%09%(committerdate:unix)", f"{prefix}{pattern}")
        found = []
        for row in rows.splitlines():
            ref, stamp = row.split("\t", 1)
            found.append((ref.removeprefix(prefix), int(stamp)))
        return found

    def branch_head(self, branch, where):
        """The commit of the branch `branch` (local, or the remote's tracking ref); None when there is none. No worktree is involved."""
        ref = f"refs/remotes/{self.remote}/{branch}" if where == "remote" else f"refs/heads/{branch}"
        done = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--verify", "-q", ref], capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else None

    def local_head(self, branch):
        """The commit of the local branch `branch`; None without it."""
        return self.branch_head(branch, "local")

    def worktree_of(self, branch):
        """The folder of the worktree `branch` is checked out in; None without one."""
        folder = self._worktrees().get(branch)
        return folder if folder and Path(folder).is_dir() else None

    def ensure_branch(self, name, start, publish):
        """The branch `name` at `start` (a ref) when it is missing; True when it was made. `publish`: the remote is the source of truth: a remote branch of that
        name is kept as it is (fetched, nothing local moved, nothing pushed); else `start`'s commit is pushed as it, with no local branch made. Without
        `publish` the local branch is made. The caller holds the integration lock."""
        if not publish:
            if self._exists(f"refs/heads/{name}"):
                return False
            run_git(self.repo, "branch", name, start)
            return True
        if run_git(self.repo, "ls-remote", self.remote, f"refs/heads/{name}").split():
            self.fetch(f"refs/heads/{name}:refs/remotes/{self.remote}/{name}")
            return False
        return self.push_branch(name, run_git(self.repo, "rev-parse", start).strip(), None)

    def sync_branch(self, folder, branch, fetch):
        """The worktree `folder` (on `branch`) brought to the remote branch's head by a fast-forward, the files with the branch. `fetch` reads the remote first, else the
        tracking ref is used as it is. `missing`: no such remote branch; `diverged`: a tracked file of the worktree has changes (a file nobody committed has none), or neither head holds the other (nothing is touched);
        `current`: the worktree has the remote head already (or more); else `synced`."""
        ref = f"refs/remotes/{self.remote}/{branch}"
        if fetch:
            self.fetch(f"+refs/heads/{branch}:{ref}")
        if not self._exists(ref):
            return "missing"
        if run_git(folder, "status", "--porcelain", "--untracked-files=no").strip():      # a file nobody committed is no change: only an untracked file in the way stops git itself
            return "diverged"
        remote = run_git(folder, "rev-parse", ref).strip()
        head = run_git(folder, "rev-parse", "HEAD").strip()
        if self._ancestor(remote, head):
            return "current"
        if not self._ancestor(head, remote):
            return "diverged"
        try:
            run_git(folder, "merge", "--ff-only", ref)
        except subprocess.CalledProcessError:       # an untracked file the remote head has too: git refuses and touches nothing
            return "diverged"
        return "synced"

    def take_in(self, folder, branch, last):
        """the remote branch read now and taken into the worktree `folder`, before a push. `(answer, remote head)`; the head is None when the branch is gone.
        `last` is the head the engine pushed last (None before its first push). `missing`: no remote branch (nothing is touched); `rewritten`: the worktree holds `last`
        and the remote does not; `dropped`: the remote holds it and the worktree does not (nothing is touched in both); `current`: the worktree has what the remote has;
        `forward`: the worktree moved forward to the remote head; `merged`: the remote head merged into the worktree; `conflict`: that merge is open in the folder."""
        found = run_git(folder, "ls-remote", self.remote, f"refs/heads/{branch}").split()
        ref = f"refs/remotes/{self.remote}/{branch}"
        if not found:
            subprocess.run(["git", "-C", str(self.repo), "update-ref", "-d", ref], capture_output=True)
            return "missing", None
        self.fetch(f"+refs/heads/{branch}:{ref}")
        remote = run_git(folder, "rev-parse", ref).strip()
        head = run_git(folder, "rev-parse", "HEAD").strip()
        if self._unfinished(folder):
            return "conflict", remote
        if last:
            ours, theirs = self._ancestor(last, head), self._ancestor(last, remote)
            if ours and not theirs:
                return "rewritten", remote
            if theirs and not ours:
                return "dropped", remote
        if self._ancestor(remote, head):
            return "current", remote
        if self._ancestor(head, remote):
            run_git(folder, "merge", "--ff-only", ref)
            return "forward", remote
        try:
            run_git(folder, *self._identity(), "merge", "--no-edit", ref)
        except subprocess.CalledProcessError:
            if self._unfinished(folder):
                return "conflict", remote
            raise
        return "merged", remote

    def worktree(self, branch, folder, start, fetch=True):
        """The folder of the worktree of `branch`: the one it has already (wherever it is), else `folder` made on it, from the remote
        branch when there is one, else from `start`, else from the remote base."""
        existing = self._worktrees().get(branch)
        if existing and Path(existing).is_dir():
            return existing
        run_git(self.repo, "worktree", "prune")        # a registration whose folder is gone would keep the branch "checked out"
        target = self._folder_of(folder)
        if fetch:
            run_git(self.repo, "fetch", self.remote)
        if (target / ".git").exists():
            self._attach(target, branch)
            return str(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if self._exists(f"refs/heads/{branch}"):
            run_git(self.repo, "worktree", "add", str(target), branch)
        else:
            first = f"{self.remote}/{branch}"
            begin = first if self._exists(f"refs/remotes/{first}") else (start or f"{self.remote}/{self.base}")
            run_git(self.repo, "worktree", "add", "--no-track", "-b", branch, str(target), begin)
        return str(target)

    def _attach(self, folder, branch):
        """The worktree `folder`, which exists but is not on `branch` (a detached HEAD), put on `branch`: a HEAD ahead of the branch moves the branch to it,
        a HEAD the branch holds already leaves the branch as it is; ValueError when neither holds the other, or the folder is on another branch."""
        current = run_git(folder, "branch", "--show-current").strip()
        if current == branch:
            return
        if current:
            raise ValueError(f"the worktree {folder} is on {current}, not on {branch}")
        head = run_git(folder, "rev-parse", "HEAD").strip()
        local = f"refs/heads/{branch}"
        known = local if self._exists(local) else f"refs/remotes/{self.remote}/{branch}"
        if not self._exists(known):
            run_git(folder, "checkout", "--no-track", "-b", branch)
        elif self._ancestor(known, head):
            run_git(folder, "checkout", "--no-track", "-B", branch)
        elif not self._ancestor(head, known):
            raise ValueError(f"the head of the worktree {folder} and the branch {branch} have diverged")
        elif known == local:
            run_git(folder, "checkout", branch)
        else:
            run_git(folder, "checkout", "--no-track", "-b", branch, known)

    def checkout_commit(self, fetch_ref, commit, folder, fetch=True):
        """A detached worktree at exactly `commit`, which `git fetch <remote> <fetch_ref>` brought (a PR's `pull/<N>/head`, a fork's too);
        ValueError when the ref does not hold that commit. Without `fetch` the commit is checked against the ref the git source's pass fetched it
        into (`refs/vataga/fetched/<fetch_ref>`); `NotFetched` when no pass has brought that ref or the ref does not hold the commit yet."""
        target = self._folder_of(folder)
        if target.is_dir() and run_git(target, "rev-parse", "HEAD").strip() == commit:
            return str(target)
        if fetch:
            run_git(self.repo, "fetch", self.remote, fetch_ref)
            fetched = run_git(self.repo, "rev-parse", "FETCH_HEAD").strip()
        else:
            if not self._exists(f"{FETCHED}/{fetch_ref}"):
                raise NotFetched(fetch_ref)
            fetched = run_git(self.repo, "rev-parse", f"{FETCHED}/{fetch_ref}").strip()
        held = subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", commit, fetched], capture_output=True)
        if held.returncode != 0:
            if not fetch:       # the pass's ref is older than the commit: the next pass brings it
                raise NotFetched(fetch_ref)
            raise ValueError(f"{fetch_ref} does not hold the commit {commit}")
        if target.is_dir():
            run_git(target, "checkout", "--detach", commit)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            run_git(self.repo, "worktree", "add", "--detach", str(target), commit)
        if run_git(target, "rev-parse", "HEAD").strip() != commit:
            raise ValueError(f"the worktree {target} is not at {commit}")
        return str(target)

    def checkout_detached(self, start, folder, fetch=True):
        """`(folder, commit)`: a detached worktree at `folder` (made, else moved) at the head of the ref `start`; the remote is read first when `fetch`."""
        if fetch:
            run_git(self.repo, "fetch", self.remote)
        commit = run_git(self.repo, "rev-parse", f"{start}^{{commit}}").strip()
        target = self._folder_of(folder)
        if target.is_dir():
            run_git(target, "checkout", "--detach", commit)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            run_git(self.repo, "worktree", "add", "--detach", str(target), commit)
        return str(target), commit

    def prepare(self, branch, folder, base=None, base_from="remote", fetch=True):
        return self.worktree(branch, folder, self.ref_of(base or self.base, base_from), fetch)

    def commit(self, branch):
        folder = self._worktrees().get(branch)
        if not folder or not Path(folder).is_dir():
            return None
        return run_git(folder, "rev-parse", "HEAD").strip()

    def status_outside(self, folder, keep):
        return status_outside(folder, keep)

    def clean(self, folder, keep=()):
        return clean(folder, keep)

    def keep_work(self, folder, branch, message, ref):
        return keep_work(folder, branch, message, ref)

    def discard(self, folder, found=()):
        return discard(folder, found)

    def base_ahead(self, branch, base=None, base_from="remote", fetch=True):
        if not self._exists(f"refs/heads/{branch}"):      # no branch yet: nothing to be behind
            return 0
        if fetch:
            run_git(self.repo, "fetch", self.remote)
        return int(run_git(self.repo, "rev-list", "--count", f"{branch}..{self.ref_of(base or self.base, base_from)}"))

    def commits_ahead(self, branch, base=None, base_from="remote"):
        """The commits of `branch` the remote branch of its name has not; without one, those since `base` that no remote
        branch holds. None when no worktree has the branch. Nothing is fetched."""
        if not self.worktree_of(branch):
            return None
        return self._lacking(branch, base, base_from)

    def unpushed(self, branch):
        """Whether the local `branch` has a commit the remote lacks (`commits_ahead`); False without the branch. No worktree is needed, nothing is fetched."""
        return self._exists(f"refs/heads/{branch}") and self._lacking(branch) > 0

    def _lacking(self, branch, base=None, base_from="remote"):
        remote = f"refs/remotes/{self.remote}/{branch}"
        if self._exists(remote):
            since = [f"^{remote}"]
        else:
            since = ["--not", f"--remotes={self.remote}"]
            if (base or self.base) and self._exists(found := self.ref_of(base or self.base, base_from)):
                since.append(found)
        return int(run_git(self.repo, "rev-list", "--count", f"refs/heads/{branch}", *since))

    def _unfinished(self, folder):
        merging = subprocess.run(["git", "-C", str(folder), "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                                 capture_output=True).returncode == 0
        return merging and bool(run_git(folder, "diff", "--name-only", "--diff-filter=U"))

    def conflict(self, branch):
        folder = self._worktrees().get(branch)
        return bool(folder) and Path(folder).is_dir() and merging(folder)

    def merge_base(self, folder, base=None, base_from="remote", fetch=True):
        if self._unfinished(folder):
            return "conflict"
        if fetch:
            run_git(folder, "fetch", self.remote)
        has_identity = subprocess.run(["git", "-C", str(folder), "config", "user.email"], capture_output=True).returncode == 0
        args = () if has_identity else IDENTITY
        try:
            run_git(folder, *args, "merge", "--no-edit", self.ref_of(base or self.base, base_from))
        except subprocess.CalledProcessError:
            if self._unfinished(folder):
                return "conflict"
            raise
        return "merged"

    def clean_merge(self, commit, first, second):
        """Whether `commit` is the merge git makes of `first` and `second` without a conflict: exactly these parents in this order, and the tree of
        `git merge-tree --write-tree first second`. A hook that changed the merge, or a hand that finished a conflict, makes it not clean."""
        parents = subprocess.run(["git", "-C", str(self.repo), "rev-list", "--parents", "-n", "1", commit], capture_output=True, text=True)
        if parents.returncode != 0 or parents.stdout.split()[1:] != [first, second]:
            return False
        made = subprocess.run(["git", "-C", str(self.repo), "merge-tree", "--write-tree", first, second], capture_output=True, text=True)
        tree = subprocess.run(["git", "-C", str(self.repo), "rev-parse", f"{commit}^{{tree}}"], capture_output=True, text=True)
        return made.returncode == 0 and tree.returncode == 0 and made.stdout.splitlines()[0] == tree.stdout.strip()

    def resolution(self, of, base_commit, commit):
        """What `commit` made of the conflict of merging `base_commit` into `of`: the difference to the merge git makes by itself, conflict markers included, and
        git's messages of that merge (a file one side deleted, a binary file and two renames show only there)."""
        def read(*args, ok=(0,)):
            done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, errors="replace")
            if done.returncode not in ok:
                raise subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
            return done.stdout
        made = read("merge-tree", "--write-tree", "--messages", "--name-only", of, base_commit, ok=(0, 1))       # 1: conflicts
        tree = made.split("\n", 1)[0]
        return tree, made.partition("\n\n")[2].strip(), read("diff", "--no-color", "--no-ext-diff", tree, commit)

    def _public(self):
        """The arguments that leave out what the remote base shows publicly already: the base itself, every branch a glob base
        matches, or (no base set here: the target is the host's default) everything the remote has."""
        if not self.base:
            return ["--not", f"--remotes={self.remote}"]
        if any(c in self.base for c in "*?["):
            return ["--not", f"--glob=refs/remotes/{self.remote}/{self.base}"]
        return [f"^{self.remote}/{self.base}"]

    def outgoing(self, folder, expected_remote_head):
        """The texts a push would publish: the branch's name and the message of each commit that neither the branch's remote
        head nor the remote base has (what the base already shows publicly is not this push's)."""
        branch = run_git(folder, "branch", "--show-current")
        known = [f"^{expected_remote_head}"] if expected_remote_head else []
        log = run_git(folder, "log", "--format=%B%x00", "HEAD", *known, *self._public())
        return [branch, *(message.strip() for message in log.split("\0") if message.strip())]

    def push(self, folder, expected_remote_head):
        branch = run_git(folder, "branch", "--show-current")
        head = run_git(folder, "rev-parse", "HEAD")
        found = run_git(folder, "ls-remote", self.remote, f"refs/heads/{branch}").split()
        remote = found[0] if found else None
        if remote == head:
            return False
        if remote != expected_remote_head:
            raise RemoteMoved(f"{branch}: the remote head is {remote}, expected {expected_remote_head}")
        try:     # no force of any kind: git itself refuses a push that is not a fast-forward
            run_git(folder, "push", self.remote, f"HEAD:refs/heads/{branch}")
        except subprocess.CalledProcessError as error:
            text = rejection(branch, error)
            if any(line in text for line in CONTENT_REFUSALS):
                raise self._content_refused(folder, branch, expected_remote_head, text) from error
            raise self._rejected(folder, branch, expected_remote_head, text) from error
        return True

    def _content_refused(self, folder, branch, expected, text):
        """The refusal of the content of `branch`, with the host's answer and the commits that were never pushed."""
        known = [f"^{expected}"] if expected else []
        unpushed = run_git(folder, "log", "--format=%h %s", "HEAD", *known, *self._public())
        return PushContentRefused(f"{branch}: the remote refused the push for what its commits hold: {text[-1500:]}\n"
                                  f"The host reads every commit, so a new commit on top does not help: write anew the commits never pushed:\n{unpushed}")

    # ---- delivery into a target branch: every write to a target runs under the integration lock

    def main_checkout(self):
        return str(self.repo)

    @contextmanager
    def integration_lock(self, wait):
        """The lock of every write to a target (a file lock in the repository's git directory, no state): `LockTimeout` when it stays held for `wait` seconds."""
        path = Path(run_git(self.repo, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "vataga-integration.lock"
        deadline = time.monotonic() + wait
        with path.open("w") as handle:
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LockTimeout(f"the integration lock of {self.repo} is held") from None
                    time.sleep(0.05)
            yield

    def _ancestor(self, ancestor, descendant):
        return subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", ancestor, descendant], capture_output=True).returncode == 0

    def _identity(self):
        has = subprocess.run(["git", "-C", str(self.repo), "config", "user.email"], capture_output=True).returncode == 0
        return () if has else IDENTITY

    def checkout_busy(self, target, checkout):
        """`checkout` is not on `target`, or has changes (modified, staged or untracked files): a merge into `target` waits."""
        return self.checkout_state(target, checkout) is not True

    def _on(self, target, checkout):
        done = subprocess.run(["git", "-C", str(checkout), "symbolic-ref", "-q", "--short", "HEAD"], capture_output=True, text=True)
        return done.returncode == 0 and done.stdout.strip() == target

    def _equals(self, checkout, commit):
        """The tracked files of `checkout`, in the index and on disk, are exactly those of `commit`."""
        return all(subprocess.run(["git", "-C", str(checkout), *args, "--quiet", commit], capture_output=True).returncode == 0
                   for args in (("diff",), ("diff", "--cached")))

    def checkout_state(self, target, checkout):
        """None when `checkout` is not on `target`; else whether it is the target's head with no change at all (untracked files count)."""
        if not self._on(target, checkout):
            return None
        head = self.branch_head(target, "local")
        return run_git(checkout, "rev-parse", "HEAD") == head and run_git(checkout, "status", "--porcelain", "--untracked-files=all") == ""

    def prepare_merge(self, target, head, message, up_to_date, checkout):
        """Under the lock: read the target and decide. `already` (head is in the target), `busy` (the checkout is not on the target or has changes),
        `behind` (`up_to_date` and the target has what head has not), `conflict` (nothing written), else `ready` with the merge commit built
        (an object, no ref moves). Writes no ref."""
        old = self.branch_head(target, "local")
        if old is None:
            raise ValueError(f"the target {target} has no local branch")
        if self._ancestor(head, old):
            return MergePlan(old, None, "already")
        if self.checkout_busy(target, checkout):
            return MergePlan(old, None, "busy")
        if up_to_date and not self._ancestor(old, head):
            return MergePlan(old, None, "behind")
        new = self._merge_commit(old, head, message)
        return MergePlan(old, new, "ready" if new else "conflict")

    def _merge_commit(self, base, head, message):
        """A commit with exactly the parents `base` and `head` and the merged tree; None on a conflict. Writes objects only."""
        found = subprocess.run(["git", "-C", str(self.repo), "merge-tree", "--write-tree", base, head], capture_output=True, text=True)
        if found.returncode == 1:
            return None
        if found.returncode != 0:
            raise subprocess.CalledProcessError(found.returncode, found.args, found.stdout, found.stderr)
        tree = found.stdout.splitlines()[0]
        return run_git(self.repo, *self._identity(), "commit-tree", tree, "-p", base, "-p", head, "-m", message)

    def build_merge(self, base, head, message):
        return self._merge_commit(base, head, message)

    def apply_merge(self, target, old, new, checkout):
        """Move the target from `old` to `new` (a compare-and-swap) and the checkout's files with it. `moved`: the target was not `old` any
        more, nothing changed. `checkout not updated`: the ref moved but the files did not (they changed meanwhile, or git refused)."""
        try:
            run_git(self.repo, "update-ref", f"refs/heads/{target}", new, old)
        except subprocess.CalledProcessError:
            if self.branch_head(target, "local") != old:
                return "moved"
            raise                                   # the target is still `old`: git could not write the ref, which is its error to show
        return self._follow(old, new, checkout)

    def _follow(self, old, new, checkout):
        if not self._equals(checkout, old):
            return "checkout not updated"
        try:
            run_git(checkout, "read-tree", "-m", "-u", old, new)
        except subprocess.CalledProcessError:
            return "checkout not updated"
        return "applied"

    def recover_merge(self, target, old, new, checkout):
        """What a merge killed after its `started` entry left: `applied` (target and files are `new`; the files are brought there when they
        still are `old`), `not applied` (the target is `old`: start again), else `checkout not updated`."""
        now = self.branch_head(target, "local")
        if now == old:
            return "not applied"
        if now != new:
            return "checkout not updated"
        if self._equals(checkout, new):
            return "applied"
        return self._follow(old, new, checkout)

    def contains(self, ancestor, head, fetch):
        if fetch:
            run_git(self.repo, "fetch", self.remote)
        return self._ancestor(ancestor, head)

    def changed_paths(self, base, head, renames=True):
        return run_git(self.repo, "diff", "--name-only", "-z", *(() if renames else ("--no-renames",)), f"{base}...{head}").split("\0")[:-1]

    def paths_at(self, rev):
        return run_git(self.repo, "ls-tree", "-r", "-z", "--name-only", rev).split("\0")[:-1]

    def text_at(self, rev, path):
        found = subprocess.run(["git", "-C", str(self.repo), "show", f"{rev}:{path}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        return found.stdout if found.returncode == 0 else None

    def fork_point(self, base, head):
        return run_git(self.repo, "merge-base", base, head).strip()

    def changed_lines(self, base, head, path):
        found = []
        for line in run_git(self.repo, "diff", "-U0", "--no-color", f"{base}...{head}", "--", path).splitlines():
            hunk = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            for first, count in ((hunk[1], hunk[2]), (hunk[3], hunk[4])) if hunk else ():
                size = 1 if count is None else int(count)
                if size:
                    found.append((int(first), int(first) + size - 1))
        return found

    def fetch(self, *refs):
        run_git(self.repo, "fetch", self.remote, *refs)

    def merge_outgoing(self, target, new):
        log = run_git(self.repo, "log", "--format=%B%x00", new, "--not", f"--remotes={self.remote}")
        return [target, *(message.strip() for message in log.split("\0") if message.strip())]

    def push_merge(self, target, expected, new):
        """`new` as the remote `target`, over exactly `expected` (a lease on it: a target that moved anywhere, even to an ancestor of `new`, rejects the push)."""
        return self._lease_push(target, expected, new)

    def push_branch(self, name, source, expected):
        """`source` (an exact commit, never a branch name) as the remote branch `name`, over exactly `expected` (None: the remote has no such branch):
        a compare-and-swap that is never a force in effect, because `source` must descend from `expected`. False when the remote head is `source` already;
        RemoteMoved when the remote head is not `expected` or `source` does not descend from it."""
        found = run_git(self.repo, "ls-remote", self.remote, f"refs/heads/{name}").split()
        current = found[0] if found else None
        if current == source:
            return False
        if current != expected:
            raise RemoteMoved(f"{name}: the remote head is {current}, expected {expected}")
        if expected and not self._ancestor(expected, source):
            raise RemoteMoved(f"{name}: {source} does not descend from the remote head {expected}")
        return self._lease_push(name, expected, source)

    def _lease_push(self, name, expected, source):
        try:
            run_git(self.repo, "push", f"--force-with-lease=refs/heads/{name}:{expected or ''}", self.remote, f"{source}:refs/heads/{name}")
        except subprocess.CalledProcessError as error:
            raise self._rejected(self.repo, name, expected, rejection(name, error)) from error
        return True

    def _rejected(self, cwd, name, expected, text):
        """What a push of `name` over `expected` that the server rejected with `text` raises: PushRefused when `text` names a rule of the remote, or
        the remote branch still holds `expected` (the remote refused for a reason of its own); RemoteMoved when it holds another head. A failed
        read raises its error."""
        if any(line in text for line in REMOTE_RULES):
            return PushRefused(f"{name}: the remote refused the push: {text[-200:]}")
        found = subprocess.run(["git", "-C", str(cwd), "ls-remote", self.remote, f"refs/heads/{name}"], capture_output=True, text=True)
        if found.returncode:
            raise classified(subprocess.CalledProcessError(found.returncode, found.args, found.stdout, found.stderr), "ls-remote")
        if (found.stdout.split() or [None])[0] == (expected or None):
            return PushRefused(f"{name}: the remote refused the push: {text[-200:]}")
        return RemoteMoved(f"{name}: the push was refused: {text[-200:]}")

    def remove(self, branch, folder):
        """Remove the worktree of `branch` (else at `folder`) and the local `branch`; a detached worktree has `branch` None."""
        found = (self._worktrees().get(branch) if branch else None) or str(self._folder_of(folder))
        from .. import adapter_agent, journal      # the agents import this module's neighbours
        shutil.rmtree(adapter_agent.tmp_of(journal.state_root(), found), ignore_errors=True)    # the task's adapter runs' TMPDIR
        adapter_agent.setup_marker_of(journal.state_root(), found).unlink(missing_ok=True)    # and its setup marker
        if Path(found).exists() or (branch and branch in self._worktrees()):
            run_git(self.repo, "worktree", "remove", "--force", found)
        run_git(self.repo, "worktree", "prune")
        if branch and self._exists(f"refs/heads/{branch}"):
            run_git(self.repo, "branch", "-D", branch)
