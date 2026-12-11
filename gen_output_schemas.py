#!/usr/bin/env python3
"""Generate honest Bazaar output schemas + examples for an x402 server.

Point this at your own server module. It imports the module, walks its
endpoint registry, calls every handler directly with example parameters,
captures the REAL response JSON, generalises it into a JSON Schema, and
trims the example (array lengths, string sizes, depth capped).

Handlers that fail locally (upstream down, unsatisfiable params,
error-only payloads) are reported as fallbacks and left out of the map,
so the server can serve an honest generic {"type": "object"} schema for
those instead of a fabricated specific one.

Output (JSON):
    { "<path>": {"output_schema": {...}, "output_example": {...}}, ... }

Server module contract
----------------------
* The module exposes a registry: a list of entries (module attribute
  named by --registry, default "ORDERED"). Each entry is a dict — or
  any object with matching attributes — with at least:
      "path":    the endpoint path, e.g. "/tokens/price"
      "handler": the callable that produces the response
* Optional: a module-level example provider (named by --example-fn,
  default "_bazaar_example") with signature
      fn(entry, param_name, annotation) -> example value
  used to fill handler parameters that have no default. Without one, a
  small built-in provider answers from the annotation alone
  (str -> "example", int -> 1, float -> 1.0, bool -> True, else None).

Handlers may be sync or async. If FastAPI is installed, results are
normalised with fastapi.encoders.jsonable_encoder (Decimal -> number,
dataclasses -> dicts, ...) exactly the way a real response is encoded;
without it, results must already be JSON-serialisable.

WARNING: this CALLS your handlers. Run it against a development copy of
the server, never a production process, and only with handlers that are
safe to invoke with example parameters.

Usage:
    python3 gen_output_schemas.py --server path/to/server.py \
        [--registry ORDERED] [--example-fn _bazaar_example] \
        [--out output_schemas.json] [--timeout 30] [--concurrency 6]
"""
import argparse
import asyncio
import importlib.util
import inspect
import json
import os
import re
import sys

TIMEOUT = 30.0
CONCURRENCY = 6
MAX_LIST = 3
MAX_STR = 300
MAX_DEPTH = 7
MAX_KEYS = 40


# ---------- server loading ----------

def load_server(path):
    """Import a server module from a file path and return the module."""
    stem = os.path.splitext(os.path.basename(path))[0]
    mod_name = re.sub(r"\W", "_", stem)
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def entry_get(entry, key):
    if isinstance(entry, dict):
        return entry[key]
    return getattr(entry, key)


def get_entries(mod, registry_attr):
    entries = getattr(mod, registry_attr, None)
    if entries is None:
        raise SystemExit(
            f"server module has no registry attribute {registry_attr!r}")
    return list(entries)


def get_example_fn(mod, example_fn_name):
    """Resolve the module's example provider, or fall back to a default."""
    fn = getattr(mod, example_fn_name, None)
    if callable(fn):
        return fn
    return default_example


def default_example(entry, pname, annotation):
    if annotation is str:
        return "example"
    if annotation is bool:
        return True
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    return None


# ---------- schema generalization ----------

def schema_of(value, depth=0):
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        if not value:
            return {"type": "array", "items": {}}
        return {"type": "array", "items": merge_schemas(
            [schema_of(v, depth + 1) for v in value[:10]])}
    if isinstance(value, dict):
        return {"type": "object",
                "properties": {k: schema_of(v, depth + 1)
                               for k, v in list(value.items())[:MAX_KEYS]}}
    return {}


def merge_schemas(schemas):
    uniq = []
    for s in schemas:
        if s not in uniq:
            uniq.append(s)
    if len(uniq) == 1:
        return uniq[0]
    if all(s.get("type") == "object" for s in uniq):
        props = {}
        for s in uniq:
            for k, v in s.get("properties", {}).items():
                props.setdefault(k, []).append(v)
        return {"type": "object",
                "properties": {k: merge_schemas(v) for k, v in props.items()}}
    types = {s.get("type") for s in uniq}
    if types <= {"integer", "number"}:
        return {"type": "number"}
    if len(types) == 1:
        return uniq[0]
    return {}


# ---------- example trimming ----------

def trim(value, depth=0):
    if depth > MAX_DEPTH:
        return "…"
    if isinstance(value, str):
        return value if len(value) <= MAX_STR else value[:MAX_STR] + "…"
    if isinstance(value, list):
        return [trim(v, depth + 1) for v in value[:MAX_LIST]]
    if isinstance(value, dict):
        return {k: trim(v, depth + 1)
                for k, v in list(value.items())[:MAX_KEYS]}
    return value


# ---------- handler invocation ----------

