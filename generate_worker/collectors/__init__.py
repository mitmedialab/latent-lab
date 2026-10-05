"""Concrete collector implementations for the generate-worker (ADR-073).

The registry in ``shared/generate/collectors.py`` names these classes
via ``CollectorSpec.impl`` ("collectors.web_fetch:WebFetchCollector",
...); ``build_collector`` lazy-imports them here — only the
generate-worker image ships this package (its /app is the
generate_worker directory), so the app server can enumerate specs
without ever importing implementations.

Importing this package pulls in the three free collector modules so
their classes resolve eagerly; ``data_provider`` (a P3 stub that raises
from both methods) resolves through ``build_collector`` on demand.
"""

from . import open_data, web_fetch, web_search  # noqa: F401
