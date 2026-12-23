# 3. A run outlives the engine

## Context

An agent can work for an hour and more, and the engine is updated several times a day. When a run belongs to the engine's process,
every update either waits for the agents or throws away their work.

## Decision

A run is a process of its own with a folder that holds its state. The engine may stop at any moment. The next one finds the run by
its folder and records the result.

## Considered options

- **Waiting for the runs before an update.** One long run holds every repository.

## Consequences

- An update takes seconds and stops no work.
- The format of the folder is a contract between releases: a new engine reads what an old one left.
- Something has to notice a process nobody owns any more.
