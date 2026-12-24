from vataga.findings.application import repair

HELPERS = ["vataga/engine/adapters/git.py", "vataga/adapters/*"]


def test_the_place_is_the_innermost_line_outside_the_helpers():
    frames = [("vataga/engine/daemon.py", 3), ("vataga/engine/run.py", 7), ("vataga/engine/adapters/git.py", 9),
              ("vataga/adapters/github/git_tools.py", 11)]

    assert repair.raised_at(frames, HELPERS) == "vataga/engine/run.py:7"


def test_no_line_outside_the_helpers_is_no_place():
    assert repair.raised_at([("vataga/engine/adapters/git.py", 9)], HELPERS) is None
    assert repair.raised_at([], HELPERS) is None


def test_the_finding_of_a_cause_says_the_same_each_time():
    assert repair.finding_of("RuntimeError:run.push") == repair.finding_of("RuntimeError:run.push")
    assert "RuntimeError:run.push" in repair.finding_of("RuntimeError:run.push")[0]


def test_a_cause_is_new_when_none_of_its_waits_was_filed():
    assert repair.is_new(["a@1", "b@1"], filed=[])
    assert repair.is_new(["a@5"], filed=["a@1", "b@1"])      # the wait filed for ended: the failure came back
    assert not repair.is_new(["a@1", "c@2"], filed=["a@1"])      # another task joined the cause