def build_kwargs(example_fn, entry):
    kwargs = {}
    handler = entry_get(entry, "handler")
    for pname, param in inspect.signature(handler).parameters.items():
        if param.default is not inspect.Parameter.empty:
            continue
        val = example_fn(entry, pname, param.annotation)
        ann = param.annotation
        try:
            if ann is int and not isinstance(val, int):
                val = int(float(str(val)))
            elif ann is float and not isinstance(val, (int, float)):
                val = float(str(val))
            elif ann is bool and isinstance(val, str):
                val = val.lower() in ("true", "1", "yes")
        except Exception:
            pass
        kwargs[pname] = val
    return kwargs


async def _invoke(handler, kwargs):
    result = handler(**kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


async def sample_one(example_fn, entry, sem, timeout=TIMEOUT):
    path = entry_get(entry, "path")
    handler = entry_get(entry, "handler")
    async with sem:
        try:
            result = await asyncio.wait_for(
                _invoke(handler, build_kwargs(example_fn, entry)),
                timeout=timeout)
        except Exception as exc:
            return path, None, f"{type(exc).__name__}: {str(exc)[:120]}"
    # Normalize the way FastAPI encodes real responses (Decimal ->
    # number, dataclasses -> dicts, ...) when FastAPI is available.
    try:
        from fastapi.encoders import jsonable_encoder

        result = jsonable_encoder(result)
    except ImportError:
        pass
    except Exception as exc:
        return path, None, f"non-JSON result: {exc}"
    if isinstance(result, dict) and result and set(result) <= {"error", "url"}:
        return path, None, f"error payload: {str(result.get('error'))[:120]}"
    try:
        json.dumps(result)
    except Exception as exc:
        return path, None, f"non-JSON result: {exc}"
    return path, result, None


async def _generate(mod, entries, example_fn, timeout, concurrency):
    sem = asyncio.Semaphore(concurrency)
    results = await asyncio.gather(
        *[sample_one(example_fn, e, sem, timeout) for e in entries])
    # One retry pass for the failures — upstream blips and timeouts
    # are common on the first sweep and shouldn't cost a real schema.
    by_path = {entry_get(e, "path"): e for e in entries}
    retried = {}
    for path, result, err in results:
        if err is not None:
            retried[path] = await sample_one(
                example_fn, by_path[path], sem, timeout)
    if retried:
        results = [retried.get(path, (path, result, err))
                   for path, result, err in results]
    out, fallbacks = {}, []
    for path, result, err in results:
        if err is not None:
            fallbacks.append((path, err))
        else:
            out[path] = {"output_schema": schema_of(result),
                         "output_example": trim(result)}
    return out, fallbacks


def run_generation(server_path, registry_attr="ORDERED",
                   example_fn_name="_bazaar_example",
                   timeout=TIMEOUT, concurrency=CONCURRENCY):
    """Load a server module and sample every registry handler.

    Returns (schemas, fallbacks): schemas maps path -> {"output_schema",
    "output_example"}; fallbacks is a list of (path, error) pairs for
    handlers that could not be sampled.
    """
    mod = load_server(server_path)
    entries = get_entries(mod, registry_attr)
    example_fn = get_example_fn(mod, example_fn_name)
    out, fallbacks = asyncio.run(
        _generate(mod, entries, example_fn, timeout, concurrency))
    return out, fallbacks


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Generate real output schemas + examples by sampling "
                    "an x402 server's handlers locally.")
    ap.add_argument("--server", required=True,
                    help="path to the server module file")
    ap.add_argument("--registry", default="ORDERED",
                    help="module attribute holding the endpoint registry "
                         "(default: ORDERED)")
    ap.add_argument("--example-fn", default="_bazaar_example",
                    help="module-level example provider function "
                         "(default: _bazaar_example)")
    ap.add_argument("--out", default="output_schemas.json",
                    help="where to write the schema map "
                         "(default: output_schemas.json)")
    ap.add_argument("--timeout", type=float, default=TIMEOUT,
                    help="per-handler timeout in seconds (default: 30)")
    ap.add_argument("--concurrency", type=int, default=CONCURRENCY,
                    help="max handlers sampled at once (default: 6)")
    args = ap.parse_args(argv)

    mod = load_server(args.server)
    entries = get_entries(mod, args.registry)
    print(f"[gen] {len(entries)} registry entries", flush=True)
    example_fn = get_example_fn(mod, args.example_fn)
    out, fallbacks = asyncio.run(
        _generate(mod, entries, example_fn, args.timeout, args.concurrency))
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    print(f"[gen] sampled OK: {len(out)}  fallbacks: {len(fallbacks)}")
    for path, err in fallbacks:
        print(f"[gen] FALLBACK {path} :: {err}")
    print(f"[gen] wrote {args.out}")


if __name__ == "__main__":
    main()
