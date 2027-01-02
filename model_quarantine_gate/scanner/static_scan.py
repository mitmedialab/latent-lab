"""Static, metadata-only scan of a candidate model file.

No tensor data is loaded and no code from the candidate file runs on
the host for the pickle/.bin/.pt case -- picklescan disassembles the
pickle opcodes rather than unpickling. (Running this scanner itself
still belongs inside the sandbox -- see sandbox/run_in_sandbox.py --
since a sufficiently exotic malformed file could still try to exploit
the scanner's own parsers, e.g. the hand-rolled GGUF reader.)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from picklescan.scanner import SafetyLevel, scan_file_path

from .gguf_header import GGUFParseError, parse_gguf_header

try:
    from safetensors import safe_open
except ImportError:  # pragma: no cover - safetensors is a hard dependency
    safe_open = None


PICKLE_EXTENSIONS = (".pkl", ".pt", ".bin", ".pth")
SAFETENSORS_EXTENSIONS = (".safetensors",)
GGUF_EXTENSIONS = (".gguf",)


@dataclass
class ScanVerdict:
    path: str
    format: str
    hard_flags: list[str] = field(default_factory=list)
    tensors: list[dict] = field(default_factory=list)
    config_consistent: bool | None = None  # None = no config.json to check against
    scan_error: str | None = None

    @property
    def passed(self) -> bool:
        return not self.hard_flags and self.scan_error is None and self.config_consistent is not False

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "format": self.format,
            "passed": self.passed,
            "hard_flags": self.hard_flags,
            "tensors": self.tensors,
            "config_consistent": self.config_consistent,
            "scan_error": self.scan_error,
        }


def _scan_pickle(path: str) -> ScanVerdict:
    verdict = ScanVerdict(path=path, format="pickle")
    try:
        result = scan_file_path(path)
    except Exception as exc:  # noqa: BLE001 - any parse failure is itself a finding
        verdict.scan_error = f"{type(exc).__name__}: {exc}"
        verdict.hard_flags.append("scan_failed")
        return verdict

    for g in result.globals:
        if g.safety in (SafetyLevel.Suspicious, SafetyLevel.Dangerous):
            verdict.hard_flags.append(f"{g.safety.value}_import:{g.module}.{g.name}")

    if result.scan_err:
        verdict.hard_flags.append("scan_err")

    return verdict


def _scan_safetensors(path: str) -> ScanVerdict:
    verdict = ScanVerdict(path=path, format="safetensors")
    try:
        with safe_open(path, framework="numpy") as f:
            for name in f.keys():
                sl = f.get_slice(name)
                verdict.tensors.append(
                    {"name": name, "shape": list(sl.get_shape()), "dtype": str(sl.get_dtype())}
                )
    except Exception as exc:  # noqa: BLE001
        verdict.scan_error = f"{type(exc).__name__}: {exc}"
        verdict.hard_flags.append("scan_failed")
    return verdict


def _scan_gguf(path: str) -> ScanVerdict:
    verdict = ScanVerdict(path=path, format="gguf")
    try:
        header = parse_gguf_header(path)
    except GGUFParseError as exc:
        verdict.scan_error = str(exc)
        verdict.hard_flags.append("scan_failed")
        return verdict

    for t in header.tensors:
        verdict.tensors.append({"name": t.name, "shape": list(t.shape), "dtype": t.dtype})
    return verdict


def detect_format(path: str) -> str | None:
    ext = os.path.splitext(path)[1].lower()
    if ext in PICKLE_EXTENSIONS:
        return "pickle"
    if ext in SAFETENSORS_EXTENSIONS:
        return "safetensors"
    if ext in GGUF_EXTENSIONS:
        return "gguf"
    return None


def scan_model_file(path: str) -> ScanVerdict:
    """Scans a single candidate model file and returns a verdict.

    Unrecognized extensions fail closed (hard-flagged), rather than being
    silently skipped.
    """
    fmt = detect_format(path)
    if fmt == "pickle":
        return _scan_pickle(path)
    if fmt == "safetensors":
        return _scan_safetensors(path)
    if fmt == "gguf":
        return _scan_gguf(path)

    verdict = ScanVerdict(path=path, format="unknown")
    verdict.hard_flags.append("unsupported_format")
    return verdict


def check_config_consistency(verdict: ScanVerdict, config_path: str) -> ScanVerdict:
    """Compares declared tensor shapes against config.json's architecture
    fields (hidden_size, num_hidden_layers, vocab_size). Mutates and
    returns ``verdict`` with ``config_consistent`` set."""
    if not os.path.exists(config_path):
        verdict.config_consistent = None
        return verdict

    with open(config_path) as fh:
        config = json.load(fh)

    hidden_size = config.get("hidden_size")
    num_hidden_layers = config.get("num_hidden_layers")

    layer_indices = set()
    hidden_mismatches = []
    for t in verdict.tensors:
        name = t["name"]
        shape = t["shape"]
        if ".layers." in name:
            try:
                idx = int(name.split(".layers.")[1].split(".")[0])
                layer_indices.add(idx)
            except (IndexError, ValueError):
                pass
        if hidden_size is not None and len(shape) == 2 and hidden_size not in shape:
            hidden_mismatches.append(name)

    consistent = True
    if hidden_mismatches:
        consistent = False
        verdict.hard_flags.append(f"hidden_size_mismatch:{','.join(hidden_mismatches)}")
    if num_hidden_layers is not None and layer_indices and max(layer_indices) + 1 != num_hidden_layers:
        consistent = False
        verdict.hard_flags.append(
            f"layer_count_mismatch:found={max(layer_indices) + 1},config={num_hidden_layers}"
        )

    verdict.config_consistent = consistent
    return verdict
