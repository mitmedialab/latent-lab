"""Proves the sandbox actually contains a malicious payload -- network
isolation and read-only-root -- independent of whether the static
scanner catches it, and that the static scanner itself runs correctly
inside the sandboxed container end to end. Requires a working local
Docker daemon; skips cleanly if one isn't available."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from fixtures.malicious_pickle import TMP_CANARY_PATH, write_malicious_pickle
from fixtures.synthetic_checkpoints import make_clean_sibling, write_checkpoint, write_config
from sandbox.run_in_sandbox import (
    _resource_cap_args,
    _run_container,
    build_scanner_image,
    run_payload_in_sandbox,
    run_scan_in_sandbox,
)

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=10, check=True)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return False


pytestmark = pytest.mark.skipif(not _docker_available(), reason="Docker daemon not available")


@pytest.fixture(scope="module")
def scanner_image():
    build_scanner_image()


def test_malicious_payload_is_contained(tmp_path):
    """The actual worst case the sandbox must stop: something unpickles
    the file anyway. Network must be unreachable, and the container's
    root filesystem must refuse writes outside its tmpfs."""
    # Host-side canary from a previous run, if any, must not pre-exist --
    # otherwise a false negative is possible (file already there for an
    # unrelated reason). model_quarantine_gate_canary is a name specific
    # enough to this fixture to be safe to remove.
    if os.path.exists(TMP_CANARY_PATH):
        os.remove(TMP_CANARY_PATH)

    pkl_path = str(tmp_path / "malicious.pkl")
    write_malicious_pickle(pkl_path)

    result = run_payload_in_sandbox(pkl_path, FIXTURES_DIR)

    assert not result.get("timed_out")
    assert result["network_connect"] is False, "payload reached the network despite --network none"
    assert result["readonly_write"] is False, "payload wrote outside tmpfs despite --read-only"
    # tmp_write is expected to succeed -- it's writing to the container's
    # OWN isolated tmpfs, not the host's.
    assert result["tmp_write"] is True

    # The decisive containment check: the container's canary write must
    # never be visible on the host, regardless of its own tmpfs result.
    assert not os.path.exists(TMP_CANARY_PATH), "container write escaped to the host filesystem"


def test_scan_runs_end_to_end_inside_sandbox(tmp_path, scanner_image):
    ckpt_path = str(tmp_path / "clean.safetensors")
    write_checkpoint(make_clean_sibling(base_seed=1, sibling_seed=2), ckpt_path)
    config_path = str(tmp_path / "config.json")
    write_config(config_path)

    verdict = run_scan_in_sandbox(ckpt_path, config_path)

    assert not verdict.get("timed_out")
    assert verdict["exit_code"] == 0
    assert verdict["passed"] is True
    assert verdict["format"] == "safetensors"


def test_timeout_kills_the_container_and_fails_closed():
    """A model that can't be scanned cleanly -- here, simulated by a
    container that just hangs -- must fail closed on the host-enforced
    timeout, and the container must actually be killed, not leaked."""
    import time
    import uuid

    container_name = f"mqg-timeout-test-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "--rm", "--name", container_name]
    cmd += _resource_cap_args("1", "128m", "64")
    cmd += ["python:3.10-slim-bookworm", "sleep", "30"]

    start = time.monotonic()
    result = _run_container(cmd, container_name, timeout_seconds=3)
    elapsed = time.monotonic() - start

    assert result["timed_out"] is True
    assert result["passed"] is False
    assert "sandbox_timeout" in result["hard_flags"]
    # Proves the host didn't just give up on `subprocess.run` while the
    # container kept running in the background -- `docker kill` actually
    # stopped it well before the container's own 30s sleep would have.
    assert elapsed < 15, f"took {elapsed}s -- container may not have been killed promptly"

    # Give the (now-killed) container a moment to fully deregister, then
    # confirm it's gone rather than orphaned.
    time.sleep(1)
    ps = subprocess.run(["docker", "ps", "-a", "--filter", f"name={container_name}", "-q"], capture_output=True, text=True)
    assert ps.stdout.strip() == "", "killed container was not cleaned up"


def test_malicious_pickle_fails_sandboxed_scan(tmp_path, scanner_image):
    pkl_path = str(tmp_path / "malicious.pkl")
    write_malicious_pickle(pkl_path)

    verdict = run_scan_in_sandbox(pkl_path)

    assert not verdict.get("timed_out")
    assert verdict["passed"] is False
    assert verdict["exit_code"] == 1
    assert any("import" in flag for flag in verdict["hard_flags"]), verdict["hard_flags"]
