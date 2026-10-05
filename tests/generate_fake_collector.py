"""A deterministic in-process collector for tests/test_generate_builder.py.

Registered dynamically with impl "generate_fake_collector:FakeCollector"
(the tests insert tests/ into sys.path). Rows come from params["rows"]:
a list of {native_id?, fields, date?, link?} dicts — no network.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional


class FakeCollector:
    def __init__(self, spec):
        self.spec = spec

    async def probe(self, params: Dict[str, Any], credential: Optional[str]):
        rows = params.get("rows") or []
        return {
            "estimated_items": len(rows),
            "estimated_cost_usd": 0.0,
            "sample": rows[:3],
        }

    async def collect(
        self,
        params: Dict[str, Any],
        credential: Optional[str],
        caps: Dict[str, Any],
        emit: Callable,
    ) -> Dict[str, Any]:
        if params.get("explode"):
            raise RuntimeError("collector exploded (test)")
        self.last_credential = credential
        for row in params.get("rows") or []:
            await emit(dict(row))
        return {"cost_usd": float(params.get("cost_usd") or 0.0)}
