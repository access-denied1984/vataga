"""The pure helpers of the interpreter live in their own modules (task 6a of the constructor)."""


def test_blocked_reason_and_last_ended():
    from vataga.engine.ports import blocked_reason
    from vataga.engine.rounds import last_ended

    assert blocked_reason([3, "unreadable"]) == "blocked by #3; unreadable"
    assert last_ended([{"step": "a"}, {"ended": "x"}, {"step": "b"}]) == 1
