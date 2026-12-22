"""`questions.continue_ids` and `questions.no_progress_roles` (ADR 0011, contract "Settings")."""
import pytest

from vataga import shipped
from vataga.engine import settings


def load(tmp_path, text=""):
    (tmp_path / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.demo]\npath = "/x"\n{text}')
    return settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


def test_the_shipped_values(tmp_path):
    loaded = load(tmp_path)
    assert loaded.repository_value("demo", "questions.continue_ids") == ["continue", "resume", "proceed", "retry", "reassign"]
    assert loaded.repository_value("demo", "questions.no_progress_roles") == ["worker"]


def test_a_repository_sets_its_own_ids(tmp_path):
    loaded = load(tmp_path, '[repositories.demo.questions]\ncontinue_ids = ["keep-going"]\n')
    assert loaded.repository_value("demo", "questions.continue_ids") == ["keep-going"]


@pytest.mark.parametrize("role", ["nobody"])
def test_an_unknown_role_is_refused(tmp_path, role):
    with pytest.raises(settings.SettingsError, match="no_progress_roles"):
        load(tmp_path, f'[repositories.demo.questions]\nno_progress_roles = ["{role}"]\n')


def test_a_role_that_writes_no_code_is_refused(tmp_path):
    with pytest.raises(settings.SettingsError, match="writes_code"):
        load(tmp_path, '[repositories.demo.questions]\nno_progress_roles = ["reviewer"]\n')


def test_the_schema_on_disk_is_the_spec():
    import json
    assert json.loads(settings.SCHEMA_FILE.read_text()) == settings.schema()
