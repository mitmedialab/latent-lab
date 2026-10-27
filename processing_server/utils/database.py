import os
import hashlib
from pathlib import Path
import json
from statistics import median
from urllib.parse import urlparse
from tqdm import tqdm
from shared.database.database import Base
from shared.ai_client import get_ai_client, get_embedding_response, get_embedding_model
from sqlalchemy import insert, select, func, or_, update, inspect, text, Table
from sqlalchemy.dialects.postgresql import insert as pg_insert
import pandas as pd
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import defer
from sqlalchemy.orm.exc import NoResultFound
import numpy as np
from collections import Counter

from shared.database import (
    get_database,
    SessionLocal,
    Dataset,
    Object,
    Topic,
    Reducer,
    ReducedObject,
    ReducedTopic,
    CentroidEmbedding,
    ClusterLabel,
    topic_association_table,
    reducer_association_table,
    create_metadata_table,
)

from shared.database.utils import (
    get_top_N_topics_with_embeddings
)

# Import logging
from shared.utils.logging import get_logger
logger = get_logger()


def compute_centroid_embedding(embeddings_json_list):
    """
    Compute centroid embedding as elementwise mean of chunk embeddings.
    
    For a single chunk, the centroid is simply that chunk's embedding.
    For multiple chunks, the centroid is the elementwise mean.
    
    Args:
        embeddings_json_list: List of JSON arrays (each is a list of floats)
        Can be a single embedding (list with one element) or multiple embeddings
    
    Returns:
        JSON array (list of floats) representing the centroid embedding
    """
    if not embeddings_json_list:
        return []

    # Filter out None/empty embeddings and ensure all are lists of the same length
    valid_embeddings = [e for e in embeddings_json_list if e and isinstance(e, (list, tuple)) and len(e) > 0]

    if not valid_embeddings:
        return []

    # Use the first embedding's length as the expected dimension and filter mismatches
    expected_dim = len(valid_embeddings[0])
    valid_embeddings = [e for e in valid_embeddings if len(e) == expected_dim]

    if not valid_embeddings:
        return []

    # If only one embedding, return it directly (centroid of one point is the point itself)
    if len(valid_embeddings) == 1:
        return valid_embeddings[0]

    # Convert JSON arrays to numpy arrays
    embeddings_array = np.array(valid_embeddings)
    
    # Compute elementwise mean
    centroid = np.mean(embeddings_array, axis=0)
    
    # Convert back to list (JSON-serializable)
    return centroid.tolist()


def majority_vote(values):
    """
    Compute majority vote from a list of values, ignoring None values.
    
    Args:
        values: List of values (can contain None)
    
    Returns:
        The most common non-None value, or None if all values are None
    """
    # Filter out None values
    non_none_values = [v for v in values if v is not None]
    
    if not non_none_values:
        return None
    
    # Count occurrences
    counter = Counter(non_none_values)
    
    # Return the most common value
    return counter.most_common(1)[0][0]


# Rows per page for whole-dataset reads. Every connection carries
# statement_timeout (DB_STATEMENT_TIMEOUT_MS, 10 min), and Postgres counts
# the time the CLIENT spends draining a result against it — pg8000 has no
# true server-side cursor, so one `.all()` / `yield_per` over 109k rows of
# 1536-dim JSON embeddings is one statement, and on a busy host it outlives
# the timeout (seen in populate_centroid_embeddings). Keyset pages keep
# each statement to seconds regardless of dataset size.
OBJECT_PAGE_SIZE = int(os.environ.get("LATENTLAB_OBJECT_PAGE_SIZE", "2000"))


def _iter_object_pages(session, dataset_id, columns, *filters, page_size=None):
    """Yield rows of ``columns`` (Object.id must be first) for one dataset
    in ascending id order, one short statement per page (keyset on id)."""
    page_size = page_size or OBJECT_PAGE_SIZE
    last_id = None
    while True:
        q = session.query(*columns).filter(Object.dataset_id == dataset_id, *filters)
        if last_id is not None:
            q = q.filter(Object.id > last_id)
        rows = q.order_by(Object.id).limit(page_size).all()
        if not rows:
            return
        yield from rows
        if len(rows) < page_size:
            return
        last_id = rows[-1][0]


def _sister_group_sizes(session, dataset_id):
    """{sister_group_id: chunk count} — one aggregate, no row payload."""
    return dict(
        session.query(Object.sisters, func.count(Object.id))
        .filter(Object.dataset_id == dataset_id, Object.sisters.isnot(None))
        .group_by(Object.sisters)
        .all()
    )


def _chunks(seq, size):
    seq = list(seq)
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _object_link_for(file_path, dataset=None):
    """The ``Object.link`` the ingest stored for ``file_path``.

    Source-aware when the ``dataset`` row is given: a live-URL dataset's
    objects carry the adapter's link (the GitHub blob URL for git), not
    ``file://``, so the bare ``file://`` check matched nothing for them and
    every re-delivered file was ingested again (``utils.source_links``).
    Without the row, the local-folder rule applies: ``file://`` + the host
    path (container paths translated as ``file_deletion`` does).
    """
    from .source_links import build_source_adapter, link_for_item

    adapter = build_source_adapter(dataset) if dataset is not None else None
    return link_for_item(adapter, file_path)


def is_file_in_database(file_path, dataset_id, dataset=None):
    "db check if file exists (pass the dataset row for a live-URL source)"
    file_link = _object_link_for(file_path, dataset)
    from .source_links import existing_identifiers_by_link

    return bool(existing_identifiers_by_link(dataset_id, [file_link]))


def get_highest_identifier_from_database(dataset_id):
    with next(get_database()) as session:
        identifiers = (
            session.query(Object.identifier)
            .filter(Object.dataset_id == dataset_id)
            .all()
        )
        if identifiers:
            highest_identifier = max(int(identifier[0]) for identifier in identifiers)
        else:
            highest_identifier = 0
        return highest_identifier


def get_file_identifier_from_database(file_path, dataset_id, dataset=None):
    """The identifier of the ingested ``file_path`` (link-aware, as
    ``is_file_in_database``); raises KeyError when it is not ingested."""
    from .source_links import existing_identifiers_by_link, strip_fragment

    file_link = _object_link_for(file_path, dataset)
    found = existing_identifiers_by_link(dataset_id, [file_link])
    return found[strip_fragment(file_link)]


def add_dataset_to_database(
    name, slug, description, public, data_type
):
    with next(get_database()) as session:
        dataset = Dataset(
            name=name,
            slug=slug,
            description=description,
            public=public,
            data_type=data_type,
            status="complete",
        )
        session.add(dataset)
        session.commit()
        return dataset.id


def count_existing_items(dataset_id):
    with next(get_database()) as session:
        existing_items_count = (
            session.query(Object).filter(Object.dataset_id == dataset_id).count()
        )
    return existing_items_count


# PostgreSQL's wire protocol sends the bind-parameter count as a signed
# 16-bit integer, capping a single statement at 32767 parameters. A
# multi-row INSERT consumes (num_columns * num_rows) parameters, so the
# number of rows that fit in one statement depends on how wide each row is.
_PG_MAX_BIND_PARAMS = 32767


