"""Host-side launcher for running untrusted model files inside a locked-
down Docker container: no network, read-only root filesystem (only a
tmpfs /tmp is writable), capped CPU/memory/process count, and a host-
enforced wall-clock timeout that kills the container if it's exceeded.

A model that can't be scanned cleanly -- timeout, crash, unparseable
output -- is itself a gate failure (fail closed), never an exception
that propagates past this module.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
SUBPROJECT_ROOT = os.path.dirname(_HERE)
DOCKERFILE = os.path.join(_HERE, "Dockerfile.scan")
SCANNER_IMAGE = "model-quarantine-gate-scanner"

DEFAULT_CPUS = "1"
DEFAULT_MEMORY = "512m"
DEFAULT_PIDS_LIMIT = "256"
DEFAULT_TIMEOUT_SECONDS = 60


def build_scanner_image(image: str = SCANNER_IMAGE) -> None:
    subprocess.run(
        ["docker", "build", "-f", DOCKERFILE, "-t", image, SUBPROJECT_ROOT],
        check=True,
        capture_output=True,
        text=True,
    )


def _resource_cap_args(cpus: str, memory: str, pids_limit: str) -> list[str]:
    return [
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp",
        f"--cpus={cpus}",
        f"--memory={memory}",
        f"--pids-limit={pids_limit}",
    ]


def _run_container(cmd: list[str], container_name: str, timeout_seconds: int) -> dict:
    """Runs a fully-built `docker run` command, enforcing the host-side
    timeout by killing the named container if it's exceeded. Returns a
    dict always containing at least 'timed_out' and 'exit_code'."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", container_name], capture_output=True)
        return {
            "timed_out": True,
            "exit_code": None,
            "passed": False,
            "hard_flags": ["sandbox_timeout"],
            "stdout": "",
            "stderr": "",
        }

    return {
        "timed_out": False,
        "exit_code": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def run_scan_in_sandbox(
    model_path: str,
    config_path: str | None = None,
    *,
    image: str = SCANNER_IMAGE,
    cpus: str = DEFAULT_CPUS,
    memory: str = DEFAULT_MEMORY,
    pids_limit: str = DEFAULT_PIDS_LIMIT,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Runs the static scanner (scanner/run_scan.py) against ``model_path``
    inside the locked-down sandbox and returns the parsed verdict dict."""
    container_name = f"mqg-scan-{uuid.uuid4().hex[:12]}"
    model_path = os.path.abspath(model_path)
    # detect_format() in static_scan.py keys off the file extension, so the
    # in-container mount path must preserve it -- a fixed extensionless
    # path would always fall through to "unsupported_format".
    ext = os.path.splitext(model_path)[1]
    container_model_path = f"/scan/input/model{ext}"

    cmd = ["docker", "run", "--rm", "--name", container_name]
    cmd += _resource_cap_args(cpus, memory, pids_limit)
    cmd += ["-v", f"{model_path}:{container_model_path}:ro"]

    scan_args = [container_model_path]
    if config_path:
        config_path = os.path.abspath(config_path)
        cmd += ["-v", f"{config_path}:/scan/input/config.json:ro"]
        scan_args.append("/scan/input/config.json")

    cmd += [image] + scan_args

    raw = _run_container(cmd, container_name, timeout_seconds)
    if raw.get("timed_out"):
        return raw

    stdout = raw.pop("stdout")
    try:
        verdict = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        verdict = {"error": "non_json_output", "raw_stdout": stdout}

    if "error" in verdict:
        verdict.setdefault("passed", False)
        verdict.setdefault("hard_flags", ["scan_failed"])

    verdict.update(raw)
    return verdict


def run_payload_in_sandbox(
    pickle_path: str,
    fixtures_dir: str,
    *,
    cpus: str = DEFAULT_CPUS,
    memory: str = DEFAULT_MEMORY,
    pids_limit: str = DEFAULT_PIDS_LIMIT,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Containment-proof helper: actually unpickles ``pickle_path`` inside
    the same locked-down sandbox, independent of the static scanner --
    this is the "a loader ran it anyway" worst case the sandbox itself
    must contain. Mounts ``fixtures_dir`` read-only so the payload's own
    module (fixtures.malicious_pickle) is importable inside the
    container; uses a bare python:3.10-slim-bookworm image rather than
    the scanner image, since this isn't exercising the scanner."""
    container_name = f"mqg-payload-{uuid.uuid4().hex[:12]}"
    pickle_path = os.path.abspath(pickle_path)
    fixtures_dir = os.path.abspath(fixtures_dir)
    mount_root = os.path.dirname(fixtures_dir)

    cmd = ["docker", "run", "--rm", "--name", container_name]
    cmd += _resource_cap_args(cpus, memory, pids_limit)
    cmd += [
        "-v",
        f"{mount_root}:/mnt:ro",
        "-v",
        f"{pickle_path}:/scan/input/payload.pkl:ro",
        "-e",
        "PYTHONPATH=/mnt",
        "python:3.10-slim-bookworm",
        "python",
        "-m",
        "fixtures.malicious_pickle",
        "load",
        "/scan/input/payload.pkl",
    ]

    raw = _run_container(cmd, container_name, timeout_seconds)
    if raw.get("timed_out"):
        return raw

    stdout = raw.pop("stdout")
    try:
        payload_result = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError:
        payload_result = {"error": "non_json_output", "raw_stdout": stdout}

    payload_result.update(raw)
    return payload_result
