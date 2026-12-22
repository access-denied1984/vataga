"""A value of a port read as JSON and back: the dataclasses of `vataga.engine.ports` and the plugin's rows keep their type and their tuples."""
import dataclasses
import json

from vataga.engine import ports

TYPES = {cls.__name__: cls for cls in vars(ports).values() if isinstance(cls, type) and dataclasses.is_dataclass(cls)}


def encode(value):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"__type": type(value).__name__, **{field.name: encode(getattr(value, field.name)) for field in dataclasses.fields(value)}}
    if isinstance(value, tuple):
        return {"__tuple": [encode(item) for item in value]}
    if isinstance(value, (set, frozenset)):
        return {"__set": sorted((encode(item) for item in value), key=json.dumps)}
    if isinstance(value, list):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        return {"__dict": [[encode(key), encode(item)] for key, item in value.items()]}
    return value


def decode(value):
    if isinstance(value, list):
        return [decode(item) for item in value]
    if isinstance(value, dict):
        if "__tuple" in value:
            return tuple(decode(item) for item in value["__tuple"])
        if "__set" in value:
            return frozenset(decode(item) for item in value["__set"])
        if "__dict" in value:
            return {decode(key): decode(item) for key, item in value["__dict"]}
        if "__type" in value:
            return TYPES[value["__type"]](**{key: decode(item) for key, item in value.items() if key != "__type"})
    return value


def dumps(value) -> str:
    return json.dumps(encode(value), sort_keys=True)


def loads(text: str):
    return decode(json.loads(text))
