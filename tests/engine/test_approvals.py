"""`approvals.<action>`: whether a write waits for the owner's yes."""
import pytest

from vataga import shipped
from vataga.engine import run, scheme, settings, settings_view
from vataga.engine.decisions import Wait
from vataga.engine.scheme_flow import SchemeFlow
from tests.engine.gate_context import HEAD_B, asked, gate_ctx

WRITES = [("push", "owner yes on push"), ("push target", "owner yes on push target"), ("post review", "owner yes on review"),
          ("reply in threads", "owner yes on reply"), ("resolve threads", "owner yes on resolve")]
DRAFTS = [{"step": "fixer", "role": "fixer", "result": "done", "source": "fixer",
           "data": {"replies": {"t1": "done"}, "draft": {"event": "APPROVE", "body": "ok"}}}]


def load(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(text)
    return settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)


@pytest.mark.parametrize("write", [w for w, _ in WRITES])
def test_every_approval_is_the_owners_as_shipped(tmp_path, write):
    assert load(tmp_path).repository_value("demo", f"approvals.{write}") == "owner"


def test_an_approval_is_owner_or_none(tmp_path):
    with pytest.raises(settings.SettingsError, match="approvals"):
        load(tmp_path, '[repositories.demo.approvals]\npush = "orchestrator"\n')


@pytest.mark.parametrize("key", ["repositories.demo.approvals.push target", "repository_defaults.approvals.push"])
def test_the_public_listener_cannot_write_an_approval(tmp_path, key):
    patterns = load(tmp_path).value("web.public_readonly")
    assert any(settings_view.matches(pattern, key) for pattern in patterns)


@pytest.mark.parametrize("write, ask", WRITES)
def test_an_approval_set_to_none_is_a_standing_yes(tmp_path, write, ask):
    ctx = gate_ctx(tmp_path, write, ask, setting=f'approvals."{write}" = "none"', entries=list(DRAFTS))
    assert run.held_write(ctx, "write") is None and asked(ctx) == []
    assert run.approval(ctx, "write") == {"standing": f"approvals.{write}"}


@pytest.mark.parametrize("write, ask", WRITES)
def test_an_approval_left_to_the_owner_holds_the_write(tmp_path, write, ask):
    ctx = gate_ctx(tmp_path, write, ask, setting=f'approvals."{write}" = "owner"', entries=list(DRAFTS))
    assert run.held_write(ctx, "write") is not None and asked(ctx) == ["write: approval"]


@pytest.mark.parametrize("key, passed", [("approvals.push", False), ("cards.confirm", False), ("merge_method", True)],
                         ids=["approval_left_to_the_owner", "cards_left_to_the_owner", "any_other_held_value"])
def test_an_auto_yes_passes_on_a_held_setting_but_never_on_owner(tmp_path, key, passed):
    loaded = load(tmp_path)
    nodes = {"go ahead": {"kind": "ask", "options": ["yes", "no"], "auto_yes": key}}
    flow = SchemeFlow(scheme.parse("task", {"start": "go ahead", "nodes": nodes}), settings.SettingsLive(loaded, "demo"), False)
    assert run.ask_stands(loaded, "demo", flow, "go ahead") is passed


@pytest.mark.parametrize("text, passed", [('approvals.push = "none"', False),
                                          ('approvals.push = "none"\napprovals."reply in threads" = "none"', True)])
def test_an_ask_that_approves_two_writes_passes_only_when_neither_waits(tmp_path, text, passed):
    loaded = load(tmp_path, f"[repositories.demo]\n{text}\n")
    nodes = {"go ahead": {"kind": "ask", "options": ["yes", "no"]}, "write": {"kind": "action", "do": "push", "requires": "go ahead"},
             "second": {"kind": "action", "do": "reply in threads", "requires": "go ahead"}}
    flow = SchemeFlow(scheme.parse("task", {"start": "write", "nodes": nodes}), settings.SettingsLive(loaded, "demo"), False)
    assert run.ask_stands(loaded, "demo", flow, "go ahead") is passed


def test_with_no_approval_needed_the_asks_of_pr_comments_pass_and_nothing_is_asked(tmp_path):
    ctx = gate_ctx(tmp_path, "push", setting='approvals.push = "none"\napprovals."reply in threads" = "none"')
    ctx.flow = SchemeFlow(ctx.loaded.scheme("demo", "pr comments"), settings.SettingsLive(ctx.loaded, "demo"), False)
    for ask in ("owner yes on push", "owner yes on reply"):
        assert run.ask_stands(ctx.loaded, "demo", ctx.flow, ask)
        run.idle(ctx, Wait(ask))
    assert asked(ctx) == []
    assert [(e["step"], e["result"], e["source"]) for e in ctx.journal] == [("owner yes on push", "yes", "setting"),
                                                                          ("owner yes on reply", "yes", "setting")]


@pytest.mark.parametrize("value, binds", [("none", False), ("owner", True)])
def test_an_earlier_yes_of_another_commit_binds_only_a_push_that_still_waits(tmp_path, value, binds):
    earlier = {"step": "owner yes on push", "result": "yes", "source": "owner", "head": HEAD_B, "commit": HEAD_B}
    ctx = gate_ctx(tmp_path, "push", "owner yes on push", requires="owner yes on push", setting=f'approvals.push = "{value}"',
                   entries=[earlier])
    assert run.bound_yes(ctx, "write") == (earlier if binds else None)


def test_write_setting_passes_ask_when_its_auto_yes_is_false(tmp_path):
    loaded = load(tmp_path, '[repositories.demo]\napprovals.push = "none"\nmerge_without_owner = false\n')
    nodes = {"go ahead": {"kind": "ask", "options": ["yes", "no"], "auto_yes": "merge_without_owner"},
             "write": {"kind": "action", "do": "push", "requires": "go ahead"}}
    flow = SchemeFlow(scheme.parse("task", {"start": "write", "nodes": nodes}), settings.SettingsLive(loaded, "demo"), False)
    assert run.ask_stands(loaded, "demo", flow, "go ahead")
