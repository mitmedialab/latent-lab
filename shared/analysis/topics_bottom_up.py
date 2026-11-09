"""Bottom-up topics: extraction + harmonization + incremental attach
(Phase 5, spec §7, decisions D15–D24).

Steps registered on the Phase 1 queue:

- ``topics_update`` — the incremental path (§7.4), run per batch: extract
  raw topics for new/changed items (content-cached — the LLM re-runs only
  when an item's content hash changed), retract memberships for retracted
  items, then run the H1–H4 harmonization attach against the dataset's
  active bottom-up topic set.
- ``topics_rebuild`` — the full path (§7.3, bundled with generation
  refits per D23): a NEW topic-set generation built from the cached raw
  extractions of every active item; the previous bottom-up set retires
  (producer-scoped — top-down and user sets are untouched).

Harmonization (§7.2):
  H1 normalize + alias match (cheap, convergent on streams),
  H2 embedding blocking (cosine ≥ τ_block against existing canonicals and
     each other, OR lexical near-match; connected components = merge
     groups; a topic seen once never *initiates* a group but may join),
  H3 LLM canonicalization (batched per group; the LLM may refuse — D18:
     near-synonyms only, "machine learning" never absorbs "deep
     learning"; siblings meet in the depth tree),
  H4 apply (remap members, aliases append, canonical name re-embedded —
     D21, counts/spans/anchors/rank recomputed; rank = raw member count,
     D22).

Idempotency: aliases are the convergence memory — re-running over an
already-harmonized set is a fixpoint no-op (§7.3, pinned by test).

LLM seams (tests monkeypatch; production uses the chat role client):
``_llm_extract_topics`` and ``_llm_canonicalize_group``.
"""

import datetime
import json
import logging
import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkSet,
    EmbeddingSpace,
    Item,
    ItemTopicExtraction,
    ProjectionPoint,
    TopicMember,
    TopicNode,
    TopicSet,
)
from shared.events import append_event
from shared.jobs import step

from .versions import stamp_topic_params

logger = logging.getLogger(__name__)

# Extraction posture (D16/D17): full token-budgeted representation, 1–5
# topics with a soft target of 3.
EXTRACTION_CHAR_BUDGET = int(6_000)  # ≈1.5k tokens
TAU_BLOCK = 0.80  # H2 cosine blocking threshold
LEXICAL_JACCARD = 0.5
EXTRACTION_COMMIT_EVERY = 25  # items extracted between commits
BLOCK_ROWS = 256  # rows per similarity product in H2 blocking

_EXTRACT_PROMPT = """Extract 1-5 short topics (soft target: 3) from this \
document. Each topic is at most 4 words, lowercase. Preserve punctuation \
and identifier characters exactly (write "covid-19", "c++" — never strip \
hyphens or symbols). Reply with ONLY a JSON array of strings, e.g. \
["climate change", "carbon tax"]. Reply [] if there is no extractable \
topical signal.

Title: {title}

Content:
{content}"""

_CANONICALIZE_PROMPT = """These topic strings were flagged as possible \
duplicates of one another (with how many documents carry each, and \
example document titles). Merge ONLY true near-synonyms or abbreviation \
expansions of the SAME concept (e.g. "ai" and "artificial intelligence"). \
Do NOT merge related-but-distinct concepts (e.g. "machine learning" must \
NOT absorb "deep learning"). Reply with ONLY JSON: \
{{"canonical_name": "<best name, <=4 words, lowercase, punctuation \
preserved>", "merge": ["<strings that are the same concept>"], \
"reject": ["<strings that are a different concept>"]}}.

Candidates:
{candidates}"""


# ─────────────────────────────────────────────────────────────────────
# LLM seams
# ─────────────────────────────────────────────────────────────────────

