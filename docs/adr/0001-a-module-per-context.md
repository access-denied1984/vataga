# 1. A module per context

## Context

The engine decides many separate things: which task is worked next, what a valid question is, what counts as a finding. When code
is split by technique (one file of steps, one of the loop, one of the inbox), a single rule is spread over all of them. A change of
the rule touches every file, and nothing shows which code depends on which.

## Decision

Code is split by what it decides. Each context has a module with three layers:

- `domain`: the rules. No files, no network, no framework.
- `application`: the use cases, which call the rules.
- `adapters`: the trackers, the files, the command line.

Dependencies point inward: `adapters` to `application` to `domain`. One module uses another only through its `application`.

## Considered options

- **Rewriting the existing code at once.** It would stop all other work. Old code moves into a module when it is reworked anyway.

## Consequences

- A rule can be read and tested in one place, without the network or the disk.
- Two styles live side by side until the old code is gone.
- A small feature costs more files than it would in one script.
