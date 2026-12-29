"""Small, explicit local JSON acceptance profile; no general schema resolver."""
import json
from decimal import Decimal, InvalidOperation
from hashlib import sha256

MAX_BYTES = 1_048_576
MAX_DEPTH = 64
MAX_SCHEMA_DEPTH = 16


class ContractError(ValueError):
    """Stable classification without echoing input text or model content."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def canonical(value) -> bytes:
    """Project-specific deterministic spelling, not universal JSON canonicalization."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def scalar_text(value):
    if type(value) is not str:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _depth_guard(text):
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ContractError("limit")
        elif char in "]}":
            depth -= 1


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate name")
        result[key] = value
    return result


def _number(token):
    if len(token) > 256:
        raise ValueError("numeric token too long")
    n = Decimal(token)
    if not n.is_finite() or (not n.is_zero() and abs(n.adjusted()) > 308):
        raise ValueError("unsupported numeric magnitude")
    if abs(n.as_tuple().exponent) > 4096:
        raise ValueError("unsupported exponent")
    return n


def _integer(token):
    if len(token) > 256:
        raise ValueError("integer token too long")
    return int(token)


def _bad_constant(_):
    raise ValueError("non-JSON number")


def _check_strings(node):
    if type(node) is str and not scalar_text(node):
        raise ValueError("not a Unicode scalar string")
    if type(node) is dict:
        for key, value in node.items():
            _check_strings(key)
            _check_strings(value)
    if type(node) is list:
        for item in node:
            _check_strings(item)


def parse_document(raw, error_code):
    if type(raw) is not bytes:
        raise ContractError(error_code)
    if len(raw) > MAX_BYTES:
        raise ContractError("limit")
    try:
        text = raw.decode("utf-8", "strict")
        _depth_guard(text)
        value = json.loads(text, object_pairs_hook=_unique, parse_int=_integer,
                           parse_float=_number, parse_constant=_bad_constant)
        _check_strings(value)
        return value
    except ContractError:
        raise
    except (ValueError, InvalidOperation, RecursionError):
        raise ContractError(error_code) from None


SCALARS = frozenset({"string", "integer", "number", "boolean", "null"})


def check_schema(node, depth=0, budget=None):
    """Require closed, fully required objects; refuse keywords not implemented here."""
    if budget is None:
        budget = [4096]
    budget[0] -= 1
    if depth > MAX_SCHEMA_DEPTH or budget[0] < 0:
        raise ContractError("limit")
    if type(node) is not dict or type(node.get("type")) is not str:
        raise ContractError("schema_profile")
    kind = node["type"]
    if depth == 0 and kind != "object":
        raise ContractError("schema_profile")
    if kind == "object":
        if set(node) != {"type", "properties", "required", "additionalProperties"}:
            raise ContractError("schema_profile")
        props, keys = node["properties"], node["required"]
        if type(props) is dict and len(props) > budget[0]:
            raise ContractError("limit")
        if (node["additionalProperties"] is not False or type(props) is not dict or
                type(keys) is not list or not all(scalar_text(k) for k in props) or
                not all(scalar_text(k) for k in keys) or len(keys) != len(props) or
                set(keys) != set(props)):
            raise ContractError("schema_profile")
        for child in props.values():
            check_schema(child, depth + 1, budget)
    elif kind == "array" and set(node) == {"type", "items"}:
        check_schema(node["items"], depth + 1, budget)
    elif kind not in SCALARS or set(node) != {"type"}:
        raise ContractError("schema_profile")


def matches(schema, value):
    kind = schema["type"]
    if kind == "object":
        props = schema["properties"]
        return (type(value) is dict and set(value) == set(props) and
                all(matches(child, value[key]) for key, child in props.items()))
    if kind == "array":
        return type(value) is list and all(matches(schema["items"], v) for v in value)
    if kind == "integer":
        return type(value) is int or (type(value) is Decimal and value == value.to_integral_value())
    if kind == "number":
        return type(value) in (int, Decimal)
    return {"string": str, "boolean": bool, "null": type(None)}[kind] is type(value)
