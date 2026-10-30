"""Generates small synthetic safetensors checkpoints for testing.

Real Hugging Face downloads are out of scope for this slice (see the
Week 1 design spec) -- these fixtures let the weight-statistics /
robust-z-score fingerprinting logic be proven correct against known
ground truth (which layer was tampered, and how) before it is ever
pointed at a real peer cohort.

Checkpoint shape: NUM_LAYERS 2D weight tensors named
``model.layers.{i}.weight`` of shape (HIDDEN, HIDDEN), plus one
embedding tensor ``model.embed.weight`` of shape (VOCAB, HIDDEN).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

import numpy as np
from safetensors.numpy import save_file

NUM_LAYERS = 4
HIDDEN = 48
VOCAB = 256

CONFIG = {
    "model_type": "synthetic-test",
    "hidden_size": HIDDEN,
    "num_hidden_layers": NUM_LAYERS,
    "vocab_size": VOCAB,
}


@dataclass(frozen=True)
class Tamper:
    kind: str
    layer: int


def _base_tensors(seed: int) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    tensors = {
        "model.embed.weight": rng.normal(0, 0.02, size=(VOCAB, HIDDEN)).astype(np.float32)
    }
    for i in range(NUM_LAYERS):
        # Each layer gets its own base scale so layers aren't statistically
        # interchangeable -- a swap should be detectable.
        scale = 0.02 * (i + 1)
        tensors[f"model.layers.{i}.weight"] = rng.normal(0, scale, size=(HIDDEN, HIDDEN)).astype(
            np.float32
        )
    return tensors


def make_clean_sibling(base_seed: int, sibling_seed: int) -> dict[str, np.ndarray]:
    """A "fine-tune" of the base: same per-layer scale, independent noise."""
    base = _base_tensors(base_seed)
    rng = np.random.default_rng(sibling_seed)
    out = {}
    for name, arr in base.items():
        # Small independent perturbation, same distribution family as base.
        out[name] = (arr + rng.normal(0, arr.std() * 0.1, size=arr.shape)).astype(np.float32)
    return out


def make_tampered(base_seed: int, sibling_seed: int, tamper: Tamper) -> dict[str, np.ndarray]:
    """A clean sibling with one deliberate, known tamper applied."""
    tensors = make_clean_sibling(base_seed, sibling_seed)
    key = f"model.layers.{tamper.layer}.weight"

    if tamper.kind == "noise":
        rng = np.random.default_rng(sibling_seed + 1000)
        tensors[key] = (tensors[key] + rng.normal(0, 5.0, size=tensors[key].shape)).astype(
            np.float32
        )
    elif tamper.kind == "zero":
        tensors[key] = np.zeros_like(tensors[key])
    elif tamper.kind == "scale":
        tensors[key] = (tensors[key] * 50.0).astype(np.float32)
    elif tamper.kind == "swap":
        other = (tamper.layer + 1) % NUM_LAYERS
        other_key = f"model.layers.{other}.weight"
        tensors[key], tensors[other_key] = tensors[other_key].copy(), tensors[key].copy()
    else:
        raise ValueError(f"unknown tamper kind: {tamper.kind}")

    return tensors


def write_checkpoint(tensors: dict[str, np.ndarray], path: str) -> None:
    save_file(tensors, path)


def write_config(path: str, config: dict | None = None) -> None:
    with open(path, "w") as fh:
        json.dump(config or CONFIG, fh)


def write_synthetic_gguf(path: str) -> None:
    """Hand-builds a minimal, valid GGUF file (header + tensor-info
    section + a tiny data section) matching CONFIG's shape, for testing
    scanner/gguf_header.py without depending on a real GGUF library or a
    real downloaded model."""
    import struct

    def gguf_string(s: str) -> bytes:
        b = s.encode("utf-8")
        return struct.pack("<Q", len(b)) + b

    tensors = [
        ("model.embed.weight", (VOCAB, HIDDEN)),
        *[(f"model.layers.{i}.weight", (HIDDEN, HIDDEN)) for i in range(NUM_LAYERS)],
    ]

    buf = bytearray()
    buf += b"GGUF"
    buf += struct.pack("<I", 3)  # version
    buf += struct.pack("<Q", len(tensors))  # tensor_count
    buf += struct.pack("<Q", 1)  # metadata_kv_count

    # One metadata kv: a string, to exercise _skip_metadata_kv's string path.
    buf += gguf_string("general.name")
    buf += struct.pack("<I", 8)  # value_type = STRING
    buf += gguf_string("synthetic-test")

    offset = 0
    for name, shape in tensors:
        buf += gguf_string(name)
        buf += struct.pack("<I", len(shape))
        for d in shape:
            buf += struct.pack("<Q", d)
        buf += struct.pack("<I", 0)  # ggml_type = F32
        buf += struct.pack("<Q", offset)
        offset += 4 * shape[0] * shape[1]

    with open(path, "wb") as fh:
        fh.write(bytes(buf))
        # Minimal data section so the file isn't truncated mid-tensor if
        # something ever reads past the header; not exercised by the
        # header-only parser.
        fh.write(b"\x00" * offset)


def write_mismatched_config(path: str) -> None:
    """A config.json whose hidden_size disagrees with CONFIG's tensors --
    for the config-vs-shape consistency check."""
    write_config(path, {**CONFIG, "hidden_size": HIDDEN + 1})


def build_cohort_dir(root: str, n_clean: int = 5) -> list[str]:
    """Writes ``n_clean`` clean sibling checkpoints under ``root``; returns paths."""
    os.makedirs(root, exist_ok=True)
    paths = []
    for i in range(n_clean):
        tensors = make_clean_sibling(base_seed=42, sibling_seed=i)
        path = os.path.join(root, f"clean_{i}.safetensors")
        write_checkpoint(tensors, path)
        paths.append(path)
    return paths
