# 1. A design is a pull request

Status: accepted when the owner merges the pull request that adds this file.

## Context

Designs were written as notes outside the repository, and the tasks cut from them carried their contract as text.
Nothing checked either: a note went stale the day its epic was published, and a worker, a reviewer and the owner
each read a task's text their own way. The repository already runs every `product/**/*.feature` as a test
(`product/README.md`).

## Decision

1. **A design is a pull request** from a branch `design/<topic>`. It holds:
   - the rules and examples of the change in `product/<area>/*.feature`; behaviour that is not built yet is tagged
     `@target` and `@task-<n>`;
   - every new word in `product/glossary.md`;
   - the contract, declared and not implemented: port protocols, settings schema keys, JSON schemas, command-line
     arguments;
   - a Storybook story for each state of every screen the change touches (`stories/`);
   - an ADR in `docs/adr/` for each architectural decision.
2. **The owner's merge is the decision.** Only the owner merges a design pull request.
3. **The description holds two tables.** `Decisions`: each decision of the design with the owner's answer.
   `Tasks`: a key, a title, the examples and contract parts the task turns green, the keys it follows, its size and
   its steps (ADR 0013).
   Publishing files one task per row and replaces each key in the `.feature` files with the task's number in the
   same pull request. Until then the check of the features fails on the key: `@target` takes only `@task-<n>`.
4. **Tasks are handed to the engine after the merge**, so that a worker starts from a base that holds the examples.
5. **A task's contract is its examples.** A task is done when its examples run without `@target` and pass. Its body
   names the examples and does not retell them. Inside a task the worker writes a failing test first, as its role
   says.
6. **A task without behaviour still has an example** (a skill the plugin registers, a file that is gone). Where
   nothing can check it, its rule is tagged `@doc` and the review checks it.
7. **Files are in English.** The discussion with the owner may be in his language and quotes the pull request; no
   translated copy is kept.
8. **A design or a task is decided by what changes.** A change of behaviour or of a decision (new or changed examples,
   glossary words, an ADR) is a design pull request. A fix of code that breaks a rule already written is a task, filed
   at once with Seen / Expected / Where by whoever finds it (the architect, or a role through a finding); it changes no rule (`docs/adr/0007-a-task-does-not-change-the-rules.md`).
9. **During a design, the owner is asked only questions of product meaning and the merge of the design pull
   request.** Writing a design, its critic rounds, pushing, opening the pull request and filing its tasks need no
   separate yes. Outside a design the engine still asks him about money, keys, infrastructure and, unless `merge_without_owner`, the
   merge of tasks.

## Consequences

- Notes outside the repository keep no designs or plans.
- A design that changes nothing observable has no examples and is an ADR alone.
- The engine's `design` workflow, when it is built, does these steps instead of a chat session.
