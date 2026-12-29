"""Run a generated example or inspect three local, pre-recorded JSON files."""
import argparse
import json
from pathlib import Path

from contract import ContractError, PreparedRequest, build_request, inspect_exchange, replay
from json_profile import MAX_BYTES


def example(invalid):
    schema = {"type": "object", "properties": {"label": {"type": "string"}},
              "required": ["label"], "additionalProperties": False}
    request = build_request(model="sample-model", name="label", schema=schema,
                            prompt="Classify the sample color.")

    def fixture(received):
        text = json.dumps({"label": 3 if invalid else "blue"})
        message = {"type": "message", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": text}]}
        envelope = {"object": "response", "id": "example", "created_at": 1,
                    "model": "sample-model", "status": "completed", "output": [message]}
        return received, json.dumps(envelope).encode("utf-8")

    return replay(request, fixture, advertised="json_schema")


def local_bytes(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except (ValueError, OSError):
        raise ContractError("file") from None
    if len(raw) > MAX_BYTES:
        raise ContractError("limit")
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--invalid", action="store_true", help="demo with a wrong field type")
    mode.add_argument("--files", nargs=3, metavar=("REQUEST", "CAPTURE", "RESPONSE"),
                      help="inspect exact prepared, captured and response bytes from local files")
    args = parser.parse_args()
    try:
        if args.files:
            req, cap, response = (local_bytes(path) for path in args.files)
            result = inspect_exchange(PreparedRequest(req), cap, response)
        else:
            result = example(args.invalid)
    except ContractError as exc:
        print(json.dumps({"status": "rejected", "code": exc.code}))
        return 2
    print(json.dumps({"status": "valid", "wire_sha256": result.captured_sha256,
                      "response_sha256": result.response_sha256, "body_sha256": result.body_sha256,
                      "provider_enforcement": result.provider_enforcement}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
