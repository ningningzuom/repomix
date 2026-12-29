# Offline structured-output contract

This fork-only experiment checks whether a recorded JSON response satisfies the
specific schema a caller intended to request. It runs locally and is not part
of the Repomix CLI, MCP server, or npm package. It is not a provider SDK.

## Try it

From the repository root, with Python 3.11 or later (standard library only):

```sh
python -B experiments/output-contract/demo.py
python -B experiments/output-contract/demo.py --invalid
python -B -m unittest discover -s experiments/output-contract -p "test_*.py"
```

The first command checks a synthetic color label. It prints `"status": "valid"`,
the request, envelope and body digests, and `"provider_enforcement": "unverified"`,
then exits 0. The second supplies a number where a string is required: it prints
`{"status": "rejected", "code": "shape"}` and exits 2. Neither command calls a model.

For a saved exchange, supply three **local files**, in order:

```sh
python -B experiments/output-contract/demo.py --files prepared.json captured.json response.json
```

The first file must contain the exact bytes returned by `build_request`, not a
pretty-printed copy. The second is the request body recorded by your fixture.
These are separate inputs: even an extra newline in the capture changes the
result. The third is the complete response envelope, not just the model's text.
The command reads the files without modifying them and prints no input content.

## Request, capture and result

- `build_request(model=..., name=..., schema=..., prompt=...)` creates a
  `PreparedRequest` whose `wire` is immutable bytes. `wire_sha256` covers those
  bytes; `schema_sha256` covers just the schema encoded with the same local
  serialization (sorted keys, ASCII escapes, compact separators). These digests
  are not signatures or a general JSON-canonicalization standard.
- `replay(request, fixture_transport, advertised="json_schema")` invokes a
  **trusted local** callback once with those bytes. The callback returns a
  tuple `(observed_request_bytes, response_bytes)`. Other advertised modes
  are rejected before the callback runs. There is no retry or fallback to a
  weaker mode. The helper is not a sandbox for untrusted Python callbacks.
- `inspect_exchange(request, observed_request_bytes, response_bytes)` checks
  an existing capture without a callback. It requires a byte-for-byte match
  before interpreting the response. It returns the parsed `value`,
  `reported_model`, `captured_sha256`, `response_sha256`, `body_sha256` and
  `provider_enforcement`. The body digest covers the UTF-8 bytes of the decoded
  output text. Digests describe what was received, not later edits to the Python
  object. Import the helpers from `contract.py` in this directory; `demo.py`
  contains an end-to-end fixture you can adapt.

The [Responses reference](https://api-docs.deepseek.com/api/create-response/)
describes the request shape used here. Specifically, the helper emits
`model`, `input`, `stream: false`, `reasoning.effort: "none"` and
`text.format: {type: "json_schema", name, schema}`. It sends nothing.
There is no client, credential discovery, tool declaration or execution.
The advertised mode and returned model name are fixture data: neither a local
match nor a provider echo proves routing, provider-side schema enforcement,
or correctness for your application.

## Local acceptance profile

This is a deliberately narrow subset of JSON Schema, **not** a general-purpose
validator. The root must be an object. Every object must declare exactly
`type`, `properties`, `required` (all property names, each once) and
`additionalProperties: false`. Arrays must declare exactly `type` and `items`.
Allowed scalar schemas have only `type`, one of `string`, `integer`, `number`,
`boolean` and `null`. Unknown keywords (even annotations), references, enums,
optional properties and schema unions are rejected, never ignored.

A successful envelope must report `object: "response"`, a nonblank ID, a
nonnegative integer `created_at`, the requested model name and `completed`.
It must have one completed assistant message (if phase is present, it must be
`final_answer`) containing exactly one nonblank
`output_text` item. The program ignores unrelated envelope metadata; present
format/reasoning echoes must match, and any echoed tools list must be empty.
It never extracts text from function calls, joins alternatives, strips code
fences, or guesses what a failed or truncated response meant.

The envelope and its text must each contain one UTF-8 JSON document. Duplicate
names (including escape-equivalent names), lone surrogates, NaN and Infinity
are rejected. Booleans are not numbers. Decimal tokens are parsed exactly;
a mathematically integral decimal can satisfy `integer`. This profile caps
each raw document at 1 MiB and JSON container nesting at 64. Schema depth
is capped at 16 edges and size at 4,096 schema nodes. Numeric tokens use at
most 256 characters; nonzero decimal magnitudes must have adjusted exponents
in [-308, 308], and decimal exponents have absolute value at most 4,096.

Use `ContractError.code` to distinguish a bad `request` or `schema_profile`,
unavailable `capability`, fixture `transport` failure, or mismatched `capture`.
`envelope_json`, `envelope`, `identity` and `echo` identify response metadata
problems. `failed`, `incomplete`, `refusal` and `status` distinguish failed,
truncated/unfinished, filtered/refused and other non-completed responses.
`content`, `empty`, `body_json` and `shape` distinguish output selection, empty
text, malformed JSON and a schema mismatch. `limit` marks document size,
nesting, or schema-node limits; the CLI uses `file` for unreadable local files.
A well-formed output can still be factually or semantically wrong; check
domain rules separately.