def _chat_json(prompt: str):
    """One temperature-0 chat call, JSON-parsed (fenced blocks tolerated).

    The deployment's chat provider and model come from the same resolvers
    the legacy pipeline uses (AI Settings → ``CHAT_PROVIDER`` /
    ``CHAT_MODEL`` env). This used to import two names that do not exist
    (``get_chat_client`` from ``settings``, ``get_chat_model_name``), so
    every v2 LLM call raised ImportError inside its caller's try/except
    and the fallbacks silently took over: cluster labels became the first
    member's title, bottom-up extraction returned nothing. The seams are
    monkeypatched in tests, which is how it went unnoticed;
    ``tests/test_v2_chat_json.py`` now drives this function for real
    against a fake provider."""
    return _chat_json_messages([{"role": "user", "content": prompt}])


def _chat_json_messages(messages: List[dict]):
    """``_chat_json`` over a full message list — the top-down labeller
    sends a multimodal user turn (text + sampled images, ADR-080 §F)
    through here with the same provider, model and parsing."""
    from shared.ai_client.factory import get_chat_client
    from shared.ai_client.settings import get_chat_model

    client = get_chat_client()
    model = get_chat_model()
    response = client.chat_completion(model=model, messages=messages, temperature=0)
    return _parse_json_reply(response)


def _parse_json_reply(response):
    text = response if isinstance(response, str) else str(response)
    match = re.search(r"[\[{].*[\]}]", text, re.DOTALL)
    return json.loads(match.group(0) if match else text)


def _llm_extract_topics(title: str, content: str) -> List[str]:
    """Seam: extract raw topic strings for one item. Tests monkeypatch."""
    try:
        raw = _chat_json(
            _EXTRACT_PROMPT.format(title=title or "", content=content)
        )
    except Exception as e:
        logger.warning(f"topic extraction failed: {e}")
        return []
    if not isinstance(raw, list):
        return []
    out = []
    for t in raw[:5]:
        if isinstance(t, str) and t.strip():
            out.append(" ".join(t.strip().lower().split())[:80])
    return out


def _llm_canonicalize_group(members: List[dict]) -> dict:
    """Seam: one batched canonicalization call per merge group (H3).
    ``members``: [{text, count, examples: [titles]}]. Returns
    {canonical_name, merge, reject}. Tests monkeypatch."""
    lines = [
        f'- "{m["text"]}" ({m["count"]} document(s); e.g. '
        + "; ".join(m["examples"][:3])
        for m in members
    ]
    try:
        result = _chat_json(
            _CANONICALIZE_PROMPT.format(candidates="\n".join(lines))
        )
        if (
            isinstance(result, dict)
            and isinstance(result.get("canonical_name"), str)
            and isinstance(result.get("merge"), list)
        ):
            result.setdefault("reject", [])
            return result
    except Exception as e:
        logger.warning(f"topic canonicalization failed: {e}")
    # Refusal-shaped fallback: nothing merges (precision over recall).
    return {
        "canonical_name": members[0]["text"],
        "merge": [members[0]["text"]],
        "reject": [m["text"] for m in members[1:]],
    }


# ─────────────────────────────────────────────────────────────────────
# Extraction (content-cached)
# ─────────────────────────────────────────────────────────────────────

