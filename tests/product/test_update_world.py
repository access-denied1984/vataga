from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from types import SimpleNamespace

from tests.product.update_world import UpdateWorld


def test_stop_releases_blocked_worker_steps():
    world = UpdateWorld.__new__(UpdateWorld)
    event = Event()
    entered = Event()
    world.blocked = {}
    world.block_worker = {('alpha', '1'): event}
    world.running = SimpleNamespace(stop=lambda: None)
    world.daemon = SimpleNamespace(pool=ThreadPoolExecutor(max_workers=1))

    def step():
        entered.set()
        event.wait()

    world.daemon.pool.submit(step)
    assert entered.wait(1)
    stopping = Thread(target=world.stop, daemon=True)
    stopping.start()
    stopping.join(1)
    try:
        assert not stopping.is_alive(), 'stop did not release the worker step'
    finally:
        event.set()
        stopping.join(2)
