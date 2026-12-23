"""The owner's answer in the tests: one open question answered through `answer_qid`, then one step."""
from vataga.engine import inbox, run


def answer(engine, ref, option, text=None):
    """Answer the one open question of reference `ref`, run one step; its `Outcome`."""
    qid = inbox.sole_qid(ref.text(), inbox.journal_of(engine, ref).read())
    if qid is None:
        raise inbox.AnswerError(f"nothing is asked of the owner on {ref.text()}")
    inbox.answer_qid(engine, qid, option, text)
    return run.step(engine, ref)
