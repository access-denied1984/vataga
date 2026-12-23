# 26. A role answers by a schema

Status: accepted when the owner merges the pull request that adds this file. It fills the setting `roles.<r>.result_schema`,
which exists and is shipped empty.

## Context

- The engine gives an agent a JSON Schema of its result, and the adapter checks the answer against it. The schema fixes the
  verdict only: `data` may be any object, since no role ships a `result_schema`.
- From 13 to 23 December 20 answers of the orchestrator were refused or lost their option after the run. In 19 of them the
  answer was right and stood one level too deep, `data.data.option`. The schema let it through, and the round was spent.
- Tried with the client of Claude: with a strict schema it refuses such an answer at once, says why, and the model gives it again
  in the same run.

## Decision

1. **The form of a role's answer is its schema in the settings.** The shipped roles have one, a repository can change it.
2. **There is a schema for each verdict,** because an answer and an escalation hold different fields. It allows no field it
   does not name.
3. **The options of the question are part of it.** The engine puts them in when the role starts.
4. **One schema serves all:** the client of the agent, the check of the adapter, and the text that tells the role what to
   answer. The instructions of the roles hold no form of their own.
5. **A wrong form is put right in the same run,** while the agent still knows its answer. It spends no round.

## Contract

```toml
[roles.orchestrator.result_schema.answer]          # by verdict; was one table for all verdicts
required = ["reason"]
properties.option = { enum = "{options}" }         # the ids of the open question; required when it is an ask of the scheme
properties.reason = { type = "string" }
properties.text = { type = "string" }
additionalProperties = false                       # shipped for every verdict
```

- `protocol.result_schema(spec)` is a `oneOf` over the verdicts where the client takes it, else the union of their fields, and
  the adapter checks the verdict's own schema. A `result_schema` that is one table for all verdicts still loads.
- `result_retries` of the adapter bounds decision 5, as today. After that the run is `failed`.
- `question_check` and `answer_check` keep what a schema cannot say, such as the evidence of a claim.
- `.vataga/result.json` of an agent without an adapter is checked by the same schema.

## Consequences

- A plugin or a repository with a role of its own that writes extra fields has to name them.
