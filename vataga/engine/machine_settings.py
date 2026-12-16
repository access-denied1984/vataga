"""A machine's own settings through the hub, for the CLI and the owner's bot: `GET|PUT /api/machines/{m}/settings`.

`ask(path, body=None, method=None)` is the caller's way to the local daemon (`api.ask_local` with the loaded settings); a refusal of
the machine or the hub raises `api.LocalRefused` with its reason, which the caller shows as it is.
"""
import json
import tomllib
from urllib.parse import quote

SECTION = "providers"       # the section `show` reads when the owner names none


def parse_value(text):
    """The value a `key=value` word holds, read as a TOML value (`3`, `true`, `"a b"`, `["x", "y"]`); a word that is not one is a string."""
    if "\n" in text:
        return text
    try:
        return tomllib.loads(f"v = {text}")["v"]
    except (tomllib.TOMLDecodeError, KeyError):
        return text


def parse_assignments(words):
    """`{key: value}` of `key=value` words (split at the first `=`); ValueError naming the word that has no key or no `=`."""
    found = {}
    for word in words:
        key, equals, value = word.partition("=")
        if not key or not equals:
            raise ValueError(f"expected key=value, got {word!r}")
        found[key] = parse_value(value)
    if not found:
        raise ValueError("expected key=value")
    return found


def path_of(machine, section=None):
    base = f"/api/machines/{quote(machine, safe='')}/settings"
    return f"{base}?section={quote(section, safe='')}" if section else base


def lines_of(answer, prefix=""):
    """`<key> = <value as JSON>\\t<layer>` for each leaf of the answer under `prefix`; an answer with no leaves is shown as it came."""
    if not isinstance(answer, dict) or "sections" not in answer:
        return [json.dumps(answer)]
    return [f"{one['path']} = {json.dumps(one['value'])}\t{one.get('layer', '')}" for one in answer["sections"]
            if one["path"].startswith(prefix)]


def show(ask, machine, key=None):
    """The leaves of the section of `key` (default `providers`) that start with `key`, as lines."""
    key = key or SECTION
    return lines_of(ask(path_of(machine, key.split(".")[0]), None, "GET"), key)


def write(ask, machine, set_=None, reset=None):
    """Set and/or reset keys on `machine`, on the version it shows now; the machine's answer."""
    version = ask(path_of(machine), None, "GET")["version"]
    body = {"version": version}
    if set_:
        body["set"] = set_
    if reset:
        body["reset"] = list(reset)
    return ask(path_of(machine), body, "PUT")
