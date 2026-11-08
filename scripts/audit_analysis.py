#!/usr/bin/env python3
"""Audit the v2 analysis plane from a checkout (ADR-072 follow-up).

    python scripts/audit_analysis.py [ids…] [--public] [--json] [--producers top_down,bottom_up]

Inside a container the same CLI is ``python -m shared.analysis.audit``,
which is what ``make audit-analysis`` runs. Read-only: reports what each
v2 dataset's layout and topic sets were built with and why they are stale.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.analysis.audit import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
