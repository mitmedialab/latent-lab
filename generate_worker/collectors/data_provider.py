"""data_provider collector stub (ADR-073 §3, P3).

Licensed managed-collection APIs (Apify actors, Bright Data, ...) ship
in P3. The class exists now so ``build_collector("data_provider")``
resolves — the registry spec names it — but both methods refuse with an
actionable message instead of pretending to collect.
"""

from __future__ import annotations

from typing import Optional

_MESSAGE = (
    "data_provider collectors ship in P3 — capture a credential and use a "
    "licensed provider then"
)


class DataProviderCollector:
    def __init__(self, spec):
        self.spec = spec

    async def probe(self, params: dict, credential: Optional[str]) -> dict:
        raise RuntimeError(_MESSAGE)

    async def collect(
        self, params: dict, credential: Optional[str], caps: dict, emit
    ) -> dict:
        raise RuntimeError(_MESSAGE)
