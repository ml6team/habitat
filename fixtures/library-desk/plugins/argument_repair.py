"""argument_repair: the built-in middleware of design note 041 as a plugin (design note 051).

The seed the code proposer starts from. Before a call reaches the tools:

- a value shaped like a JSON Schema with a value (`{"type": "string", "value": X}`, with any
  of `title`, `description`, `format`) is replaced by X, repeatedly;
- the garbled form a small model also writes, the value packed into `type` with broken
  quoting (`{"type": "string\\": \\"M1005"}`), is recovered as the text after the last `": "`
  with quotes stripped, only where the property wants a string;
- any other copied schema without a value (`{"title": "Query", "type": "string"}`) is
  dropped, so the tool reports the argument missing rather than mistyped;
- a scalar is coerced to the property's single declared scalar type (`"12"` to 12 for an
  integer, 12 to `"12"` for a string, `"true"` to true for a boolean).

Properties declared as objects, and arguments the schema does not declare, are left alone.
It never adds a key and never invents a value. The hook receives copies as JSON values and
runs in a fresh sandbox process per call, so it keeps no state.
"""

import json
import math
import re

# Keys a JSON Schema fragment uses; a dict made only of these is shaped like a schema.
SCHEMA_KEYS = frozenset(
    {"type", "title", "description", "value", "format", "default", "enum", "examples"}
)
SCALAR_TYPES = frozenset({"string", "integer", "number", "boolean"})
INTEGER_TEXT = re.compile(r"^-?\d+$")
# The broken quoting a small model leaves inside a schema's `type`: `string": "M1005`.
GARBLE = '": "'


def declared_types(schema):
    """Every JSON type a property's schema allows, through `type` lists and anyOf/oneOf."""
    if not isinstance(schema, dict):
        return frozenset()
    found = set()
    declared = schema.get("type")
    if isinstance(declared, str):
        found.add(declared)
    elif isinstance(declared, list):
        found.update(kind for kind in declared if isinstance(kind, str))
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list):
            for option in options:
                found.update(declared_types(option))
    return frozenset(found)


def schema_shaped(value):
    """The value when it looks like a JSON Schema fragment, else None."""
    if not isinstance(value, dict) or not value:
        return None
    if not set(value) <= SCHEMA_KEYS:
        return None
    named = isinstance(value.get("type"), (str, list)) or isinstance(value.get("title"), str)
    return value if named else None


def json_type(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def allowed(value, types):
    kind = json_type(value)
    return kind in types or (kind == "integer" and "number" in types)


def coerced(value, target):
    """`value` as `target` when it is a plain spelling of a `target` value; else unchanged."""
    if target == "string" and isinstance(value, (bool, int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        text = value.strip()
        if target == "integer" and INTEGER_TEXT.match(text):
            return int(text)
        if target == "number":
            try:
                number = float(text)
            except ValueError:
                return value
            return number if math.isfinite(number) else value
        if target == "boolean" and text.lower() in ("true", "false"):
            return text.lower() == "true"
    if target == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def garbled_value(node):
    """The value packed into a schema's `type` with broken quoting; only for a dict whose one
    key is `type` and whose text starts with a JSON type name. Always text the model wrote."""
    declared = node.get("type")
    if set(node) != {"type"} or not isinstance(declared, str) or GARBLE not in declared:
        return None
    head = declared.split('"', 1)[0].strip()
    if head not in SCALAR_TYPES:
        return None
    found = declared.rsplit(GARBLE, 1)[1].strip().strip('"').strip()
    return found or None


def repaired(value, schema):
    """(keep, value): whether the argument stays, and its repaired value."""
    types = declared_types(schema)
    if not types or "object" in types:
        return True, value
    shaped = schema_shaped(value)
    while shaped is not None and "value" in shaped:
        value = shaped["value"]
        shaped = schema_shaped(value)
    if shaped is not None:
        recovered = garbled_value(shaped)
        if recovered is not None and types & SCALAR_TYPES == frozenset({"string"}):
            return True, recovered
        # A schema copied in place of a value: drop it, so the tool reports it missing.
        return False, value
    targets = types & SCALAR_TYPES
    if len(targets) == 1 and not allowed(value, types):
        return True, coerced(value, next(iter(targets)))
    return True, value


def repair(arguments, schema):
    """Arguments repaired against a tool's JSON Schema; never adds a key or invents a value."""
    found = schema.get("properties")
    properties = found if isinstance(found, dict) else {}
    result = {}
    for key, value in arguments.items():
        if key not in properties:
            result[key] = value
            continue
        keep, fixed = repaired(value, properties[key])
        if keep:
            result[key] = fixed
    return result


def on_call(call, tool):
    """The call with its arguments repaired against the tool's parameters."""
    parameters = tool.get("parameters")
    arguments = call.get("arguments")
    if not isinstance(parameters, dict) or not isinstance(arguments, dict):
        return None
    return {"name": call["name"], "arguments": repair(arguments, parameters)}
