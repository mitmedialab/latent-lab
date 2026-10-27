import asyncio
import gc
import os
import json
import traceback
from shared.database import DatasetTable, STATIC_OBJECT_COLUMNS, get_database, Object
from shared.utils.logging import get_logger
from utils.data import (
    create_converted_data,
    get_data_from_csv,
    get_data_from_folder,
    # tokenize_truncate_text,
    tokenize_divide_text,
    infer_column_types,
    jsonl_to_df,
)
from utils.embeddings import (
    process_embeddings_requests,
    create_object_identifier_to_embedding,
)
from utils.topics import (
    process_topics_requests,
    create_topic_text_to_object_identifiers,
)
from utils.topic_embedding import (
    process_topic_embedding_requests,
    create_topic_text_to_embedding,
)
from utils.database import (
    add_objects_to_database,
    add_topics_to_database,
    add_topic_associations_to_database,
    add_reduced_objects_to_database,
    add_reduced_topics_to_database,
    add_reducer_to_database,
    clean_up_empty_topics,
    get_file_identifier_from_database,
    get_highest_identifier_from_database,
    get_objects_as_dataframe,
    is_file_in_database,
    rebuild_topdown_reduced_topics,
    remove_all_reduced_objects_from_database,
    remove_all_reduced_topics_from_database,
    remove_all_reducer_associations_from_database,
    remove_all_reducers_from_database,
    remove_list_of_objects_from_database,
    update_cluster_topic_for_reduced_objects,
    update_cluster_topic_from_membership,
    update_kmeans_cluster_assignments,
    update_hdbscan_cluster_assignments,
)
from utils.reducer import create_reducer, save_reducer, create_topic_id_to_point, load_reducer, transform_new_objects
from utils.date import create_date_parser
from utils.general import (
    delete_file,
)
from utils.thumbnail import generate_thumbnails_for_dataset, delete_thumbnails_for_objects
from utils.step_progress import threadsafe_reporter

import shutil

# Initialize logger
logger = get_logger()


def _cleanup_extracted_images(slug: str):
    """Remove temp directory of downloaded extracted images."""
    d = f"tmp/{slug}_extracted_images"
    if os.path.isdir(d):
        shutil.rmtree(d, ignore_errors=True)
        logger.info(f"Cleaned up extracted images: {d}")

# Progress tracking constants
PROCESSING_STEPS = {
    # Algorithmic Mirror datasets run two stages BEFORE the pipeline proper
    # (parallel_processor → algorithmic_preprocessing_pipeline): fetching the
    # titles/descriptions the platform exports leave out, then rewriting
    # them into one common form. They report as step 1 with a fractional
    # position (see send_progress_update's `fraction`), so the tile shows
    # what is happening from the first second instead of sitting on
    # "pending" for the — often long — duration of both.
    "ENRICHING": {"step": 1, "total": 12, "message": "Fetching the titles and descriptions the exports leave out"},
    "HARMONIZING": {"step": 1, "total": 12, "message": "Rewriting descriptions into one common form"},
    "INITIALIZING": {"step": 1, "total": 12, "message": "Initializing dataset processing"},
    "DOWNLOADING_DATA": {"step": 2, "total": 12, "message": "Downloading and preparing data"},
    "CREATING_DATE_PARSER": {"step": 3, "total": 12, "message": "Creating date parser"},
    "CONVERTING_DATA": {"step": 4, "total": 12, "message": "Converting data to internal format"},
    "GENERATING_EMBEDDINGS": {"step": 5, "total": 12, "message": "Generating embeddings"},
    "EXTRACTING_TOPICS": {"step": 6, "total": 12, "message": "Extracting topics"},
    "PROCESSING_TOPICS": {"step": 7, "total": 12, "message": "Processing topic embeddings"},
    "STORING_DATA": {"step": 8, "total": 12, "message": "Storing data in database"},
    "GENERATING_THUMBNAILS": {"step": 9, "total": 12, "message": "Generating thumbnails"},
    "CREATING_REDUCER": {"step": 10, "total": 12, "message": "Creating dimensionality reducer"},
    "CLUSTERING": {"step": 11, "total": 12, "message": "Running clustering algorithms"},
    "FINALIZING": {"step": 12, "total": 12, "message": "Finalizing processing"},
}


def progress_percent(step: int, total: int, fraction=None) -> int:
    """Percent complete for a step. With ``fraction`` (0..1) the step is
    reported as partially done — ``step - 1 + fraction`` of ``total`` — so a
    long stage can move the bar while it runs; without it, the historical
    value ``step / total`` (the step counted as done once entered)."""
    if fraction is None:
        return round((step / total) * 100)
    fraction = min(1.0, max(0.0, float(fraction)))
    return round(((step - 1 + fraction) / total) * 100)


