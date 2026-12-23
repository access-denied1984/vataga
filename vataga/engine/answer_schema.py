"""The schema of a role's answer as one run of it is held to (docs/adr/0026-a-role-answers-by-a-schema.md).

`roles.<r>.result_schema` is a schema of the result's `data` for each verdict, merged over the layers by verdict and by property, or one table
for all verdicts, which replaces what the lower layers hold. The options of the open question are put where a property says `OPTIONS`.
"""
import json

from ..agents import protocol

OPTIONS = "{options}"       # `properties.<name> = { enum = "{options}" }`: the ids of the open question


def _laid_over(low, high):
    found = {**low, **high}
    if "properties" in low or "properties" in high:
        found["properties"] = {**low.get("properties", {}), **high.get("properties", {})}
    return found


def merged(loaded, role):
    """`roles.<role>.result_schema` of every layer, the lowest first, laid over each other; None when no layer sets it."""
    path = f"roles.{role}.result_schema"
    layers = [value for _, value in loaded.history.get(path, ())] if path in loaded.values else []
    found = None
    for table in layers:
        if not protocol.by_verdict(table):
            found = table
            continue
        base = found if protocol.by_verdict(found) else {}
        found = {**base, **{verdict: _laid_over(base.get(verdict, {}), own) for verdict, own in table.items()}}
    return found


def _filled(schema, ids):
    """`schema` with `ids` in the properties that hold `OPTIONS`; with no ids those properties are left out."""
    if "properties" not in schema:
        return schema
    properties, gone = {}, set()
    for name, held in schema["properties"].items():
        if not (isinstance(held, dict) and held.get("enum") == OPTIONS):
            properties[name] = held
        elif ids:
            properties[name] = {**held, "enum": list(ids)}
        else:
            gone.add(name)
    found = {**schema, "properties": properties}
    if gone and "required" in found:
        found["required"] = [name for name in found["required"] if name not in gone]
    return found


def _needing(schema, name):
    """`schema` that requires `name`, when it names it."""
    if name not in schema.get("properties", {}) or name in schema.get("required", ()):
        return schema
    return {**schema, "required": [*schema.get("required", ()), name]}


def of(loaded, role, question=None):
    """The `RunSpec.result_schema` of a run of `role`. `question` is `(option ids, whether it is an ask of the scheme)` of the open question
    the run answers, None for a run that answers none."""
    found = merged(loaded, role)
    if found is None:
        return None
    ids, scheme = question or ((), False)
    if not protocol.by_verdict(found):
        return _filled(found, ids)
    found = {verdict: _filled(own, ids) for verdict, own in found.items()}
    if question is not None:
        needed = {**dict.fromkeys(loaded.value(f"roles.{role}.answers", []), "option" if scheme else "text"),
                  **dict.fromkeys(loaded.value(f"roles.{role}.escalates", []), "reason")}
        for verdict, name in needed.items():
            if verdict in found:
                found[verdict] = _needing(found[verdict], name)
    return found


def text(schema):
    """The paragraph of a role's prompt that says what the `data` of its result holds; empty without a schema."""
    if not schema:
        return ""
    if not protocol.by_verdict(schema):
        return f"The `data` of your result follows this JSON Schema: {json.dumps(schema)}\n"
    lines = "".join(f"- {verdict}: {json.dumps(own)}\n" for verdict, own in schema.items())
    return f"The `data` of your result follows the JSON Schema of its verdict:\n{lines}"
