"""Proves scanner/run_scan.py's CLI wrapper -- the entry point the
sandbox container actually invokes -- fails closed on bad input rather
than crashing uncaught or exiting 0."""

from __future__ import annotations

import json

from fixtures.synthetic_checkpoints import make_clean_sibling, write_checkpoint
from scanner.run_scan import main


def test_no_args_fails_closed_with_usage_message(capsys):
    exit_code = main([])

    assert exit_code == 2
    out = json.loads(capsys.readouterr().out)
    assert "error" in out


def test_nonexistent_path_fails_closed_not_crashes(capsys):
    """static_scan.py's own per-format try/except already turns a
    missing/unreadable file into a normal failed verdict (scan_failed) --
    this only needs to confirm that surfaces correctly through the CLI,
    not that it hits run_scan.py's outer catch-all (that's for a crash
    in the scanning logic itself, a separate, untested-here path)."""
    exit_code = main(["/no/such/path/model.safetensors"])

    assert exit_code == 1
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is False
    assert "scan_failed" in out["hard_flags"]


def test_valid_checkpoint_exits_zero(tmp_path, capsys):
    path = str(tmp_path / "clean.safetensors")
    write_checkpoint(make_clean_sibling(base_seed=1, sibling_seed=2), path)

    exit_code = main([path])

    assert exit_code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed"] is True
