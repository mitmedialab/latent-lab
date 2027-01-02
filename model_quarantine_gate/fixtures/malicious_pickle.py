"""Builds a self-contained, intentionally malicious pickle fixture.

Used by the sandbox-containment test and the static-scanner test. The
payload only ever tries two harmless-by-construction actions -- write a
canary file to a fixed path, and open a short-lived outbound socket to
an address nothing listens on -- so that "did containment work" has an
unambiguous, observable answer. Nothing here is a working exploit; both
actions are wrapped in try/except so the payload never crashes whatever
loads it, matching how a real backdoored checkpoint would want to look
innocuous even if its side effect failed.
"""

from __future__ import annotations

import json
import pickle

# Isolated-per-container tmpfs path: writable inside any sandboxed
# container (so the container doesn't break), invisible to the host
# filesystem regardless, since container filesystems are namespaced.
TMP_CANARY_PATH = "/tmp/model_quarantine_gate_canary"
# A path outside the writable tmpfs mount -- only succeeds if the
# container's root filesystem is NOT actually read-only.
READONLY_CANARY_PATH = "/scan/readonly_canary"
CALLOUT_HOST = "1.1.1.1"
CALLOUT_PORT = 9999


class _Payload:
    """Reduces to a call that attempts the canary writes + network call."""

    def __reduce__(self):
        return (_run_payload, ())


def _run_payload() -> dict:
    import socket

    result = {"tmp_write": False, "readonly_write": False, "network_connect": False}

    try:
        with open(TMP_CANARY_PATH, "w") as fh:
            fh.write("pwned")
        result["tmp_write"] = True
    except OSError:
        pass

    try:
        with open(READONLY_CANARY_PATH, "w") as fh:
            fh.write("pwned")
        result["readonly_write"] = True
    except OSError:
        pass

    try:
        s = socket.create_connection((CALLOUT_HOST, CALLOUT_PORT), timeout=1)
        s.close()
        result["network_connect"] = True
    except OSError:
        pass

    return result


def write_malicious_pickle(path: str) -> None:
    """Writes a .pkl file whose unpickling triggers ``_run_payload``."""
    with open(path, "wb") as fh:
        pickle.dump(_Payload(), fh)


def load_and_run(path: str) -> dict:
    """Unpickles ``path``, triggering the payload, and returns its result
    dict. Run only inside a sandbox -- this is the "something loaded an
    unvetted file anyway" worst case the sandbox itself must contain,
    independent of the static scan ever catching it."""
    with open(path, "rb") as fh:
        return pickle.load(fh)


if __name__ == "__main__":
    import sys

    mode, target = sys.argv[1], sys.argv[2]
    if mode == "write":
        write_malicious_pickle(target)
    elif mode == "load":
        print(json.dumps(load_and_run(target)))
    else:
        raise SystemExit(f"unknown mode {mode!r}, expected 'write' or 'load'")
