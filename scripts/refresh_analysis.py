#!/usr/bin/env python3
"""Rebuild stale v2 layouts and topic sets from a checkout (ADR-072 follow-up).

    python scripts/refresh_analysis.py <ids…> | --public | --all
        [--producers top_down,bottom_up] [--apply] [--include-live] [--force]
        [--inline] [--timeout SECONDS]

Dry run unless ``--apply``. Inside a container the same CLI is
``python -m shared.analysis.refresh``, which is what ``make
refresh-analysis`` runs. Embeddings are never touched: every refreshed
dataset gets a new promoted layout generation and a fresh topic set per
producer through ``schedule_analysis_rebuild``, one dataset at a time.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.analysis.refresh import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