async def send_progress_update(dataset_id, step_key, progress_callback=None, additional_info=None, processor=None,
                               fraction=None, message=None):
    """Send progress update via WebSocket callback and store in processor.

    ``fraction`` reports partial progress within the step (see
    progress_percent); ``message`` replaces the step's stock message, for
    stages that can say how far along they are ("312/2000 TikTok videos").

    Doubles as the pipeline's step-boundary deletion guard: it runs right
    before every step, so it is the one reliable point to notice that
    DELETE /dataset/{id} marked the dataset 'deleting' (or already removed
    the row). Cancellation via /stop-watching only lands at an await — a
    long synchronous step blocks the event loop past the endpoint's 5s
    stop-watching timeout, after which the cascade delete proceeds anyway;
    without this check the pipeline would keep writing into (or after) that
    cascade. Raising CancelledError rides the existing clean-cancel path:
    no status write, no error email, task tracking cleaned up in finally.
    """
    try:
        with next(get_database()) as session:
            dataset = DatasetTable().get_record_by_id(session, dataset_id)
        deleted = dataset is None or (dataset.status or "") == "deleting"
    except Exception as e:
        logger.warning(f"Deletion guard check failed for dataset {dataset_id}: {e}")
        deleted = False  # fail open: a transient DB error must not kill the run
    if deleted:
        logger.info(
            f"Dataset {dataset_id} deleted mid-processing — aborting pipeline "
            f"before step '{step_key}'"
        )
        raise asyncio.CancelledError(f"dataset {dataset_id} deleted")

    step_info = PROCESSING_STEPS[step_key]
    progress_data = {
        "type": "dataset_processing_progress",
        "dataset_id": dataset_id,
        "step": step_info["step"],
        "total_steps": step_info["total"],
        "progress": progress_percent(step_info["step"], step_info["total"], fraction),
        "message": message or step_info["message"],
        "additional_info": additional_info or {}
    }

    # Store progress in processor for HTTP API access
    if processor:
        processor.update_dataset_progress(dataset_id, progress_data)

    # Send via WebSocket callback
    if progress_callback:
        try:
            await progress_callback(json.dumps(progress_data))
        except Exception as e:
            logger.error(f"Failed to send progress update: {e}")


def source_link_resolver(dataset):
    """``path -> link`` for a URL-sourced dataset: the adapter's public
    URL (github.com/.../blob/..., a Drive link) with the pipeline's
    ``file://`` fallback — the exact value ``Object.link`` stores, so
    existing-file checks and deletions match by it. None (logged) when the
    adapter cannot be built; None without logging for a dataset that has
    no ``source_type``."""
    if not getattr(dataset, "source_type", None):
        return None
    from shared.live_sources import build_adapter

    try:
        adapter = build_adapter(dataset)
    except Exception as e:
        logger.error(
            f"live_source[{dataset.id}]: failed to resolve adapter "
            f"for link lookup: {e}"
        )
        return None

    def resolve(path: str) -> str:
        try:
            link = adapter.link_for(path)
        except Exception:
            link = None
        return link or f"file://{path}"

    return resolve


async def delete_objects_by_links(dataset, links):
    """Delete the dataset's objects whose ``link`` is in ``links`` (exact
    match), with their derived rows and thumbnails. The deletion leg for
    URL-sourced datasets and the stale leg of a full-state resync."""
    from utils.database import remove_list_of_objects_by_links

    links = list(links)
    if not links:
        return
    object_ids_to_delete = []
    with next(get_database()) as session:
        for link in links:
            rows = session.query(Object.id).filter(
                Object.link == link, Object.dataset_id == dataset.id
            ).all()
            object_ids_to_delete.extend(row[0] for row in rows)
    remove_list_of_objects_by_links(links, dataset.id)
    if object_ids_to_delete:
        logger.info(
            f"Cleaning up thumbnails for {len(object_ids_to_delete)} deleted objects"
        )
        delete_thumbnails_for_objects(object_ids_to_delete, dataset.slug, dataset.id)


async def file_deletion(dataset, deleted_files):
    logger.info(f"Removing {len(deleted_files)} deleted files from database")

    # URL-sourced datasets: ask the adapter to rebuild the `link` value
    # for each deleted item, then delete by exact link match. The
    # adapter is the only thing that knows how a particular source_type
    # serialises its identifiers into URLs (github.com/.../blob/...,
    # file://..., or something else for future adapters).
    if getattr(dataset, "source_type", None):
        resolve_link = source_link_resolver(dataset)
        if resolve_link is None:
            return
        await delete_objects_by_links(
            dataset, [resolve_link(item_id) for item_id in deleted_files]
        )
        return

    # Convert container paths (/app/datasets/...) to host paths (DATASETS_PATH/...)
    # The watcher sees container-mounted paths, but DB stores links with host paths
    datasets_path = os.getenv("DATASETS_PATH", "")
    container_datasets_dir = "/app/datasets"
    host_deleted_files = []
    for fp in deleted_files:
        if datasets_path and fp.startswith(container_datasets_dir):
            host_fp = fp.replace(container_datasets_dir, datasets_path, 1)
            host_deleted_files.append(host_fp)
        else:
            host_deleted_files.append(fp)

    logger.info(f"Converted paths for deletion: {host_deleted_files}")

    # Collect object IDs before DB deletion so we can clean up their thumbnails
    object_ids_to_delete = []
    with next(get_database()) as session:
        for file_path in host_deleted_files:
            file_link = f"file://{file_path}"
            rows = session.query(Object.id).filter(
                Object.link == file_link, Object.dataset_id == dataset.id
            ).all()
            object_ids_to_delete.extend(row[0] for row in rows)

    remove_list_of_objects_from_database(host_deleted_files, dataset.id)

    # Clean up thumbnails and rebuild atlas for remaining objects
    if object_ids_to_delete:
        logger.info(f"Cleaning up thumbnails for {len(object_ids_to_delete)} deleted objects")
        delete_thumbnails_for_objects(object_ids_to_delete, dataset.slug, dataset.id)


