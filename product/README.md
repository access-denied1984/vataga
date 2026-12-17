# Product spec

The spec is the `.feature` files under this folder. `tests/product/test_features.py` runs every one of them with
pytest-bdd; a new file needs no registration. A step whose text matches no step definition fails the suite.
Scenario names are unique within a file, its rules included; a repeated name fails the collection.

## Tags

- `@target`: the behaviour is not built yet; the example is deselected. It must carry `@task-<n>` (the task that builds
  it), else the collection fails.
- `@live`: needs a real outside system; deselected from the normal run.
- `@doc`: documents a rule and is not executable; deselected.

A `Rule:` without examples is accepted.

## Designs

A change is designed as a pull request into this folder (`docs/adr/0001-a-design-is-a-pull-request.md`): its rules
and examples, new glossary words, the contract it declares, the stories of the screens it touches and its ADRs. The
owner's merge is the decision. Until its tasks are filed, a design's `@target` examples carry task keys and this
check fails on them.

## A task does not change the rules

A task's pull request may change this folder and `docs/adr/` only by turning `@target @task-<n>` into `@task-<n>`
for the examples of its own task (`sp-<n>` of its branch); a branch `design/<topic>` may change anything. The rules
check runs in CI on every pull request and fails on any other change
(`docs/adr/0007-a-task-does-not-change-the-rules.md`). `tests/product/plain_words.txt` and the step code are not
rules.
