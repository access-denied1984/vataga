"""The bridge's `answers` sends the raw answer of the read it is given, not the last one any thread got."""
import threading

from vataga.engine import bridge


class Process:
    methods = {"tracker": ("queue", "lists", "answers")}

    def __init__(self):
        self.sent = []
        self.next = []

    def call(self, port, method, params):
        if method == "answers":
            self.sent.append(params["result"])
            return []
        return self.next.pop(0)


def raw(number):
    return [{"kind": "task", "task": {"number": number, "title": "t", "state": "open", "status": None, "labels": []}}]


def test_answers_gets_the_raw_answer_of_its_own_read_whatever_another_thread_read_since():
    process = Process()
    proxy = bridge.TrackerProxy(process, {})
    process.next = [raw(1), raw(2)]
    mine = proxy.queue()
    other = threading.Thread(target=proxy.queue)
    other.start()
    other.join()
    proxy.answers("queue", (), mine)
    assert process.sent == [raw(1)]
