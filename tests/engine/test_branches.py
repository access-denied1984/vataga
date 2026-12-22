"""The name of a task's branch: made once by the step `branch`, read from the journal after (vataga/engine/branches.py)."""
import pytest

from vataga import shipped
from vataga.engine import branches, ports, settings

TEMPLATE, FALLBACK = "feat/sp-{number}/{slug}", "feat/sp-{number}"


class Flow:
    """The tags of a scheme: the step `branch` is the one that journals the target, the name and the base."""

    def tags(self, node):
        return frozenset({"target_journal"} if node == "branch" else ())


FLOW = Flow()


def named(name, base="main", n=None, result="ok"):
    data = {"target": "main", "name": name, "base": base, **({"n": n} if n else {})}
    return {"step": "branch", "result": result, "data": data}


RESTART, KEEP = {"restart": True, "source": "owner"}, {"restart": True, "source": "owner", "keep_branch": True}


@pytest.mark.parametrize("title, expected", [
    ("Fix the list", "feat/sp-1/fix-the-list"),
    ("Fix the List 2", "feat/sp-1/fix-the-list-2"),
    ("Исправить список", "feat/sp-1"),
    ("Поправить CSS у кнопки", "feat/sp-1"),
    ("Café au lait", "feat/sp-1"),
    ("Fix the список", "feat/sp-1"),
    ("123", "feat/sp-1"),
    ("!!!", "feat/sp-1"),
    ("", "feat/sp-1"),
])
def test_a_title_gives_a_slug_only_when_every_letter_is_plain_english(title, expected):
    assert branches.name_of(1, title, TEMPLATE, FALLBACK) == expected


def test_a_slug_is_cut_at_forty_characters():
    slug = branches.name_of(1, "word " * 20, TEMPLATE, FALLBACK).removeprefix("feat/sp-1/")
    assert 0 < len(slug) <= 40 and not slug.endswith("-")


def test_the_number_of_an_epic_may_be_text():
    assert branches.name_of("k3x9q", "Новый бэкенд", "epic/{number}-{slug}", "epic/{number}") == "epic/k3x9q"
    assert branches.name_of("k3x9q", "New backend", "epic/{number}-{slug}", "epic/{number}") == "epic/k3x9q-new-backend"
    assert branches.name_of(9, "Новый бэкенд", "epic/{number}-{slug}", "epic/{number}") == "epic/9"


def test_the_name_is_the_last_one_the_journal_holds():
    entries = [named("feat/sp-1/old"), {"step": "x", "result": "ok"}, named("feat/sp-1/newer")]
    assert branches.branch_of(FLOW, entries) == "feat/sp-1/newer"


def test_an_entry_of_another_step_names_no_branch_for_the_step():
    assert branches.branch_of(FLOW, [{"step": "other", "result": "ok", "data": {"name": "x"}}]) is None


def test_a_failed_step_names_nothing():
    assert branches.branch_of(FLOW, [named("feat/sp-1/x", result="no target")]) is None


def test_a_task_begun_before_the_names_were_journalled_keeps_the_branch_of_its_first_entry_that_names_one():
    entries = [{"workflow": "task"}, {"started": "worker", "branch": "feat/sp-1/old-title"}, {"started": "x", "branch": "feat/sp-1/other"}]
    assert branches.branch_of(FLOW, entries) == "feat/sp-1/old-title"


def test_a_journal_that_names_nothing_gives_none():
    assert branches.branch_of(FLOW, []) is None
    assert branches.branch_of(FLOW, [{"workflow": "task"}, {"step": "take task", "result": "ok"}]) is None


def test_a_restart_that_did_not_keep_the_branch_drops_the_names_before_it():
    entries = [named("feat/sp-1/old"), RESTART]
    assert branches.branch_of(FLOW, entries) is None
    assert branches.branch_of(FLOW, [*entries, named("feat/sp-1/old-r2")]) == "feat/sp-1/old-r2"


def test_a_restart_that_kept_the_branch_keeps_its_name():
    assert branches.branch_of(FLOW, [named("feat/sp-1/old"), KEEP]) == "feat/sp-1/old"
    assert branches.branch_of(FLOW, [named("feat/sp-1/old"), RESTART, named("feat/sp-1/old-r2"), KEEP]) == "feat/sp-1/old-r2"


