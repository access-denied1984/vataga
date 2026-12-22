# 2. New code by context, in three layers

Status: accepted when the owner merges the pull request that adds this file. Decision 1 gained the planned modules and the
module that must exist on 22 December (task #1200).

## Context

The engine is split by technique, not by what it does: `vataga/engine/run.py` and `vataga/engine/daemon.py` are
over 130 KB each, and a change of one rule touches several of them. Nothing checks which code may use which.

## Decision

1. **New functionality goes into a module per context.** `product/contexts.md` lists each context, its kind (core,
   supporting, generic) and its module. A folder of new code that is not listed there fails the boundary check.
   - A module of the table must exist: a listed module that is not in the tree (no folder, no `.py` file) fails the check,
     naming it, and so does a check that builds no import rule at all (its output says `no import rule`), so the real
     tree cannot pass by checking nothing.
   - A context designed but not built yet (its ADR accepted, no code) is listed under `## Planned`, in a table of the same
     columns. Its module may be absent; once its folder exists it is checked like a module of the table, so the task
     that writes its code changes nothing in `product/contexts.md`; the next design that touches the file moves a built
     module up to the table.
2. **Three layers inside a module, depending inward:** `domain` (rules; no I/O, no framework, no legacy code) ←
   `application` (use cases, named with glossary words; the `When` step of an example calls one) ← `adapters`
   (command line, trackers, files, the engine's existing code).
3. **Modules use each other only through their `application` use cases** or domain events, never through another
   module's `domain` or `adapters`.
4. **The existing code is legacy**: listed in `product/contexts.md`, not checked, and moved into a module only when it
   is reworked heavily anyway. It is never rewritten for its own sake.
5. **The boundary check** is import-linter, run by the normal test run and by CI. It fails on: a module importing
   another module's `domain` or `adapters`; `domain` importing `application`, `adapters` or legacy code;
   `application` importing `adapters`.
6. Tactical DDD (aggregates, value objects, domain events in code) is used where it pays, decided per context in an
   ADR.

## Consequences

- The first context is `plan`: the owner's plan in the tracker (goals, horizons, filing, handing work to the engine),
  module `vataga/plan/`.
- Legacy code may call a module's use cases; a module reaches legacy code only from its `adapters`.
