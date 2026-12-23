"""The notice of a long busy (ADR 0016 decision 7): one in journal 0 of each repository the account serves, updated when `until` moves, closed
when the account has read again; a shorter busy is none."""
from types import SimpleNamespace

import pytest

from vataga.engine import inbox
from vataga.engine.journal import Journal
from vataga.intake.adapters.store import FactStore
from vataga.intake.adapters.wrapped import Intake
from vataga.intake.application.budget import long_busy, make_busy

ACCOUNT = "tracko:rzd"


class Loaded:
    def source_value(self, source, key):
        return None

    def value(self, path, default=None):
        return {"account": "rzd"} if path == "adapters.tracko.settings" else default

    def repository_value(self, repository, key):
        return "process:tracko" if key == "tracker" else None


@pytest.fixture
def scene(tmp_path):
    clock, store = [1000.0], FactStore(tmp_path / "core.db")
    state = tmp_path / "state"

    def engine(repository):
        return SimpleNamespace(repository=repository, loaded=Loaded(), tracker=SimpleNamespace(), host=SimpleNamespace(), state=state)

    yield SimpleNamespace(intake=Intake(store, lambda: clock[0]), store=store, clock=clock, state=state, engine=engine)
    store.close()


def open_notices(scene, repository):
    return [ask["asked"] for ask in inbox.open_asks(Journal(repository, 0, scene.state).read())]


def test_a_busy_shorter_than_the_notice_after_is_no_notice(scene):
    make_busy(scene.store, ACCOUNT, 1120.0, 1000.0)
    assert long_busy(scene.store, 600) == []
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    assert open_notices(scene, "rzd") == []


def test_a_busy_longer_than_the_notice_after_is_one_notice_that_names_the_time(scene):
    make_busy(scene.store, ACCOUNT, 1900.0, 1000.0)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    assert open_notices(scene, "rzd") == [f"source tracko busy until {__import__('datetime').datetime.fromtimestamp(1900.0).strftime('%H:%M')}"]


def test_the_notice_is_written_in_each_repository_the_account_serves(scene):
    make_busy(scene.store, ACCOUNT, 1900.0, 1000.0)
    scene.intake.sync_notices({"rzd": scene.engine("rzd"), "rzd-two": scene.engine("rzd-two")}, 600)      # the plugin's setting names one account for both
    assert len(open_notices(scene, "rzd")) == 1 and len(open_notices(scene, "rzd-two")) == 1


def test_a_notice_is_updated_when_until_moves_and_stays_one(scene):
    make_busy(scene.store, ACCOUNT, 1900.0, 1000.0)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    make_busy(scene.store, ACCOUNT, 3600.0, 1100.0)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    found = open_notices(scene, "rzd")
    assert len(found) == 1 and found[0].startswith("source tracko busy until")
    assert Journal("rzd", 0, scene.state).read()[-1]["until"] == 3600.0


def test_a_notice_is_closed_when_the_account_has_read_again(scene):
    make_busy(scene.store, ACCOUNT, 1900.0, 1000.0)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    scene.store.clear_busy(ACCOUNT)
    scene.intake.sync_notices({"rzd": scene.engine("rzd")}, 600)
    assert open_notices(scene, "rzd") == []
    assert Journal("rzd", 0, scene.state).read()[-1]["result"] == "read again"