def test_the_base_is_the_one_the_round_started_on():
    assert branches.base_of(FLOW, [named("a", base="feat/sp-3/x")]) == "feat/sp-3/x"


def test_the_base_of_an_earlier_round_is_no_base_of_this_one():
    entries = [named("a", base="feat/sp-3/x"), {"ended": "merged", "again": None}]
    assert branches.base_of(FLOW, entries) is None
    assert branches.base_of(FLOW, [*entries, named("a", base="main")]) == "main"


def test_a_journal_without_a_base_gives_none():
    assert branches.base_of(FLOW, []) is None
    assert branches.base_of(FLOW, [{"step": "branch", "result": "ok", "data": {"target": "main"}}]) is None


def test_the_round_number_is_one_unless_the_step_says_otherwise():
    assert branches.n_of(FLOW, []) == 1
    assert branches.n_of(FLOW, [named("a")]) == 1
    assert branches.n_of(FLOW, [named("a"), RESTART, named("a-r2", n=2)]) == 2


def test_the_round_number_is_kept_across_a_restart_that_keeps_the_branch():
    assert branches.n_of(FLOW, [named("a"), RESTART, named("a-r2", n=2), KEEP]) == 2


def test_a_restart_that_does_not_keep_the_branch_starts_the_count_again():
    assert branches.n_of(FLOW, [named("a"), RESTART, named("a-r2", n=2), RESTART]) == 1


# ---- the name of a fresh round

def fresh(entries, taken=()):
    return branches.fresh_name(FLOW, entries, "{name}-r{n}", 1, lambda name: name in taken)


def test_the_first_fresh_round_is_number_two():
    assert fresh([named("a"), RESTART]) == ("a-r2", 2)


def test_a_later_fresh_round_counts_from_the_first_name():
    assert fresh([named("a"), RESTART, named("a-r2", n=2), RESTART]) == ("a-r3", 3)


def test_a_round_that_kept_the_branch_does_not_count():
    assert fresh([named("a"), KEEP, named("a"), RESTART]) == ("a-r2", 2)


def test_a_name_on_the_remote_is_skipped():
    assert fresh([named("a"), RESTART], taken={"a-r2", "a-r3"}) == ("a-r4", 4)


def test_the_first_name_of_an_old_task_is_the_branch_its_entries_name():
    assert fresh([{"started": "worker", "branch": "a"}, RESTART]) == ("a-r2", 2)


def test_an_old_task_keeps_its_first_name_across_two_fresh_restarts():
    entries = [{"started": "worker", "branch": "a"}, RESTART, named("a-r2", n=2), {"started": "worker", "branch": "a-r2"}, RESTART]
    assert fresh(entries) == ("a-r3", 3)


def test_a_journalled_name_beats_the_branch_of_an_entry_before_it():
    assert fresh([{"started": "worker", "branch": "other"}, named("a"), RESTART]) == ("a-r2", 2)


def test_a_round_that_named_nothing_before_the_first_fresh_restart_takes_the_first_name_after_it():
    assert fresh([{"step": "take task", "result": "ok"}, RESTART, named("a"), RESTART]) == ("a-r2", 2)


def test_a_template_without_the_number_still_finds_a_free_name():
    asked = []

    def taken(name):
        asked.append(name)
        assert len(asked) < 10, "the search for a free name does not end"
        return name == "again/a"
    assert branches.fresh_name(FLOW, [named("a"), RESTART], "again/{name}", 1, taken) == ("again/a-r2", 2)


def test_a_keep_restart_of_a_fresh_round_that_never_named_a_branch_keeps_the_last_name():
    assert branches.branch_of(FLOW, [named("a"), RESTART, KEEP]) == "a"
    assert branches.branch_of(FLOW, [named("a"), RESTART, RESTART, KEEP]) == "a"
    entries = [named("a"), RESTART, named("a-r2", n=2), RESTART, KEEP, KEEP]
    assert (branches.branch_of(FLOW, entries), branches.n_of(FLOW, entries)) == ("a-r2", 2)


def test_a_fresh_restart_leaves_the_round_without_a_name():
    assert branches.branch_of(FLOW, [named("a"), KEEP, RESTART]) is None
    assert branches.branch_of(FLOW, [named("a"), KEEP, RESTART, {"step": "take task", "result": "ok"}]) is None