def _item_representation(session: Session, item: Item) -> str:
    """Token-budgeted representation (§7.1): title + lead + per-chunk
    samples from the item's current chunk set — never text[:300]."""
    chunk_set = (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == item.version)
        .order_by(ChunkSet.id.desc())
        .first()
    )
    if chunk_set is None:
        return ""
    chunks = [
        c.text
        for c in session.query(Chunk)
        .filter(Chunk.chunk_set_id == chunk_set.id, Chunk.modality == "text")
        .order_by(Chunk.ordinal)
        if c.text
    ]
    if not chunks:
        return ""
    budget = EXTRACTION_CHAR_BUDGET
    lead = chunks[0][: budget // 2]
    remaining = budget - len(lead)
    samples: List[str] = []
    rest = chunks[1:]
    if rest and remaining > 0:
        per = max(200, remaining // len(rest))
        for c in rest:
            if remaining <= 0:
                break
            piece = c[: min(per, remaining)]
            samples.append(piece)
            remaining -= len(piece)
    return "\n\n".join([lead] + samples)


def ensure_extractions(
    session: Session, items: Sequence[Item]
) -> Dict[int, List[str]]:
    """Raw topics per item, from cache when the content hash matches —
    the expensive call re-runs only for new/changed content. An empty
    list is the explicit no_topics marker (extracted, nothing found)."""
    out: Dict[int, List[str]] = {}
    cached = {
        row.item_id: row
        for row in session.query(ItemTopicExtraction).filter(
            ItemTopicExtraction.item_id.in_([i.id for i in items])
        )
    }
    pending = 0
    for item in items:
        row = cached.get(item.id)
        if row is not None and row.content_hash == item.content_hash:
            out[item.id] = list(row.topics or [])
            continue
        content = _item_representation(session, item)
        topics = _llm_extract_topics(item.title or "", content) if content else []
        if row is None:
            row = ItemTopicExtraction(
                item_id=item.id, content_hash=item.content_hash, topics=topics
            )
            session.add(row)
        else:
            row.content_hash = item.content_hash
            row.topics = topics
            row.extracted_at = datetime.datetime.now(datetime.timezone.utc)
        out[item.id] = topics
        pending += 1
        if pending >= EXTRACTION_COMMIT_EVERY:
            # One chat call per item: a build that dies at item 7,000 must
            # not lose the 6,999 extractions it already paid for.
            _commit_keep_loaded(session)
            pending = 0
    session.commit()
    return out


# ─────────────────────────────────────────────────────────────────────
# Harmonization
# ─────────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    """Match-time normalization (§7.1: storage preserves punctuation;
    matching casefolds, collapses whitespace, folds trivial plurals)."""
    t = " ".join(text.casefold().split())
    words = [
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in t.split(" ")
    ]
    return " ".join(words)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _lexical_near(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    if na in nb or nb in na:
        return True
    wa, wb = set(na.split()), set(nb.split())
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= LEXICAL_JACCARD


def _commit_keep_loaded(session: Session) -> None:
    """Commit WITHOUT expiring the rows this build still holds.

    Ends the transaction, which hands the connection back to the pool: a
    connection left idle inside a transaction for longer than
    ``DB_IDLE_IN_TX_TIMEOUT_MS`` (10 min) is closed by Postgres, and the
    next statement then dies with pg8000's "network error". Any stretch of
    this build that computes or calls a provider for minutes must start
    from here. The default expire-on-commit would turn every later
    attribute read into its own SELECT."""
    previous = getattr(session, "expire_on_commit", True)
    try:
        session.expire_on_commit = False
    except Exception:  # a stub session in a unit test
        pass
    try:
        session.commit()
    finally:
        try:
            session.expire_on_commit = previous
        except Exception:
            pass


def _unit_rows(vectors):
    """Row-normalised float matrix; an all-zero row stays zero, so its
    cosine with anything is 0.0 exactly like ``_cosine``."""
    import numpy as np

    X = np.asarray(vectors, dtype=np.float64)
    if X.ndim != 2:
        X = X.reshape(len(vectors), -1)
    norms = np.linalg.norm(X, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return X / norms


def _lexical_keys(texts: Sequence[str]):
    norms = [_norm(t) for t in texts]
    return norms, [frozenset(n.split()) for n in norms]


def _lexical_near_keys(na: str, wa, nb: str, wb) -> bool:
    """``_lexical_near`` over pre-normalised keys."""
    if na in nb or nb in na:
        return True
    if not wa or not wb:
        return False
    shared = len(wa & wb)
    return shared > 0 and shared / len(wa | wb) >= LEXICAL_JACCARD


def blocking_pairs(
    reps: Sequence[str], vectors, initiates: Sequence[bool]
) -> List[Tuple[int, int]]:
    """H2 blocking between new forms: every ``(i, j)``, ``i < j``, whose
    cosine is at least ``TAU_BLOCK`` or whose texts are lexically near,
    AND where at least one of the two may initiate a group (long-tail
    protection). Same pairs as the all-pairs ``_cosine`` / ``_lexical_near``
    loop it replaces — that loop was pure Python over full vectors, hours
    of CPU at 10k forms — computed as chunked matrix products, with the
    lexical test run only for pairs an initiator takes part in."""
    import numpy as np

    n = len(reps)
    if n < 2:
        return []
    pairs = set()
    X = _unit_rows(vectors)
    flags = np.asarray(list(initiates), dtype=bool)
    for start in range(0, n, BLOCK_ROWS):
        sims = X[start:start + BLOCK_ROWS] @ X.T
        rows, cols = np.nonzero(sims >= TAU_BLOCK)
        for a, j in zip(rows.tolist(), cols.tolist()):
            i = start + a
            if i < j and (flags[i] or flags[j]):
                pairs.add((i, j))
    norms, words = _lexical_keys(reps)
    for i in range(n):
        if not initiates[i]:
            continue
        na, wa = norms[i], words[i]
        for j in range(n):
            if j == i or (j < i and initiates[j]):
                continue  # an initiator pair is visited once, from its lower index
            if _lexical_near_keys(na, wa, norms[j], words[j]):
                pairs.add((i, j) if i < j else (j, i))
    return sorted(pairs)


def blocking_node_pairs(
    reps: Sequence[str], vectors, node_texts: Sequence[str], node_vectors
) -> List[Tuple[int, int]]:
    """H2 blocking of new forms against existing canonicals: every
    ``(form index, node index)`` that is cosine- or lexically near."""
    import numpy as np

    if not len(reps) or not len(node_texts):
        return []
    pairs = set()
    X = _unit_rows(vectors)
    N = _unit_rows(node_vectors)
    if X.shape[1] == N.shape[1]:
        for start in range(0, len(reps), BLOCK_ROWS):
            sims = X[start:start + BLOCK_ROWS] @ N.T
            rows, cols = np.nonzero(sims >= TAU_BLOCK)
            pairs.update((start + a, b) for a, b in zip(rows.tolist(), cols.tolist()))
    norms, words = _lexical_keys(reps)
    node_norms, node_words = _lexical_keys(node_texts)
    for i in range(len(reps)):
        na, wa = norms[i], words[i]
        for b in range(len(node_texts)):
            if _lexical_near_keys(na, wa, node_norms[b], node_words[b]):
                pairs.add((i, b))
    return sorted(pairs)


def _active_set(session: Session, dataset_id: int) -> Optional[TopicSet]:
    return (
        session.query(TopicSet)
        .filter(
            TopicSet.dataset_id == dataset_id,
            TopicSet.producer == "bottom_up",
            TopicSet.state == "ready",
        )
        .order_by(TopicSet.id.desc())
        .first()
    )


def _embed_topic_texts(space: EmbeddingSpace, texts: List[str]) -> List[List[float]]:
    from shared.ingest.steps import _embed_texts

    return _embed_texts(space, texts)


def _harmonize_attach(
    session: Session,
    topic_set: TopicSet,
    space: EmbeddingSpace,
    raw_by_item: Dict[int, List[str]],
) -> dict:
    """H1–H4 over one batch of raw (item → topics) pairs against the
    given set's existing canon. Membership provenance 'llm' (D15)."""
    # Gather raw occurrences: normalized text → [(item_id, raw_text)].
    occurrences: Dict[str, List[Tuple[int, str]]] = {}
    for item_id, topics in raw_by_item.items():
        for raw in topics:
            occurrences.setdefault(_norm(raw), []).append((item_id, raw))
    if not occurrences:
        return {"matched": 0, "new_canonicals": 0, "merged": 0}

    nodes = (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id, TopicNode.level == 0)
        .all()
    )
    by_alias: Dict[str, TopicNode] = {}
    for node in nodes:
        by_alias[_norm(node.canonical_text)] = node
        for alias in node.aliases or []:
            by_alias.setdefault(_norm(alias), node)

    attach: Dict[int, set] = {}  # node id → item ids
    matched = 0

    # H1 — alias match.
    unmatched: Dict[str, List[Tuple[int, str]]] = {}
    for norm_text, occ in occurrences.items():
        node = by_alias.get(norm_text)
        if node is not None:
            attach.setdefault(node.id, set()).update(i for i, _ in occ)
            matched += len(occ)
        else:
            unmatched[norm_text] = occ

    new_canonicals = 0
    merged = 0
    if unmatched:
        # H2 — embedding blocking. Embed one representative raw string per
        # normalized form; compare against existing canonicals + each other.
        forms = sorted(unmatched)
        reps = [unmatched[f][0][1] for f in forms]
        node_vecs = [(n, n.embedding) for n in nodes if n.embedding]
        # The embedding calls and the blocking below touch no table for
        # minutes on a large dataset: do not sit in a transaction for it.
        _commit_keep_loaded(session)
        vectors = _embed_topic_texts(space, reps)

        # Union-find over (new forms + involved existing nodes).
        parent: Dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # Long-tail protection: a form seen once may JOIN a group but not
        # initiate one with another singleton.
        def initiates(f: str) -> bool:
            return len(unmatched[f]) > 1

        for i, j in blocking_pairs(reps, vectors, [initiates(f) for f in forms]):
            union(forms[i], forms[j])
        for i, b in blocking_node_pairs(
            reps,
            vectors,
            [node.canonical_text for node, _ in node_vecs],
            [nvec for _, nvec in node_vecs],
        ):
            union(f"node:{node_vecs[b][0].id}", forms[i])

        groups: Dict[str, dict] = {}
        for i, f in enumerate(forms):
            root = find(f)
            g = groups.setdefault(root, {"forms": [], "node": None})
            g["forms"].append((f, reps[i], vectors[i]))
        for node, _ in node_vecs:
            key = f"node:{node.id}"
            if key in parent:
                root = find(key)
                g = groups.setdefault(root, {"forms": [], "node": None})
                g["node"] = node

        titles_by_item: Dict[int, str] = {}

        def _titles(item_ids: List[int]) -> List[str]:
            missing = [i for i in item_ids if i not in titles_by_item]
            if missing:
                for iid, title in session.query(Item.id, Item.title).filter(
                    Item.id.in_(missing)
                ):
                    titles_by_item[iid] = title or ""
            return [titles_by_item.get(i, "") for i in item_ids]

        for g in groups.values():
            if not g["forms"]:
                continue
            if len(g["forms"]) == 1 and g["node"] is None:
                # Nothing to merge: new canonical, verbatim (punctuation
                # preserved — D20).
                f, raw, vec = g["forms"][0]
                node = _get_or_create_node(session, topic_set, raw, vec)
                if node.id is None:
                    session.flush()
                attach.setdefault(node.id, set()).update(
                    i for i, _ in unmatched[f]
                )
                by_alias[_norm(node.canonical_text)] = node
                nodes.append(node)
                new_canonicals += 1
                continue

            # H3 — LLM canonicalization for a real merge group.
            members = []
            if g["node"] is not None:
                members.append({
                    "text": g["node"].canonical_text,
                    "count": g["node"].member_count,
                    "examples": [],
                })
            for f, raw, _vec in g["forms"]:
                occ = unmatched[f]
                members.append({
                    "text": raw,
                    "count": len(occ),
                    "examples": _titles([i for i, _ in occ[:3]]),
                })
            verdict = _llm_canonicalize_group(members)
            merge_norms = {_norm(t) for t in verdict.get("merge", [])}
            canonical_name = " ".join(
                str(verdict.get("canonical_name", members[0]["text"]))
                .strip().lower().split()
            )[:80] or members[0]["text"]

            target: Optional[TopicNode] = None
            if g["node"] is not None and _norm(g["node"].canonical_text) in merge_norms:
                target = g["node"]
                if _norm(canonical_name) != _norm(target.canonical_text):
                    # Canonical renamed: alias the old name, re-embed (D21).
                    target.aliases = sorted(
                        set(target.aliases or []) | {target.canonical_text}
                    )
                    target.canonical_text = canonical_name
                    target.embedding = _embed_topic_texts(space, [canonical_name])[0]
                    merged += 1

            for f, raw, vec in g["forms"]:
                occ_items = {i for i, _ in unmatched[f]}
                if _norm(raw) in merge_norms:
                    if target is None:
                        target = _get_or_create_node(
                            session,
                            topic_set,
                            canonical_name,
                            _embed_topic_texts(space, [canonical_name])[0],
                        )
                        session.flush()
                        nodes.append(target)
                        new_canonicals += 1
                    if _norm(raw) != _norm(target.canonical_text):
                        target.aliases = sorted(set(target.aliases or []) | {raw})
                        merged += 1
                    attach.setdefault(target.id, set()).update(occ_items)
                    by_alias[_norm(raw)] = target
                else:
                    # LLM-rejected (different concept): its own canonical.
                    node = _get_or_create_node(session, topic_set, raw, vec)
                    session.flush()
                    nodes.append(node)
                    by_alias[_norm(raw)] = node
                    attach.setdefault(node.id, set()).update(occ_items)
                    new_canonicals += 1

    session.flush()

    # H4 — apply memberships (idempotent upsert per (topic, unit)).
    for node_id, item_ids in attach.items():
        if not item_ids:
            continue
        existing = {
            uid
            for (uid,) in session.query(TopicMember.unit_id).filter(
                TopicMember.topic_id == node_id,
                TopicMember.unit_id.in_(item_ids),
            )
        }
        for uid in item_ids - existing:
            session.add(
                TopicMember(
                    topic_id=node_id, unit_id=uid, weight=1.0, provenance="llm"
                )
            )
    session.commit()
    return {
        "matched": matched,
        "new_canonicals": new_canonicals,
        "merged": merged,
    }


