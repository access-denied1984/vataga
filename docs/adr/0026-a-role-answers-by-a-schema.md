# 26. A role answers by a schema

Status: accepted when the owner merges the pull request that adds this file. It fills the setting `roles.<r>.result_schema`,
which exists and is shipped empty.

## Context

- The adapter checks an answer against a JSON Schema. Claude is given the schema and refuses a wrong form itself; Codex and Hermes
  learn the form from the text and are checked after their turn. The schema fixes the verdict only: `data` may be any object, since no role ships a `result_schema`.
- From 13 to 23 December 20 answers of the orchestrator were refused after the run. In 19 of them the answer stood one level too
  deep, `data.data.option`. The schema let it through, and the round was spent. 7 more were taken without their option.
- Tried with the client of Claude: with a strict schema it refuses such an answer at once, says why, and the model gives it again
  in the same run.

## Decision

1. **The form of a role's answer is its schema in the settings.** The shipped roles have one, a repository can change it.
2. **There is a schema for each verdict,** because an answer and an escalation hold different fields. It allows no field it
   does not name.
3. **The options of the question are part of it.** The engine puts them in when the role starts.
4. **One schema serves all:** the client of the agent, the check of the adapter, and the text that tells the role what to
   answer. The instructions of the roles hold no form of their own.
5. **A wrong form is put right in the same run,** while the agent still knows its answer. It spends no round. A client that takes
   no schema is told what is wrong and answers again (`result_retries`).

## Contract

```toml
[roles.orchestrator.result_schema.answer]          # by verdict; was one table for all verdicts
required = ["reason"]
properties.option = { enum = "{options}" }         # the ids of the open question; required when it is an ask of the scheme
properties.reason = { type = "string" }
properties.text = { type = "string" }              # required for an answer to a role's question
properties.remainder = { type = "string" }
properties.noticed = { type = "array" }            # in every verdict of every role: what it saw beside its task
additionalProperties = false                       # shipped for every verdict
```

- `protocol.result_schema(spec)` is a `oneOf` over the verdicts where the client takes it, else the union of their fields, and
  the adapter checks the verdict's own schema. A `result_schema` that is one table for all verdicts still loads.
- The layers are merged by verdict and by property, so a repository that adds a field keeps the rest. A single table of a higher
  layer replaces them all, as today.
- The shipped schemas name every field the engine reads (`remainder`, `noticed`, the tasks of `cards_check`, the steps of a plan); a test holds
  them against the examples in the roles' instructions. `{options}` with no question or no options leaves the property out.
- `result_retries` of the adapter bounds decision 5, as today. After that the run is `failed`.
- `question_check` and `answer_check` keep what a schema cannot say, such as the evidence of a claim.

## Consequences

- #1061 asks a part of this for the options of an answer and for escalations.
- A plugin or a repository with a role of its own that writes extra fields has to name them.
