"""Offline checks for the request, capture and output boundaries."""
import json
import unittest
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256

import contract as c

SCHEMA = {"type": "object", "properties": {"label": {"type": "string"}},
          "required": ["label"], "additionalProperties": False}
MODEL = "sample-model"


def wire(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def response(body='{"label":"blue"}', **updates):
    result = {"object": "response", "id": "r1", "created_at": 1, "model": MODEL,
              "status": "completed", "output": [
                  {"type": "message", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": body}]}]}
    return {**result, **updates}


def prepare(schema=None):
    return c.build_request(model=MODEL, name="label", schema=SCHEMA if schema is None else schema,
                           prompt="Classify the sample color.")


class OfflineContractTest(unittest.TestCase):
    def setUp(self):
        self.request = prepare()

    def checked(self, obj=None, capture=None):
        return c.inspect_exchange(self.request, self.request.wire if capture is None else capture,
                                  wire(response() if obj is None else obj))

    def reject(self, code, function, *args):
        with self.assertRaises(c.ContractError) as raised:
            function(*args)
        self.assertEqual(raised.exception.code, code)

    def test_exact_request_and_receipt(self):
        req = self.request
        self.assertEqual(json.loads(req.wire), {
            "model": MODEL, "input": "Classify the sample color.",
            "reasoning": {"effort": "none"}, "stream": False,
            "text": {"format": {"type": "json_schema", "name": "label", "schema": SCHEMA}}})
        observed = []
        def exchange(raw):
            observed.append(raw)
            return raw, wire(response())
        result = c.replay(req, exchange, advertised="json_schema")
        self.assertEqual(observed, [req.wire])
        self.assertEqual(result.value, {"label": "blue"})
        self.assertEqual(result.captured_sha256, sha256(req.wire).hexdigest())
        self.assertEqual(req.wire_sha256, result.captured_sha256)
        self.assertEqual(req.schema_sha256, sha256(json.dumps(SCHEMA, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest())
        self.assertEqual(result.response_sha256, sha256(wire(response())).hexdigest())
        self.assertEqual(result.body_sha256, sha256(b'{"label":"blue"}').hexdigest())
        self.assertEqual(result.provider_enforcement, "unverified")

    def test_schema_frozen_independent_of_caller_mutation(self):
        s = deepcopy(SCHEMA)
        req = prepare(s)
        s["properties"]["label"]["type"] = "array"
        self.assertEqual(req.wire, self.request.wire)

    def test_declared_not_supported(self):
        for mode in ("unknown", "json_object", "tool_arguments", "text"):
            with self.subTest(mode=mode), self.assertRaises(c.ContractError) as raised:
                c.replay(self.request, lambda _: self.fail("must not dispatch"), advertised=mode)
            self.assertEqual(raised.exception.code, "capability")

    def test_capture_is_exact_and_rejects_downgraded_request(self):
        payload = json.loads(self.request.wire)
        payload["text"]["format"] = {"type": "json_object"}
        for capture in (wire(payload), self.request.wire + b" "):
            self.reject("capture", self.checked, None, capture)

    def test_one_call_on_error(self):
        attempts = []
        def broken(raw):
            attempts.append(raw)
            raise ValueError("synthetic")
        with self.assertRaises(c.ContractError) as raised:
            c.replay(self.request, broken, advertised="json_schema")
        self.assertEqual(raised.exception.code, "transport")
        self.assertEqual(attempts, [self.request.wire])

    def test_schema_subset_rejects_unsupported_or_ambiguous_constraints(self):
        for s in ({}, {"type": "array", "items": {"type": "string"}},
                  {**SCHEMA, "description": "not supported"},
                  {**SCHEMA, "additionalProperties": True},
                  {**SCHEMA, "required": ["label", "label"]},
                  {**SCHEMA, "required": []},
                  {**SCHEMA, "properties": {"label": {"type": "string", "enum": ["blue"]}}},
                  {**SCHEMA, "properties": {1: {"type": "string"}}}):
            with self.subTest(s=s):
                self.reject("schema_profile", prepare, s)

    def test_envelope_status_and_identity(self):
        for field, value, code in (("status", "failed", "failed"), ("status", "queued", "status"),
                                  ("status", "incomplete", "incomplete"),
                                  ("model", "other", "identity"),
                                  ("id", " ", "envelope"), ("created_at", False, "envelope"),
                                  ("error", {"code": "unknown"}, "envelope"),
                                  ("incomplete_details", {"reason": "test"}, "envelope"),
                                  ("object", "unrelated", "envelope")):
            with self.subTest(field=field):
                self.reject(code, self.checked, response(**{field:value}))

    def test_no_tool_or_mixed_or_wrong_role(self):
        msg = response()["output"][0]
        for output in ([], [msg, msg], [{"type":"function_call"}],
                       [{**msg, "role": "user"}], [{**msg, "status": "incomplete"}],
                       [{**msg, "content": []}], [{**msg, "content": msg["content"] * 2}]):
            with self.subTest(output=output):
                self.reject("content", self.checked, response(output=output))
        self.reject("refusal", self.checked, response(output=[{**msg, "content":[{"type":"refusal"}]}]))

    def test_explicit_message_phase_must_be_final(self):
        msg = response()["output"][0]
        final = self.checked(response(output=[{**msg, "phase": "final_answer"}]))
        self.assertEqual(final.value, {"label":"blue"})
        self.reject("content", self.checked, response(output=[{**msg, "phase":"commentary"}]))
        self.reject("content", self.checked, response(output=[{**msg, "phase":None}]))

    def test_optional_echo_and_reported_evidence(self):
        text = json.loads(self.request.wire)["text"]
        self.assertEqual(self.checked(response(text=text)).value, {"label":"blue"})
        self.reject("echo", self.checked, response(text={"format":{"type":"text"}}))

    def test_echo_cannot_replace_false_with_zero(self):
        echo = json.loads(self.request.wire)["text"]
        echo["format"]["schema"]["additionalProperties"] = 0
        self.reject("echo", self.checked, response(text=echo))

    def test_reject_tools_when_none_requested(self):
        self.reject("echo", self.checked, response(tools=[{"type":"function"}]))

    def test_prepared_request_cannot_downgrade_format(self):
        blob = json.loads(self.request.wire)
        blob["text"]["format"]["type"] = "json_object"
        self.reject("request", c.PreparedRequest, wire(blob))

    def test_incomplete_filter_and_token_limit_are_distinct(self):
        for reason, code in (("content_filter", "refusal"), ("max_output_tokens", "incomplete")):
            self.reject(code, self.checked, response(status="incomplete", incomplete_details={"reason":reason}, output=[]))

    def test_profile_bounds_shared_or_wide_schemas(self):
        s = deepcopy(SCHEMA)
        s["properties"] = {str(i): {"type":"string"} for i in range(5000)}
        s["required"] = list(s["properties"])
        self.reject("limit", prepare, s)

    def test_strict_document_and_payload(self):
        for raw, code in (("", "empty"), ("  \n", "empty"), ("  {} extra", "body_json"),
                          ('```json\n{}\n```', "body_json"),
                          ('{"label":"a","la\\u0062el":"b"}', "body_json"),
                          ('{"label":NaN}', "body_json"), ('{"label":1e999}', "body_json"),
                          ('{"label":"\\ud800"}', "body_json"),
                          ('{"other":"blue"}', "shape"), ('{"label":false}', "shape"),
                          ('{"label":"blue","extra":1}', "shape")):
            with self.subTest(raw=raw):
                self.reject(code, self.checked, response(raw))

    def test_raw_envelope_bytes(self):
        for bad in (b'{"id":1,"id":2}', b"[] []", b"\xff", b'\xef\xbb\xbf{}', b'{"x":Infinity}'):
            self.reject("envelope_json", c.inspect_exchange, self.request, self.request.wire, bad)
        self.reject("limit", c.inspect_exchange, self.request, self.request.wire, b" " * (1048576+1))
        self.reject("limit", c.inspect_exchange, self.request, self.request.wire, b"["*70+b"]"*70)

    def test_exact_numbers_and_nested_types(self):
        s = {"type":"object", "properties":{"items":{"type":"array","items":{"type":"integer"}},
                                             "x":{"type":"number"}, "on":{"type":"boolean"},
                                             "other":{"type":"null"}},
             "required":["items","x","on","other"], "additionalProperties":False}
        req = prepare(s)
        good = '{"items":[1,2.00],"x":1.00000000000000000001,"on":true,"other":null}'
        self.assertEqual(c.inspect_exchange(req, req.wire, wire(response(good))).value["x"],
                         Decimal("1.00000000000000000001"))
        for bad in (good.replace("2.00","2.00000000000000000001"),
                    good.replace("2.00","true"),good.replace("true","1")):
            self.reject("shape", c.inspect_exchange, req, req.wire, wire(response(bad)))


class DemoTest(unittest.TestCase):
    def test_cli_exercises_examples_and_checks_saved_fixture(self):
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        def run(*args):
            done = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("demo.py")), *args],
                                  capture_output=True, text=True, check=False)
            return done.returncode, json.loads(done.stdout)

        code, summary = run()
        self.assertEqual((code, summary["status"], summary["provider_enforcement"]),
                         (0, "valid", "unverified"))
        self.assertNotIn("value", summary)
        self.assertEqual(run("--invalid"), (2, {"status":"rejected", "code":"shape"}))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            req, cap, env = [base / f for f in ("request", "capture", "envelope")]
            req.write_bytes(prepare().wire)
            cap.write_bytes(req.read_bytes())
            env.write_bytes(wire(response()))
            code, summary = run("--files", req, cap, env)
            self.assertEqual((code, summary["wire_sha256"]), (0, sha256(req.read_bytes()).hexdigest()))
            cap.write_bytes(cap.read_bytes() + b" ")
            self.assertEqual(run("--files", req, cap, env), (2, {"status":"rejected", "code":"capture"}))
            env.unlink()
            self.assertEqual(run("--files", req, cap, env), (2, {"status":"rejected", "code":"file"}))


if __name__ == "__main__":
    unittest.main()
