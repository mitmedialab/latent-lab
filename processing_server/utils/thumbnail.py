from __future__ import annotations

from sqlalchemy import select
from PIL import Image, ImageDraw, ImageFont
from urllib.parse import urlparse
import os
import json
import mimetypes
import tempfile
import concurrent.futures
from typing import Optional
from sqlalchemy import update
from shared.database import get_database, Object, Dataset
from shared.utils.logging import get_logger
from shared.storage.operations import upload_file, get_file, delete_file, list_files_in_folder
import io
import gc

# PDF page rasterisers. pypdfium2 ships PDFium inside its wheel, so it renders
# wherever the venv runs — the desktop app included, which bundles no poppler.
# pdf2image shells out to poppler's pdftoppm and stays as the fallback where
# that is installed (the Docker images). Neither is required at import time.
try:
    import pypdfium2 as pdfium
except Exception:  # pragma: no cover - optional dependency
    pdfium = None
try:
    from pdf2image import convert_from_path
except Exception:  # pragma: no cover - optional dependency
    convert_from_path = None

logger = get_logger()


def _thumbnail_source(item: dict) -> str:
    """Pick the source to render a thumbnail from.

    Prefer a local, directly-readable file path (`_thumb_path`, set for
    live-URL work-tree files) over the public `link`. Some sources expose
    a `link` that isn't downloadable file bytes — a GitHub `/blob/` page
    or a Google Drive `/view` URL (HTML, and auth-walled) — so rendering
    from those fails. Cloud / CSV / local-folder items have no
    `_thumb_path` and fall back to `link`, exactly as before.
    """
    return item.get("_thumb_path") or item.get("link")


def get_thumbnail_key(dataset_slug: str, filename: str) -> str:
    """Generate storage key for a thumbnail."""
    return f"thumbnails/{dataset_slug}/{filename}"


def get_atlas_key(dataset_slug: str, atlas_index: int) -> str:
    """Generate storage key for an atlas."""
    return f"thumbnails/{dataset_slug}/atlas_{atlas_index}.png"


def get_atlas_metadata_key(dataset_slug: str) -> str:
    """Generate storage key for atlas metadata."""
    return f"thumbnails/{dataset_slug}/atlas_metadata.json"


def get_thumbnails_in_storage(dataset_slug: str) -> list:
    """Get list of thumbnail files from storage for a dataset."""
    folder_prefix = f"thumbnails/{dataset_slug}/"
    files = list_files_in_folder(folder_prefix)
    # Filter for PNG files and exclude atlas files
    thumbnails = [f for f in files if f.endswith('.png') and '/atlas_' not in f]
    return thumbnails


def load_image_from_storage(storage_key: str) -> Image.Image:
    """Load an image from storage into PIL Image."""
    image_data = get_file(storage_key)
    if image_data:
        return Image.open(io.BytesIO(image_data))
    return None


PDF_THUMBNAIL_MAX_PX = 512


def _env_number(name: str, default, cast):
    raw = os.environ.get(name, "").strip()
    try:
        value = cast(raw) if raw else default
    except ValueError:
        value = default
    return value if value > 0 else default


# Remote thumbnail sources (a CSV row's image / link URL; our own bucket is
# never read this way, only by key) go through the SSRF guard in
# ``shared.safe_http`` with these
# bounds; the old unbounded ``requests.get`` would download anything the
# URL named, from anywhere the worker could reach.
THUMBNAIL_FETCH_TIMEOUT = _env_number("THUMBNAIL_FETCH_TIMEOUT", 30.0, float)
THUMBNAIL_FETCH_MAX_BYTES = _env_number("THUMBNAIL_FETCH_MAX_BYTES", 50 * 1024 * 1024, int)

_MAGIC_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
    (b"%PDF", "application/pdf"),
    (b"{\\rtf", "application/rtf"),
)