def test_a_task_that_never_had_a_branch_has_no_fresh_name():
    assert fresh([{"step": "take task", "result": "ok"}, RESTART]) is None


# ---- a blocker is looked for by the name `branch_of` gives

class Blockers:
    def blockers(self, number): return [1]


class Host:
    def __init__(self, branch): self.branch = branch

    def pr_for_branch(self, name):
        return ports.Pr(10, "open", "h", "main", name, "https://pr") if name == self.branch else None


def test_a_blocker_is_stacked_on_by_the_name_its_journal_gives_not_by_its_title():
    host = Host("feat/sp-1/old-title")
    assert ports.stacking(Blockers(), host, None, 2, "main", branch_of=lambda n: "feat/sp-1/old-title") == ("feat/sp-1/old-title", ())
    assert ports.stacking(Blockers(), host, None, 2, "main", branch_of=lambda n: "feat/sp-1/new-title") == ("main", (1,))


def test_a_blocker_with_no_name_to_look_for_is_waited_for():
    assert ports.stacking(Blockers(), Host("x"), None, 2, "main") == ("main", (1,))
    assert ports.stacking(Blockers(), Host("x"), None, 2, "main", branch_of=lambda n: None) == ("main", (1,))


def test_begun_since_restart_ignores_previous_round_but_counts_new_work():
    from vataga.engine import branches

    old = [{"step": "worker"}, {"action": "stop"}, {"restart": True}]
    assert not branches.begun_since_restart(old, "cleanup")
    assert branches.begun_since_restart(old + [{"started": "worker"}], "cleanup")
    assert not branches.begun_since_restart(old + [{"step": "cleanup"}], "cleanup")
    assert branches.begun_since_restart([{"step": "worker"}], "cleanup")


@pytest.mark.parametrize("value, problem", [("{name}-r{n}", ""), ("again/{name}", ""), ("r{n}", "must contain {name}"), ("{name}-{slug}", "unknown placeholders")])
def test_the_template_of_a_fresh_name_needs_the_first_name(tmp_path, value, problem):
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.demo]\nbranch_restart = "{value}"\n')
    load = lambda: settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)
    if not problem:
        assert load().repository_value("demo", "branch_restart") == value
        return
    with pytest.raises(settings.SettingsError, match=problem.replace("{", r"\{").replace("}", r"\}")):
        load()


def test_replaced_of_lists_every_name_before_the_restart_that_did_not_keep_the_branch():
    named = lambda name: {"step": "branch", "result": "ok", "data": {"name": name}}
    restart = {"restart": True, "source": "owner"}
    keep = {**restart, "keep_branch": True}
    flow = FLOW
    assert branches.replaced_of(flow, [named("a")]) == []
    assert branches.replaced_of(flow, [named("a"), restart]) == ["a"]
    assert branches.replaced_of(flow, [named("a"), restart, named("a-r2")]) == ["a"]                  # the current round's own name is not replaced
    assert branches.replaced_of(flow, [named("a"), restart, named("a-r2"), restart]) == ["a", "a-r2"]   # r2 stopped before `close replaced PR`
    assert branches.replaced_of(flow, [named("a"), restart, named("a-r2"), restart, named("a-r3")]) == ["a", "a-r2"]
    assert branches.replaced_of(flow, [named("a"), restart, named("a"), restart]) == ["a"]            # no duplicates
    assert branches.replaced_of(flow, [named("a"), restart, restart, named("a-r2")]) == ["a"]         # a round that named none
    assert branches.replaced_of(flow, [{"branch": "legacy"}, restart]) == ["legacy"]
    assert branches.replaced_of(flow, [restart]) == []
    assert branches.replaced_of(flow, [named("a"), restart, named("a-r2"), keep]) == []               # the round keeps the branch: nothing replaced


@pytest.mark.parametrize("value, ok", [("Moved.", True), ("#{number} is on {branch} now", True), ("{title}", False)])
def test_restart_note_takes_only_its_own_placeholders_and_needs_none(tmp_path, value, ok):
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.demo]\nrestart_note = "{value}"\n')
    load = lambda: settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    if ok:
        assert load().repository_value("demo", "restart_note") == value
    else:
        with pytest.raises(settings.SettingsError):
            load()
