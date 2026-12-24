"""`guard.told_words`: which role runs are told the words of the deny list, and what of a session holds them."""
from types import SimpleNamespace

import pytest

from vataga.engine import guard, run



def settings(public=True, **providers):
    values = {"repositories.r.public": public}
    return SimpleNamespace(value=lambda path, default=None: values.get(path, default),
                           provider_value=lambda provider, key: providers.get(provider, True))


def test_a_public_repository_tells_each_word():
    part = guard.told_words(settings(), "r", "claude", lambda: ["acme", "zorg"])
    assert "- acme" in part.splitlines() and "- zorg" in part.splitlines()


@pytest.mark.parametrize("loaded", [settings(public=False), settings(claude=False)])
def test_nobody_else_is_told_and_the_list_is_not_read(loaded):
    def unreadable():
        raise OSError
    assert guard.told_words(loaded, "r", "claude", unreadable) == ""


def test_an_empty_list_adds_nothing():
    assert guard.told_words(settings(), "r", "claude", lambda: []) == ""


def test_an_unreadable_list_is_refused():
    def unreadable():
        raise FileNotFoundError
    with pytest.raises(guard.Forbidden, match="deny list cannot be read"):
        guard.told_words(settings(), "r", "claude", unreadable)


@pytest.mark.parametrize("out", ["a", "b"])
def test_a_session_is_not_resumed_on_a_provider_that_is_told_otherwise(out):
    entries = [{"started": "worker", "handle": "h", "model": "a:sonnet"}, {"aborted": "worker", "cause": "limit", "handle": "h", "session": "s"}]
    values = {"repositories.r.public": True, "run_failures.limit.resume": True}
    loaded = SimpleNamespace(value=lambda path, default=None: values.get(path, default), provider_value=lambda provider, key: provider != out)
    found = SimpleNamespace(entries=entries, model="b:sonnet", loaded=loaded, token="", engine=SimpleNamespace(repository="r"))
    assert run.resumes(found, "worker") is None


# ---- what a role hands over

def test_the_places_name_where_a_word_is_and_never_the_word():
    data = {"summary": "clean", "tasks": [{"title": "a"}, {"title": "the ACME one"}], "replies": {"acme-thread": "ok"}}
    found = guard.held(data, ["clean", "for Zorg"], ["acme", "zorg"])
    assert found == [{"place": "data.tasks[1].title", "term": 0}, {"place": "a key of data.replies", "term": 0},
                     {"place": "the message of commit 2 to push, newest first", "term": 1}]
    assert "acme" not in str(found).lower()


def test_a_clean_answer_holds_nothing():
    assert guard.held({"a": [1, None, True, "x"]}, [], ["acme"]) == []


def test_a_role_told_the_words_is_told_the_place_and_the_word_and_any_other_the_place():
    places = [{"place": "data.summary", "term": 1}]
    told = guard.given_back(places, ["zorg", "acme"])
    assert "data.summary" in told and '"acme"' in told
    withheld = guard.given_back(places, [])
    assert "data.summary" in withheld and "acme" not in withheld
