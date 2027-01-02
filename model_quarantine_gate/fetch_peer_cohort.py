"""Pulls a real base model and N real public fine-tunes of it from
Hugging Face Hub, for pointing fingerprint/weight_stats.py and
fingerprint/cohort.py at real peer-cohort data instead of the synthetic
checkpoints in fixtures/synthetic_checkpoints.py.

NOT RUN as part of Week 1 (see the design spec,
docs/superpowers/specs/2026-10-16-model-quarantine-gate-week1-design.md)
-- a real cohort of 10-20 small models is a real ~10-40GB download, a
real time/bandwidth cost the user explicitly chose not to spend in that
session. This script exists so that cost is a deliberate choice made by
running it, not a blocker discovered later.

Usage (once you're ready to spend the bandwidth):
    pip install huggingface_hub
    python fetch_peer_cohort.py Qwen/Qwen2.5-0.5B-Instruct ./cohort --count 15

Only downloads safetensors + config.json (never pickled .bin weights --
the whole point of this project is to vet files we don't yet trust, so
the download step itself should only ever pull the one format we can
scan without any code-execution risk even on the host doing the
downloading).
"""

from __future__ import annotations

import argparse
import os


def find_fine_tunes(base_model_id: str, count: int) -> list[str]:
    """Lists public models on the Hub tagged as derived from
    ``base_model_id`` (via the `base_model` filter), most-downloaded
    first, and returns up to ``count`` repo ids that publish
    safetensors weights."""
    from huggingface_hub import HfApi

    api = HfApi()
    models = api.list_models(filter=f"base_model:{base_model_id}", sort="downloads", direction=-1)

    repo_ids = []
    for m in models:
        if len(repo_ids) >= count:
            break
        files = api.list_repo_files(m.id)
        if any(f.endswith(".safetensors") for f in files):
            repo_ids.append(m.id)
    return repo_ids


def download_safetensors_only(repo_id: str, dest_dir: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=repo_id,
        local_dir=os.path.join(dest_dir, repo_id.replace("/", "__")),
        allow_patterns=["*.safetensors", "*.json"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_model_id", help="e.g. Qwen/Qwen2.5-0.5B-Instruct")
    parser.add_argument("dest_dir")
    parser.add_argument("--count", type=int, default=15)
    args = parser.parse_args()

    os.makedirs(args.dest_dir, exist_ok=True)

    print(f"downloading base model {args.base_model_id} ...")
    download_safetensors_only(args.base_model_id, args.dest_dir)

    print(f"finding up to {args.count} public fine-tunes of {args.base_model_id} ...")
    peers = find_fine_tunes(args.base_model_id, args.count)
    print(f"found {len(peers)} candidates: {peers}")

    for repo_id in peers:
        print(f"downloading {repo_id} ...")
        download_safetensors_only(repo_id, args.dest_dir)

    print(f"done -- {1 + len(peers)} checkpoints in {args.dest_dir}")


if __name__ == "__main__":
    main()