def _insert_metadata_rows(session, metadata_table, metadata_rows, max_rows_per_batch):
    """Insert metadata rows via multi-row INSERTs, batched so the
    bind-parameter count never exceeds PostgreSQL's 16-bit limit.

    Rows may have heterogeneous key sets — ADR-058 author chunking emits
    some rows WITH author_name/commit_sha/etc. and some WITHOUT (files
    where blame fell through), and wide CSVs vary column presence per row.
    SQLAlchemy 2.x rejects heterogeneous dict keysets in
    ``insert().values([...])``, so we first pad every row to the union of
    keys with None (lands as SQL NULL on columns the row didn't supply).
    That makes the column count uniform, after which each batch is sized by
    (num_columns * num_rows) <= _PG_MAX_BIND_PARAMS so even very wide
    metadata tables stay under the protocol ceiling.
    """
    if not metadata_rows:
        return

    all_keys: set = set()
    for row in metadata_rows:
        all_keys.update(row.keys())
    for row in metadata_rows:
        for key in all_keys:
            row.setdefault(key, None)

    num_columns = max(len(all_keys), 1)
    # Largest row count that keeps the parameter count under the protocol
    # ceiling, never exceeding the caller's preferred batch size.
    safe_rows = max(1, _PG_MAX_BIND_PARAMS // num_columns)
    batch_rows = min(max_rows_per_batch, safe_rows)

    for start in range(0, len(metadata_rows), batch_rows):
        batch = metadata_rows[start : start + batch_rows]
        session.execute(insert(metadata_table).values(batch))


def add_objects_to_database(
    converted_data_file,
    object_identifier_to_embedding,
    dataset_id,
    column_types,
    new_files_with_identifiers=None,
    chunk_size=1000,
    metadata_chunk_size=500,
):
    # create the metadata table with fields determined by those present in the converted_data_file
    metadata_table, column_names = create_metadata_table(
        dataset_id, column_types, new_files_with_identifiers
    )

    # First pass: Read all items and group by document (using link as document identifier)
    # For chunks from the same document, they should share the same sisters value
    documents = {}  # key: document identifier (link), value: list of chunk items
    all_items = []
    # Preload existing identifiers to avoid duplicates on reprocessing
    existing_identifiers = set()
    with next(get_database()) as session:
        for (identifier,) in session.query(Object.identifier).filter(Object.dataset_id == dataset_id).all():
            try:
                existing_identifiers.add(int(identifier))
            except Exception:
                # Some identifiers may be non-integer strings; skip strict casting in that case
                try:
                    existing_identifiers.add(identifier)
                except Exception:
                    pass

    # Build a link-to-identifier mapping so that add_objects_to_database can
    # look up embeddings under the same identifier that create_embedding_requests_file used.
    # When new_files_with_identifiers is provided, the embedding requests file uses the
    # remapped identifier (e.g. 9) but the converted_data JSONL has the counter-based
    # identifier (e.g. 1).  We need to remap when looking up in object_identifier_to_embedding.
    _link_to_embedding_id = {}
    if new_files_with_identifiers:
        # Build the same mapping that create_embedding_requests_file uses
        _link_to_embedding_id = {
            link: ident for link, ident in new_files_with_identifiers.items()
        }

    with open(converted_data_file) as file:
        for line in file:
            item = json.loads(line)
            all_items.append(item)

            # Use link as document identifier (all chunks from same document share the same link)
            # If no link, use a hash of title+identifier as fallback
            doc_key = item.get("link")
            if not doc_key:
                import hashlib
                doc_key = hashlib.md5(f"{item.get('title', '')}{item.get('identifier', '')}".encode()).hexdigest()

            if doc_key not in documents:
                documents[doc_key] = []
            documents[doc_key].append(item)

    # Generate sister_group_id for each document
    # Use sequential IDs starting from 1 (or max existing + 1 if adding new files)
    # First, get existing sister_group_ids for documents that already exist in the database
    existing_doc_keys_to_sister_id = {}
    with next(get_database()) as session:
        # Get distinct (link, sisters) pairs for this dataset
        existing_objects = session.query(Object.link, Object.sisters).filter(
            Object.dataset_id == dataset_id,
            Object.sisters.isnot(None),
            Object.link.isnot(None)
        ).distinct().all()
        
        for link, sisters_id in existing_objects:
            if link:
                existing_doc_keys_to_sister_id[link] = int(sisters_id)
        
        # Also get max sister_group_id to continue sequence for new documents
        max_result = session.query(func.max(Object.sisters)).filter(
            Object.dataset_id == dataset_id,
            Object.sisters.isnot(None)
        ).scalar()
        max_existing_sister_id = int(max_result) if max_result is not None else 0
    
    # Sort documents by doc_key for consistent ordering
    sorted_doc_keys = sorted(documents.keys())
    
    # Assign sequential IDs
    # - Reuse existing sister_group_id if document already exists
    # - Otherwise, assign new sequential ID starting from max_existing_sister_id + 1
    doc_key_to_sister_group_id = {}
    next_new_id = max_existing_sister_id + 1
    
    for doc_key in sorted_doc_keys:
        if doc_key in existing_doc_keys_to_sister_id:
            # Reuse existing sister_group_id for this document
            doc_key_to_sister_group_id[doc_key] = existing_doc_keys_to_sister_id[doc_key]
        else:
            # Assign new sequential ID
            doc_key_to_sister_group_id[doc_key] = next_new_id
            next_new_id += 1

    # Second pass: Insert chunks as Object rows with sisters field set
    objects = []
    count = 0
    metadata_map = {}  # dictionary to store metadata for each object
    object_id_to_sister_group_id = {}  # track which objects belong to which sister group
    
    _skipped_missing = 0
    _skipped_invalid = 0
    _appended = 0
    # Debug: log identifier types for mismatch detection
    item_ids = [item["identifier"] for item in all_items[:5]]
    emb_keys = list(object_identifier_to_embedding.keys())[:5]
    logger.info(
        f"DB INSERT LOOP: {len(all_items)} total items, {len(object_identifier_to_embedding)} embeddings available. "
        f"Sample item identifiers (type={type(item_ids[0]).__name__ if item_ids else '?'}): {item_ids}. "
        f"Sample embedding keys (type={type(emb_keys[0]).__name__ if emb_keys else '?'}): {emb_keys}"
    )

    with tqdm(
        total=len(all_items), desc="Adding chunk objects to database"
    ) as progress_bar:

        for item in all_items:
            # Use the identifier from the converted_data item (which is unique per chunk)
            # This ensures each chunk gets a unique identifier even when documents are split
            identifier = item["identifier"]
            
            # Note: We don't use new_files_with_identifiers here because:
            # 1. When a document is split into chunks, each chunk needs a unique identifier
            # 2. new_files_with_identifiers maps file paths to single identifiers (document-level)
            # 3. The identifier from item["identifier"] is already unique per chunk (from counter in create_converted_data)
            
            # Determine sister_group_id for this chunk
            doc_key = item.get("link")
            if not doc_key:
                doc_key = hashlib.md5(f"{item.get('title', '')}{item.get('identifier', '')}".encode()).hexdigest()
            sister_group_id = doc_key_to_sister_group_id[doc_key]

            # Check if embedding exists for this identifier
            # When new_files_with_identifiers is provided, the embedding may be stored
            # under the remapped identifier (from new_files_with_identifiers) rather than
            # the counter-based identifier from converted_data.
            embedding_key = identifier
            if identifier not in object_identifier_to_embedding and _link_to_embedding_id:
                item_link = urlparse(item.get("link", "")).path if item.get("link") else ""
                if item_link in _link_to_embedding_id:
                    remapped_id = _link_to_embedding_id[item_link]
                    if remapped_id in object_identifier_to_embedding:
                        embedding_key = remapped_id
                        logger.debug(f"Remapped embedding lookup: {identifier} -> {remapped_id} for {item_link}")

            if embedding_key not in object_identifier_to_embedding:
                _skipped_missing += 1
                logger.warning(f"Missing embedding for chunk identifier {identifier} (group={item.get('group')}), skipping")
                progress_bar.update(1)
                continue

            # Validate embedding is a list of numeric values (not an error string)
            emb = object_identifier_to_embedding[embedding_key]
            if not isinstance(emb, list) or len(emb) == 0 or not all(isinstance(v, (int, float)) for v in emb):
                _skipped_invalid += 1
                logger.warning(f"Invalid embedding for chunk identifier {identifier} (type={type(emb).__name__}, len={len(emb) if isinstance(emb, list) else 'N/A'}), skipping")
                progress_bar.update(1)
                continue

            object = Object(
                dataset_id=dataset_id,
                identifier=identifier,
                title=item["title"],
                text=item["text"],
                date=item["date"],
                link=item["link"],
                image=item["image"],
                group=item["group"],
                embedding=object_identifier_to_embedding[embedding_key],
                sisters=sister_group_id,
                enriched_caption=item.get("enriched_caption"),
                size_bytes=item.get('sizeBytes', None),
                inodeLinks=item.get('inodeLinks', None),
                userID=item.get('userID', None),
                groupID=item.get('groupID', None),
                timeLastAccessed=item.get('timeLastAccessed', None),
                timeLastModified=item.get('timeLastModified', None),
            )
            objects.append(object)
            count += 1
            _appended += 1

            # store metadata for this object
            metadata_map[object.identifier] = {
                column_name: item[column_name]
                for column_name in column_names
                if column_name in item
            }

            if count >= chunk_size:
                session = SessionLocal(expire_on_commit=False)
                try:
                    session.add_all(objects)
                    session.flush()  # Flush to get object IDs

                    # Track object_id to sister_group_id mapping
                    for obj in objects:
                        object_id_to_sister_group_id[obj.id] = obj.sisters

                    metadata_chunk = []

                    # add metadata for all objects in this chunk now that object IDs are defined
                    for obj in objects:
                        # insert metadata for each object
                        metadata_entry = {
                            "object_id": obj.id,
                            "dataset_id": dataset_id,
                        }

                        for column_name, column_value in metadata_map.get(
                            obj.identifier, {}
                        ).items():
                            if column_value != None:
                                metadata_entry[column_name] = column_value

                        metadata_chunk.append(metadata_entry)

                    # Batch metadata insertion. _insert_metadata_rows pads
                    # heterogeneous rows to a uniform column list and sizes
                    # each batch so the bind-parameter count stays under
                    # PostgreSQL's 16-bit ceiling, even for wide tables.
                    _insert_metadata_rows(
                        session, metadata_table, metadata_chunk, metadata_chunk_size
                    )

                    session.commit()
                    logger.info(f"DB COMMIT: chunk batch committed ({len(objects)} objects)")
                except Exception as e:
                    session.rollback()
                    logger.error(f"DB CHUNK BATCH ERROR: {e}")
                    raise
                finally:
                    session.close()

                objects = []
                metadata_map = {}
                count = 0

            progress_bar.update(1)

    logger.info(f"DB INSERT SUMMARY: appended={_appended}, skipped_missing={_skipped_missing}, skipped_invalid={_skipped_invalid}, total={_appended + _skipped_missing + _skipped_invalid}")

    # Log group breakdown of appended objects
    _group_counts = {}
    for obj in objects:
        g = obj.group or "None"
        _group_counts[g] = _group_counts.get(g, 0) + 1
    logger.info(f"DB INSERT GROUPS: {_group_counts}")

    # Insert remaining objects
    logger.info(f"DB INSERT: {len(objects)} objects in remaining batch (total items processed: {len(all_items)})")
    if len(objects) > 0:
        session = SessionLocal(expire_on_commit=False)
        try:
            session.add_all(objects)
            logger.info(f"DB SESSION NEW: {len(session.new)} new objects in session before flush")
            session.flush()
            logger.info(f"DB FLUSH: {len(objects)} objects flushed, first id={objects[0].id if objects else '?'}, last id={objects[-1].id if objects else '?'}")

            # Track object_id to sister_group_id mapping
            for obj in objects:
                object_id_to_sister_group_id[obj.id] = obj.sisters

            metadata_chunk = []

            # add metadata for all objects in this chunk now that object IDs are defined
            for obj in objects:
                # insert metadata for each object
                metadata_entry = {"object_id": obj.id, "dataset_id": dataset_id}

                for column_name, column_value in metadata_map.get(
                    obj.identifier, {}
                ).items():
                    if column_value != None:
                        metadata_entry[column_name] = column_value

                metadata_chunk.append(metadata_entry)

            logger.info(f"DB METADATA: inserting {len(metadata_chunk)} metadata entries")
            # Batched + padded the same way as the chunked path above; this
            # path previously inserted every row in one statement, which blew
            # PostgreSQL's 32767 bind-parameter limit on wide metadata tables.
            _insert_metadata_rows(
                session, metadata_table, metadata_chunk, metadata_chunk_size
            )
            session.commit()
            logger.info(f"DB COMMIT: remaining batch committed successfully ({len(objects)} objects)")
        except Exception as e:
            session.rollback()
            logger.error(f"DB REMAINING BATCH ERROR: {type(e).__name__}: {e}")
            raise
        finally:
            session.close()

    # Verify: count objects in DB (use a fresh session)
    verify_session = SessionLocal()
    try:
        db_count = verify_session.query(Object).filter(Object.dataset_id == dataset_id).count()
        logger.info(f"DB VERIFY: {db_count} objects in database for dataset {dataset_id}")
        if db_count != _appended:
            logger.error(
                f"DB MISMATCH: expected {_appended} objects but found {db_count}! "
                f"Possible session lifecycle issue."
            )
    finally:
        verify_session.close()

    # Third pass: Compute and store centroids for each sister group
    logger.info("Computing and storing centroid embeddings...")
    populate_centroid_embeddings(dataset_id, object_id_to_sister_group_id)


def populate_centroid_embeddings(dataset_id, object_id_to_sister_group_id=None):
    """
    Compute and store centroid embeddings for each sister group.
    
    For each unique sister_group_id:
    1. Get all chunk embeddings with that sister_group_id
    2. Compute centroid embedding (elementwise mean, or the single embedding if only one chunk)
    3. Compute majority vote for group and kmeans_cluster
    4. Insert or upsert into centroid_embeddings table
    
    Note: Single-chunk documents still get centroids - the centroid is simply the chunk's embedding.

    Streams chunks in keyset pages and emits each group as soon as all of
    its chunks have been seen, so neither the statement time nor the
    process memory grows with dataset size.
    """
    with next(get_database()) as session:
        sizes = _sister_group_sizes(session, dataset_id)
        if not sizes:
            logger.info("No objects with sisters field found, skipping centroid computation")
            return

        logger.info(f"Computing centroids for {len(sizes)} sister groups...")

        # Batch upserts so the bind-parameter count stays under the protocol
        # ceiling (see _PG_MAX_BIND_PARAMS): 5 columns per row.
        batch_rows = min(1000, max(1, _PG_MAX_BIND_PARAMS // 5))
        pending = {}  # sister_group_id -> [(embedding, group, kmeans_cluster), ...]
        batch = []
        stored = 0

        def flush():
            nonlocal batch, stored
            if not batch:
                return
            # Use insert with on_conflict_do_update for upsert (PostgreSQL specific)
            stmt = pg_insert(CentroidEmbedding).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=['sister_group_id'],
                set_=dict(
                    embedding=stmt.excluded.embedding,
                    group=stmt.excluded.group,
                    kmeans_cluster=stmt.excluded.kmeans_cluster,
                )
            )
            session.execute(stmt)
            session.commit()
            stored += len(batch)
            batch = []

        def finish(sister_group_id, chunks):
            # For single-chunk documents the centroid is the chunk's
            # embedding; for multi-chunk documents the elementwise mean.
            batch.append({
                "sister_group_id": sister_group_id,
                "dataset_id": dataset_id,
                "embedding": compute_centroid_embedding([c[0] for c in chunks]),
                "group": majority_vote([c[1] for c in chunks]),
                "kmeans_cluster": majority_vote([c[2] for c in chunks]),
            })
            if len(batch) >= batch_rows:
                flush()

        rows = _iter_object_pages(
            session, dataset_id,
            (Object.id, Object.sisters, Object.embedding, Object.group, Object.kmeans_cluster),
            Object.sisters.isnot(None),
        )
        for _oid, sister_group_id, embedding, group, kmeans_cluster in rows:
            chunks = pending.setdefault(sister_group_id, [])
            chunks.append((embedding, group, kmeans_cluster))
            if len(chunks) >= sizes.get(sister_group_id, 1):
                finish(sister_group_id, pending.pop(sister_group_id))

        # Groups whose count moved underneath us (concurrent edit) still get
        # a centroid from what was read.
        for sister_group_id, chunks in pending.items():
            finish(sister_group_id, chunks)
        flush()

        logger.info(f"Stored {stored} centroid embeddings")


def update_centroid_kmeans_clusters(dataset_id):
    """
    Update centroid kmeans_cluster values based on majority vote of their sisters.
    
    This function should be called after kmeans clustering has been run and
    Object.kmeans_cluster values have been updated.
    
    For each centroid:
    1. Get all chunks (sisters) with the same sister_group_id
    2. Compute majority vote of their kmeans_cluster values
    3. Update the centroid's kmeans_cluster field
    
    If there's a tie, picks the first most common value (arbitrary but consistent).
    """
    with next(get_database()) as session:
        # Only the two columns needed, paged (see OBJECT_PAGE_SIZE).
        sister_groups = {}
        for _oid, sister_group_id, kmeans_cluster in _iter_object_pages(
            session, dataset_id,
            (Object.id, Object.sisters, Object.kmeans_cluster),
            Object.sisters.isnot(None),
        ):
            sister_groups.setdefault(sister_group_id, []).append(kmeans_cluster)

        if not sister_groups:
            logger.info("No objects with sisters field found, skipping centroid kmeans_cluster update")
            return

        logger.info(f"Updating kmeans_cluster for {len(sister_groups)} centroids...")

        # Majority vote per group (ties pick the first most common value),
        # then one UPDATE per (cluster, id chunk) — k is small, so this is a
        # handful of statements instead of one SELECT + UPDATE per centroid.
        by_vote = {}
        for gid, kmeans_clusters in sister_groups.items():
            by_vote.setdefault(majority_vote(kmeans_clusters), []).append(gid)
        updates_count = 0
        for cid, gids in by_vote.items():
            for part in _chunks(gids, 10000):
                result = session.execute(
                    update(CentroidEmbedding)
                    .where(
                        CentroidEmbedding.dataset_id == dataset_id,
                        CentroidEmbedding.sister_group_id.in_(part),
                    )
                    .values(kmeans_cluster=cid)
                )
                updates_count += result.rowcount or 0
        session.commit()
        logger.info(f"Updated kmeans_cluster for {updates_count} centroids")


 # for renamed files, update the title and link in the database
def update_object_title_in_database(old_path, new_path, dataset_id):
    with next(get_database()) as session:
        # find the object with the old filepath
        object = (
            session.query(Object)
            .filter(
                Object.link == f"file://{old_path}", Object.dataset_id == dataset_id
            )
            .first()
        )
        if object:
            # update the title and link
            object.title = Path(new_path).name  # use the file name with extension
            object.link = f"file://{new_path}"
            session.commit()


def update_object_link_in_database(old_link: str, new_link: str, new_title: str, dataset_id: int):
    """Rename an object identified by an exact `link` value (any URL scheme)."""
    with next(get_database()) as session:
        obj = (
            session.query(Object)
            .filter(Object.link == old_link, Object.dataset_id == dataset_id)
            .first()
        )
        if obj:
            obj.title = new_title
            obj.link = new_link
            session.commit()


def update_kmeans_cluster_assignments(object_ids, kmeans_cluster_assignments):
    """Bulk-write KMeans cluster assignments to `object.kmeans_cluster` and
    `reduced_object.kmeans_cluster`. One UPDATE statement per table instead
    of one round-trip per object — same hang-risk mitigation as
    `_writeback_variant_clusters` (see commit 71907b8)."""
    if not object_ids:
        return
    oids = [int(o) for o in object_ids]
    cids = [int(c) for c in kmeans_cluster_assignments]

    with next(get_database()) as session:
        # dataset_id from any object (caller's contract says they're all the same)
        first_object = session.query(Object).filter(Object.id == oids[0]).first()
        dataset_id = first_object.dataset_id if first_object else None

        session.execute(
            text(
                """
                UPDATE object AS o
                   SET kmeans_cluster = v.cid
                  FROM unnest(:oids ::int[], :cids ::int[]) AS v(oid, cid)
                 WHERE o.id = v.oid
                """
            ),
            {"oids": oids, "cids": cids},
        )
        session.execute(
            text(
                """
                UPDATE reduced_object AS r
                   SET kmeans_cluster = v.cid
                  FROM unnest(:oids ::int[], :cids ::int[]) AS v(oid, cid)
                 WHERE r.object_id = v.oid
                """
            ),
            {"oids": oids, "cids": cids},
        )
        session.commit()

        if dataset_id:
            update_centroid_kmeans_clusters(dataset_id)


def update_hdbscan_cluster_assignments(cluster_labels):
    """Write HDBSCAN cluster labels to the hdbscan_cluster column.

    Args:
        cluster_labels: {object_id: cluster_label} where -1 = noise
    """
    if not cluster_labels:
        return
    oids = [int(o) for o in cluster_labels.keys()]
    cids = [int(c) for c in cluster_labels.values()]

    with next(get_database()) as session:
        session.execute(
            text(
                """
                UPDATE object AS o
                   SET hdbscan_cluster = v.cid
                  FROM unnest(:oids ::int[], :cids ::int[]) AS v(oid, cid)
                 WHERE o.id = v.oid
                """
            ),
            {"oids": oids, "cids": cids},
        )
        session.execute(
            text(
                """
                UPDATE reduced_object AS r
                   SET hdbscan_cluster = v.cid
                  FROM unnest(:oids ::int[], :cids ::int[]) AS v(oid, cid)
                 WHERE r.object_id = v.oid
                """
            ),
            {"oids": oids, "cids": cids},
        )
        session.commit()
    logger.info(f"Updated {len(cluster_labels)} objects with HDBSCAN cluster labels")


def get_number_of_kmeans_clusters_from_database(dataset_id):
    with next(get_database()) as session:
        kmeans_cluster_count = (
            session.query(func.count(Object.kmeans_cluster.distinct()))
            .filter(Object.dataset_id == dataset_id)
            .scalar()
        )
    return kmeans_cluster_count


def add_topics_to_database(
    topic_text_to_object_identifiers,
    topic_text_to_embedding,
    dataset_id,
    chunk_size=1000,
):
    # duplicate topics not added
    existing_topic_texts = set()
    with next(get_database()) as session:
        existing_topics = (
            session.query(Topic.text)
            .filter(Topic.dataset_id == dataset_id)
            .yield_per(1000)
        )
        for topic in existing_topics:
            existing_topic_texts.add(topic.text)

    topics = []
    count = 0

    for topic_text in tqdm(
        topic_text_to_object_identifiers.keys(), desc="Adding topics to database"
    ):
        if topic_text in existing_topic_texts:
            continue

        if not topic_text:
            logger.warning("Skipping empty topic text")
            continue

        topic = Topic(
            dataset_id=dataset_id,
            text=topic_text,
            embedding=topic_text_to_embedding[topic_text],
            extraction_method="bottom_up",
        )
        topics.append(topic)
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.add_all(topics)
                session.commit()
            topics = []
            count = 0

    if len(topics) > 0:
        with next(get_database()) as session:
            session.add_all(topics)
            session.commit()


def update_topic_embeddings_in_database(
    topic_id_to_embedding,
    chunk_size=1000,
):
    updates = []
    count = 0

    for topic_id, embedding in tqdm(
        topic_id_to_embedding.items(),
        desc="Updating topic embeddings in database",
    ):
        updates.append(
            {
                "id": topic_id,
                "embedding": embedding,
            }
        )
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.execute(update(Topic), updates)
                session.commit()
            updates = []
            count = 0

    if len(updates) > 0:
        with next(get_database()) as session:
            session.execute(update(Topic), updates)
            session.commit()


def clean_up_empty_topics(dataset_id):
    with next(get_database()) as session:
        # find topics with empty text
        empty_topics = (
            session.query(Topic.id)
            .filter(Topic.dataset_id == dataset_id, Topic.text == "")
            .all()
        )
        empty_topic_ids = [topic.id for topic in empty_topics]

        # delete associations for empty topics in topic_association_table
        session.query(topic_association_table).filter(
            topic_association_table.c.topic_id.in_(empty_topic_ids)
        ).delete(synchronize_session=False)

        # delete associations for empty topics in reduced_topic table
        session.query(ReducedTopic).filter(
            ReducedTopic.topic_id.in_(empty_topic_ids)
        ).delete(synchronize_session=False)

        # delete empty topics
        session.query(Topic).filter(Topic.id.in_(empty_topic_ids)).delete(
            synchronize_session=False
        )
        session.commit()


def add_topic_associations_to_database(
    topic_text_to_object_identifiers,
    dataset_id,
    new_files_with_identifiers=None,
    chunk_size=1000,
):
    topic_id_to_object_identifier = {}
    new_topic_texts = set(topic_text_to_object_identifiers.keys())

    with next(get_database()) as session:
        topics = (
            session.query(Topic.id, Topic.text)
            .filter(Topic.dataset_id == dataset_id, Topic.text.in_(new_topic_texts))
            .yield_per(1000)
        )

        for topic_id, topic_text in topics:
            topic_id_to_object_identifier[topic_id] = topic_text_to_object_identifiers[
                topic_text
            ]

    object_identifier_to_object_id = {}
    if new_files_with_identifiers:
        new_object_identifiers = set(
            str(identifier) for identifier in new_files_with_identifiers.values()
        )
    else:
        new_object_identifiers = None

    with next(get_database()) as session:
        objects = (
            session.query(Object.id, Object.identifier)
            .filter(Object.dataset_id == dataset_id)
            .yield_per(1000)
        )
        for object_id, object_identifier in objects:
            if (
                new_object_identifiers is None
                or object_identifier in new_object_identifiers
            ):
                object_identifier_to_object_id[object_identifier] = object_id

    topic_associations = []
    count = 0

    for topic_id, object_identifiers in tqdm(
        topic_id_to_object_identifier.items(),
        desc="Adding topic associations to database",
    ):
        for object_identifier in object_identifiers:
            if object_identifier in object_identifier_to_object_id:
                association = {
                    "object_id": object_identifier_to_object_id[object_identifier],
                    "topic_id": topic_id,
                }
                if association not in topic_associations:  # Check for duplicates
                    topic_associations.append(association)
                    count += 1

                if count >= chunk_size:
                    with next(get_database()) as session:
                        session.execute(
                            insert(topic_association_table).values(topic_associations)
                        )
                        session.commit()
                    topic_associations = []
                    count = 0

    if len(topic_associations) > 0:
        with next(get_database()) as session:
            session.execute(insert(topic_association_table).values(topic_associations))
            session.commit()


def get_topic_text_to_embedding(dataset_id):
    with next(get_database()) as session:
        topics = (
            session.query(Topic.text, Topic.embedding)
            .filter(Topic.dataset_id == dataset_id)
            .all()
        )
        topic_text_to_embedding = {topic.text: topic.embedding for topic in topics}
        session.commit()
    return topic_text_to_embedding


def _parse_embedding(embedding):
    """Parse an embedding that may be a JSON string, list, tuple, or numpy array."""
    if isinstance(embedding, str):
        return np.array(json.loads(embedding), dtype=float)
    if isinstance(embedding, (list, tuple)):
        # Handle SQLAlchemy Row tuples like (embedding_value,)
        if len(embedding) == 1 and isinstance(embedding[0], (str, list)):
            return _parse_embedding(embedding[0])
        return np.array(embedding, dtype=float)
    return np.array(embedding, dtype=float)


def find_most_similar_topic(topics, document_embedding):
    max_similarity = -1
    most_similar_topic = None
    doc_emb = _parse_embedding(document_embedding).reshape(1, -1)
    for topic in topics:
        topic_embedding = _parse_embedding(topic["embedding"]).reshape(1, -1)
        similarity = cosine_similarity(topic_embedding, doc_emb)[0][0]
        if similarity > max_similarity:
            max_similarity = similarity
            most_similar_topic = topic
    return most_similar_topic


def get_topic_embedding_from_db(topic_text, dataset_id):
    with next(get_database()) as session:
        try:
            embedding = (
                session.query(Topic.embedding)
                .filter(Topic.text == topic_text, Topic.dataset_id == dataset_id)
                .one_or_none()
            )
            return embedding
        except NoResultFound:
            logger.debug(f"No embedding found in database for topic: {topic_text}")
            return None


def get_existing_cluster_topics_from_database(dataset_id):
    with next(get_database()) as session:
        top_10_topics = (
            session.query(ReducedObject.cluster_topic)
            .filter(ReducedObject.dataset_id == dataset_id)
            .distinct()
            .all()
        )
        top_10_topics = [topic[0] for topic in top_10_topics]
        top_10_topics_with_embeddings = (
            session.query(Topic.text, Topic.embedding)
            .filter(Topic.dataset_id == dataset_id, Topic.text.in_(top_10_topics))
            .all()
        )
        return [
            {"text": topic.text, "embedding": topic.embedding}
            for topic in top_10_topics_with_embeddings
        ]


def update_cluster_topic_for_reduced_objects(
    dataset_id, cluster_list=None, new_files_with_identifiers=None,
    clustering_method=None,
):
    if cluster_list:
        logger.debug(f"Using provided cluster list: {cluster_list}")
        top_10_topics_with_embeddings = []

        for topic in cluster_list:
            embedding = get_topic_embedding_from_db(topic, dataset_id)
            if embedding is None:
                logger.warning(f"Embedding not found in database for topic: {topic}")
                embedding = get_embedding_response(input=topic, model=get_embedding_model())
                logger.debug(f"Generated embedding for topic '{topic}': shape {np.array(embedding).shape}")
            top_10_topics_with_embeddings.append(
                {"text": topic, "embedding": embedding}
            )
    elif new_files_with_identifiers:
        logger.debug("Using top 10 topics from ReducedObject database")
        top_10_topics_with_embeddings = get_existing_cluster_topics_from_database(
            dataset_id
        )

    else:
        logger.debug("Using top 10 topics from database")
        top_10_topics_with_embeddings = get_top_N_topics_with_embeddings(dataset_id)

    with next(get_database()) as session:
        if new_files_with_identifiers:
            logger.debug("Processing objects for new files only")
            identifiers = [
                str(identifier) for identifier in new_files_with_identifiers.values()
            ]
            objects = (
                session.query(Object)
                .filter(
                    Object.dataset_id == dataset_id, Object.identifier.in_(identifiers)
                )
                .all()
            )
        else:
            objects = (
                session.query(Object).filter(Object.dataset_id == dataset_id).all()
            )
        for obj in objects:
            most_similar_topic = find_most_similar_topic(
                top_10_topics_with_embeddings, obj.embedding
            )
            if most_similar_topic:
                topic_text = most_similar_topic["text"]
                # Determine which column(s) to update based on clustering method
                ro_update = {"cluster_topic": topic_text}
                obj_update = {"cluster_topic": topic_text}
                if clustering_method == "hdbscan":
                    ro_update["hdbscan_cluster_topic"] = topic_text
                elif clustering_method == "kmeans":
                    ro_update["kmeans_cluster_topic"] = topic_text
                else:
                    # Legacy: write to both specific columns when method unknown
                    ro_update["kmeans_cluster_topic"] = topic_text

                # update reduced object table so FE up to date
                session.query(ReducedObject).filter(
                    ReducedObject.object_id == obj.id
                ).update(ro_update)

                # update object table so reduced obj table inherits cluster_topic for new files
                session.query(Object).filter(Object.id == obj.id).update(
                    obj_update
                )
        session.commit()
        logger.info(f"Updated {len(objects)} objects with cluster topics")


def update_cluster_topic_from_membership(dataset_id, topic_data, clustering_method):
    """Write cluster topic columns from the labels' exact cluster membership.

    An object that belongs to cluster X must carry cluster X's label — the
    similarity shortcut in update_cluster_topic_for_reduced_objects can hand
    it a *different* cluster's label (whichever centroid its embedding is
    closest to, drawn from a topic pool that may also contain bottom-up
    topics), which makes the legend disagree with the on-map labels.

    Objects in no member list (HDBSCAN noise) fall back to the most similar
    label of THIS run, so they keep getting a name without reaching into
    other topic generations/methods.

    Args:
        topic_data: {label_text: {member_ids, centroid_embedding, ...}} as
            produced by extract_topics_topdown.
        clustering_method: 'hdbscan' or 'kmeans' — selects the per-method
            ReducedObject column; cluster_topic is always written.
    """
    method_column = {
        "hdbscan": "hdbscan_cluster_topic",
        "kmeans": "kmeans_cluster_topic",
    }.get(clustering_method)

    assigned_ids = set()
    with next(get_database()) as session:
        for label_text, info in topic_data.items():
            member_ids = info.get("member_ids") or []
            if not member_ids:
                continue
            assigned_ids.update(member_ids)

            ro_update = {"cluster_topic": label_text}
            if method_column:
                ro_update[method_column] = label_text

            # Chunked: a top-level cluster of a 100k-row dataset can exceed
            # the driver's bind-parameter ceiling in one IN list.
            for part in _chunks(member_ids, 10000):
                session.query(ReducedObject).filter(
                    ReducedObject.dataset_id == dataset_id,
                    ReducedObject.object_id.in_(part),
                ).update(ro_update, synchronize_session=False)
                session.query(Object).filter(
                    Object.dataset_id == dataset_id,
                    Object.id.in_(part),
                ).update({"cluster_topic": label_text}, synchronize_session=False)
        session.commit()

        # Fallback pass: noise/unclustered objects get the nearest of this
        # run's labels (same behavior class as before, but candidates are
        # never polluted by bottom-up or stale topics).
        candidates = [
            {"text": text, "embedding": info["centroid_embedding"]}
            for text, info in topic_data.items()
            if info.get("centroid_embedding")
        ]
        # Stream (id, embedding) in keyset pages and skip assigned ids in
        # Python: `NOT IN (<every assigned id>)` overflows the driver's
        # bind-parameter cap at ~65k members, and full ORM rows for every
        # noise point was one long statement (see OBJECT_PAGE_SIZE).
        fallback = {}  # label_text -> [object_id, ...]
        if candidates:
            for oid, embedding in _iter_object_pages(
                session, dataset_id, (Object.id, Object.embedding)
            ):
                if oid in assigned_ids or embedding is None:
                    continue
                most_similar = find_most_similar_topic(candidates, embedding)
                if most_similar:
                    fallback.setdefault(most_similar["text"], []).append(oid)
        fallback_count = 0
        for label_text, oids in fallback.items():
            ro_update = {"cluster_topic": label_text}
            if method_column:
                ro_update[method_column] = label_text
            for part in _chunks(oids, 10000):
                session.query(ReducedObject).filter(
                    ReducedObject.object_id.in_(part)
                ).update(ro_update, synchronize_session=False)
                session.query(Object).filter(Object.id.in_(part)).update(
                    {"cluster_topic": label_text}, synchronize_session=False
                )
            fallback_count += len(oids)
        session.commit()

    logger.info(
        f"Cluster topics set from membership for {len(assigned_ids)} objects "
        f"({fallback_count} noise objects via similarity fallback, method={clustering_method})"
    )


def add_reducer_to_database(dataset_id):
    with next(get_database()) as session:
        dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
        reducer = Reducer(
            datasets=[dataset],
        )
        session.add(reducer)
        session.commit()

        return reducer.id


def add_reduced_objects_to_database(
    object_id_to_point, dataset_id, reducer_id, reducer_model, chunk_size=1000
):
    """
    Create ReducedObject entries for visualization.
    
    NEW APPROACH: Each chunk is an independent ReducedObject.
    - Each chunk gets its own ReducedObject with its own (x, y) coordinates
    - Chunks are linked through sisters field (sister_group_id)
    - sister_points is empty (chunks are independent, not grouped)
    - centroid_point stores the centroid's 2D coordinates for document-level representation
    """
    with next(get_database()) as session:
        # Centroid data per sister group. Only the scalar columns for every
        # group; embeddings only for MULTI-chunk groups — a single-chunk
        # document's centroid IS its chunk's embedding, so its centroid
        # point is the chunk's own fitted point (no transform, no load).
        # At 100k single-chunk rows the old full load was ~5 GB of JSON in
        # one statement plus one UMAP transform call per chunk.
        group_sizes = _sister_group_sizes(session, dataset_id)
        centroid_map = {
            gid: {"kmeans_cluster": kmeans_cluster}
            for gid, kmeans_cluster in session.query(
                CentroidEmbedding.sister_group_id, CentroidEmbedding.kmeans_cluster
            ).filter(CentroidEmbedding.dataset_id == dataset_id)
        }
        multi_gids = [
            gid for gid, n in group_sizes.items() if n > 1 and gid in centroid_map
        ]
        centroid_points = {}
        for part in _chunks(multi_gids, OBJECT_PAGE_SIZE):
            rows = session.query(
                CentroidEmbedding.sister_group_id, CentroidEmbedding.embedding
            ).filter(
                CentroidEmbedding.dataset_id == dataset_id,
                CentroidEmbedding.sister_group_id.in_(part),
            ).all()
            gids, vecs = [], []
            for gid, emb in rows:
                vec = _as_vector(emb)
                if vec is not None:
                    gids.append(gid)
                    vecs.append(vec)
            if not vecs:
                continue
            try:
                reduced = reducer_model.transform(np.vstack(vecs))
                for gid, point in zip(gids, reduced):
                    centroid_points[gid] = point.tolist()[:2]
            except Exception as e:
                logger.warning(f"Failed to transform {len(vecs)} centroid embeddings: {e}")

        # Ordered by PK so ReducedObject rows are inserted in a stable
        # sequence across re-uploads (matches get_objects_as_dataframe).
        # Embedding and text are deferred: never read below, and loading
        # them materialises every vector as Python floats (~49 KB/row at
        # 1536 dims — ~5 GB at 100k rows, while the fitted reducer is live).
        _unread = (defer(Object.embedding), defer(Object.text))
        chunk_objects = session.query(Object).options(*_unread).filter(
            Object.dataset_id == dataset_id,
            Object.sisters.isnot(None)
        ).order_by(Object.id).all()

        normal_objects = session.query(Object).options(*_unread).filter(
            Object.dataset_id == dataset_id,
            Object.sisters.is_(None)
        ).order_by(Object.id).all()

    reduced_objects = []
    count = 0

    # Process chunks (one ReducedObject per chunk)
    for chunk_obj in tqdm(chunk_objects, desc="Adding reduced chunks"):
        # Get the reduced point for this chunk from object_id_to_point
        if chunk_obj.id not in object_id_to_point:
            logger.warning(f"Missing reduced point for chunk {chunk_obj.id}")
            continue
        
        point = object_id_to_point[chunk_obj.id]
        sister_group_id = chunk_obj.sisters
        
        # Centroid point for this sister group: the batch-transformed
        # centroid for multi-chunk documents, the chunk's own point for
        # single-chunk ones.
        centroid_point = None
        if sister_group_id in centroid_points:
            centroid_point = centroid_points[sister_group_id]
        elif sister_group_id in centroid_map and group_sizes.get(sister_group_id) == 1:
            centroid_point = list(point[:2])
        
        reduced_object = ReducedObject(
            x=point[0],
            y=point[1],
            title=chunk_obj.title,
            group=chunk_obj.group,
            date=chunk_obj.date,
            reducer_id=reducer_id,
            object_id=chunk_obj.id,  # Link to this specific chunk
            dataset_id=dataset_id,
            cluster_topic=chunk_obj.cluster_topic,
            kmeans_cluster=centroid_map.get(sister_group_id, {}).get("kmeans_cluster") or chunk_obj.kmeans_cluster,
            sisters=sister_group_id,  # Links chunks together
            sister_points=[],  # Empty - chunks are independent
            centroid_point=centroid_point,  # Store centroid's 2D coordinates
        )
        reduced_objects.append(reduced_object)
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.add_all(reduced_objects)
                session.commit()
            reduced_objects = []
            count = 0

    # Process normal objects (without chunks)
    for obj in tqdm(normal_objects, desc="Adding reduced normal objects"):
        # Get the reduced point from object_id_to_point (reducer was trained on these)
        if obj.id not in object_id_to_point:
            logger.warning(f"Missing reduced point for object {obj.id}")
            continue
        
        point = object_id_to_point[obj.id]
        
        reduced_object = ReducedObject(
            x=point[0],
            y=point[1],
            title=obj.title,
            group=obj.group,
            date=obj.date,
            reducer_id=reducer_id,
            object_id=obj.id,
            dataset_id=dataset_id,
            cluster_topic=obj.cluster_topic,
            kmeans_cluster=obj.kmeans_cluster,
            sisters=None,  # No chunks
            sister_points=[],  # No chunks
            centroid_point=None,  # No centroid (not a chunk)
        )
        reduced_objects.append(reduced_object)
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.add_all(reduced_objects)
                session.commit()
            reduced_objects = []
            count = 0

    if len(reduced_objects) > 0:
        with next(get_database()) as session:
            session.add_all(reduced_objects)
            session.commit()


def get_objects_as_dataframe(dataset_id):
    """
    Get objects as dataframe for reducer training.
    Trains on ALL sisters (chunks) - the atomic units.
    Also includes normal objects (documents without chunks).
    Does NOT include centroids in training - centroids are transformed later.

    Large datasets: prefer get_object_embedding_matrix, which never holds
    the vectors as Python lists.
    """
    with next(get_database()) as session:
        # Only the three columns used — full ORM rows would also drag every
        # object's text into memory. Chunks first, then normal objects,
        # each in PK order (deterministic input for UMAP/clustering).
        data = [
            {"id": oid, "embedding": emb, "sister_group_id": sisters}
            for oid, emb, sisters in _object_embedding_rows(session, dataset_id)
        ]

        if not data:
            return pd.DataFrame()

        df = pd.DataFrame(data).set_index("id")
        return df


def _object_embedding_rows(session, dataset_id, batch_size=None):
    """Yield (id, embedding, sisters) — chunks first, then normal objects,
    each in PK order, in keyset pages (see OBJECT_PAGE_SIZE)."""
    for sisters_filter in (Object.sisters.isnot(None), Object.sisters.is_(None)):
        yield from _iter_object_pages(
            session, dataset_id,
            (Object.id, Object.embedding, Object.sisters),
            sisters_filter,
            page_size=batch_size,
        )


def _as_vector(emb):
    """Coerce a stored embedding to a 1-D float32 array, or None if invalid
    (missing, empty, non-numeric — e.g. an error string from a failed call)."""
    if emb is None:
        return None
    if isinstance(emb, str):
        try:
            emb = json.loads(emb)
        except ValueError:
            return None
    if not isinstance(emb, list) or not emb:
        return None
    try:
        vec = np.asarray(emb, dtype=np.float32)
    except (TypeError, ValueError):
        return None
    if vec.ndim != 1:
        return None
    return np.nan_to_num(vec, copy=False)


def get_object_embedding_matrix(dataset_id, batch_size=2000):
    """Stream every object's embedding into one float32 matrix.

    Same row set and order as get_objects_as_dataframe, but at 4 bytes per
    dimension: at 1536 dims that is ~6 KB/row instead of ~49 KB/row of
    Python floats plus a float64 copy — the difference between ~0.7 GB and
    ~7 GB at 100k rows. Rows with an invalid embedding, or one whose length
    differs from the first valid row, are skipped (and counted in a warning).

    Returns (object_ids, sister_group_ids, matrix[n, dim] float32).
    """
    with next(get_database()) as session:
        n = session.query(func.count(Object.id)).filter(
            Object.dataset_id == dataset_id
        ).scalar() or 0
        ids, sisters_out = [], []
        matrix = None
        skipped = 0
        for oid, emb, sisters in _object_embedding_rows(session, dataset_id, batch_size):
            vec = _as_vector(emb)
            if vec is None:
                skipped += 1
                continue
            if matrix is None:
                matrix = np.empty((n, vec.shape[0]), dtype=np.float32)
            if vec.shape[0] != matrix.shape[1] or len(ids) >= n:
                skipped += 1
                continue
            matrix[len(ids)] = vec
            ids.append(oid)
            sisters_out.append(sisters)

    if skipped:
        logger.warning(
            f"Dataset {dataset_id}: skipped {skipped} objects with invalid "
            f"or mismatched embeddings"
        )
    if matrix is None:
        return [], [], np.empty((0, 0), dtype=np.float32)
    return ids, sisters_out, matrix[: len(ids)]


def get_topics_as_dataframe(dataset_id, exclude_top_down=False):
    with next(get_database()) as session:
        # Select only the necessary columns
        objects_query = session.query(Topic.id, Topic.embedding).filter(
            Topic.dataset_id == dataset_id
        )
        if exclude_top_down:
            # Top-down topics are positioned at their members' 2D centroid
            # (rebuild_topdown_reduced_topics), never by UMAP-transforming
            # their label embedding — that transform can land far from the
            # cluster the label names.
            objects_query = objects_query.filter(
                or_(
                    Topic.extraction_method.is_(None),
                    Topic.extraction_method != "top_down",
                )
            )

        # Convert query results directly to DataFrame
        df = pd.DataFrame(objects_query, columns=["id", "embedding"]).set_index("id")

        return df


def fetch_topic_lengths(session, dataset_id):
    topic_lengths = {}

    results = session.execute(
        select(topic_association_table.c.topic_id, func.count())
        .join(Topic, Topic.id == topic_association_table.c.topic_id)
        .where(Topic.dataset_id == dataset_id)
        .group_by(topic_association_table.c.topic_id)
    ).fetchall()

    for topic_id, length in results:
        topic_lengths[topic_id] = length

    return topic_lengths


def fetch_reduced_objects(session, dataset_id, reducer_id):
    reduced_objects = (
        session.query(ReducedObject)
        .filter(
            ReducedObject.dataset_id == dataset_id,
            ReducedObject.reducer_id == reducer_id,
        )
        .all()
    )

    return {
        reduced_object.object_id: reduced_object for reduced_object in reduced_objects
    }


def add_reduced_topics_to_database(
    topic_id_to_point, dataset_id, reducer_id, chunk_size=1000
):
    reduced_objects = []
    with next(get_database()) as session:
        reduced_objects = (
            session.query(ReducedObject)
            .filter(
                ReducedObject.dataset_id == dataset_id,
                ReducedObject.reducer_id == reducer_id,
            )
            .all()
        )
    reduced_object_id_to_reduced_object = {
        reduced_object.object_id: reduced_object for reduced_object in reduced_objects
    }

    topic_id_to_object_ids = {}
    with next(get_database()) as session:
        results = session.execute(
            select(
                topic_association_table.c.topic_id, topic_association_table.c.object_id
            )
            .join(Topic, Topic.id == topic_association_table.c.topic_id)
            .where(Topic.dataset_id == dataset_id)
        ).fetchall()

        for topic_id, object_id in results:
            if topic_id not in topic_id_to_object_ids:
                topic_id_to_object_ids[topic_id] = [object_id]
            else:
                topic_id_to_object_ids[topic_id].append(object_id)

    topics = []
    with next(get_database()) as session:
        topics = session.query(Topic).filter(Topic.dataset_id == dataset_id).all()

        topic_lengths = fetch_topic_lengths(session, dataset_id)
        ranked_topics = sorted(
            topics, key=lambda topic: topic_lengths.get(topic.id, 0), reverse=True
        )

        reduced_topics = []
        count = 0

        ranking = 0
        for topic in tqdm(ranked_topics, desc="Adding reduced topics to database"):
            transform_point = topic_id_to_point.get(topic.id)
            if transform_point is None:
                # No transformed position — top-down topics are excluded from
                # the UMAP-transform path and re-anchored at their members'
                # centroid by rebuild_topdown_reduced_topics instead.
                continue

            start, end = None, None
            member_xs, member_ys = [], []
            object_ids = topic_id_to_object_ids.get(topic.id, [])
            for object_id in object_ids:
                reduced_object = reduced_object_id_to_reduced_object.get(object_id)
                if reduced_object is None:
                    # Member without a row under this reducer (e.g. its
                    # embedding was invalid and got filtered out).
                    continue
                member_xs.append(reduced_object.x)
                member_ys.append(reduced_object.y)
                if reduced_object.date is not None:
                    start = (
                        reduced_object.date
                        if start is None
                        else min(start, reduced_object.date)
                    )
                    end = (
                        reduced_object.date
                        if end is None
                        else max(end, reduced_object.date)
                    )

            # Anchor the label on its members' per-axis median — on the mass
            # of the points it describes, robust to a spread-out membership.
            # UMAP.transform() of the topic-text embedding (an out-of-sample
            # phrase, unlike any document) can land in empty space far from
            # every member; keep it only as a fallback for memberless topics.
            if member_xs:
                x, y = median(member_xs), median(member_ys)
            else:
                x, y = transform_point

            reduced_topic = ReducedTopic(
                x=x,
                y=y,
                text=topic.text,
                ranking=ranking,
                start=start,
                end=end,
                dataset_id=topic.dataset_id,
                topic_id=topic.id,
                reducer_id=reducer_id,
            )
            reduced_topics.append(reduced_topic)
            ranking += 1
            count += 1

            if count >= chunk_size:
                session.add_all(reduced_topics)
                session.commit()
                reduced_topics = []
                count = 0

        if len(reduced_topics) > 0:
            session.add_all(reduced_topics)
            session.commit()


def add_topdown_topics_to_database(topic_data, dataset_id, chunk_size=1000):
    """Create Topic records + ObjectTopicAssociation records from top-down cluster data.

    Args:
        topic_data: {topic_label: {cluster_id, member_ids, centroid_embedding, size}}
        dataset_id: Dataset ID
    """
    topics_to_add = []
    count = 0

    for topic_text, info in topic_data.items():
        if not topic_text:
            continue

        topic = Topic(
            dataset_id=dataset_id,
            text=topic_text,
            embedding=info["centroid_embedding"],
            extraction_method="top_down",
        )
        topics_to_add.append(topic)
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.add_all(topics_to_add)
                session.commit()
            topics_to_add = []
            count = 0

    if topics_to_add:
        with next(get_database()) as session:
            session.add_all(topics_to_add)
            session.commit()

    logger.info(f"Added {len(topic_data)} top-down topics to database")

    # Now create associations: look up the topic IDs we just created.
    # Filter on extraction_method so a same-text bottom-up topic from the
    # same run can never capture the associations of a cluster label.
    with next(get_database()) as session:
        topic_text_to_id = {}
        topics = (
            session.query(Topic.id, Topic.text)
            .filter(
                Topic.dataset_id == dataset_id,
                Topic.text.in_(topic_data.keys()),
                Topic.extraction_method == "top_down",
            )
            .order_by(Topic.id)
            .all()
        )
        for topic_id, text in topics:
            topic_text_to_id[text] = topic_id

    associations = []
    assoc_count = 0

    for topic_text, info in topic_data.items():
        topic_id = topic_text_to_id.get(topic_text)
        if topic_id is None:
            continue
        for member_id in info["member_ids"]:
            associations.append({"object_id": member_id, "topic_id": topic_id})
            assoc_count += 1

            if assoc_count >= chunk_size:
                with next(get_database()) as session:
                    session.execute(insert(topic_association_table).values(associations))
                    session.commit()
                associations = []
                assoc_count = 0

    if associations:
        with next(get_database()) as session:
            session.execute(insert(topic_association_table).values(associations))
            session.commit()

    logger.info(f"Added topic associations for {len(topic_data)} top-down topics")


def add_topdown_reduced_topics_to_database(topic_data, dataset_id, reducer_id, chunk_size=1000):
    """Create ReducedTopic records positioned at cluster centroid 2D coords.

    x, y = mean of cluster members' ReducedObject.x, ReducedObject.y
    ranking = by cluster size (largest cluster = rank 0)
    start/end = min/max dates from cluster member objects

    Args:
        topic_data: {topic_label: {cluster_id, member_ids, centroid_embedding, size}}
        dataset_id: Dataset ID
        reducer_id: Reducer ID for the ReducedTopic records
    """
    # Look up topic IDs (top-down rows only — see add_topdown_topics_to_database)
    with next(get_database()) as session:
        topic_text_to_id = {}
        topics = (
            session.query(Topic.id, Topic.text)
            .filter(
                Topic.dataset_id == dataset_id,
                Topic.text.in_(topic_data.keys()),
                Topic.extraction_method == "top_down",
            )
            .order_by(Topic.id)
            .all()
        )
        for topic_id, text in topics:
            topic_text_to_id[text] = topic_id

    # Sort by cluster size descending for ranking
    sorted_topics = sorted(topic_data.items(), key=lambda x: x[1]["size"], reverse=True)

    reduced_topics = []
    count = 0

    for ranking, (topic_text, info) in enumerate(sorted_topics):
        topic_id = topic_text_to_id.get(topic_text)
        if topic_id is None:
            continue

        member_ids = info["member_ids"]

        # Compute 2D centroid from reduced objects
        with next(get_database()) as session:
            reduced_objs = (
                session.query(ReducedObject.x, ReducedObject.y, ReducedObject.date)
                .filter(
                    ReducedObject.object_id.in_(member_ids),
                    ReducedObject.reducer_id == reducer_id,
                    ReducedObject.dataset_id == dataset_id,
                )
                .all()
            )

        if not reduced_objs:
            logger.warning(f"No reduced objects for topic '{topic_text}', skipping")
            continue

        xs = [ro.x for ro in reduced_objs]
        ys = [ro.y for ro in reduced_objs]
        x = sum(xs) / len(xs)
        y = sum(ys) / len(ys)

        # Compute date range
        dates = [ro.date for ro in reduced_objs if ro.date is not None]
        start = min(dates) if dates else None
        end = max(dates) if dates else None

        reduced_topic = ReducedTopic(
            x=x,
            y=y,
            text=topic_text,
            ranking=ranking,
            start=start,
            end=end,
            dataset_id=dataset_id,
            topic_id=topic_id,
            reducer_id=reducer_id,
        )
        reduced_topics.append(reduced_topic)
        count += 1

        if count >= chunk_size:
            with next(get_database()) as session:
                session.add_all(reduced_topics)
                session.commit()
            reduced_topics = []
            count = 0

    if reduced_topics:
        with next(get_database()) as session:
            session.add_all(reduced_topics)
            session.commit()

    logger.info(f"Added {len(sorted_topics)} top-down reduced topics to database")


def rebuild_topdown_reduced_topics(dataset_id, reducer_id):
    """Re-anchor existing top-down topics in a (re)trained reducer's layout.

    Top-down ReducedTopic rows must sit at the 2D centroid of their member
    objects — never at a UMAP .transform() of the label embedding, which can
    land anywhere relative to the cluster (create_topic_id_to_point therefore
    excludes top-down topics). After a reducer retrain the old rows are gone,
    so this rebuilds them from the topic associations under the new layout.

    No-op when the dataset has no top-down topics (e.g. a full reprocess just
    purged them; step 11 will re-create everything from fresh clusters).
    """
    with next(get_database()) as session:
        rows = (
            session.query(Topic.id, Topic.text, topic_association_table.c.object_id)
            .join(
                topic_association_table,
                topic_association_table.c.topic_id == Topic.id,
            )
            .filter(
                Topic.dataset_id == dataset_id,
                Topic.extraction_method == "top_down",
            )
            .all()
        )

    if not rows:
        return

    members_by_text = {}
    for _topic_id, text, object_id in rows:
        members_by_text.setdefault(text, []).append(object_id)

    topic_data = {
        text: {"member_ids": member_ids, "size": len(member_ids)}
        for text, member_ids in members_by_text.items()
    }
    logger.info(
        f"Re-anchoring {len(topic_data)} top-down topics under reducer {reducer_id}"
    )
    add_topdown_reduced_topics_to_database(topic_data, dataset_id, reducer_id)


def get_primary_reducer_id(dataset_id):
    """Get the primary reducer ID for a dataset."""
    from shared.database import DatasetTable
    dataset_table = DatasetTable()
    with next(get_database()) as session:
        dataset = dataset_table.get_record_by_id(session, dataset_id)
        reducer = dataset_table.get_primary_reducer(session, dataset)
        return reducer.id if reducer else None


def remove_all_objects_from_database(dataset_id):
    with next(get_database()) as session:
        session.query(Object).filter(Object.dataset_id == dataset_id).delete(
            synchronize_session=False
        )
        session.commit()


def remove_all_csv_data_for_dataset(dataset_id):
    """
    Remove rows from legacy/auxiliary csv_data table that reference objects
    in the specified dataset. This protects against FK violations when deleting
    from the primary object table.
    """
    with next(get_database()) as session:
        try:
            # Prefer deleting by object_id subquery to avoid assuming schema
            delete_sql = text(
                """
                DELETE FROM csv_data
                WHERE object_id IN (
                    SELECT id FROM "object" WHERE dataset_id = :dataset_id
                )
                """
            )
            session.execute(delete_sql, {"dataset_id": dataset_id})
            session.commit()
            logger.info(f"Removed csv_data rows for dataset {dataset_id}")
        except Exception as e:
            # If the table doesn't exist or other non-fatal issues, log and continue
            logger.warning(f"Skipping csv_data cleanup for dataset {dataset_id}: {e}")
            session.rollback()


def remove_objects_from_reduced_object_table(object_ids):
    with next(get_database()) as session:
        session.query(ReducedObject).filter(
            ReducedObject.object_id.in_(object_ids)
        ).delete(synchronize_session=False)
        session.commit()


def remove_objects_from_topic_association_table(object_ids):
    with next(get_database()) as session:
        # Find topic IDs associated with the object IDs
        topic_ids_to_check = (
            session.query(topic_association_table.c.topic_id)
            .filter(topic_association_table.c.object_id.in_(object_ids))
            .distinct()
            .all()
        )
        topic_ids_to_check = [topic_id[0] for topic_id in topic_ids_to_check]

        topic_ids_to_remove = []

        # Check if topics are only associated with the given object IDs
        for topic_id in topic_ids_to_check:
            count = (
                session.query(topic_association_table)
                .filter(topic_association_table.c.topic_id == topic_id)
                .count()
            )
            if count == 1:
                topic_ids_to_remove.append(topic_id)

        # Delete associations from the topic_association_table
        session.execute(
            topic_association_table.delete().where(
                topic_association_table.c.object_id.in_(object_ids)
            )
        )
        session.commit()

    return topic_ids_to_remove


def remove_topics_from_topics_table(topic_ids_to_remove):
    with next(get_database()) as session:

        if topic_ids_to_remove:
            session.query(Topic).filter(Topic.id.in_(topic_ids_to_remove)).delete(
                synchronize_session=False
            )
            session.commit()


def remove_associations_from_reduced_topic_table(topic_ids_to_remove):
    with next(get_database()) as session:
        session.query(ReducedTopic).filter(
            ReducedTopic.topic_id.in_(topic_ids_to_remove)
        ).delete(synchronize_session=False)
        session.commit()


def remove_metadata_for_objects(object_ids, dataset_id):
    table_name = f"metadata-table-{dataset_id}"

    with next(get_database()) as session:
        metadata_table = Table(table_name, Base.metadata, autoload_with=session.bind)
        session.query(metadata_table).filter(
            metadata_table.c.object_id.in_(object_ids)
        ).delete(synchronize_session=False)
        session.commit()


def remove_list_of_objects_by_links(links, dataset_id):
    """Remove objects whose `link` matches one of the supplied values exactly.

    Used by URL-sourced (git) datasets where `link` is e.g. a github.com URL
    rather than `file://...`. The legacy `remove_list_of_objects_from_database`
    accepts host paths and prepends `file://` for backward compatibility.
    """
    with next(get_database()) as session:
        for file_link in links:
            object_ids = (
                session.query(Object.id)
                .filter(Object.link == file_link, Object.dataset_id == dataset_id)
                .all()
            )

            if object_ids:
                object_ids = [obj_id[0] for obj_id in object_ids]
                topic_ids_to_remove = remove_objects_from_topic_association_table(
                    object_ids
                )
                remove_objects_from_reduced_object_table(object_ids)
                remove_associations_from_reduced_topic_table(topic_ids_to_remove)
                remove_topics_from_topics_table(topic_ids_to_remove)
                remove_metadata_for_objects(object_ids, dataset_id)

            session.query(Object).filter(
                Object.link == file_link, Object.dataset_id == dataset_id
            ).delete(synchronize_session=False)

        session.commit()


def remove_list_of_objects_from_database(file_paths, dataset_id):
    with next(get_database()) as session:
        for file_path in file_paths:
            file_link = f"file://{file_path}"
            # find the object IDs to be deleted
            object_ids = (
                session.query(Object.id)
                .filter(Object.link == file_link, Object.dataset_id == dataset_id)
                .all()
            )

            if object_ids:
                object_ids = [
                    obj_id[0] for obj_id in object_ids
                ]  # extract IDs from tuples

                # delete associations from the topic_association_table
                topic_ids_to_remove = remove_objects_from_topic_association_table(
                    object_ids
                )
                # delete associations from the reduced_object table
                remove_objects_from_reduced_object_table(object_ids)

                # remove from reduced topics
                remove_associations_from_reduced_topic_table(topic_ids_to_remove)

                ## given the topic ids from remove objects from topic association table
                remove_topics_from_topics_table(topic_ids_to_remove)

                # remove metadata for the object
                remove_metadata_for_objects(object_ids, dataset_id)

            # delete the objects themselves
            session.query(Object).filter(
                Object.link == file_link, Object.dataset_id == dataset_id
            ).delete(synchronize_session=False)

        session.commit()


def remove_all_topics_from_database(dataset_id, new_files=None):
    with next(get_database()) as session:
        reducer_ids = remove_all_reducer_associations_from_database(dataset_id)
        remove_all_reduced_topics_from_database(reducer_ids)

        # delete topics
        session.query(Topic).filter(Topic.dataset_id == dataset_id).delete(
            synchronize_session=False
        )
        session.commit()


def remove_all_topic_associations_from_database(dataset_id):
    with next(get_database()) as session:
        object_ids_query = select(Object.id).filter(Object.dataset_id == dataset_id)
        subquery = object_ids_query.subquery()

        delete_query = topic_association_table.delete().where(
            topic_association_table.c.object_id.in_(select(subquery.c.id))
        )
        session.execute(delete_query)
        session.commit()


def remove_topics_for_full_reprocess(dataset_id):
    """Purge every topic artifact of a dataset ahead of a full (re)process.

    A full run regenerates all topics from scratch, but historically nothing
    deleted the previous generation — so each reprocess (or a switch between
    bottom_up/top_down) stacked another set of Topic/ReducedTopic rows, and
    the reducer step then re-projected the stale ones into the new layout at
    positions unrelated to any cluster. Deletes associations, reduced topics
    and topics only; objects and reducers are managed by their own steps.
    """
    with next(get_database()) as session:
        topic_ids = select(Topic.id).filter(Topic.dataset_id == dataset_id)
        result = session.execute(
            topic_association_table.delete().where(
                topic_association_table.c.topic_id.in_(topic_ids)
            )
        )
        reduced_deleted = (
            session.query(ReducedTopic)
            .filter(ReducedTopic.dataset_id == dataset_id)
            .delete(synchronize_session=False)
        )
        topics_deleted = (
            session.query(Topic)
            .filter(Topic.dataset_id == dataset_id)
            .delete(synchronize_session=False)
        )
        session.commit()
        if topics_deleted or reduced_deleted:
            logger.info(
                f"Full reprocess purge for dataset {dataset_id}: "
                f"{topics_deleted} topics, {reduced_deleted} reduced topics, "
                f"{result.rowcount} associations removed"
            )


def remove_all_reducers_from_database(reducer_ids):
    with next(get_database()) as session:
        session.query(Reducer).filter(Reducer.id.in_(reducer_ids)).delete(
            synchronize_session=False
        )
        session.commit()


def remove_all_reducer_associations_from_database(dataset_id):
    with next(get_database()) as session:
        reducers = (
            session.query(Reducer).filter(Reducer.datasets.any(id=dataset_id)).all()
        )
        reducer_ids = [reducer.id for reducer in reducers]

        session.query(reducer_association_table).filter(
            reducer_association_table.c.reducer_id.in_(reducer_ids)
        ).delete(synchronize_session=False)
        session.commit()

        return reducer_ids


def remove_all_reduced_objects_from_database(dataset_id, reducer_ids):
    with next(get_database()) as session:
        session.query(ReducedObject).filter(
            or_(
                ReducedObject.dataset_id == dataset_id,
                ReducedObject.reducer_id.in_(reducer_ids),
            )
        ).delete(synchronize_session=False)
        session.commit()


def remove_all_reduced_topics_from_database(reducer_ids):
    with next(get_database()) as session:
        session.query(ReducedTopic).filter(
            ReducedTopic.reducer_id.in_(reducer_ids)
        ).delete(synchronize_session=False)
        session.commit()


def remove_metadata_table(dataset_id):
    table_name = f"metadata-table-{dataset_id}"

    # Use the inspector to check if the table exists in the database
    with next(get_database()) as session:
        inspector = inspect(session.bind)
        if table_name in inspector.get_table_names():
            # Drop the table if it exists
            session.execute(text(f'DROP TABLE IF EXISTS "{table_name}"'))
            session.commit()
        else:
            logger.debug(f"No metadata table found for dataset_id {dataset_id}.")


def remove_dataset_from_database(dataset_id):
    with next(get_database()) as session:
        dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
        if dataset is not None:
            session.delete(dataset)
            session.commit()


def purge_dataset_derived_content(dataset_id):
    """Delete every derived row for a dataset while KEEPING the dataset row.

    Used by full (non-incremental) re-runs of table-sourced datasets
    (csv / sheet): unlike folder sources there is no per-file identity to
    diff against, so a re-run must start from a clean slate — without this,
    every STORING_DATA pass inserts a second copy of all objects (observed
    as a doubled map after POST /dataset/{id}/reprocess). Same deletion
    order as remove_entire_dataset_from_database, minus the dataset row
    and the v2 purge. The uploaded converted_data.csv in object storage is
    untouched — it is the source the re-run rebuilds from.
    """
    logger.info(f"Purging derived content for dataset {dataset_id} (full re-run)...")
    remove_metadata_table(dataset_id)
    reducer_ids = remove_all_reducer_associations_from_database(dataset_id)
    remove_all_reduced_objects_from_database(dataset_id, reducer_ids)
    remove_all_reduced_topics_from_database(reducer_ids)
    remove_all_reducers_from_database(reducer_ids)
    remove_all_topic_associations_from_database(dataset_id)
    remove_all_csv_data_for_dataset(dataset_id)
    remove_all_objects_from_database(dataset_id)
    remove_all_topics_from_database(dataset_id)
    remove_all_cluster_labels_from_database(dataset_id)


def remove_entire_dataset_from_database(dataset_id):
    logger.info(f"Removing entire dataset {dataset_id} from database...")
    remove_metadata_table(dataset_id)
    reducer_ids = remove_all_reducer_associations_from_database(dataset_id)
    remove_all_reduced_objects_from_database(dataset_id, reducer_ids)
    remove_all_reduced_topics_from_database(reducer_ids)
    remove_all_reducers_from_database(reducer_ids)
    remove_all_topic_associations_from_database(dataset_id)
    # Remove any legacy/auxiliary csv_data rows before deleting objects to avoid FK violations
    remove_all_csv_data_for_dataset(dataset_id)
    remove_all_objects_from_database(dataset_id)
    remove_all_topics_from_database(dataset_id)
    remove_all_cluster_labels_from_database(dataset_id)
    # v2-engine rows (delete-path parity, Phase 4): the v2 schema has no FK
    # into the legacy dataset table, so nothing cascades on its own.
    from shared.database.v2.purge import purge_v2_dataset

    with next(get_database()) as session:
        purge_v2_dataset(session, dataset_id)
        session.commit()
    remove_dataset_from_database(dataset_id)
    logger.info(f"Dataset {dataset_id} completely removed from database")


# ── Cluster Labels ────────────────────────────────────────────────


def remove_all_cluster_labels_from_database(dataset_id):
    """Remove all cluster labels for a dataset."""
    with next(get_database()) as session:
        count = session.query(ClusterLabel).filter(
            ClusterLabel.dataset_id == dataset_id
        ).delete()
        session.commit()
        if count:
            logger.info(f"Removed {count} cluster labels for dataset {dataset_id}")


def normalize_cluster_id(raw_cid):
    """Map a cluster key (int, or lineage-path string like "1_0_3") to a
    deterministic integer for the ClusterLabel.cluster_id column.

    String keys are reduced with sha256, NOT Python's builtin hash(): str hash
    is salted per process (PYTHONHASHSEED), so the same hierarchy re-labeled in
    a new run would get entirely different cluster_ids, breaking any stored
    reference to them. Kept under 10**9 to fit a signed 32-bit int column.
    """
    try:
        if not isinstance(raw_cid, str):
            return int(raw_cid)
        if raw_cid.isdigit() or (raw_cid.startswith("-") and raw_cid[1:].isdigit()):
            return int(raw_cid)
    except (ValueError, TypeError):
        pass
    digest = hashlib.sha256(str(raw_cid).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % (10**9)


def save_cluster_labels(dataset_id, clustering_method, labels_data, hierarchy_level=0, parent_label_id=None, reducer_id=None):
    """Save cluster labels to the cluster_label table.

    Args:
        dataset_id: Dataset ID
        clustering_method: 'hdbscan' or 'kmeans'
        labels_data: list of dicts with keys: cluster_id, label, member_count, centroid_x, centroid_y, centroid_embedding
            Each dict may also include 'parent_label_id' to override the batch-level parent.
        hierarchy_level: 0 = top level, 1 = sub-level, etc.
        parent_label_id: Default FK to parent cluster_label (for sub-levels). Overridden by per-label parent_label_id.
        reducer_id: Optional reducer scope. None = primary reducer (legacy + default reads),
            otherwise the variant reducer the labels belong to (concept projection variants).

    Returns:
        list of created ClusterLabel IDs
    """
    created_ids = []
    with next(get_database()) as session:
        for ld in labels_data:
            # Per-label parent_label_id overrides batch default
            plid = ld.get("parent_label_id", parent_label_id)
            cid = normalize_cluster_id(ld["cluster_id"])

            # Truncate label to fit VARCHAR(255) column
            raw_label = ld["label"] or "unlabeled cluster"
            if len(raw_label) > 255:
                raw_label = raw_label[:252] + "..."

            cl = ClusterLabel(
                dataset_id=dataset_id,
                clustering_method=clustering_method,
                hierarchy_level=hierarchy_level,
                cluster_id=cid,
                parent_label_id=plid,
                label=raw_label,
                member_count=ld.get("member_count"),
                centroid_x=ld.get("centroid_x"),
                centroid_y=ld.get("centroid_y"),
                centroid_embedding=ld.get("centroid_embedding"),
                member_object_ids=ld.get("member_object_ids"),
                reducer_id=reducer_id,
            )
            session.add(cl)
            session.flush()  # get the ID
            created_ids.append(cl.id)
        session.commit()
    logger.info(
        f"Saved {len(created_ids)} cluster labels for dataset {dataset_id} "
        f"({clustering_method}, level {hierarchy_level})"
    )
    return created_ids


def get_cluster_labels_from_database(dataset_id, clustering_method=None, hierarchy_level=None):
    """Retrieve cluster labels from the database."""
    with next(get_database()) as session:
        query = session.query(ClusterLabel).filter(ClusterLabel.dataset_id == dataset_id)
        if clustering_method:
            query = query.filter(ClusterLabel.clustering_method == clustering_method)
        if hierarchy_level is not None:
            query = query.filter(ClusterLabel.hierarchy_level == hierarchy_level)
        return query.order_by(ClusterLabel.hierarchy_level, ClusterLabel.cluster_id).all()


def get_reduced_object_points(dataset_id, reducer_id=None):
    """Get 2D UMAP coordinates for reduced objects in a dataset.

    A dataset can hold ReducedObject rows for several reducers at once
    (stale primary reducers from before a reprocess, concept-projection
    variants). Without a reducer_id filter the returned dict collapses
    those to an arbitrary row per object — coordinates from a layout the
    map may not be displaying. Pass the primary reducer's id whenever the
    result must line up with what the client renders.

    Args:
        reducer_id: scope to this reducer's rows. None = all rows (legacy).

    Returns:
        dict: {object_id: [x, y]}
    """
    with next(get_database()) as session:
        query = session.query(
            ReducedObject.object_id, ReducedObject.x, ReducedObject.y
        ).filter(ReducedObject.dataset_id == dataset_id)
        if reducer_id is not None:
            query = query.filter(ReducedObject.reducer_id == reducer_id)
        return {row.object_id: [row.x, row.y] for row in query.all()}


def refresh_cluster_label_anchors(dataset_id):
    """Re-anchor primary-scope cluster labels after a reducer retrain.

    ClusterLabel.centroid_x/y live in the layout that existed when the labels
    were extracted. A manual UMAP rerun replaces that layout without
    re-running extraction, which would leave the hierarchy labels (and their
    click-highlight member sets) pointing at coordinates from the old frame.
    Recomputes each label's anchor from its stored member_object_ids against
    the new primary reducer's points. Variant-scoped labels (reducer_id set)
    are aligned separately by the concept-projection pipeline and are left
    alone.
    """
    from utils.label_anchors import compute_label_anchor

    reducer_id = get_primary_reducer_id(dataset_id)
    if reducer_id is None:
        logger.warning(
            f"refresh_cluster_label_anchors: no primary reducer for dataset {dataset_id}"
        )
        return

    id_to_point = get_reduced_object_points(dataset_id, reducer_id=reducer_id)
    if not id_to_point:
        return

    updated = 0
    with next(get_database()) as session:
        labels = (
            session.query(ClusterLabel)
            .filter(
                ClusterLabel.dataset_id == dataset_id,
                ClusterLabel.reducer_id.is_(None),
            )
            .all()
        )
        for label in labels:
            x, y = compute_label_anchor(label.member_object_ids, id_to_point)
            if x is None:
                continue
            label.centroid_x = x
            label.centroid_y = y
            updated += 1
        session.commit()

    if updated:
        logger.info(
            f"Re-anchored {updated} cluster labels for dataset {dataset_id} "
            f"under reducer {reducer_id}"
        )