def _sniff_file_type(path: str) -> Optional[str]:
    """The MIME type a file's leading bytes prove (the raster images PIL
    opens, PDF, RTF), else None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    for magic, mime in _MAGIC_TYPES:
        if head.startswith(magic):
            return mime
    return None


def _file_type_from_file(path: str) -> Optional[str]:
    """What a LOCAL file is, decided from the file itself — its magic
    bytes, else its extension — never from a caller-supplied label: the
    ``group`` column the legacy pipeline hands in is the ingest's MIME
    guess for folder files but user data for a CSV row. None when the
    file is not something a tile can be rendered from."""
    sniffed = _sniff_file_type(path)
    if sniffed:
        return sniffed
    guess = None
    try:
        from shared.utils.file_types import get_mime_for_extension

        guess = get_mime_for_extension(path)
    except Exception:  # the table is optional here
        guess = None
    guess = guess or mimetypes.guess_type(path)[0]
    if guess and (
        guess.startswith(("text/", "image/")) or guess in ("application/pdf", "application/rtf")
    ):
        return guess
    return None


def _default_local_roots() -> list:
    """The roots a local thumbnail source may sit under when the caller
    names none: the folder allowlist and the git / Drive working trees
    (the same set ``shared.live_sources.local_source_file`` accepts)."""
    from shared.live_sources import allowed_folder_roots, repos_root

    return list(allowed_folder_roots()) + [repos_root()]


def _local_thumbnail_roots(dataset) -> list:
    """Where THIS dataset's ``file://`` thumbnail sources may be read from:
    its file-source roots (``shared.live_sources.dataset_local_roots`` —
    empty for a CSV) plus the directory the parser's extracted images are
    written to (``utils/data.py``, ``_thumb_path``)."""
    from shared.live_sources import dataset_local_roots

    roots = dataset_local_roots(dataset)
    roots.append(os.path.realpath(f"tmp/{dataset.slug}_extracted_images"))
    return roots


def _local_ref_refusal(dataset, item: dict) -> Optional[str]:
    """Why a ``file://`` thumbnail source may NOT be opened for ``item``,
    or None when it may. A CSV / sheet row's ``link`` is user data and is
    never read from disk; a ``_thumb_path`` was set by the folder / live
    ingest from a path it walked (or a parser image it saved); a legacy
    live-folder dataset's own file links are its watched files. The
    renderer then additionally holds the path inside the dataset's roots
    (``_local_thumbnail_roots``)."""
    data_type = getattr(dataset, "data_type", None) or ""
    if data_type == "csv":
        return "a CSV row's link is never read from disk"
    if item.get("_thumb_path"):
        return None
    if data_type == "live_folder":
        return None
    return f"a {data_type or 'unknown'} dataset's link is never read from disk"


def render_pdf_page(file_path: str, page_num: int = 1, max_px: int = PDF_THUMBNAIL_MAX_PX):
    """Rasterise one page of a PDF (1-based ``page_num``) as a PIL image whose
    longest side is ``max_px``.

    pypdfium2 first: it carries PDFium in the wheel, so it works wherever the
    processing server's venv does — including the desktop app, which bundles
    no poppler and where every PDF tile used to fail with "Unable to get page
    count. Is poppler installed and in PATH?". pdf2image (poppler) is the
    fallback when pypdfium2 is absent or cannot open the file. Returns None
    when neither could render the page; never raises.
    """
    if pdfium is not None:
        try:
            pdf = pdfium.PdfDocument(file_path)
            try:
                if page_num < 1 or page_num > len(pdf):
                    logger.debug(f"PDF {file_path} has no page {page_num}")
                    return None
                page = pdf[page_num - 1]
                try:
                    width, height = page.get_size()  # PDF points (1/72 in)
                    scale = max_px / max(float(width), float(height), 1.0)
                    bitmap = page.render(scale=max(scale, 0.05))
                    img = bitmap.to_pil().convert("RGB")
                finally:
                    page.close()
            finally:
                pdf.close()
            img.thumbnail((max_px, max_px))
            return img
        except Exception as e:
            logger.warning(f"pypdfium2 could not render page {page_num} of {file_path}: {e}")
    if convert_from_path is not None:
        try:
            pages = convert_from_path(file_path, first_page=page_num, last_page=page_num)
            if pages:
                img = pages[0]
                img.thumbnail((max_px, max_px))
                return img
            logger.debug("No pages returned by convert_from_path.")
        except Exception as e:
            logger.warning(f"pdf2image (poppler) could not render page {page_num} of {file_path}: {e}")
    else:
        logger.debug("pdf2image is not installed; no fallback PDF renderer")
    return None


def calculate_atlas_size(thumbnail_images: list, padding=2):
    """Pick atlas dimensions for a batch.

    Previously this estimated cols/rows from a uniform-tile assumption and
    then took ``min(max_texture_size, cols*max_width)``. That estimate was
    very wrong for batches mixing wide PDF first-page thumbnails (~480×500)
    with tiny extracted-image icons (~30×30) — the first wide-tile row
    locks ``row_height`` at ~500, the next row is 30 px of tiny tiles, the
    one after that holds the spillover, and 90 %+ of the atlas is empty
    vertical space. Worse, atlas_height was being computed against the
    estimate, so partial atlases ended up unnecessarily short.

    Simpler + more robust: always allocate the full max_texture_size square
    and let the shelf packer in generate_texture_atlas_from_images fill it.
    Overflow naturally rolls into the next atlas. The trailing atlas is
    never larger than it needs to be because the last batch just has fewer
    tiles to pack; the WebGL upload cost scales with pixels written, not
    canvas size, since RGBA8 textures of the same dimensions cost the same
    GPU memory regardless of how full they are. With max_texture_size=4096,
    one atlas is ~64 MB GPU memory.
    """
    num_thumbnails = len(thumbnail_images)
    if num_thumbnails == 0:
        return 0, 0

    # 4096 is universally supported on every WebGL2 device. Down from 8192
    # — at 8192 a single atlas was 256 MB GPU memory and 18 of them blew
    # past 4 GB on the 7k-PDF gdrive dataset, causing continuous WebGL
    # texture thrashing in the visualization client.
    max_texture_size = 4096
    return max_texture_size, max_texture_size


def generate_texture_atlas_from_images(
    dataset_slug: str,
    thumbnail_data: list,
    thumbnail_size=(256, 256),
    padding=2,
    max_thumbnails_per_atlas=1024,
):
    # ``thumbnail_size`` here is the per-tile cap in the atlas, NOT the
    # full-resolution thumbnail stored per object. Tiles cap at 256 px so
    # zoom-in onto a single thumbnail still has retina-sharp source data
    # to upscale from — the original 512 px tiles + 8192² atlases blew GPU
    # memory; 128 px was an over-correction (visibly soft when a
    # thumbnail filled the viewport). The real fix was the 4096 atlas
    # bound + shelf-pack geometry; 256 px tiles in 4096² atlases pack
    # 16×16=256 per atlas, so a 4 000-thumbnail dataset is ~16 atlases
    # at ~64 MB GPU each. Per-object thumbnails (used by the selection
    # panel preview) are stored separately at full resolution and not
    # affected.
    """
    Generate texture atlases safely from in-memory thumbnail data.
    Processes images in chunks to avoid memory exhaustion.
    """
    if not thumbnail_data:
        logger.debug(f"No thumbnail data provided for dataset: {dataset_slug}")
        return [], None

    all_metadata = {}
    atlases = []
    atlas_index = 0

    # Use a queue so overflow images carry over to the next atlas
    remaining = list(thumbnail_data)

    while remaining:
        batch = remaining[:max_thumbnails_per_atlas]
        remaining = remaining[max_thumbnails_per_atlas:]
        logger.info(f"Processing atlas batch {atlas_index}: {len(batch)} thumbnails")

        try:
            # Prepare resized images
            batch_images = []
            batch_keys = []

            for img, key_name in batch:
                try:
                    img_copy = img.copy()
                    img_copy.thumbnail(thumbnail_size)
                    batch_images.append(img_copy)
                    batch_keys.append(key_name)
                except Exception as e:
                    logger.warning(f"Skipping image {key_name}: {e}")

            if not batch_images:
                logger.warning(f"No valid images in batch {atlas_index}")
                continue

            # Calculate atlas dimensions
            atlas_width, atlas_height = calculate_atlas_size(batch_images, padding)

            if atlas_width == 0 or atlas_height == 0:
                logger.warning(f"Atlas {atlas_index} has invalid size, skipping.")
                continue

            # Sort by descending height so each row of the shelf-pack has
            # near-uniform tile heights — short tiles no longer leak vertical
            # space alongside a tall tile in the same row. The metadata is
            # keyed by filename so packing order doesn't affect lookup.
            sorted_pairs = sorted(
                zip(batch_images, batch_keys),
                key=lambda p: p[0].size[1],
                reverse=True,
            )

            atlas = Image.new("RGBA", (atlas_width, atlas_height), (0, 0, 0, 0))
            metadata = {}
            x_offset, y_offset = 0, 0
            row_height = 0
            overflow = []  # images that didn't fit

            for i, (img, key_name) in enumerate(sorted_pairs):
                img_width, img_height = img.size

                if x_offset + img_width + padding > atlas_width:
                    x_offset = 0
                    y_offset += row_height + padding
                    row_height = 0

                if y_offset + img_height + padding > atlas_height:
                    # Carry overflow images to next atlas. Use sorted_pairs
                    # for the slice — i indexes into the sorted iteration,
                    # not the original batch_images / batch_keys lists.
                    overflow = list(sorted_pairs[i:])
                    logger.info(
                        f"Atlas {atlas_index} full; {len(overflow)} images overflow to next atlas"
                    )
                    break

                atlas.paste(img, (x_offset, y_offset))
                metadata[key_name] = {
                    "x": x_offset / atlas_width,
                    "y": y_offset / atlas_height,
                    "width": img_width / atlas_width,
                    "height": img_height / atlas_height,
                    "original_width": img_width,
                    "original_height": img_height,
                }

                x_offset += img_width + padding
                row_height = max(row_height, img_height)

            # Prepend overflow to remaining so they're packed in the next atlas
            if overflow:
                remaining = overflow + remaining

            # Upload atlas to storage
            atlas_key = get_atlas_key(dataset_slug, atlas_index)
            with io.BytesIO() as buffer:
                atlas.save(buffer, format="PNG")
                buffer.seek(0)
                success = upload_file(
                    file_content=buffer.read(),
                    destination_file_name=atlas_key,
                    content_type="image/png",
                    metadata={"dataset_slug": dataset_slug, "atlas_index": str(atlas_index)},
                )

            if success:
                atlases.append(atlas_key)
                all_metadata[f"atlas_{atlas_index}"] = metadata
                logger.info(f"Uploaded atlas {atlas_index} ({len(metadata)} images)")
            else:
                logger.error(f"Failed to upload atlas {atlas_index}")

            # Cleanup
            del atlas
            del batch_images
            del batch_keys
            gc.collect()

        except Exception as e:
            logger.error(f"Error processing atlas batch {atlas_index}: {e}")

        atlas_index += 1

    # Add a 1x1 transparent "default" entry for objects without thumbnails.
    # Without this, deck.gl renders the full atlas texture as the icon.
    if all_metadata:
        first_atlas_key = next(iter(all_metadata))
        all_metadata[first_atlas_key]["default"] = {
            "x": 0,
            "y": 0,
            "width": 0.001,
            "height": 0.001,
            "original_width": 1,
            "original_height": 1,
        }

    # Save metadata JSON
    metadata_key = get_atlas_metadata_key(dataset_slug)
    metadata_json = json.dumps(all_metadata, indent=4)
    success = upload_file(
        file_content=metadata_json,
        destination_file_name=metadata_key,
        content_type="application/json",
        metadata={"dataset_slug": dataset_slug},
    )

    if success:
        logger.info(f"Atlas metadata uploaded: {metadata_key}")
        return atlases, metadata_key
    else:
        logger.error(f"Failed to upload atlas metadata: {metadata_key}")
        return atlases, None



def generate_individual_thumbnail_in_memory(
    file_path: str, object_id: int, dataset_slug: str, file_type: str, page_num=1,
    storage_key: str = None, local_roots=None,
):
    """Generate individual thumbnail in memory without uploading to storage yet.

    When ``storage_key`` is provided the source bytes are read directly from
    the configured object store via the authenticated storage client
    (:func:`get_file`). This is the reliable path for storage-backed (folder)
    datasets: it works for private buckets and any ``STORAGE_NAME``, unlike an
    unauthenticated HTTP GET of a hard-coded public URL. If the object is not
    in storage (live-folder ``file://`` items, parser-extracted images on local
    disk, external links) we fall back to rendering from ``file_path``.

    A ``file://`` source is opened only when its real path is inside one of
    ``local_roots`` (the dataset's file-source roots; by default the folder
    allowlist and the working trees, as ``local_source_file`` accepts), and
    its type is read from the file (magic bytes, then extension) — ``file_type``
    is not trusted for a local file. An ``http(s)://`` source goes through the
    SSRF guard with a timeout and a byte cap.
    """
    if not file_path and not storage_key:
        logger.debug(f"No file path provided for object_id: {object_id}")
        return None

    # Track if we need to clean up a temporary file
    temp_file_to_cleanup = None
    # True once file_path names a temp file this function wrote itself.
    own_temp_file = False

    # Prefer an authenticated read from our own object storage. Materialize the
    # bytes to a temp file and route through the local-file branch below.
    if storage_key:
        try:
            data_bytes = get_file(storage_key)
        except Exception as e:
            logger.debug(f"Storage read failed for {storage_key}: {e}")
            data_bytes = None
        if data_bytes:
            suffix = os.path.splitext(storage_key)[1]
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_file:
                tmp_file.write(data_bytes)
                temp_file_to_cleanup = tmp_file.name
            file_path = f"file://{temp_file_to_cleanup}"
            own_temp_file = True
            logger.debug(f"Loaded thumbnail source from storage: {storage_key}")
        else:
            logger.debug(
                f"Object not in storage ({storage_key}); "
                f"falling back to file_path for object_id {object_id}"
            )

    if not file_path:
        logger.debug(f"No thumbnail source resolved for object_id: {object_id}")
        return None

    # Handle different file path types
    if file_path.startswith("file://"):
        # Local file system path
        local_path = file_path[7:]  # Remove 'file://' prefix
        logger.debug(f"Using local file: {local_path}")

        if own_temp_file:
            # Bytes we just materialised from our own object store.
            if not os.path.isfile(local_path):
                return None
            file_type = _sniff_file_type(local_path) or file_type
        else:
            # A path from an item's row: only a file inside the dataset's
            # local roots (the host → container remap of a legacy live
            # folder's link happens inside the check), and only as what the
            # file itself says it is.
            from shared.live_sources import contained_local_file

            roots = list(local_roots) if local_roots is not None else _default_local_roots()
            resolved, reason = contained_local_file(local_path, roots)
            if resolved is None:
                logger.warning(
                    f"Refusing local thumbnail source for object {object_id}: {reason} ({local_path})"
                )
                return None
            derived_type = _file_type_from_file(resolved)
            if derived_type is None:
                logger.debug(f"Local file {resolved} is not a type a tile is rendered from")
                return None
            if isinstance(file_type, str) and file_type and file_type != derived_type:
                logger.debug(
                    f"Thumbnail type for {resolved} read from the file ({derived_type}), "
                    f"not the row ({file_type})"
                )
            local_path, file_type = resolved, derived_type

        file_path = local_path  # Use local path for processing

    elif file_path.startswith(("http://", "https://")):
        # A remote file (public storage URL, a CSV row's link): fetched
        # through the SSRF guard, bounded in time and size.
        logger.debug(f"Downloading remote file: {file_path}")
        try:
            from shared import safe_http

            status, _headers, body = safe_http.safe_get(
                file_path, timeout=THUMBNAIL_FETCH_TIMEOUT, max_bytes=THUMBNAIL_FETCH_MAX_BYTES
            )
            if status != 200:
                raise RuntimeError(f"HTTP {status}")

            # Create temporary file with proper extension
            suffix = os.path.splitext(urlparse(file_path).path)[1]
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_file:
                tmp_file.write(body)
                temp_file_to_cleanup = tmp_file.name  # Track temp file for cleanup
                file_path = tmp_file.name
                logger.debug(f"Downloaded to temp file: {file_path}")
            # What the bytes prove wins over what the row claimed.
            file_type = _sniff_file_type(file_path) or file_type

        except Exception as e:
            logger.error(f"Failed to download remote file: {e}")
            return None
    else:
        logger.warning(f"Unsupported file path format: {file_path}")
        return None

    if not isinstance(file_type, str) or not file_type:
        logger.debug(f"No usable file type for thumbnail source {file_path}")
        return None

    try:
        logger.debug("Generating thumbnail in memory")
        img = None
        
        if file_type.startswith("image/"):
            logger.debug("IMAGE thumbnail generation")
            img = Image.open(file_path)
            img.thumbnail((512, 512))

        elif file_type == "application/pdf":
            logger.debug(f"PDF thumbnail generation (page {page_num})")
            img = render_pdf_page(file_path, page_num)
            if img is None:
                return None

        elif file_type.startswith("text/"):
            logger.debug("TEXT thumbnail generation")
            with open(file_path, "r", encoding='utf-8', errors='ignore') as file:
                text = file.read(700)  # Read first 700 characters
                img = Image.new("RGB", (512, 512), color=(255, 255, 255))
                d = ImageDraw.Draw(img)
                d.text((10, 10), text, fill=(0, 0, 0))

        elif file_type == "application/rtf":
            logger.debug("RTF thumbnail generation")
            try:
                # Convert RTF to plain text using pypandoc (needs the pandoc
                # binary; imported here so a missing one only costs RTF tiles).
                import pypandoc

                text = pypandoc.convert_file(file_path, "plain")[:700]
                img = Image.new("RGB", (512, 512), color=(255, 255, 255))
                d = ImageDraw.Draw(img)
                font = ImageFont.load_default()
                d.text((10, 10), text, font=font, fill=(0, 0, 0))
            except Exception as e:
                logger.error(f"Error processing RTF file: {e}")
                return None

        if img is None:
            logger.debug(f"Unsupported file type for thumbnail: {file_type}")
            return None

        return img

    except Exception as e:
        logger.error(f"Error generating thumbnail for {file_path}: {e}")
        return None
    
    finally:
        # Clean up temporary file if we downloaded one
        if temp_file_to_cleanup and os.path.exists(temp_file_to_cleanup):
            try:
                os.unlink(temp_file_to_cleanup)
                logger.debug(f"Cleaned up temporary file: {temp_file_to_cleanup}")
            except Exception as e:
                logger.warning(f"Failed to clean up temporary file {temp_file_to_cleanup}: {e}")


def upload_thumbnail_to_storage(img: Image.Image, object_id: int, dataset_slug: str, file_type: str):
    """Upload a PIL image as thumbnail to storage."""
    try:
        # Convert PIL image to bytes
        img_buffer = io.BytesIO()
        img.save(img_buffer, format='PNG')
        img_bytes = img_buffer.getvalue()

        # Generate storage key
        thumbnail_key = get_thumbnail_key(dataset_slug, f"{object_id}.png")

        # Upload to storage
        success = upload_file(
            file_content=img_bytes,
            destination_file_name=thumbnail_key,
            content_type="image/png",
            metadata={
                "object_id": str(object_id),
                "dataset_slug": dataset_slug,
                "file_type": file_type
            }
        )

        if success:
            logger.debug(f"Thumbnail uploaded to storage: {thumbnail_key}")
            return thumbnail_key
        else:
            logger.error(f"Failed to upload thumbnail: {thumbnail_key}")
            return None

    except Exception as e:
        logger.error(f"Error uploading thumbnail: {e}")
        return None


def update_database_with_thumbnail(object_id: int, dataset_id: int, thumbnail_key: str):
    """Update database with app server URL for the thumbnail."""
    with next(get_database()) as session:
        try:
            # Get dataset slug for generating app server URL
            dataset = session.execute(
                select(Dataset.slug)
                .where(Dataset.id == dataset_id)
            ).scalar_one_or_none()
            
            if not dataset:
                logger.error(f"Dataset {dataset_id} not found")
                return
            
            # Generate relative app server URL - client will resolve with BASE_URL
            thumbnail_filename = thumbnail_key.split('/')[-1]  # Extract filename from key
            thumbnail_url = f"/dataset/{dataset}/thumbnail/{thumbnail_filename}"
            
            logger.debug(f"Updating object {object_id} with thumbnail URL: {thumbnail_url}")

            session.execute(
                update(Object)
                .where(Object.id == object_id)
                .values(image=thumbnail_url)
            )
            session.commit()
            
            logger.debug(f"Successfully updated object {object_id} with thumbnail URL")

        except Exception as e:
            logger.error(f"Error updating database with thumbnail for object {object_id}: {e}")
            session.rollback()


def delete_atlases_from_storage(dataset_slug: str):
    """Delete atlas files from storage for a dataset."""
    try:
        folder_prefix = f"thumbnails/{dataset_slug}/"
        files = list_files_in_folder(folder_prefix)
        
        # Find and delete atlas files
        atlas_files = [f for f in files if '/atlas_' in f and f.endswith('.png')]
        
        for atlas_file in atlas_files:
            success = delete_file(atlas_file)
            if success:
                logger.debug(f"Deleted atlas from storage: {atlas_file}")
            else:
                logger.error(f"Failed to delete atlas: {atlas_file}")
                
    except Exception as e:
        logger.error(f"Error deleting atlases for dataset {dataset_slug}: {e}")


def delete_atlas_metadata_from_storage(dataset_slug: str):
    """Delete atlas metadata from storage for a dataset."""
    try:
        metadata_key = get_atlas_metadata_key(dataset_slug)
        success = delete_file(metadata_key)
        if success:
            logger.debug(f"Deleted atlas metadata from storage: {metadata_key}")
        else:
            logger.debug(f"Atlas metadata not found or failed to delete: {metadata_key}")
    except Exception as e:
        logger.error(f"Error deleting atlas metadata for dataset {dataset_slug}: {e}")


def delete_thumbnails_for_objects(object_ids, dataset_slug, dataset_id):
    """
    Delete individual thumbnail files for the given object IDs, then rebuild
    the texture atlas from the remaining valid thumbnails.
    """
    logger.info(f"Deleting thumbnails for {len(object_ids)} objects in dataset {dataset_slug}")

    # 1. Delete individual thumbnail files for each deleted object
    for obj_id in object_ids:
        thumb_key = get_thumbnail_key(dataset_slug, f"{obj_id}.png")
        try:
            delete_file(thumb_key)
            logger.debug(f"Deleted thumbnail: {thumb_key}")
        except Exception as e:
            logger.warning(f"Failed to delete thumbnail {thumb_key}: {e}")

    # 2. Delete old atlas files and metadata
    delete_atlases_from_storage(dataset_slug)
    delete_atlas_metadata_from_storage(dataset_slug)

    # 3. Rebuild atlas from remaining valid individual thumbnails
    remaining_keys = get_thumbnails_in_storage(dataset_slug)
    logger.info(f"Rebuilding atlas from {len(remaining_keys)} remaining thumbnails")

    if not remaining_keys:
        logger.info(f"No remaining thumbnails for dataset {dataset_slug}, atlas cleared")
        return

    # Cross-check against current DB objects to filter any other stale thumbnails
    with next(get_database()) as session:
        valid_ids = set(
            row[0] for row in session.execute(
                select(Object.id).where(Object.dataset_id == dataset_id)
            ).fetchall()
        )

    atlas_input = []
    for thumb_key in remaining_keys:
        filename = thumb_key.split("/")[-1]  # e.g. "42.png"
        try:
            obj_id = int(filename.replace(".png", ""))
        except ValueError:
            logger.warning(f"Skipping non-standard thumbnail filename: {filename}")
            continue

        if obj_id not in valid_ids:
            logger.debug(f"Removing stale thumbnail {thumb_key} (object {obj_id} not in DB)")
            try:
                delete_file(thumb_key)
            except Exception:
                pass
            continue

        img = load_image_from_storage(thumb_key)
        if img:
            atlas_input.append((img, filename))
        else:
            logger.warning(f"Failed to load thumbnail from storage: {thumb_key}")

    if atlas_input:
        logger.info(f"Building atlas with {len(atlas_input)} valid thumbnails")
        generate_texture_atlas_from_images(dataset_slug, atlas_input)
    else:
        logger.info(f"No valid thumbnails remaining for dataset {dataset_slug}")


# Default thumbnail functionality removed - frontend handles missing images


def _log_thumbnail_stats(dataset_slug: str, stats: dict) -> None:
    """One line per dataset with the counts, and an ERROR (not a warning
    buried among per-file lines) when supported files produced no tile at
    all — the map then shows no thumbnails in either mode, which reads as a
    viewer bug unless the log says otherwise."""
    logger.info(f"Thumbnail stats for {dataset_slug}: {stats}")
    supported = stats.get("supported_items", 0)
    if supported and not stats.get("thumbnail_success", 0):
        logger.error(
            f"No thumbnail could be rendered for any of the {supported} supported "
            f"file(s) in {dataset_slug} ({stats.get('thumbnail_failed', 0)} failed); "
            "the map will show no tiles. See the per-file errors above (PDF "
            "renderer, unreadable paths)."
        )


def generate_thumbnails_for_dataset(
    raw_data, dataset_slug, dataset_id, new_files_with_identifiers=None
):
    """
    Generate thumbnails for a dataset and store them in cloud storage.
    """    
    if not raw_data:
        logger.warning(f"No raw_data provided for dataset: {dataset_slug}")
        return [], None 
    # Get dataset information to check if it's a CSV with image URLs
    with next(get_database()) as session:
        dataset = session.execute(
            select(Dataset).where(Dataset.id == dataset_id)
        ).scalar_one_or_none()
        
        if not dataset:
            logger.error(f"Dataset {dataset_id} not found")
            return [], None
    
    # Check if this is a CSV dataset that might have image URLs
    if dataset.data_type == "csv":
        logger.info(f"Detected CSV dataset {dataset_slug}, checking for image URL field")
        
        # Try CSV image URL thumbnail generation first
        atlases, metadata_key = generate_thumbnails_from_csv_image_urls(
            raw_data, dataset_slug, dataset_id, dataset
        )
        
        # If we successfully generated thumbnails from URLs, return them
        if atlases and len(atlases) > 0:
            logger.info(f"Successfully generated thumbnails from CSV image URLs for {dataset_slug}")
            return atlases, metadata_key
        else:
            logger.info(f"No image URLs found or processed for CSV dataset {dataset_slug}, falling back to standard thumbnail generation")
    
    # Standard thumbnail generation for file-based datasets or CSV without image URLs
    logger.info(f"Using standard thumbnail generation for dataset {dataset_slug}")
    
    supported_file_types = [
        "image/",
        "application/pdf", 
        "text/",
        "application/rtf",
    ]

    thumbnail_data = []  # List of (image, key_name, object_id, dataset_id, file_type)
    sibling_aliases = []  # List of (sibling_key, primary_key) for chunk siblings

    # Track processing statistics
    stats = {
        "total_items": len(raw_data),
        "no_link": 0,
        "unsupported_type": 0,
        "no_identifier": 0,
        "no_object_id": 0,
        "thumbnail_failed": 0,
        "thumbnail_success": 0,
        "supported_items": 0
    }

    # Phase 1: DB lookups (must be on main thread) — build a work list
    work_items = []  # [(file_path, primary_id, chunk_ids, file_type), ...]

    # Where this dataset's file:// sources may be read from (empty for a CSV).
    local_roots = _local_thumbnail_roots(dataset)
    stats["local_ref_refused"] = 0

    with next(get_database()) as session:
        for i, item in enumerate(raw_data):
            logger.debug(f"Processing item {i+1}/{len(raw_data)}: {item.get('title', 'No title')}")

            file_path = _thumbnail_source(item)
            if not file_path:
                stats["no_link"] += 1
                continue

            if str(file_path).startswith("file://"):
                refusal = _local_ref_refusal(dataset, item)
                if refusal:
                    logger.debug(f"Skipping local thumbnail source for {item.get('title', '?')!r}: {refusal}")
                    stats["local_ref_refused"] += 1
                    continue

            file_type = item.get("group", "")

            # `group` comes from a CSV column, so a blank cell arrives as a
            # pandas NaN (a float), not "". NaN is truthy, so the old
            # `file_type and …` guard let it through and `.startswith` raised
            # AttributeError. Treat any non-string group as "no type" → the
            # item is simply unsupported for thumbnailing and skipped.
            is_supported = isinstance(file_type, str) and any(
                file_type.startswith(supported) for supported in supported_file_types
            )
            if not is_supported:
                stats["unsupported_type"] += 1
                continue

            stats["supported_items"] += 1

            if not file_path or not dataset_id:
                continue

            item_title = item.get("title", "")
            if not item_title:
                stats["no_identifier"] += 1
                continue

            results = session.execute(
                select(Object.id)
                .where(Object.title == item_title)
                .where(Object.dataset_id == dataset_id)
                .order_by(Object.id)
            ).fetchall()
            chunk_ids = [row[0] for row in results] if results else []

            # Storage-backed (folder) files live in object storage at
            # data/<slug>/content/<filename>. Read them through the
            # authenticated storage client rather than an unauthenticated GET
            # of a hard-coded public URL. Live-folder items (file:// in
            # file_path) and other dataset types keep their existing source.
            storage_key = None
            if dataset.data_type == "folder" and not file_path.startswith("file://"):
                storage_key = f"data/{dataset_slug}/content/{item_title}"

            if chunk_ids:
                work_items.append((file_path, storage_key, chunk_ids[0], chunk_ids, file_type))
            else:
                logger.warning(f"No object found for identifier: {item_title} in dataset {dataset_id}")
                stats["no_object_id"] += 1

    # Phase 2: Generate thumbnails in parallel
    THUMB_WORKERS = int(os.environ.get("THUMBNAIL_WORKERS", "4"))
    logger.info(f"Generating {len(work_items)} thumbnails with {THUMB_WORKERS} workers")

    def _gen_thumb(args):
        fp, skey, primary_id, _, ftype = args
        return generate_individual_thumbnail_in_memory(
            fp, primary_id, dataset_slug, ftype, storage_key=skey, local_roots=local_roots
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=THUMB_WORKERS) as executor:
        results_iter = executor.map(_gen_thumb, work_items)

        for (file_path, storage_key, primary_id, chunk_ids, file_type), thumbnail_img in zip(work_items, results_iter):
            if thumbnail_img:
                key_name = f"{primary_id}.png"
                thumbnail_data.append((thumbnail_img, key_name, primary_id, dataset_id, file_type))
                if len(chunk_ids) > 1:
                    for sibling_id in chunk_ids[1:]:
                        sibling_aliases.append((f"{sibling_id}.png", key_name))
                stats["thumbnail_success"] += 1
            else:
                logger.warning(f"Failed to generate thumbnail for {file_path}")
                stats["thumbnail_failed"] += 1

    _log_thumbnail_stats(dataset_slug, stats)

    if len(thumbnail_data) == 0:
        logger.warning(f"No thumbnails generated for dataset {dataset_slug}. Check file types and paths.")
        return [], None

    # Upload individual thumbnails to storage and update database
    successful_uploads = []
    for img, key_name, object_id, db_dataset_id, file_type in thumbnail_data:
        thumbnail_key = upload_thumbnail_to_storage(img, object_id, dataset_slug, file_type)
        if thumbnail_key:
            successful_uploads.append((img, key_name))
            # Update database with accessible thumbnail URL
            # Always overwrite file:// URLs (not browser-accessible) and None values
            try:
                with next(get_database()) as db_session:
                    existing_image = db_session.execute(
                        select(Object.image)
                        .where(Object.id == object_id)
                    ).scalar_one_or_none()

                    if existing_image is None or existing_image.startswith("file://"):
                        update_database_with_thumbnail(object_id, db_dataset_id, thumbnail_key)
            except Exception as e:
                logger.error(f"Error checking/updating database for object {object_id}: {e}")
        else:
            logger.error(f"Failed to upload thumbnail for object_id: {object_id}")

    logger.debug(f"Successfully uploaded {len(successful_uploads)} thumbnails to storage")

    # Clean up existing atlases before rebuilding
    if new_files_with_identifiers:
        logger.debug("New files detected - cleaning up existing atlases")
        delete_atlases_from_storage(dataset_slug)
        delete_atlas_metadata_from_storage(dataset_slug)

    # When adding new files, rebuild atlas from ALL individual thumbnails in storage
    # (not just the newly generated ones) so existing thumbnails are preserved
    if new_files_with_identifiers:
        logger.info("Rebuilding atlas from all individual thumbnails in storage")
        all_thumbnail_keys = get_thumbnails_in_storage(dataset_slug)
        logger.info(f"Found {len(all_thumbnail_keys)} total individual thumbnails in storage")

        # Cross-check against current DB objects to filter stale thumbnails
        with next(get_database()) as session:
            valid_ids = set(
                row[0] for row in session.execute(
                    select(Object.id).where(Object.dataset_id == dataset_id)
                ).fetchall()
            )

        all_uploads = []
        for thumb_key in all_thumbnail_keys:
            # Extract filename (e.g. "42.png") from the storage key
            key_name = thumb_key.split("/")[-1]
            try:
                obj_id = int(key_name.replace(".png", ""))
            except ValueError:
                logger.warning(f"Skipping non-standard thumbnail filename: {key_name}")
                continue

            if obj_id not in valid_ids:
                logger.debug(f"Removing stale thumbnail {thumb_key} (object {obj_id} not in DB)")
                try:
                    delete_file(thumb_key)
                except Exception:
                    pass
                continue

            img = load_image_from_storage(thumb_key)
            if img:
                all_uploads.append((img, key_name))
            else:
                logger.warning(f"Failed to load existing thumbnail from storage: {thumb_key}")

        atlas_input = all_uploads
        logger.info(f"Building atlas with {len(atlas_input)} valid thumbnails (existing + new)")
    else:
        atlas_input = successful_uploads

    # Generate texture atlas
    logger.debug(f"Starting atlas generation for {dataset_slug}")
    atlases, metadata_key = generate_texture_atlas_from_images(dataset_slug, atlas_input)

    # Add sibling aliases to atlas metadata so chunk siblings share the same thumbnail
    if sibling_aliases and metadata_key:
        from shared.storage.operations import get_file as _get_file
        try:
            raw_meta = _get_file(metadata_key)
            if raw_meta:
                import json as _json
                meta = _json.loads(raw_meta)
                for atlas_key, atlas_entries in meta.items():
                    for sibling_key, primary_key in sibling_aliases:
                        if primary_key in atlas_entries:
                            atlas_entries[sibling_key] = atlas_entries[primary_key]
                updated_json = _json.dumps(meta, indent=4)
                upload_file(
                    file_content=updated_json,
                    destination_file_name=metadata_key,
                    content_type="application/json",
                    metadata={"dataset_slug": dataset_slug},
                )
                logger.info(f"Added {len(sibling_aliases)} sibling aliases to atlas metadata")
        except Exception as e:
            logger.error(f"Failed to add sibling aliases to atlas metadata: {e}")

    logger.debug(f"Thumbnail generation complete for {dataset_slug}")
    return atlases, metadata_key

def is_valid_image_url(url: str) -> bool:
    """Check if a URL is potentially a valid image URL."""
    if not url or not isinstance(url, str):
        return False
    
    # Basic URL validation
    if not url.startswith(('http://', 'https://')):
        return False
    
    return True


def download_and_validate_image(url: str, timeout: int = 10, max_bytes: int = None) -> Image.Image:
    """
    Download an image from URL and validate it's a proper image.
    Returns PIL Image object or None if invalid.

    The URL comes from a CSV cell, so it goes through the SSRF guard
    (``shared.safe_http``: public addresses only, pinned connection, every
    redirect re-checked) with a byte cap (``THUMBNAIL_FETCH_MAX_BYTES``).
    """
    try:
        from shared import safe_http

        headers = {
            'User-Agent': 'Mozilla/5.0 (compatible; LatentLab/1.0)'
        }
        try:
            status, resp_headers, body = safe_http.safe_get(
                url, timeout=timeout, max_bytes=max_bytes or THUMBNAIL_FETCH_MAX_BYTES, headers=headers
            )
        except safe_http.SafeHttpError as e:
            logger.debug(f"Refused image URL {url}: {e}")
            return None
        if status != 200:
            logger.debug(f"URL {url} answered HTTP {status}")
            return None

        # Check content type
        content_type = (resp_headers.get('content-type') or '').lower()
        if not content_type.startswith('image/'):
            logger.debug(f"URL {url} returned non-image content-type: {content_type}")
            return None
        
        # Try to open as image
        img_data = io.BytesIO(body)
        img = Image.open(img_data)
        
        # Validate image can be processed
        img.verify()  # This checks if the image is corrupted
        
        # Reopen image for processing (verify() closes the file)
        img_data.seek(0)
        img = Image.open(img_data)
        
        # Convert to RGB if necessary (for consistency)
        if img.mode != 'RGB':
            img = img.convert('RGB')
        
        logger.debug(f"Successfully downloaded and validated image from {url}: {img.size}")
        return img
        
    except Exception as e:
        logger.debug(f"Failed to process image from {url}: {e}")
        return None


def generate_thumbnails_from_csv_image_urls(raw_data, dataset_slug, dataset_id, dataset):
    """
    Generate thumbnails from CSV image URLs when the dataset has an image field.
    The image URLs should be available in the 'image' field of raw_data after field mapping conversion.
    """
    logger.info(f"Generating thumbnails from CSV image URLs for dataset: {dataset_slug}")

    # Check all items for valid URLs and collect them
    valid_items = []
    for i, item in enumerate(raw_data):
        if item.get('image') and is_valid_image_url(item.get('image')):
            valid_items.append((i, item))
    
    if not valid_items:
        logger.warning(f"No valid image URLs found in 'image' field for dataset {dataset_slug}")
        return [], None
        
    logger.info(f"Found {len(valid_items)} valid image URLs in dataset {dataset_slug}")

    # Batch database query to get all object IDs at once
    logger.info("Fetching all object IDs in batch...")
    with next(get_database()) as session:
        objects = session.execute(
            select(Object.id)
            .where(Object.dataset_id == dataset_id)
            .order_by(Object.id)  # Objects inserted in order
        ).fetchall()
        
        object_ids = [obj[0] for obj in objects]
        logger.info(f"Retrieved {len(object_ids)} object IDs from database")

    # Download and process images in parallel
    def download_and_process_image(item_data):
        """Process a single image download and resize."""
        row_index, item = item_data
        
        if row_index >= len(object_ids):
            logger.warning(f"Row index {row_index} exceeds available objects ({len(object_ids)})")
            return None
            
        object_id = object_ids[row_index]
        image_url = item['image']
        
        try:
            logger.debug(f"Downloading image from {image_url} for object_id {object_id}")
            # Download and validate image
            img = download_and_validate_image(image_url)
            if img is None:
                logger.warning(f"Failed to download image from {image_url}")
                return None
            
            # Resize to thumbnail
            img.thumbnail((512, 512))
            key_name = f"{object_id}.png"
            
            logger.debug(f"Successfully processed image for object_id {object_id}")
            return (img, key_name, object_id, dataset_id, "image/url")
            
        except Exception as e:
            logger.error(f"Error processing image {image_url}: {e}")
            return None

    # Download images in parallel (max 10 concurrent downloads)
    logger.info(f"Starting parallel download of {len(valid_items)} images...")
    thumbnail_data = []
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        # Submit all download tasks
        future_to_item = {
            executor.submit(download_and_process_image, item_data): item_data[0] + 1  # +1 for 1-based logging
            for item_data in valid_items
        }
        
        # Collect results as they complete
        completed = 0
        for future in concurrent.futures.as_completed(future_to_item):
            result = future.result()
            completed += 1
            if result is not None:
                thumbnail_data.append(result)
            
            # Log progress every 10 items or at the end
            if completed % 10 == 0 or completed == len(valid_items):
                logger.info(f"Download progress: {completed}/{len(valid_items)} completed, {len(thumbnail_data)} successful")

    if len(thumbnail_data) == 0:
        logger.warning(f"No thumbnails generated from CSV image URLs for dataset {dataset_slug}")
        return [], None

    logger.info(f"Successfully downloaded and processed {len(thumbnail_data)} images")

    # Upload thumbnails to storage in parallel
    def upload_single_thumbnail(thumbnail_item):
        """Upload a single thumbnail to storage."""
        img, key_name, object_id, db_dataset_id, file_type = thumbnail_item
        
        try:
            thumbnail_key = upload_thumbnail_to_storage(img, object_id, dataset_slug, file_type)
            if thumbnail_key:
                # Update database with thumbnail URL (only for items without existing images)
                try:
                    with next(get_database()) as db_session:
                        existing_image = db_session.execute(
                            select(Object.image)
                            .where(Object.id == object_id)
                        ).scalar_one_or_none()

                        if existing_image is None or (existing_image and existing_image.startswith("file://")):
                            update_database_with_thumbnail(object_id, db_dataset_id, thumbnail_key)
                except Exception as e:
                    logger.error(f"Error checking/updating database for object {object_id}: {e}")
                
                return (img, key_name), object_id  # Return data for atlas + object_id for logging
            return None, object_id
            
        except Exception as e:
            logger.error(f"Error uploading thumbnail for object_id {object_id}: {e}")
            return None, object_id

    logger.info(f"Starting parallel upload of {len(thumbnail_data)} thumbnails...")
    successful_uploads = []
    
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        # Submit all upload tasks
        upload_futures = [
            executor.submit(upload_single_thumbnail, thumbnail_item)
            for thumbnail_item in thumbnail_data
        ]
        
        # Collect results as they complete
        completed = 0
        for future in concurrent.futures.as_completed(upload_futures):
            upload_result, object_id = future.result()
            completed += 1
            if upload_result is not None:
                successful_uploads.append(upload_result)
            else:
                logger.error(f"Failed to upload thumbnail for object_id: {object_id}")
            
            # Log progress every 10 items or at the end
            if completed % 10 == 0 or completed == len(thumbnail_data):
                logger.info(f"Upload progress: {completed}/{len(thumbnail_data)} completed, {len(successful_uploads)} successful")

    logger.info(f"Successfully uploaded {len(successful_uploads)} thumbnails to storage")

    # Generate texture atlas from in-memory thumbnails
    logger.info(f"Starting atlas generation from CSV thumbnails for {dataset_slug}")
    atlases, metadata_key = generate_texture_atlas_from_images(dataset_slug, successful_uploads)
    
    logger.info(f"CSV thumbnail generation complete for {dataset_slug}")
    return atlases, metadata_key
