# Fleet clocks

Fleet lease elapsed time uses `CLOCK_BOOTTIME` when available, so time spent asleep counts toward the lease cut-off. On platforms without `CLOCK_BOOTTIME`, it falls back to `time.monotonic()`, which may not count time spent asleep. On those platforms, a sleeping runner may not cut itself off promptly after waking.

## The hub

What a machine is follows from its settings: a runner when `hub.url` is set, else a hub when `hub.port` is above 0, else solo. The kind is read when the daemon starts.

At start the hub records its own machine row and, when there is none, the fleet's first term. It then adopts what its local journals show begun: each such task is leased to the hub, unless another machine has claimed or holds it, which is noted as a conflict.

A task is stepped on the hub only under the hub's lease. A task with no lease gets one when placement picks the hub and no other machine has begun it; otherwise the daemon logs why it waits. A task leased to another machine is read from that machine's replica.

The hub places nothing on another machine yet: it is the only candidate, so a task it may not run waits.

## The write gate

Every outside write of the engine (tracker, code host, pushes) is admitted by the machine's write ledger before it is made
(`vataga/engine/writes/`), on a single machine too. A write whose outcome is unknown (a crash or a lost answer during the call)
stays open and is never sent again; overlapping writes wait (`write held: …`) until it is proven. The text a write posts ends with
the hidden marker `<!-- vataga-op:<id> -->`.
