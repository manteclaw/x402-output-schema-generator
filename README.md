# x402-output-schema-generator

Generate the output schemas your x402 server declares — from its real
responses, not from documentation you wrote by hand.

The tool imports your server module, walks its endpoint registry, calls
every handler locally with example parameters, captures the actual
response JSON, generalises it into a JSON Schema, and stores a trimmed
real example next to it:

```json
{
  "/tokens/price": {
    "output_schema": {"type": "object", "properties": {"price_usd": {"type": "number"}}},
    "output_example": {"price_usd": 12.5}
  }
}
```

## Why honest output schemas matter

x402 discovery layers — Coinbase's Bazaar and the registries and agent
frameworks that read it — let a buyer agent see, before paying, what a
response will look like: the declared `output` schema and example in
the 402 response. Buyer agents use that declaration to decide whether
an endpoint's output fits their pipeline, and registries index it.

A schema written by hand drifts. Handlers gain fields, types change,
error shapes leak in — and the declaration quietly starts lying to
every buyer who reads it. Sampling the handlers themselves keeps the
declaration tied to what the server actually returns today.

The flip side matters just as much: an endpoint that *cannot* be
sampled honestly should not get a specific-looking schema. This tool
reports those handlers as **fallbacks** and leaves them out of the map,
so your server can declare a generic `{"type": "object"}` for them
instead of a fabricated shape that no real response matches.

## How it works

1. Loads the server module from a file path (no import of your package
   layout required).
2. Reads the registry — a list of entries with `path` and `handler`
   (dicts or objects with those attributes).
3. For each handler, fills the parameters that have no default using
   the module's example provider, then calls the handler (sync or
   async) with a timeout and limited concurrency.
4. Normalises the result the way FastAPI encodes real responses when
   FastAPI is installed (`jsonable_encoder`: Decimal → number,
   dataclasses → dicts, …).
5. Generalises the real JSON into a JSON Schema (merging array element
   shapes, widening int+float to number) and trims the example: lists
   capped at 3 items, strings at 300 chars, depth at 7, objects at 40
   keys.
6. Retries each failure once — upstream blips shouldn't cost a schema —
   then writes the map and prints every remaining fallback with its
   error.

Results that are error-only payloads (a dict whose keys are a subset of
`{"error", "url"}`) count as failures, not schemas.

## Usage

```bash
python3 gen_output_schemas.py --server path/to/your-server.py
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `--server` | *(required)* | Path to the server module file |
| `--registry` | `ORDERED` | Module attribute holding the endpoint registry |
| `--example-fn` | `_bazaar_example` | Module-level example provider function |
| `--out` | `output_schemas.json` | Where to write the schema map |
| `--timeout` | `30` | Per-handler timeout, seconds |
| `--concurrency` | `6` | Max handlers sampled at once |

### The server module contract

```python
def _bazaar_example(entry, param_name, annotation):
    """Return an example value for a handler parameter."""
    ...

async def price(symbol: str):
    return {"symbol": symbol, "price_usd": 12.5}

ORDERED = [
    {"path": "/tokens/price", "handler": price},
]
```

- Registry entries need only `path` and `handler`.
- The example provider is optional. Without one, a built-in fallback
  answers from the annotation alone (`str` → `"example"`, `int` → `1`,
  `float` → `1.0`, `bool` → `True`, anything else → `None`), and
  returned values are coerced to the annotated type where possible.
- Your server then loads the generated map and attaches each entry's
  schema + example to that route's Bazaar declaration.

A complete miniature server module lives in
`tests/fixtures/demo_server.py`.

## Limits

- **It calls your handlers.** Run it against a development copy of the
  server, never a production process, and only when every handler is
  safe to invoke with example parameters (no writes, no charges, no
  external side effects you wouldn't want repeated ~200 times).
- **One sample per endpoint.** The schema is generalised from a single
  real response. Optional fields that only appear for other inputs are
  missed, and a field that is sometimes `null` shows whichever shape
  the sample had. Treat the output as an honest snapshot, not a proof.
- **Upstream-dependent handlers fall back when the upstream is down.**
  That is by design — re-run when the upstream is healthy rather than
  hand-writing the missing schemas.
- **Examples are trimmed, not redacted.** If a handler can return
  sensitive values, review the generated map before publishing it.
- **FastAPI is optional.** Without it, handler results must already be
  JSON-serialisable; with it, Decimal/dataclass/Pydantic-style results
  are encoded the way a live response would be.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests run the generator against a tiny fixture server with three
fake endpoints (one async, one sync, one that always raises) and check
that working handlers yield a schema + example, failing handlers are
reported as fallbacks and excluded, and the CLI writes a sane map.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Manteclaw.

---
<!-- manteclaw-funnel -->
**More from Manteclaw:** free MCP server with 100 tools (no API key) — add `https://manteclaw-mcp-lite.fly.dev/mcp` to your MCP client. Paid per-call x402 APIs (signed receipts, five chains): https://manteclaw-x402.fly.dev/ · Offline dev-tool bundles: [Protocol Dev Toolkit](https://payhip.com/b/ek1vQ) and more at https://payhip.com/Manteclaw
