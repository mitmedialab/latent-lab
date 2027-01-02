"""Proves the static scanner hard-flags a malicious pickle, passes a
clean safetensors/GGUF checkpoint, and catches a config/shape mismatch
-- all via metadata-only parsing, no tensor data loaded, no code run."""

from __future__ import annotations

from fixtures.malicious_pickle import write_malicious_pickle
from fixtures.synthetic_checkpoints import (
    make_clean_sibling,
    write_checkpoint,
    write_config,
    write_mismatched_config,
    write_synthetic_gguf,
)
from scanner.gguf_header import parse_gguf_header
from scanner.static_scan import check_config_consistency, scan_model_file


def test_malicious_pickle_is_hard_flagged(tmp_path):
    path = str(tmp_path / "malicious.pkl")
    write_malicious_pickle(path)

    verdict = scan_model_file(path)

    assert not verdict.passed
    assert any("import" in flag for flag in verdict.hard_flags), verdict.hard_flags


def test_clean_safetensors_passes_and_lists_tensors(tmp_path):
    path = str(tmp_path / "clean.safetensors")
    write_checkpoint(make_clean_sibling(base_seed=1, sibling_seed=2), path)

    verdict = scan_model_file(path)

    assert verdict.passed
    assert verdict.format == "safetensors"
    tensor_names = {t["name"] for t in verdict.tensors}
    assert "model.embed.weight" in tensor_names
    assert "model.layers.0.weight" in tensor_names


def test_gguf_header_is_parsed_without_loading_data(tmp_path):
    path = str(tmp_path / "synthetic.gguf")
    write_synthetic_gguf(path)

    header = parse_gguf_header(path)
    assert header.tensor_count == 5  # embed + 4 layers
    names = {t.name for t in header.tensors}
    assert "model.embed.weight" in names
    assert "model.layers.3.weight" in names

    verdict = scan_model_file(path)
    assert verdict.passed
    assert verdict.format == "gguf"


def test_config_shape_mismatch_is_flagged(tmp_path):
    ckpt_path = str(tmp_path / "clean.safetensors")
    write_checkpoint(make_clean_sibling(base_seed=1, sibling_seed=2), ckpt_path)
    verdict = scan_model_file(ckpt_path)
    assert verdict.passed  # sanity: the checkpoint alone is fine

    config_path = str(tmp_path / "config_mismatched.json")
    write_mismatched_config(config_path)
    verdict = check_config_consistency(verdict, config_path)

    assert verdict.config_consistent is False
    assert not verdict.passed
    assert any("hidden_size_mismatch" in flag for flag in verdict.hard_flags)


def test_config_shape_match_passes(tmp_path):
    ckpt_path = str(tmp_path / "clean.safetensors")
    write_checkpoint(make_clean_sibling(base_seed=1, sibling_seed=2), ckpt_path)
    verdict = scan_model_file(ckpt_path)

    config_path = str(tmp_path / "config.json")
    write_config(config_path)
    verdict = check_config_consistency(verdict, config_path)

    assert verdict.config_consistent is True
    assert verdict.passed


def test_unsupported_extension_fails_closed(tmp_path):
    path = str(tmp_path / "mystery.xyz")
    with open(path, "wb") as fh:
        fh.write(b"not a model")

    verdict = scan_model_file(path)

    assert not verdict.passed
    assert "unsupported_format" in verdict.hard_flags
