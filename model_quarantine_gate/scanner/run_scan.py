"""Entry point run *inside* the sandbox container.

Takes a candidate model file path (expected to be mounted read-only by
run_in_sandbox.py), runs the static scan, and prints the verdict as
JSON on stdout -- the only channel the host trusts coming back out of
the container, since stdout from this process is captured and parsed,
never evaluated or executed.
"""

from __future__ import annotations

import json
import sys

from .static_scan import check_config_consistency, scan_model_file


def main(argv: list[str]) -> int:
    if not argv:
        print(json.dumps({"error": "usage: run_scan.py <model_path> [config_path]"}))
        return 2

    model_path = argv[0]
    config_path = argv[1] if len(argv) > 1 else None

    try:
        verdict = scan_model_file(model_path)
        if config_path:
            verdict = check_config_consistency(verdict, config_path)
    except Exception as exc:  # noqa: BLE001 - never let the container crash silently
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}))
        return 1

    print(json.dumps(verdict.to_dict()))
    return 0 if verdict.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
