# Product spec

The spec is the `.feature` files under this folder. `tests/product/test_features.py` runs every one of them with
pytest-bdd; a new file needs no registration. A step whose text matches no step definition fails the suite.
Scenario names are unique within a file, its rules included; a repeated name fails the collection.

## Tags

- `@target`: the behaviour is not built yet; the example runs and has to fail. One that passes fails the suite: it shows
  nothing, or its task is done and left the tag on. One with a step nobody wrote fails it too: the code of the steps
  comes with the example. It must carry `@task-<n>` (the task that builds it), else the collection fails.
- `@live`: needs a real outside system; deselected from the normal run.
- `@doc`: documents a rule and is not executable; deselected.

A `Rule:` without examples is accepted.

## Contracts

`product/contract/` holds what vataga promises whatever does the work inside. Each example reads as one thing the owner,
or somebody outside of the engine, sees. `tests/contract/` runs them, a suite of its own that takes nothing from the
other tests: its steps change what is outside of the engine, let time pass and look at what can be seen.

    python -m pytest -c tests/contract/pytest.ini --rootdir=. --confcutdir=tests/contract tests/contract

- Whoever writes the promise writes its test: the architect in the design, triage for a finding. The worker changes neither:
  `product/`, `tests/contract/` and `tests/bugs/` are rules. The machine's `check` command runs the suite first, on the
  commit alone: `vataga/` and these folders are checked out into an empty one, so that no other file has a say.
- Here a `@target` example has to fail in the assertion of a `Then` step. An error in a step fails the suite.
- Each example runs once for each engine in `SERVING` of `tests/contract/stand.py`. Another implementation is added there,
  and passes, before a machine can choose it; `test_serving.py` fails when `vataga engine core` starts any other.
- A bug that reached the owner adds the example that would have caught it, or says why no promise was broken.
- A task that makes an example of another task pass cannot turn it on: its worker asks, and the architect takes the tag off.

The other examples of `product/` keep their step code in `tests/product/steps/`, which a task may change.

## Levels of the tests

Each test has one level (`architecture/test-levels.feature`, words in the glossary). `tests/contract/` and `tests/live/` are levels by
their folder; the examples of `product/` outside of the contract and `tests/bugs/` count as integration. Any other test is a unit test
unless it is marked:

    @pytest.mark.integration("git")      # the one real thing it needs: git, process or network; a process may use the other two
    @pytest.mark.unit                    # a test of the list below that was rewritten

A unit test may write in a folder of its own, a store it opens there included. A fixture that several tests share counts for each
test that uses it. The level `live` is not the tag `@live`: the tag marks an example of a feature that needs a real outside system.

`architecture/not-unit-yet.txt` names the tests that reached outside before there were levels. They are held to nothing and run with the
integration tests. A task that rewrites one marks it, and does not touch the list: nothing is added to it, and a name whose test is
gone or marked says nothing. The list goes when all of its tests are marked or gone.

## Designs

A change is designed as a pull request into this folder: its rules
and examples, new glossary words, the contract it declares, the stories of the screens it touches and its ADRs. The
owner's merge is the decision. Until its tasks are filed, a design's `@target` examples carry task keys and this
check fails on them.