def _process_reducer_full_train(dataset_id):
    """Full UMAP train: delete old reducers, fit new model on all objects.

    Cleanup must run on EVERY full train, not only when new files arrive:
    a reprocess that skips it leaves the old reducer in place, the display
    stays pinned to that stale layout (get_primary_reducer) while a second
    set of reduced_object rows accumulates, and later clustering reads a
    mix of both frames — which put top-down topic labels at positions
    unrelated to the rendered clusters. Also removes concept-projection
    variant reducers: they are Procrustes-aligned to the old base layout
    and would be stale against the new one (re-seeding repopulates them).
    """
    reducer_ids = remove_all_reducer_associations_from_database(dataset_id)
    if reducer_ids:
        logger.info(f"Cleaning up {len(reducer_ids)} existing reducer(s) for full retrain...")
        remove_all_reduced_objects_from_database(dataset_id, reducer_ids)
        remove_all_reduced_topics_from_database(reducer_ids)
        remove_all_reducers_from_database(reducer_ids)

    logger.info("Creating dimensionality reducer (full train)...")
    reducer_model, object_id_to_point = create_reducer(dataset_id)

    topic_id_to_point = create_topic_id_to_point(dataset_id, reducer_model)

    reducer_id = add_reducer_to_database(dataset_id)
    save_reducer(reducer_model, reducer_id)

    logger.info("Adding reduced objects to database...")
    add_reduced_objects_to_database(
        object_id_to_point=object_id_to_point,
        dataset_id=dataset_id,
        reducer_id=reducer_id,
        reducer_model=reducer_model,
    )

    if topic_id_to_point:
        logger.info("Adding reduced topics to database...")
        add_reduced_topics_to_database(
            topic_id_to_point=topic_id_to_point,
            dataset_id=dataset_id,
            reducer_id=reducer_id,
        )
    else:
        logger.warning("No reduced topic points to add to database - skipping")

    # Top-down topics (if any survive — e.g. a manual UMAP rerun that skips
    # re-extraction) are re-anchored at their members' centroid in the new
    # layout instead of being UMAP-transformed above.
    rebuild_topdown_reduced_topics(dataset_id, reducer_id)


def _process_reducer_incremental(dataset_id):
    """Incremental UMAP: load existing reducer, .transform() only new objects."""
    dataset_table = DatasetTable()
    with next(get_database()) as session:
        dataset = dataset_table.get_record_by_id(session, dataset_id)
        reducer = dataset_table.get_primary_reducer(session, dataset)

    if not reducer:
        logger.warning("No existing reducer found — falling back to full train")
        _process_reducer_full_train(dataset_id)
        return

    reducer_id = reducer.id
    logger.info(f"Loading existing reducer {reducer_id} for incremental transform...")
    reducer_model = load_reducer(reducer_id)

    if reducer_model is None:
        logger.warning(f"Could not load reducer {reducer_id} from storage — falling back to full train")
        _process_reducer_full_train(dataset_id)
        return

    # Get IDs of objects that already have reduced points under this reducer
    with next(get_database()) as session:
        from shared.database import ReducedObject
        existing_ids = [
            row[0] for row in session.query(ReducedObject.object_id)
            .filter(ReducedObject.reducer_id == reducer_id)
            .all()
        ]

    logger.info(f"Transforming new objects with existing reducer (existing: {len(existing_ids)})...")
    new_object_id_to_point = transform_new_objects(
        reducer_model, dataset_id, existing_object_ids=existing_ids
    )

    if new_object_id_to_point:
        logger.info(f"Adding {len(new_object_id_to_point)} new reduced objects to database...")
        add_reduced_objects_to_database(
            object_id_to_point=new_object_id_to_point,
            dataset_id=dataset_id,
            reducer_id=reducer_id,
            reducer_model=reducer_model,
        )
    else:
        logger.info("No new objects to transform")

    # Re-transform topics (associations may have changed with new objects)
    logger.info("Re-transforming topic positions...")
    # Remove old reduced topics for this reducer and re-add
    remove_all_reduced_topics_from_database([reducer_id])
    topic_id_to_point = create_topic_id_to_point(dataset_id, reducer_model)
    if topic_id_to_point:
        add_reduced_topics_to_database(
            topic_id_to_point=topic_id_to_point,
            dataset_id=dataset_id,
            reducer_id=reducer_id,
        )
    # Top-down topics were removed above too — re-anchor them at their
    # members' centroid (now including any newly transformed objects).
    rebuild_topdown_reduced_topics(dataset_id, reducer_id)


def process_reducer(dataset_id, new_files=False, force_retrain=False):
    if not new_files or force_retrain:
        # Initial processing or explicit full retrain
        _process_reducer_full_train(dataset_id)
        return

    # Incremental update: check dataset settings for preference
    rerun_umap = False
    try:
        dataset_table = DatasetTable()
        with next(get_database()) as session:
            dataset = dataset_table.get_record_by_id(session, dataset_id)
            if dataset and dataset.settings:
                rerun_umap = dataset.settings.get("rerun_umap_on_new_files", False)
    except Exception as e:
        logger.warning(f"Could not read dataset settings: {e}")

    if rerun_umap:
        logger.info("Dataset setting rerun_umap_on_new_files=True — performing full retrain")
        _process_reducer_full_train(dataset_id)
    else:
        logger.info("Using incremental UMAP transform for new files")
        _process_reducer_incremental(dataset_id)


# assigns next identifiers to new files based on the highest identifier in the database
async def create_new_files_with_identifiers(
    dataset_id, new_files, new_files_with_identifiers={}
):
    highest_identifier = int(get_highest_identifier_from_database(dataset_id))
    next_identifier = highest_identifier + 1

    for i, file in enumerate(new_files):
        new_files_with_identifiers[file] = next_identifier + i

    logger.debug(f"Assigned identifiers to {len(new_files)} new files starting from {next_identifier}")
    return new_files_with_identifiers


