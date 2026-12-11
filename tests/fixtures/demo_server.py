"""A tiny fake x402 server module used only by the tests.

It mimics the registry contract gen_output_schemas.py expects: an
ORDERED list of {"path", "handler"} entries plus a _bazaar_example
provider. Nothing here is a real service — the handlers return canned
data, and one of them always fails on purpose.
"""


def _bazaar_example(entry, pname, annotation):
    if pname == "symbol":
        return "DEMO"
    if pname == "count":
        return 2
    if annotation is int:
        return 1
    if annotation is float:
        return 1.0
    if annotation is bool:
        return True
    return "example"


async def price(symbol: str):
    return {
        "symbol": symbol,
        "price_usd": 12.5,
        "ok": True,
        "levels": [
            {"side": "bid", "size": 100},
            {"side": "ask", "size": 250},
        ],
        "note": None,
    }


def echo(count: int):
    # A sync handler — the generator must support those too.
    return {"count": count, "items": list(range(count))}


async def broken(symbol: str):
    raise RuntimeError("upstream down")


ORDERED = [
    {"path": "/demo/price", "handler": price},
    {"path": "/demo/echo", "handler": echo},
    {"path": "/demo/broken", "handler": broken},
]
