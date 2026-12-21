"""A load reuses what an earlier load of the same text made (the parsed files, the parsed schemes, the scheme checks), and only that:
an edit is read, a scheme cannot be changed by its holder, a check runs again when a setting it read changed."""
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import scheme_check, settings, trackers


def load(folder, text="", repository=None):
    (folder / "engine.toml").write_text(text)
    return settings.load(repository, folder / "machine.toml", shipped=shipped.DIR)


def test_an_edited_file_is_read_again(tmp_path):
    assert load(tmp_path, "[queue]\nparallel = 2\n").value("queue.parallel") == 2
    assert load(tmp_path, "[queue]\nparallel = 5\n").value("queue.parallel") == 5       # the same size, read again
    assert load(tmp_path, "[queue]\nparallel = 2\n").value("queue.parallel") == 2


def test_a_value_changed_by_its_holder_is_not_in_the_next_load(tmp_path):
    first = load(tmp_path)
    first.value("roles.worker.models").append("changed:model")
    assert "changed:model" not in load(tmp_path).value("roles.worker.models")


def test_a_scheme_cannot_be_changed_by_its_holder(tmp_path):
    first = load(tmp_path).scheme(None, "task")
    with pytest.raises(TypeError, match="read-only"):
        first.nodes["added"] = SimpleNamespace(id="added")
    assert "added" not in load(tmp_path).scheme(None, "task").nodes


def test_a_scheme_check_runs_again_when_a_setting_it_read_changed(tmp_path, monkeypatch):
    checks = []
    real = scheme_check.check
    monkeypatch.setattr(scheme_check, "check", lambda *args: checks.append(1) or real(*args))
    monkeypatch.setattr(settings, "_SCHEME_CHECKS", {})         # nothing reused from the loads of other tests
    load(tmp_path, "[roles.worker]\nrounds = 3\n")
    once = len(checks)
    assert once > 0
    load(tmp_path, "[roles.worker]\nrounds = 3\n")
    assert len(checks) == once                      # the same settings: every check reused
    load(tmp_path, "[roles.worker]\nrounds = 4\n")
    assert len(checks) > once                       # a value the checks read changed: checked again


def test_a_scheme_check_that_fails_fails_every_load(tmp_path):
    text = '[workflows.task.nodes.worker]\nrole = "nobody"\n'
    said = []
    for _ in range(2):
        try:
            load(tmp_path, text)
        except settings.SettingsError as error:
            said.append(str(error))
    assert len(said) == 2 and said[0] == said[1]


def test_the_code_host_is_asked_once_per_load(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(trackers, "host_supports", lambda loaded, repository: asked.append(repository) or None)
    load(tmp_path, '[repositories."o/app"]\nengine = "new"\ntracker = "github:o/app"\n', "o/app")
    assert asked == ["o/app"]
