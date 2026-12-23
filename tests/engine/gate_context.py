"""A context of a small scheme for the tests of the write gate."""
from types import SimpleNamespace

from vataga import shipped as shipped_dir
from vataga.engine import scheme as scheme_module, settings
from vataga.engine.scheme_flow import SchemeFlow

HEAD_A, HEAD_B = "a" * 40, "b" * 40


class GateJournal(list):
    def read(self):
        return list(self)


def gate_ctx(tmp_path, do, ask="", requires="", setting="", entries=()):
    """A context of a two-node scheme: the action `write` (`do`) and, with `ask`, the ask node of that name."""
    nodes = {"write": {"kind": "action", "do": do, **({"requires": requires} if requires else {})}}
    if ask:
        nodes[ask] = {"kind": "ask", "options": ["yes", "no"]}
    scheme = scheme_module.parse("task", {"start": "write", "nodes": nodes})
    (tmp_path / "engine.toml").write_text(f"[repositories.demo]\n{setting}\n")
    loaded = settings.load("demo", tmp_path / "machine.toml", shipped=shipped_dir.DIR)
    live = settings.SettingsLive(loaded, "demo")
    facts = SimpleNamespace(head=HEAD_A, commit=HEAD_A, wanted=None, target="master", pr=7)
    git = SimpleNamespace(commit=lambda branch: facts.commit, branch_head=lambda target, where: facts.head)
    journal = GateJournal(entries)
    return SimpleNamespace(flow=SchemeFlow(scheme, live, False), entries=journal, journal=journal, round=journal, loaded=loaded,
                           engine=SimpleNamespace(repository="demo", git=git, loaded=loaded), per=lambda head: {}, facts=facts, git=git, branch="feat/x", begun=lambda: True, token="", via="", args={}, do="")


def asked(ctx):
    return [e["asked"] for e in ctx.journal if "asked" in e]


def said_yes(ctx, step="write", source="owner", **more):
    """The answer to the latest question, as the inbox records it."""
    question = next((e for e in reversed(ctx.journal) if "asked" in e), {})
    entry = {"step": question.get("asked", step), "result": "yes", "source": source, "head": ctx.facts.head, "commit": ctx.facts.commit,
             **({"payload": question["payload"]} if "payload" in question else {}), **more}
    ctx.journal.append(entry)
