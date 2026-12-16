"""Run counts of a provider from the journals on this machine: agent starts in a window, and starts still without a result.

An agent start is `{"started": step, "runs": "agent", "model": "<provider>:<name>", "at": ...}`; its result is a later
`{"step": step, ...}` of the same journal.
"""
import json
from datetime import datetime, timedelta

from . import entries as entries_module
from .fleet import ledger
from .providers import account_of
from .journal import Journal


def _of(entry, provider):
    return entry.get("runs") == "agent" and str(entry.get("model", "")).startswith(f"{provider}:")


def started(root, provider, hours, now_):
    """Agent starts of `provider` recorded in the last `hours` before `now_`; a journal not modified inside the window is not opened."""
    since = now_ - timedelta(hours=hours)
    count = 0
    for repository, name in Journal.all(root):
        journal = Journal(repository, name, root)
        try:
            if journal.path.stat().st_mtime < since.timestamp():
                continue
        except FileNotFoundError:
            continue
        for entry in entries(journal):
            if "started" in entry and _of(entry, provider) and datetime.fromisoformat(entry["at"]) >= since:
                count += 1
    return count


def entries(journal: Journal) -> list[dict]:
    """Every complete line of a journal that is a JSON object; a bad or unfinished line must not hide the others from a count."""
    try:
        data = journal.path.read_bytes()
    except FileNotFoundError:
        return []
    found = []
    for line in data.split(b"\n")[:-1]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            found.append(entry)
    return found


def running(root, provider):
    """Agent starts of `provider` neither finished nor aborted, over every journal."""
    return running_of(root, [provider])[provider]


def running_of(root, providers):
    """`{provider: running}` for each of `providers` in one pass over the journals; a run is keyed by (step, token) as `run.unfinished` does."""
    counts = dict.fromkeys(providers, 0)
    for repository, name in Journal.all(root):
        open_ = {}
        for entry in entries(Journal(repository, name, root)):
            token = entries_module.token_of(entry)
            if "started" in entry:
                if entry.get("runs") == "agent":
                    open_[(entry["started"], token)] = entry
                else:
                    open_.pop((entry["started"], token), None)
            elif isinstance(entry.get("aborted"), list):
                for key in [key for key in open_ if key[0] in entry["aborted"]]:
                    del open_[key]
            elif isinstance(entry.get("released"), str):
                key = (entry["released"], token)
                if key in open_ and open_[key].get("handle") == entry.get("handle"):
                    del open_[key]
            elif entry.get("step") or entry.get("aborted"):
                open_.pop((entry.get("step") or entry.get("aborted"), token), None)
        for entry in open_.values():
            for provider in counts:
                counts[provider] += _of(entry, provider)
    return counts


def running_by_account(root, loaded):
    """`{account: running}` of this machine's journals over the configured providers; an account with no run is left out."""
    found = {}
    for provider, count in running_of(root, loaded.names("providers")).items():
        if count:
            account = account_of(loaded, provider)
            found[account] = found.get(account, 0) + count
    return found


def running_fleet(root, provider, loaded):
    """Runs on the account of `provider` across the fleet: this machine's journals now, plus what the other machines last
    reported. Advisory: the provider enforces its limits."""
    account = account_of(loaded, provider)
    return running_by_account(root, loaded).get(account, 0) + ledger.running_elsewhere(root, loaded, account)
