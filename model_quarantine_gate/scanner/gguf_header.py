"""Minimal, header-only GGUF parser.

Reads just enough of the GGUF container format to list each tensor's
name, shape and dtype for the quarantine gate's config/shape check and
static scan. Never reads tensor data. Deliberately does not depend on
any third-party GGUF library -- the header layout is simple and fixed,
and a hand-rolled reader keeps the gate's dependency surface small.

Format (little-endian), per the GGUF spec:
    magic:            4 bytes, b"GGUF"
    version:          uint32
    tensor_count:     uint64
    metadata_kv_count: uint64
    metadata_kv:      metadata_kv_count entries (skipped -- see _skip_metadata_kv)
    tensor_info:      tensor_count entries of:
        name:    uint64 length + utf8 bytes
        n_dims:  uint32
        dims:    n_dims * uint64
        dtype:   uint32 (ggml_type enum)
        offset:  uint64 (byte offset into the data section -- unused here)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"GGUF"

# ggml_type enum values we might encounter in practice; good enough for the
# shape/config check, which only needs a human-readable label.
_GGML_TYPE_NAMES = {
    0: "F32",
    1: "F16",
    2: "Q4_0",
    3: "Q4_1",
    6: "Q5_0",
    7: "Q5_1",
    8: "Q8_0",
    9: "Q8_1",
    10: "Q2_K",
    11: "Q3_K",
    12: "Q4_K",
    13: "Q5_K",
    14: "Q6_K",
    15: "Q8_K",
    24: "I8",
    25: "I16",
    26: "I32",
    28: "BF16",
}

# GGUF metadata value-type tags, needed only to know how many bytes to skip.
_TYPE_SIZES = {
    0: 1,  # UINT8
    1: 1,  # INT8
    2: 2,  # UINT16
    3: 2,  # INT16
    4: 4,  # UINT32
    5: 4,  # INT32
    6: 4,  # FLOAT32
    7: 1,  # BOOL
    10: 8,  # UINT64
    11: 8,  # INT64
    12: 8,  # FLOAT64
}
_TYPE_STRING = 8
_TYPE_ARRAY = 9


class GGUFParseError(ValueError):
    pass


@dataclass(frozen=True)
class GGUFTensorInfo:
    name: str
    shape: tuple[int, ...]
    dtype: str


@dataclass(frozen=True)
class GGUFHeader:
    version: int
    tensor_count: int
    metadata_kv_count: int
    tensors: tuple[GGUFTensorInfo, ...]


class _Reader:
    def __init__(self, data: bytes):
        self._data = data
        self._pos = 0

    def read(self, n: int) -> bytes:
        if self._pos + n > len(self._data):
            raise GGUFParseError("unexpected end of file while parsing GGUF header")
        chunk = self._data[self._pos : self._pos + n]
        self._pos += n
        return chunk

    def u32(self) -> int:
        return struct.unpack("<I", self.read(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.read(8))[0]

    def gguf_string(self) -> str:
        length = self.u64()
        return self.read(length).decode("utf-8", errors="replace")

    def skip_metadata_value(self, value_type: int) -> None:
        if value_type == _TYPE_STRING:
            self.gguf_string()
        elif value_type == _TYPE_ARRAY:
            elem_type = self.u32()
            count = self.u64()
            for _ in range(count):
                self.skip_metadata_value(elem_type)
        elif value_type in _TYPE_SIZES:
            self.read(_TYPE_SIZES[value_type])
        else:
            raise GGUFParseError(f"unknown GGUF metadata value type {value_type}")


def parse_gguf_header(path: str) -> GGUFHeader:
    """Parse only the GGUF header/tensor-info section of ``path``.

    Reads the whole file into memory for simplicity (candidate model files
    are read read-only inside the sandbox regardless; this never touches
    the tensor data section meaningfully -- it stops as soon as the last
    tensor-info entry is parsed).
    """
    with open(path, "rb") as fh:
        data = fh.read()

    if data[:4] != MAGIC:
        raise GGUFParseError(f"not a GGUF file (bad magic: {data[:4]!r})")

    r = _Reader(data)
    r.read(4)  # magic, already checked
    version = r.u32()
    tensor_count = r.u64()
    metadata_kv_count = r.u64()

    for _ in range(metadata_kv_count):
        r.gguf_string()  # key
        value_type = r.u32()
        r.skip_metadata_value(value_type)

    tensors = []
    for _ in range(tensor_count):
        name = r.gguf_string()
        n_dims = r.u32()
        dims = tuple(r.u64() for _ in range(n_dims))
        ggml_type = r.u32()
        r.u64()  # offset, unused -- we never read the data section
        dtype_name = _GGML_TYPE_NAMES.get(ggml_type, f"UNKNOWN({ggml_type})")
        tensors.append(GGUFTensorInfo(name=name, shape=dims, dtype=dtype_name))

    return GGUFHeader(
        version=version,
        tensor_count=tensor_count,
        metadata_kv_count=metadata_kv_count,
        tensors=tuple(tensors),
    )
