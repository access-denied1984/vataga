# 2. The engine is a constructor

## Context

Every team leads its tasks in its own way: for one a review and checks are enough, in another an architect and a critic argue until
they agree, in a third a person has to agree before each merge. All the ways cannot be foreseen, and a change of the engine for each
is expensive.

## Decision

The engine gives the parts, and the process is put together from them in the settings. The parts are nodes: a role, a command, an
action, a question, a wait, a choice, parallel branches, an end. Edges with conditions join them into a graph. The engine runs any such
graph, and its code names no process, node or role. What does not have to be the same for everybody is a setting.

## Considered options

- **Ready-made processes with options.** Simpler, but every way of working nobody foresaw is a change of the engine.

## Consequences

- A new process needs no code while the parts are enough. Code is written for a new part, and every process can use it.
- The shipped processes are put together from the same parts, and an owner can change each node and edge of them.
- The graph is a language: it has a checker of its own, and an error in it shows at the load.
- A task carries the graph it began with, so a change of the settings does not touch work under way.
