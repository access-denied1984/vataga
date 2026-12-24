"""Looks at the journals of every process and of the replicas, and turns each new line into an event of the log (events.py).

A line is new when its index is at or beyond the watcher's position of its journal. On start the position of a journal is
`max(checkpoint in events.positions.json, highest index of it in the log + 1)`, so a crash between the log append and the
checkpoint can neither lose nor repeat a line. `changes()` publishes nothing; `publish` appends each change to the log first and
only then advances the positions and writes the checkpoint. A journal the watcher has never been told of (the very first
start: no log, no checkpoint) starts at its current end: what happened before the log is not an event.

A journal is known by its source key: the reference of a local one, `<ref>~<machine>` of a replica (fleet/roots.py). A replica
source seen for the first time, at a start or later, starts at its current end too, and that position is checkpointed at once.
"""
import heapq
import json
import os
from pathlib import Path

from .events import Log
from .fleet import roots
from .journal import state_root


class Watcher:
    def __init__(self, state):
        self.state = Path(state) if state is not None else state_root()
        self.log = Log(self.state, 0)           # only reads the log and its checkpoint; appends go to the log given to `publish`
        virgin = not self.log.path.exists() and not self.log.positions_path.exists()
        self.next = {ref: int(index) for ref, index in self.log.positions().items()}
        for source, index in self.log.next_indexes().items():
            self.next[source] = max(self.next.get(source, 0), index)
        self.cursor = {}                        # source -> (byte offset, index) just after the last committed line
        self.pending = {}                       # (source, index) -> byte offset after that line
        self.replicas = {}                      # source of a replica -> (ref, machine)
        self.journals(virgin)

    def journals(self, virgin=False):
        """`[(source, path)]` of every journal. A replica seen for the first time, and at the very first start (`virgin`)
        every journal, is skipped to its end; the checkpoint is written only after all of them are."""
        found, new = [], False
        for one in roots.physical(self.state):
            source, path = one.reference, roots.journal_of(one).path
            if one.machine:
                source = f"{one.reference}~{one.machine}"
                self.replicas[source] = (one.reference, one.machine)
            if source not in self.next and (virgin or one.machine):
                self.skip(source, path)
                new = True
            found.append((source, path))
        if new or virgin:
            self.log.save_positions(self.next)
        return found

    def skip(self, source, path):
        """What the journal holds now is not an event."""
        self.next[source] = sum(1 for _ in self.read(source, path, 0))

    def read(self, source, path, floor):
        """`(index, entry, end offset)` of every complete line from the cursor on whose index is at least `floor`."""
        offset, index = self.cursor.get(source, (0, 0))
        try:
            if source in self.cursor and os.stat(path).st_size == offset:
                return                          # nothing was added since the last look: most journals, at most passes
            with open(path, "rb") as handle:
                if handle.seek(0, 2) < offset:
                    offset, index = 0, 0
                handle.seek(offset)
                data = handle.read()
        except FileNotFoundError:
            return
        end = data.rfind(b"\n") + 1             # a last line without its newline is still being written
        position = offset
        for raw in data[:end].split(b"\n")[:-1]:
            position += len(raw) + 1
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            if index >= floor:
                yield index, entry, position
            index += 1

    def changes(self):
        """`[(source, index, entry)]`, the new complete journal lines, per journal in order, oldest first overall."""
        lists = []
        self.pending = {}
        for source, path in self.journals():
            floor = self.next.get(source, 0)
            found = []
            for index, entry, end in self.read(source, path, 0):
                if index < floor:
                    self.cursor[source] = (end, index + 1)      # already committed: never read again
                    continue
                found.append((source, index, entry))
                self.pending[(source, index)] = end
            lists.append(found)
        return list(heapq.merge(*lists, key=lambda change: (change[2].get("at", ""), change[0])))

    def done(self, batch):
        """The batch is in the log: advance the positions in memory, then write the checkpoint."""
        for source, index, _ in batch:
            self.next[source] = max(self.next.get(source, 0), index + 1)
            self.cursor[source] = (self.pending[(source, index)], index + 1)
        if batch:
            self.log.save_positions(self.next)

    def publish(self, log):
        """Append every change to `log` (an event already in it is skipped), then checkpoint. Returns the batch."""
        batch = self.changes()
        for source, index, entry in batch:
            data = {"ref": source}
            if source in self.replicas:
                ref, machine = self.replicas[source]
                data = {"ref": ref, "machine": machine, "source": source}
            log.append("journal", {**data, "index": index, "entry": entry}, key=(source, index))
        self.done(batch)
        return batch


def run(watcher, log, stop, interval, report=print, seen=None):
    """Publish every `interval` seconds until `stop` (a threading.Event) is set; `seen(batch)` is told of each non-empty batch."""
    while not stop.wait(interval):
        try:
            batch = watcher.publish(log)
            if batch and seen is not None:
                seen(batch)
        except Exception as error:      # a failing look must not end the watching
            report(f"engine: event log: {error!r}")
