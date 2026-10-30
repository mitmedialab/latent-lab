"""Real-cost smoke test: generates real grounded-QA triples from a real
exported Latent Lab collection using a real teacher model, then scores
a real "policy" model's answers against them.

NOT RUN as part of Week 2 (see docs/superpowers/specs/2026-10-30-rl-
environment-week2-design.md) -- every real teacher/policy-model call
here costs real API money. The rest of this subproject's test suite
makes zero such calls, by design (see README.md). Run this yourself
once you're ready to spend that cost and look at real output.

Usage:
    cd rl_env
    # DB_* and the AI provider's API key env vars must already be
    # configured, same as app_server/processing_server (see the repo
    # root's env.*.template files).
    python smoke_test_real_teacher.py <dataset_id> --num-chunks 5
"""

from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_id", type=int)
    parser.add_argument("--num-chunks", type=int, default=5)
    parser.add_argument("--teacher-model", default=None, help="Defaults to CHAT_MODEL env var's model.")
    args = parser.parse_args()

    # Imported lazily, exactly like model_quarantine_gate/data_export/
    # export_collection.py and env/split.py -- shared.database.database
    # opens a real engine at import time, and shared.ai_client pulls in
    # every provider SDK; neither belongs in this module's import-time
    # footprint just so pytest can collect the rest of the suite.
    from shared.ai_client import get_chat_client, get_chat_model
    from shared.database.database import Object, SessionLocal

    from baseline.scorer import score_baseline
    from task_builder.qa_generation import ChunkInput, generate_qa_triples

    chat_client = get_chat_client()
    model = args.teacher_model or get_chat_model()

    session = SessionLocal()
    try:
        objects = (
            session.query(Object)
            .filter(Object.dataset_id == args.dataset_id)
            .limit(args.num_chunks)
            .all()
        )
        if not objects:
            raise SystemExit(f"no objects found for dataset_id={args.dataset_id}")

        chunks = [ChunkInput(chunk_id=o.id, title=o.title, text=o.text) for o in objects]
        report = generate_qa_triples(chunks, chat_client, model=model)

        print(f"generated {len(report.triples)} QA triples, dropped {len(report.dropped_chunk_ids)}:")
        for triple in report.triples:
            print(f"  Q: {triple.question}\n  A: {triple.answer}  (source: {triple.source_title})")

        def policy_answer(question: str, context: str) -> str:
            messages = [
                {
                    "role": "user",
                    "content": f"Context:\n{context}\n\nQuestion: {question}\nAnswer concisely, and name the source file if you can.",
                }
            ]
            return chat_client.chat_completion(model=model, messages=messages)

        baseline = score_baseline(report.triples, policy_answer)
        print(
            f"\nbaseline grounded-QA accuracy: {baseline.grounded_qa_accuracy:.2f}, "
            f"citation rate: {baseline.citation_rate:.2f}"
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
