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

## Boundary check

`tests/product/test_boundaries.py` checks the import rules of `docs/adr/0002-new-code-by-context.md` on the repository
with import-linter, using the modules and legacy paths of `product/contexts.md` (`tests/product/boundaries.py` makes
the contracts). It runs with the normal tests and in CI; the examples of `architecture/boundaries.feature` run the same
check on a scratch package.
