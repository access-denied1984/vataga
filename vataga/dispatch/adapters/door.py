"""The front door of a core that serves alone: the API, the event log, the Funnel, the fleet and the notifications with the owner's taps.

It is the engine's `Daemon`, made and never ticked: the API's routes and the bot's taps reach a pulled repository through it as they do through the
daemon (an answer, a stop, a message or a delivery is an event of the core's store). `turn` is what a tick did for the door, and the update of
the code: the daemon's own, which waits for the core's steps in flight.
"""
import threading

from vataga.engine import api, daemon, events, watch


def wire(front, core):
    """What the front asks of the loop that serves: the slots the queue shows are the core's, and the messages left unsent when an update ends
    without a restart are the core's to send."""
    front.slots_in_use, front.flush_chats = core.held_slots, core.send_unsent
    front.notice_writes = core.notice_all_writes      # a recheck through the API closes the notice at once
    front.writer_moved = lambda repository: core.cache.pop(repository, None)     # its engine was connected to the old writer


class Door:
    def __init__(self, core):
        self.core, self.server, self.refused, self.next_look = core, None, None, 0.0
        front = self.front = daemon.Daemon(core.machine_file, state=core.state, connect=core.connect, load=core.load, clock=core.clock,
                                           log=core.log, pool=core.pool, checkout=core.checkout, said=core.unread_said)
        front.awaited, front.started_at = core.flights, core.started_at     # an update waits for the core's steps, from the commit the core runs
        wire(front, core)
        front.event_log = events.Log(front.state, front.value("api.events_keep"))
        self.stopped = threading.Event()
        self.watcher = threading.Thread(target=watch.run, daemon=True, name="events", args=(
            watch.Watcher(front.state), front.event_log, self.stopped, front.value("api.watch_interval"), front.log, front.watched))
        self.watcher.start()
        try:
            front.reconcile_funnel()
            front.fleet.start(front)
        except BaseException:       # the next turn makes another door: this one leaves no thread behind
            self.close()
            raise

    def listen(self):
        """Start the API; a taken port (a daemon that has not yielded yet) is tried again at the next turn, and said once per reason."""
        if self.server is not None:
            return
        server = api.Server(self.front, self.front.loaded, log=self.front.event_log)
        try:
            server.start()
        except OSError as error:
            if str(error) != self.refused:
                self.refused = str(error)
                self.core.log(f"core: the API is not started: {error}")
            return
        self.server, self.refused = server, None

    def turn(self, now):
        front = self.front
        front.reload()
        self.listen()
        front.connect_notifier()
        if now >= self.next_look:       # as the daemon's poll did: the questions are looked at again, whatever the watcher saw
            self.next_look = now + front.value("daemon.poll_interval")
            front.inbox_changed = True
            front.look_at_code()
        front.fleet.tick(front)
        front.update_code()
        front.notify_owner()

    def close(self):
        self.front.fleet.stop()
        self.stopped.set()
        self.front.drop_notifier()
        if self.server is not None:
            self.server.stop()
            self.server = None
        self.watcher.join()