async def process_queue(session, dataset, new_files=None, progress_callback=None, processor=None,
                        preloaded_rows=None):
    """Process a single dataset through the complete processing pipeline with progress tracking.

    ``preloaded_rows``: the dataset's rows already in memory, used instead of
    reading converted_data.csv back from object storage (the Algorithmic
    Mirror stage passes its enriched rows; see algorithmic_preprocessing_pipeline).
    """

    try:
        dataset_table = DatasetTable()   # ❗ stateless now
        logger.info(f"Starting processing for dataset {dataset.id}: {dataset.name}")
        dataset_id = dataset.id

        # ---------------------------
        # Validate dataset exists
        # ---------------------------
        if not dataset_table.get_record_by_id(session, dataset_id):
            logger.error(f"Dataset with ID {dataset_id} does not exist")
            return

        # Step 1: Initializing
        await send_progress_update(dataset_id, "INITIALIZING", progress_callback, processor=processor)
        logger.info(f"Initializing processing for {dataset.name} ({dataset.slug})")

        # The processing server is a long-running process with its own
        # in-memory system_settings cache (30s TTL in shared.ai_client). A
        # PATCH /system-settings happens in the *app server* process and can
        # only invalidate that process's cache — this process would otherwise
        # keep serving stale deployment-tier defaults until its own TTL
        # lapses. Drop the cache at the start of every run so a reprocess
        # triggered right after a settings change snapshots current defaults.
        try:
            from shared.ai_client.settings import invalidate_cache
            invalidate_cache()
        except Exception as e:
            logger.debug(f"Could not invalidate system settings cache: {e}")

        # IMPORTANT: Set status and commit immediately
        # This prevents the main loop from re-submitting this dataset
        # Use "updating" only for genuine incremental updates (dataset already has data)
        has_existing_data = get_highest_identifier_from_database(dataset_id) > 0
        new_status = "updating" if new_files and has_existing_data else "processing"

        # Snapshot pipeline settings into dataset.settings on first processing
        # so incremental updates use the same configuration.
        if not new_files:
            from shared.ai_client.settings import get_pipeline_settings
            pipeline_snapshot = get_pipeline_settings()
            # Fill in system-tier defaults ONLY for keys the dataset does not
            # already define. Explicit per-dataset settings (e.g.
            # embedding_provider / embedding_model / image_embedding_method)
            # must win on reprocess and never be clobbered by the snapshot.
            # existing dataset.settings wins over the system snapshot; build a
            # fresh dict (rather than mutating dataset.settings in place) so
            # SQLAlchemy reliably flags the JSON column dirty.
            current_ds_settings = {**pipeline_snapshot, **(dataset.settings or {})}
            dataset_table.update_record(session, dataset, status=new_status, settings=current_ds_settings)
        else:
            dataset_table.update_record(session, dataset, status=new_status)
        session.commit()
        logger.info(f"Dataset {dataset_id} status set to '{new_status}' and committed")

        existing_files = []
        new_files_with_identifiers = {}

        # Full CSV re-runs must rebuild from a clean slate: table-sourced
        # datasets have no per-file identity to diff against (unlike the
        # folder path below), so without a purge every STORING_DATA pass
        # inserts a second copy of all objects — observed as a doubled map
        # after POST /dataset/{id}/reprocess. The uploaded
        # converted_data.csv in object storage is the rebuild source and is
        # untouched. No-op on a first run (nothing derived exists yet).
        if dataset.data_type == "csv" and not new_files:
            from utils.database import purge_dataset_derived_content
            purge_dataset_derived_content(dataset.id)

        # ---------------------------
        # Handle new file detection
        # ---------------------------
        if new_files:
            temp_new_files = []
            logger.info(f"Processing {len(new_files)} new files")

            # A URL-sourced object stores the adapter's public URL, not
            # file://<path>; match by what it actually carries, or every
            # resynced / modified file is ingested a second time.
            resolve_link = source_link_resolver(dataset)
            for file in new_files:
                link = resolve_link(file) if resolve_link else None
                if is_file_in_database(file, dataset.id, link=link):
                    identifier = get_file_identifier_from_database(file, dataset.id, link=link)
                    new_files_with_identifiers[file] = identifier
                    existing_files.append(file)
                else:
                    temp_new_files.append(file)

            new_files_with_identifiers = await create_new_files_with_identifiers(
                dataset_id, temp_new_files, new_files_with_identifiers
            )

            if existing_files:
                logger.info(f"Removing {len(existing_files)} existing files to avoid duplicates")
                await file_deletion(dataset, existing_files)

        # Step 2: Downloading data
        is_folder = dataset.data_type in ("folder", "live_folder")
        # Folder ingest reports WITHIN the step (fraction 0 → 1 as parser
        # batches complete), so enter it at fraction 0 to keep the bar
        # monotonic; the other sources keep the historical "step entered"
        # reading.
        await send_progress_update(
            dataset_id, "DOWNLOADING_DATA", progress_callback, processor=processor,
            fraction=0.0 if is_folder else None,
        )
        logger.info("Loading dataset contents...")

        if preloaded_rows is not None:
            raw_data = list(preloaded_rows)
        elif dataset.data_type == "csv":
            raw_data = await asyncio.to_thread(get_data_from_csv, dataset)
        elif is_folder:
            # get_data_from_folder runs in a worker thread for the whole of
            # step 2 — hours for a large corpus behind a serialised parser —
            # and used to report nothing until it returned, so /progress's
            # last_updated froze at the step entry and a hung parser looked
            # exactly like a slow one. It reports per parser batch now,
            # bridged from the worker thread onto this loop.
            report = threadsafe_reporter(
                asyncio.get_running_loop(),
                lambda fraction, message: send_progress_update(
                    dataset_id, "DOWNLOADING_DATA", progress_callback,
                    processor=processor, fraction=fraction, message=message,
                ),
            )
            raw_data = await asyncio.to_thread(
                get_data_from_folder, dataset, new_files, report
            )
        logger.info(f"Loaded {len(raw_data)} items from dataset")

        # Step 3: Creating date parser
        await send_progress_update(dataset_id, "CREATING_DATE_PARSER", progress_callback, processor=processor)
        logger.info("Creating date parser...")
        if dataset.data_type in ("folder", "live_folder"):
            # Folder uploads always have dates from file mtime in ISO format
            # ("%Y-%m-%dT%H:%M:%S") — no LLM needed
            from datetime import datetime as _dt
            def date_parser(date_str):
                if not isinstance(date_str, str) or not date_str.strip():
                    return None
                try:
                    return _dt.fromisoformat(date_str)
                except (ValueError, TypeError):
                    return None
            logger.info("Using direct ISO date parser for folder dataset")
        else:
            try:
                date_parser = create_date_parser(raw_data, 100)
            except Exception as date_err:
                logger.warning(f"Date parser LLM failed, using dateutil fallback: {date_err}")
                from dateutil.parser import parse as _dateutil_parse
                def date_parser(date_str):
                    if not isinstance(date_str, str) or not date_str.strip():
                        return None
                    try:
                        return _dateutil_parse(date_str)
                    except (ValueError, TypeError):
                        return None

        prefix = f"tmp/{dataset.slug}_"
        converted_data_file = prefix + "converted_data.jsonl"
        embedding_requests_file = prefix + "embedding_requests.jsonl"
        embedding_responses_file = prefix + "embedding_responses.jsonl"
        topic_requests_file = prefix + "topic_requests.jsonl"
        topic_responses_file = prefix + "topic_responses.jsonl"
        topic_embedding_requests_file = prefix + "topic_embedding_requests.jsonl"
        topic_embedding_responses_file = prefix + "topic_embedding_responses.jsonl"
        topic_responses_file_2 = prefix + "topic_responses_2.jsonl" if new_files else None

        # ===== IMAGE FILTERING =====
        # Read include_images setting (snapshotted in dataset.settings)
        ds_settings = dataset.settings or {}
        include_images = ds_settings.get("include_images", True)
        if not include_images:
            original_count = len(raw_data)
            raw_data = [
                item for item in raw_data
                if not (item.get("group") and isinstance(item["group"], str) and item["group"].startswith("image"))
            ]
            filtered_count = original_count - len(raw_data)
            if filtered_count > 0:
                logger.info(f"Filtered out {filtered_count} image items (include_images=false)")

        # Step 4: Convert data
        await send_progress_update(dataset_id, "CONVERTING_DATA", progress_callback,
                                   {"items_count": len(raw_data)}, processor=processor)
        logger.info(f"Converting {len(raw_data)} items to internal format...")

        create_converted_data(
            raw_data=raw_data,
            converted_data_file=converted_data_file,
            identifier=lambda item: item,
            text=lambda item: item["text"] if isinstance(item["text"], list) else tokenize_divide_text(item["text"]),
            title=lambda item: item["title"],
            sisters=lambda item: item,
            static_fields=STATIC_OBJECT_COLUMNS,
            date=lambda item: date_parser(item["date"]) if (date_parser and "date" in item and item["date"]) else None,
            link=lambda item: item.get("link"),
            image=lambda item: item.get("image"),
            group=lambda item: item.get("group"),
        )

        column_types = infer_column_types(jsonl_to_df(converted_data_file))

        # ===== CONTEXT-ENRICHED CAPTIONS =====
        context_enriched = ds_settings.get("context_enriched_captions", False)
        image_method = ds_settings.get("image_embedding_method", "caption")
        if include_images and context_enriched and image_method == "caption":
            logger.info("Running context-enriched caption generation for images...")
            from utils.caption_enrichment import enrich_image_captions
            enriched_captions = enrich_image_captions(converted_data_file)
            logger.info(f"Enriched {len(enriched_captions)} image captions")
        else:
            enriched_captions = {}

        # ===== UNIFIED PIPELINE =====
        # Read pipeline settings from dataset.settings (snapshotted above)
        topic_methods = ds_settings.get("topic_methods", ["top_down"])
        clustering_methods = ds_settings.get("clustering_methods", ["hdbscan"])
        # Legacy compat: if old single-value keys exist, use them
        if not isinstance(topic_methods, list):
            topic_methods = [topic_methods]
        if not isinstance(clustering_methods, list):
            clustering_methods = [clustering_methods]

        run_bottom_up = "bottom_up" in topic_methods
        run_top_down = "top_down" in topic_methods

        from utils.clustering import run_all_clustering
        from utils.database import (
            get_primary_reducer_id,
            save_cluster_labels,
            remove_all_cluster_labels_from_database,
        )

        # Pre-flight: the legacy engine embeds with the DEPLOYMENT's
        # provider+model (the per-dataset embedding keys are snapshotted
        # but not read by this engine — the v2 engine honours them). Decide
        # that pair through the resolver every door shares so an
        # incompatible deployment config (a provider pinned in AI Settings
        # while EMBEDDING_MODEL names another provider's model) fails here
        # with an actionable message instead of one 404 per embed request.
        from shared.ai_client.settings import (
            EmbeddingConfigError,
            embedding_pair_problem,
            resolve_embedding_space,
        )
        try:
            _global_provider, _global_model = resolve_embedding_space(
                {}, origin="the deployment settings"
            )
        except EmbeddingConfigError as exc:
            raise RuntimeError(f"embedding configuration: {exc}") from exc
        _ds_provider = (ds_settings.get("embedding_provider") or "").strip().lower()
        _ds_model = (ds_settings.get("embedding_model") or "").strip()
        if (_ds_provider and _ds_provider != _global_provider) or (
            _ds_model and _ds_model != _global_model
        ):
            logger.warning(
                f"Dataset {dataset_id} settings pin embedding "
                f"{_ds_provider or '?'}/{_ds_model or '?'} but the legacy engine "
                f"embeds with the deployment's {_global_provider}/{_global_model}; "
                "create the dataset with settings.engine='v2' to honour a "
                "per-dataset pair"
                + (
                    f" ({embedding_pair_problem(_ds_provider, _ds_model)})"
                    if embedding_pair_problem(_ds_provider, _ds_model)
                    else ""
                )
            )

        # Pre-flight: verify the AI provider is reachable before spending time
        # on embeddings / topics.  This fails fast with a clear error instead of
        # letting hundreds of requests time out individually.
        from shared.ai_client.factory import get_embedding_client, get_chat_client
        for _label, _get_client in [("embedding", get_embedding_client), ("chat", get_chat_client)]:
            _provider = _get_client()
            if hasattr(_provider, 'check_health') and not _provider.check_health():
                _name = getattr(_provider, 'provider_name', 'unknown')
                raise ConnectionError(
                    f"AI provider '{_name}' is not reachable (checked before {_label} step). "
                    f"Please ensure the service is running."
                )

        # Step 5: Generate embeddings (always needed)
        await send_progress_update(dataset_id, "GENERATING_EMBEDDINGS", progress_callback, processor=processor)
        logger.info("Generating embeddings...")

        if run_bottom_up:
            # Bottom-up needs both embeddings and topic extraction. Model
            # swapping only happens when BOTH the embedding model and the chat
            # model live on the same local Ollama server — then run them
            # sequentially. Otherwise (cloud, or a heterogeneous split like
            # Anthropic chat + OpenAI embeddings) run them in parallel for speed.
            from shared.ai_client.settings import get_chat_provider, get_embedding_provider
            _both_ollama = (
                get_embedding_provider() == "ollama" and get_chat_provider() == "ollama"
            )

            async def _run_embeddings():
                await process_embeddings_requests(
                    converted_data_file=converted_data_file,
                    embedding_requests_file=embedding_requests_file,
                    embedding_responses_file=embedding_responses_file,
                    new_files_with_identifiers=new_files_with_identifiers,
                )
                logger.info("Embedding generation complete")

            async def _run_topics():
                await process_topics_requests(
                    converted_data_file=converted_data_file,
                    topic_requests_file=topic_requests_file,
                    topic_responses_file=topic_responses_file_2 or topic_responses_file,
                    item_type=dataset.description,
                    new_files_with_identifiers=new_files_with_identifiers,
                )
                logger.info("Topic extraction complete")

            if _both_ollama:
                # Sequential: embeddings first, then topics — no model swapping
                logger.info("Ollama (chat+embedding) detected: running embeddings then topics sequentially to avoid model swapping")
                await _run_embeddings()
                await _run_topics()
            else:
                await asyncio.gather(_run_embeddings(), _run_topics())
        else:
            # Top-down only: just embeddings
            await process_embeddings_requests(
                converted_data_file=converted_data_file,
                embedding_requests_file=embedding_requests_file,
                embedding_responses_file=embedding_responses_file,
                new_files_with_identifiers=new_files_with_identifiers,
            )

        object_identifier_to_embedding = create_object_identifier_to_embedding(
            embedding_responses_file=embedding_responses_file
        )

        # Step 6: Process bottom-up topic embeddings (if enabled)
        if run_bottom_up:
            await send_progress_update(dataset_id, "PROCESSING_TOPICS", progress_callback, processor=processor)
            logger.info("Processing bottom-up topic embeddings...")

            topic_text_to_object_identifiers = create_topic_text_to_object_identifiers(
                topic_responses_file=topic_responses_file_2 or topic_responses_file,
            )

            await process_topic_embedding_requests(
                topic_text_to_object_identifiers=topic_text_to_object_identifiers,
                topic_embedding_requests_file=topic_embedding_requests_file,
                topic_embedding_responses_file=topic_embedding_responses_file,
            )

            topic_text_to_embedding = create_topic_text_to_embedding(
                topic_embedding_responses_file=topic_embedding_responses_file,
            )

        # Step 7: Store objects in database
        await send_progress_update(dataset_id, "STORING_DATA", progress_callback, processor=processor)
        logger.info("Storing data in database...")

        if not new_files:
            # Full (re)process: every topic is regenerated below, so purge the
            # previous generation first. Without this, reprocessing (or
            # switching between bottom_up/top_down) stacks topic sets and the
            # reducer step re-projects the stale ones into the new layout at
            # positions unrelated to any cluster.
            from utils.database import remove_topics_for_full_reprocess
            remove_topics_for_full_reprocess(dataset_id)

        add_objects_to_database(
            converted_data_file=converted_data_file,
            object_identifier_to_embedding=object_identifier_to_embedding,
            dataset_id=dataset_id,
            column_types=column_types,
            new_files_with_identifiers=new_files_with_identifiers,
        )
        # The vectors now live in the DB; this dict is ~49 KB/object of
        # Python floats (~5 GB at 100k x 1536 dims) and nothing below reads
        # it — holding it through UMAP/clustering is what OOM'd the host.
        del object_identifier_to_embedding
        gc.collect()

        if run_bottom_up:
            add_topics_to_database(
                topic_text_to_object_identifiers=topic_text_to_object_identifiers,
                topic_text_to_embedding=topic_text_to_embedding,
                dataset_id=dataset_id,
            )
            clean_up_empty_topics(dataset_id)
            add_topic_associations_to_database(
                topic_text_to_object_identifiers=topic_text_to_object_identifiers,
                dataset_id=dataset_id,
                new_files_with_identifiers=new_files_with_identifiers,
            )

        # Step 8: Thumbnails (before UMAP so they're ready)
        if dataset.notes != "algorithmic_mirror_dataset":
            await send_progress_update(dataset_id, "GENERATING_THUMBNAILS", progress_callback, processor=processor)
            logger.info("Generating thumbnails...")
            generate_thumbnails_for_dataset(raw_data, dataset.slug, dataset_id, new_files_with_identifiers)

        # Step 9: UMAP dimensionality reduction
        await send_progress_update(dataset_id, "CREATING_REDUCER", progress_callback, processor=processor)
        logger.info("Creating dimensionality reducer...")
        process_reducer(dataset_id, new_files)

        if run_bottom_up:
            # Update cluster_topic for bottom-up topics
            update_cluster_topic_for_reduced_objects(
                dataset_id, new_files_with_identifiers=new_files_with_identifiers,
                clustering_method="kmeans",
            )

        # Step 10: Clustering (on 2D UMAP output)
        await send_progress_update(dataset_id, "CLUSTERING", progress_callback, processor=processor)

        # Decide whether to do incremental cluster assignment or full clustering.
        # Even when new_files is set (e.g. first processing via reconciliation),
        # we must fall through to full clustering if no clusters exist yet.
        ran_incremental_clustering = False
        if new_files:
            from utils.clustering import assign_to_existing_clusters
            from shared.database import get_database, ClusterLabel, Object, ReducedObject

            # Check if existing clusters are available to assign into
            with next(get_database()) as session:
                cluster_labels_db = (
                    session.query(ClusterLabel)
                    .filter(
                        ClusterLabel.dataset_id == dataset_id,
                        ClusterLabel.hierarchy_level == 0,
                    )
                    .all()
                )

                existing_cluster_info = {}
                cluster_id_to_label = {}
                for cl in cluster_labels_db:
                    if cl.centroid_embedding:
                        existing_cluster_info[cl.cluster_id] = {
                            "centroid_embedding": cl.centroid_embedding,
                            "centroid_2d": [cl.centroid_x, cl.centroid_y] if cl.centroid_x is not None else [0, 0],
                            "member_ids": cl.member_object_ids or [],
                            "size": cl.member_count or 0,
                        }
                        cluster_id_to_label[cl.cluster_id] = cl.label

            if existing_cluster_info:
                # Incremental update: assign new objects to existing clusters
                logger.info("Assigning new objects to existing clusters...")

                # Find objects that lack cluster assignments
                with next(get_database()) as session:
                    new_obj_ids = [
                        row[0] for row in session.query(ReducedObject.object_id)
                        .filter(
                            ReducedObject.dataset_id == dataset_id,
                            ReducedObject.hdbscan_cluster.is_(None),
                        )
                        .all()
                    ]

                if new_obj_ids:
                    new_cluster_labels = assign_to_existing_clusters(
                        dataset_id, new_obj_ids, existing_cluster_info
                    )
                    update_hdbscan_cluster_assignments(new_cluster_labels)

                    # Assign hdbscan_cluster_topic based on which cluster they joined
                    with next(get_database()) as session:
                        for obj_id, cluster_id in new_cluster_labels.items():
                            topic_label = cluster_id_to_label.get(cluster_id)
                            if topic_label and cluster_id != -1:
                                # Object has only `cluster_topic`; the
                                # hdbscan/kmeans-specific topic columns live
                                # on ReducedObject (updated just below). Don't
                                # put hdbscan_cluster_topic in the Object
                                # update — it's not a column there and
                                # SQLAlchemy raises "Unconsumed column names".
                                session.query(Object).filter(Object.id == obj_id).update({
                                    "cluster_topic": topic_label,
                                })
                                session.query(ReducedObject).filter(
                                    ReducedObject.object_id == obj_id
                                ).update({
                                    "cluster_topic": topic_label,
                                    "hdbscan_cluster_topic": topic_label,
                                })
                        session.commit()
                    logger.info(f"Assigned {len(new_cluster_labels)} new objects to existing clusters with topic labels")
                else:
                    logger.info("No new objects need cluster assignment")
                ran_incremental_clustering = True
            else:
                logger.info("No existing clusters found — falling through to full clustering for first-time processing")

        if not ran_incremental_clustering:
            # Full processing: run clustering from scratch
            logger.info(f"Running clustering: {clustering_methods}...")

            clustering_results = run_all_clustering(dataset_id, ds_settings)

            # Step 11: Top-down topic extraction from clusters
            if run_top_down:
                await send_progress_update(dataset_id, "EXTRACTING_TOPICS", progress_callback, processor=processor)
                logger.info("Extracting top-down topics from clusters...")

                from utils.topics_topdown import extract_topics_topdown
                from utils.clustering import run_hierarchical_hdbscan
                from utils.database import (
                    add_topdown_topics_to_database,
                    add_topdown_reduced_topics_to_database,
                    get_reduced_object_points,
                )
                from utils.label_anchors import compute_label_anchor

                reducer_id = get_primary_reducer_id(dataset_id)

                # Clear existing cluster labels for this dataset
                remove_all_cluster_labels_from_database(dataset_id)

                topdown_sample_size = ds_settings.get("topdown_sample_size", 10)

                # Label anchors must live in the layout the client renders:
                # the primary reducer's reduced_object rows.
                primary_id_to_point = get_reduced_object_points(
                    dataset_id, reducer_id=reducer_id
                )

                for method_name, (cluster_labels_dict, cluster_info) in clustering_results.items():
                    if not cluster_info:
                        logger.warning(f"No clusters from {method_name} — skipping top-down labels")
                        continue

                    logger.info(f"Extracting top-down topics for {method_name} ({len(cluster_info)} clusters)...")

                    # --- Level 0: Label top-level clusters ---
                    topic_data = await extract_topics_topdown(
                        dataset_id, cluster_info, dataset.description,
                        sample_size=topdown_sample_size,
                    )

                    if topic_data:
                        # Store level-0 cluster labels
                        labels_for_db = []
                        for label_text, td in topic_data.items():
                            cid = td.get("cluster_id", 0)
                            anchor_x, anchor_y = compute_label_anchor(
                                td.get("member_ids"),
                                primary_id_to_point,
                                cluster_info.get(cid, {}).get("centroid_2d"),
                            )
                            labels_for_db.append({
                                "cluster_id": cid,
                                "label": label_text,
                                "member_count": td.get("size", 0),
                                "centroid_x": anchor_x,
                                "centroid_y": anchor_y,
                                "centroid_embedding": cluster_info.get(cid, {}).get("centroid_embedding"),
                                "member_object_ids": td.get("member_ids"),
                            })
                        level0_ids = save_cluster_labels(dataset_id, method_name, labels_for_db, hierarchy_level=0)

                        # Build map: cluster_id → saved label ID for parent references
                        cid_to_label_id = {}
                        for i, ld in enumerate(labels_for_db):
                            if i < len(level0_ids):
                                cid_to_label_id[ld["cluster_id"]] = level0_ids[i]

                        # Store as topics for legacy compat (reduced_topics table)
                        add_topdown_topics_to_database(topic_data, dataset_id)
                        if reducer_id:
                            add_topdown_reduced_topics_to_database(topic_data, dataset_id, reducer_id)

                        # Update cluster topic columns on reduced_objects from
                        # the labels' exact membership — the similarity-based
                        # path could hand an object a different cluster's label
                        # (or a bottom-up topic) and desync the legend from the
                        # on-map labels.
                        update_cluster_topic_from_membership(
                            dataset_id, topic_data, method_name
                        )

                        # --- Hierarchical sub-clustering (HDBSCAN only) ---
                        if method_name == "hdbscan":
                            hierarchy = run_hierarchical_hdbscan(dataset_id, cluster_info, ds_settings)

                            # Accumulate all labels across levels so sub-clusters
                            # avoid semantic duplication with parent/sibling labels
                            all_prior_labels = set(topic_data.keys())

                            # hierarchy[0] is level 0 (already saved above), process deeper levels
                            for level, _, level_cluster_info in hierarchy[1:]:
                                logger.info(f"Labeling hierarchy level {level}: {len(level_cluster_info)} sub-clusters...")

                                sub_topic_data = await extract_topics_topdown(
                                    dataset_id, level_cluster_info, dataset.description,
                                    sample_size=topdown_sample_size,
                                    prior_labels=all_prior_labels,
                                )

                                if sub_topic_data:
                                    sub_labels_for_db = []
                                    for label_text, td in sub_topic_data.items():
                                        sub_data = level_cluster_info.get(td.get("cluster_id"), {})
                                        parent_key = sub_data.get("_parent_key")
                                        # Resolve parent label ID
                                        parent_id = None
                                        if parent_key is not None and parent_key in cid_to_label_id:
                                            parent_id = cid_to_label_id[parent_key]

                                        anchor_x, anchor_y = compute_label_anchor(
                                            td.get("member_ids"),
                                            primary_id_to_point,
                                            sub_data.get("centroid_2d"),
                                        )
                                        # parent_label_id must be per-label: labels at one
                                        # level descend from DIFFERENT parents, and the
                                        # batch-level kwarg would stamp the last loop
                                        # iteration's parent onto every row.
                                        sub_labels_for_db.append({
                                            "cluster_id": td.get("cluster_id", 0),
                                            "label": label_text,
                                            "member_count": td.get("size", 0),
                                            "centroid_x": anchor_x,
                                            "centroid_y": anchor_y,
                                            "centroid_embedding": sub_data.get("centroid_embedding"),
                                            "member_object_ids": td.get("member_ids"),
                                            "parent_label_id": parent_id,
                                        })

                                    sub_level_ids = save_cluster_labels(
                                        dataset_id, method_name, sub_labels_for_db,
                                        hierarchy_level=level,
                                    )

                                    # Update cid_to_label_id for next level
                                    for i, sld in enumerate(sub_labels_for_db):
                                        if i < len(sub_level_ids):
                                            cid_to_label_id[sld["cluster_id"]] = sub_level_ids[i]

                                    # Accumulate sub-level labels for the next level
                                    all_prior_labels.update(sub_topic_data.keys())

                                    logger.info(f"Saved {len(sub_labels_for_db)} labels at hierarchy level {level}")
                    else:
                        logger.warning(f"No topics generated from {method_name} top-down extraction")
            else:
                logger.info("Top-down topic extraction disabled — skipping")

        # Step 12: Finalizing
        await send_progress_update(dataset_id, "FINALIZING", progress_callback, processor=processor)
        logger.info("Finalizing processing...")

        dataset_table.update_record(session, dataset, status="complete")
        session.commit()

        logger.info(f"Finished processing for {dataset.name} ({dataset.slug})")

        # Auto-seed concept projections (latent manipulation), if enabled.
        # Non-blocking from the user's perspective: dataset is already marked
        # "complete" above; failures here are logged but don't fail the run.
        # Only seed on initial processing — skip incremental updates.
        if not new_files:
            try:
                ds_settings_now = dataset.settings or {}
                if ds_settings_now.get("concept_seeding_enabled"):
                    from jobs.concept_seeding import auto_seed_concepts_for_dataset
                    auto_seed_concepts_for_dataset(dataset_id)
            except Exception as seed_err:
                logger.error(f"concept auto-seed failed for dataset {dataset_id}: {seed_err}")

        # Cleanup
        delete_file(converted_data_file)
        delete_file(embedding_responses_file)
        if new_files:
            delete_file(topic_responses_file_2)
        if run_bottom_up:
            delete_file(topic_embedding_responses_file)
        _cleanup_extracted_images(dataset.slug)

    except KeyboardInterrupt:
        logger.warning("Processing interrupted by user - pausing dataset")
        dataset_table.update_record(session, dataset, status="paused")
        session.commit()
        exit()

    except Exception as e:
        logger.error("="*60)
        logger.error(f"ERROR PROCESSING DATASET {dataset.name} ({dataset.slug})")
        logger.error("="*60)
        logger.exception(f"Error details: {str(e)}")
        logger.error("="*60)

        try:
            # For incremental updates (new_files), restore "complete" status so the
            # watcher stays active — the original data is still intact in the DB.
            if new_files:
                logger.info(f"Incremental update failed — restoring status to 'complete' to keep watcher alive")
                dataset_table.update_record(session, dataset, status="complete")
            else:
                dataset_table.update_record(session, dataset, status="error")
            session.commit()
        except Exception as commit_error:
            logger.error(f"Failed to update dataset status: {str(commit_error)}")

        raise
