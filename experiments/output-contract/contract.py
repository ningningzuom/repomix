"""Prepare and check a single structured Responses-style exchange, entirely offline."""
import re
from dataclasses import dataclass
from typing import Callable

from json_profile import (
    MAX_BYTES, ContractError, canonical, check_schema, digest, matches,
    parse_document, scalar_text,
)


def _name(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _wire_fields(model, name, schema, prompt):
    if not _name(model, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"):
        raise ContractError("request")
    if not _name(name, r"[A-Za-z0-9_-]{1,64}"):
        raise ContractError("request")
    if type(prompt) is not str or len(prompt) > MAX_BYTES:
        raise ContractError("request")
    if not scalar_text(prompt) or not prompt.strip():
        raise ContractError("request")
    check_schema(schema)
    return {
        "model": model, "input": prompt,
        "text": {"format": {"type": "json_schema", "name": name, "schema": schema}},
        "reasoning": {"effort": "none"}, "stream": False,
    }


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    """Immutable exact bytes. A reconstructed instance obeys the same wire checks."""
    wire: bytes

    def __post_init__(self):
        data = parse_document(self.wire, "request")
        try:
            f = data["text"]["format"]
            expected = _wire_fields(data["model"], f["name"], f["schema"], data["input"])
        except (KeyError, TypeError):
            raise ContractError("request") from None
        if canonical(expected) != self.wire:
            raise ContractError("request")

    @property
    def wire_sha256(self):
        return digest(self.wire)

    @property
    def schema_sha256(self):
        schema = parse_document(self.wire, "request")["text"]["format"]["schema"]
        return digest(canonical(schema))


def build_request(*, model: str, name: str, schema: dict, prompt: str) -> PreparedRequest:
    """Build bytes only. Does not create a client, read configuration or connect."""
    return PreparedRequest(canonical(_wire_fields(model, name, schema, prompt)))


@dataclass(frozen=True, slots=True)
class Result:
    value: dict
    reported_model: str
    captured_sha256: str
    response_sha256: str
    body_sha256: str

    @property
    def provider_enforcement(self):
        return "unverified"


def _same_tree(left, right):
    # Python containers otherwise consider numeric zero equal to JSON false.
    if type(left) is not type(right):
        return False
    if type(right) is dict:
        return (left.keys() == right.keys() and
                all(_same_tree(left[k], v) for k, v in right.items()))
    if type(right) is list:
        return len(left) == len(right) and all(_same_tree(a, b) for a, b in zip(left, right))
    return left == right


def _single_text(env):
    output = env.get("output")
    if type(output) is not list or len(output) != 1:
        raise ContractError("content")
    msg = output[0]
    if (type(msg) is not dict or msg.get("type") != "message" or
            msg.get("role") != "assistant" or msg.get("status") != "completed"):
        raise ContractError("content")
    if "phase" in msg and msg["phase"] != "final_answer":
        raise ContractError("content")
    parts = msg.get("content")
    if type(parts) is not list or len(parts) != 1 or type(parts[0]) is not dict:
        raise ContractError("content")
    part = parts[0]
    if part.get("type") == "refusal":
        raise ContractError("refusal")
    if part.get("type") != "output_text" or type(part.get("text")) is not str:
        raise ContractError("content")
    if not part["text"].strip():
        raise ContractError("empty")
    return part["text"].encode("utf-8")


def inspect_exchange(request: PreparedRequest, captured_request_bytes: bytes,
                     response_bytes: bytes) -> Result:
    """Evaluate a local capture; never fetch missing data or repair a response."""
    if type(request) is not PreparedRequest:
        raise ContractError("request")
    if type(captured_request_bytes) is not bytes or captured_request_bytes != request.wire:
        raise ContractError("capture")
    expected = parse_document(request.wire, "request")
    env = parse_document(response_bytes, "envelope_json")
    if (type(env) is not dict or env.get("object") != "response" or
            type(env.get("id")) is not str or not env["id"].strip() or
            type(env.get("created_at")) is not int or env["created_at"] < 0):
        raise ContractError("envelope")
    if env.get("model") != expected["model"]:
        raise ContractError("identity")
    status = env.get("status")
    details = env.get("incomplete_details")
    if status == "incomplete" and type(details) is dict and details.get("reason") == "content_filter":
        raise ContractError("refusal")
    if status in ("incomplete", "failed"):
        raise ContractError(status)
    if status != "completed":
        raise ContractError("status")
    if env.get("error") is not None or env.get("incomplete_details") is not None:
        raise ContractError("envelope")
    fmt = expected["text"]["format"]
    if "tools" in env and env["tools"] != []:
        raise ContractError("echo")
    if "text" in env:
        echo = env["text"]
        if type(echo) is not dict or not _same_tree(echo.get("format"), fmt):
            raise ContractError("echo")
    if "reasoning" in env:
        echo = env["reasoning"]
        if type(echo) is not dict or echo.get("effort") != "none":
            raise ContractError("echo")
    body = _single_text(env)
    value = parse_document(body, "body_json")
    if not matches(fmt["schema"], value):
        raise ContractError("shape")
    return Result(value, env["model"], digest(captured_request_bytes),
                  digest(response_bytes), digest(body))


Fixture = Callable[[bytes], tuple[bytes, bytes]]


def replay(request: PreparedRequest, fixture_transport: Fixture, *, advertised: str) -> Result:
    """Invoke a trusted local fixture once. Never retry or substitute a weaker format."""
    if advertised != "json_schema":
        raise ContractError("capability")
    if type(request) is not PreparedRequest:
        raise ContractError("request")
    try:
        capture = fixture_transport(request.wire)
    except Exception:
        raise ContractError("transport") from None
    if type(capture) is not tuple or len(capture) != 2:
        raise ContractError("transport")
    return inspect_exchange(request, *capture)