def _get_or_create_node(
    session: Session, topic_set: TopicSet, text: str, vector: List[float]
) -> TopicNode:
    node = (
        session.query(TopicNode)
        .filter(
            TopicNode.topic_set_id == topic_set.id,
            TopicNode.canonical_text == text,
        )
        .first()
    )
    if node is None:
        node = TopicNode(
            topic_set_id=topic_set.id,
            canonical_text=text,
            aliases=[],
            level=0,
            embedding=vector,
        )
        session.add(node)
    return node


def refresh_topic_stats(session: Session, topic_set: TopicSet) -> None:
    """Recompute member_count, spans, anchors (member median in the
    promoted projection — ADR-066 discipline), and rank (raw member
    count, D22) for a set's leaf topics."""
    from shared.analysis.projection import get_promoted_projection

    projection = get_promoted_projection(session, topic_set.dataset_id, "item")
    nodes = (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id, TopicNode.level == 0)
        .all()
    )
    for node in nodes:
        member_ids = [
            uid
            for (uid,) in session.query(TopicMember.unit_id).filter(
                TopicMember.topic_id == node.id
            )
        ]
        active = (
            session.query(Item)
            .filter(Item.id.in_(member_ids), Item.lifecycle == "active")
            .all()
            if member_ids
            else []
        )
        node.member_count = len(active)
        dates = [i.event_date for i in active if i.event_date]
        node.span_start = min(dates) if dates else None
        node.span_end = max(dates) if dates else None
        if projection is not None and active:
            coords = (
                session.query(ProjectionPoint.x, ProjectionPoint.y)
                .filter(
                    ProjectionPoint.projection_id == projection.id,
                    ProjectionPoint.unit_id.in_([i.id for i in active]),
                )
                .all()
            )
            if coords:
                xs = sorted(c[0] for c in coords)
                ys = sorted(c[1] for c in coords)
                node.anchor_x = xs[len(xs) // 2]
                node.anchor_y = ys[len(ys) // 2]
    # Rank: dense rank by raw member count, descending (D22). Long-tail
    # topics survive as low-rank rows; display thresholds are the
    # client's concern (the count is on the wire).
    for rank, node in enumerate(
        sorted(nodes, key=lambda n: (-n.member_count, n.canonical_text)), start=1
    ):
        node.rank = rank
    session.commit()


# ─────────────────────────────────────────────────────────────────────
# Steps
# ─────────────────────────────────────────────────────────────────────

def _ensure_set(session: Session, dataset_id: int) -> TopicSet:
    topic_set = _active_set(session, dataset_id)
    if topic_set is None:
        prior = (
            session.query(TopicSet)
            .filter(
                TopicSet.dataset_id == dataset_id,
                TopicSet.producer == "bottom_up",
            )
            .order_by(TopicSet.generation.desc())
            .first()
        )
        topic_set = TopicSet(
            dataset_id=dataset_id,
            producer="bottom_up",
            generation=(prior.generation + 1) if prior else 1,
            state="ready",
            params=stamp_topic_params({"method": "extraction"}),
        )
        session.add(topic_set)
        session.commit()
    return topic_set


@step("topics_update")
def topics_update(session: Session, payload: dict) -> dict:
    """Incremental bottom-up pass for one batch (§7.4)."""
    dataset_id = payload["dataset_id"]
    space = session.get(EmbeddingSpace, payload["space_id"])
    if space is None:
        raise RuntimeError(f"embedding space {payload['space_id']} not found")
    item_ids = payload.get("item_ids") or []
    retracted_ids = payload.get("retracted_ids") or []

    topic_set = _ensure_set(session, dataset_id)

    removed = 0
    if retracted_ids:
        node_ids = [
            nid
            for (nid,) in session.query(TopicNode.id).filter(
                TopicNode.topic_set_id == topic_set.id
            )
        ]
        if node_ids:
            removed = (
                session.query(TopicMember)
                .filter(
                    TopicMember.topic_id.in_(node_ids),
                    TopicMember.unit_id.in_(retracted_ids),
                )
                .delete(synchronize_session=False)
            )
            session.commit()

    items = (
        session.query(Item)
        .filter(Item.id.in_(item_ids), Item.lifecycle == "active")
        .all()
        if item_ids
        else []
    )
    stats = {"matched": 0, "new_canonicals": 0, "merged": 0}
    if items:
        raw = ensure_extractions(session, items)
        stats = _harmonize_attach(session, topic_set, space, raw)

    refresh_topic_stats(session, topic_set)
    append_event(
        session, dataset_id, "topics_updated",
        {"set": topic_set.id, **stats, "removed_memberships": removed},
    )
    return {"topic_set": topic_set.id, **stats, "removed_memberships": removed}


@step("topics_rebuild")
def topics_rebuild(session: Session, payload: dict) -> dict:
    """Full bottom-up rebuild as a NEW generation (§7.3; bundled with
    refits per D23). Retires the previous bottom-up set only (producer-
    scoped purge discipline). Raw extractions come from the content cache
    — no LLM re-extraction for unchanged items."""
    dataset_id = payload["dataset_id"]
    space = session.get(EmbeddingSpace, payload["space_id"])
    if space is None:
        raise RuntimeError(f"embedding space {payload['space_id']} not found")

    prior = _active_set(session, dataset_id)
    generation = (prior.generation + 1) if prior else 1
    topic_set = TopicSet(
        dataset_id=dataset_id,
        producer="bottom_up",
        generation=generation,
        state="building",
        projection_id=payload.get("projection_id"),
        params=stamp_topic_params({"method": "extraction"}),
    )
    session.add(topic_set)
    session.commit()

    try:
        return _rebuild_into(session, dataset_id, topic_set, prior, space, generation)
    except Exception as exc:
        from shared.analysis.topic_sets import abandon_topic_set

        abandon_topic_set(session, topic_set.id, exc)
        raise


def _rebuild_into(
    session: Session,
    dataset_id: int,
    topic_set: TopicSet,
    prior: Optional[TopicSet],
    space: EmbeddingSpace,
    generation: int,
) -> dict:
    items = (
        session.query(Item)
        .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
        .order_by(Item.id)
        .all()
    )
    raw = ensure_extractions(session, items) if items else {}
    stats = _harmonize_attach(session, topic_set, space, raw)

    from shared.analysis.topics_tree import build_depth_tree

    tree_nodes = build_depth_tree(session, topic_set, space)

    topic_set.state = "ready"
    if prior is not None:
        prior.state = "retired"
    session.commit()
    refresh_topic_stats(session, topic_set)
    append_event(
        session, dataset_id, "topics_updated",
        {"set": topic_set.id, "rebuild": True, "generation": generation, **stats},
    )
    return {
        "topic_set": topic_set.id,
        "generation": generation,
        "tree_nodes": tree_nodes,
        **stats,
    }
