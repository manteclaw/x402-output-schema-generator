"""Tests for gen_output_schemas.py against a tiny fixture server.

Run from the repo root:
    python3 -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "demo_server.py")
sys.path.insert(0, ROOT)

import gen_output_schemas as gen  # noqa: E402


class GenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out, cls.fallbacks = gen.run_generation(FIXTURE, timeout=10)

    def test_working_handler_yields_schema_and_example(self):
        self.assertIn("/demo/price", self.out)
        entry = self.out["/demo/price"]
        schema = entry["output_schema"]
        self.assertEqual(schema["type"], "object")
        props = schema["properties"]
        self.assertEqual(props["symbol"], {"type": "string"})
        self.assertEqual(props["price_usd"], {"type": "number"})
        self.assertEqual(props["ok"], {"type": "boolean"})
        self.assertEqual(props["note"], {"type": "null"})
        self.assertEqual(props["levels"]["type"], "array")
        level_props = props["levels"]["items"]["properties"]
        self.assertEqual(level_props["side"], {"type": "string"})
        self.assertEqual(level_props["size"], {"type": "integer"})
        example = entry["output_example"]
        self.assertEqual(example["symbol"], "DEMO")
        self.assertEqual(example["price_usd"], 12.5)
        self.assertEqual(len(example["levels"]), 2)

    def test_sync_handler_is_supported(self):
        self.assertIn("/demo/echo", self.out)
        entry = self.out["/demo/echo"]
        self.assertEqual(
            entry["output_schema"]["properties"]["count"],
            {"type": "integer"})
        self.assertEqual(entry["output_example"]["items"], [0, 1])

    def test_failing_handler_is_fallback_and_excluded(self):
        self.assertNotIn("/demo/broken", self.out)
        fallback_paths = [path for path, _ in self.fallbacks]
        self.assertIn("/demo/broken", fallback_paths)
        err = dict(self.fallbacks)["/demo/broken"]
        self.assertIn("RuntimeError", err)
        self.assertIn("upstream down", err)


class SchemaUnitTests(unittest.TestCase):
    def test_error_payload_is_a_fallback(self):
        import asyncio

        async def err_handler():
            return {"error": "nope", "url": "https://example.com/x"}

        entry = {"path": "/demo/err", "handler": err_handler}
        sem = asyncio.Semaphore(1)
        path, result, err = asyncio.run(
            gen.sample_one(gen.default_example, entry, sem, timeout=5))
        self.assertEqual(path, "/demo/err")
        self.assertIsNone(result)
        self.assertIn("error payload", err)

    def test_merge_schemas_widens_int_and_float(self):
        merged = gen.merge_schemas(
            [{"type": "integer"}, {"type": "number"}])
        self.assertEqual(merged, {"type": "number"})

    def test_trim_caps_lists_strings_and_depth(self):
        self.assertEqual(gen.trim([1, 2, 3, 4, 5]), [1, 2, 3])
        long = gen.trim("x" * 500)
        self.assertEqual(len(long), gen.MAX_STR + 1)
        self.assertTrue(long.endswith("…"))


class CliTests(unittest.TestCase):
    def test_cli_writes_schema_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "schemas.json")
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(ROOT, "gen_output_schemas.py"),
                 "--server", FIXTURE, "--out", out_path],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("sampled OK: 2", proc.stdout)
            self.assertIn("FALLBACK /demo/broken", proc.stdout)
            with open(out_path) as f:
                data = json.load(f)
            self.assertIn("/demo/price", data)
            self.assertNotIn("/demo/broken", data)


if __name__ == "__main__":
    unittest.main()
