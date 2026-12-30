#!/usr/bin/env python3
"""Copy or move ONE dataset between two Latent Lab deployments.

Both deployments are described by their ``.env`` files (the same files the
Docker stacks read): the database (local Postgres, Cloud SQL through the
connector, or a ``DATABASE_URL``) and the object store (``gcp``, ``minio`` /
``s3``, or a ``local`` directory for tests). Nothing is re-embedded: every row
the dataset owns is copied verbatim with FRESH ids on the target, and every
place an id or the slug hides is rewritten.

Legacy engine (the 12-step pipeline):

  dataset → reducer (+ reducer_association_table) → object → topic
  → topic_association_table → reduced_object → reduced_topic
  → centroid_embedding → cluster_label → concept_projection
  → concept_projection_variant → metadata-table-{id}

  object.sisters / reduced_object.sisters / centroid_embedding.sister_group_id
  (re-numbered above the target's highest — the centroid table keys on them),
  object.image (``/dataset/{slug}/thumbnail/{object_id}.png``), object.link
  (a folder dataset's ``/dataset/{slug}/files/{name}`` path — ADR-083; a link
  straight into the source bucket, as releases before it wrote, becomes that
  path on the target),
  cluster_label.parent_label_id + member_object_ids, concept
  exemplar_spec.object_ids, reducer.projection_variant_metadata.

v2 engine (``settings.engine == "v2"``, ADR-068…078):

  dataset → reducer (concept variants) → source → embedding_space → item
  → item_version → chunk_set → chunk → metadata_field → chunk_embedding
  → item_embedding → space_alignment → projection → projection_point
  → topic_set → topic_node → topic_member → item_topic_extraction
  → cluster_label → concept_projection (+ variants)

  pgvector columns travel as their text form; projection.aligned_to,
  projection.params.reducer_id / concept_projection_id, topic_node.parent_id,
  projection_point / topic_member unit ids, every ``v2/raw/{id}/`` and
  ``v2/projections/{id}/{pid}/`` reference, and the WIRE ids
  (``item.id + 10^12``) in cluster_label.member_object_ids, concept exemplars
  and thumbnail file names. Jobs and the event feed are execution history
  and are not copied; neither are Generate conversations.

Object storage: ``data/{slug}/`` and ``thumbnails/{slug}/`` are copied under
the target slug, per-object thumbnails renamed to the new ids and
``atlas_metadata.json`` re-keyed (merged, never truncated, when the prefix
is shared); ``v2/raw/{id}/`` and ``v2/projections/{id}/`` move to the new
ids. When both deployments use the SAME bucket and the slug is kept,
``data/{slug}/`` is left as is — both datasets read it.

The copy is stamped in ``dataset.settings.copied_from`` so a re-run is a
no-op for the rows and merely finishes the bucket sync and re-verifies.
Owners are matched by email on the target; a missing owner is created from
the source's user row with its identity fields only (email, username, full
name, image, active flag), the default role and empty settings — no
password hash unless ``--copy-password`` is passed explicitly (the two
deployments are separate accounts systems; a copied hash would let the
source password sign in on the target). Live sources land paused.

Refuses: non-complete datasets (``--allow-incomplete`` overrides) and
differing Alembic heads.

Usage (dry run first — it prints the plan and writes nothing):

    python scripts/transfer_dataset.py \\
        --source-env ops/.env.prod --target-env ops/.env.dev \\
        --dataset 42 --dry-run
    python scripts/transfer_dataset.py ... --dataset 42
    python scripts/transfer_dataset.py ... --dataset 42 --mode move --confirm-move 42

Exit codes: 0 done · 2 refused / not found · 3 verification failed · 1 error.
By default the log names datasets by id only (no slugs, names or emails);
``--log-names`` includes them.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Optional
from urllib.parse import quote

import sqlalchemy as sa

ENGINE_V2 = "v2"
COPIED_FROM_KEY = "copied_from"
WIRE_ID_OFFSET = 10**12  # v2 items on the legacy wire: item.id + 10^12
THUMB_RE = re.compile(r"^/dataset/(?P<slug>[^/]+)/thumbnail/(?P<name>\d+\.png)$")
ATLAS_KEY_RE = re.compile(r"^(?P<id>\d+)\.png$")
# A folder dataset's stored-file link (ADR-083) and the shape releases before
# it wrote: a URL straight into the bucket, any host. Same patterns as
# shared/storage/content_links.py (this script imports nothing from shared).
CONTENT_LINK_RE = re.compile(r"^/dataset/(?P<slug>[^/]+)/files/(?P<name>[^/]+)$")
LEGACY_CONTENT_LINK_RE = re.compile(r"^https?://[^/]+/[^/]+/data/(?P<slug>[^/]+)/content/(?P<name>[^/?#]+)(?:[?#].*)?$")


def reslug_content_link(link: str, src_slug: str, target_slug: str) -> str:
    """``link`` for the copy: a stored-file path or a legacy bucket URL of the
    SOURCE dataset becomes the stored-file path under the target slug (the
    objects are copied under it); any other link is returned unchanged."""
    m = CONTENT_LINK_RE.match(link)
    if m and m.group("slug") == src_slug:
        return f"/dataset/{target_slug}/files/{m.group('name')}"
    m = LEGACY_CONTENT_LINK_RE.match(link)
    if m and m.group("slug") == src_slug:
        from urllib.parse import quote, unquote

        return f"/dataset/{target_slug}/files/{quote(unquote(m.group('name')), safe='')}"
    return link

LEGACY_TABLES = (
    "alembic_version", "users", "dataset", "reducer", "reducer_association_table", "object", "topic",
    "topic_association_table", "reduced_object", "reduced_topic", "centroid_embedding", "cluster_label",
    "concept_projection", "concept_projection_variant",
)
V2_TABLES = (
    "source", "embedding_space", "item", "item_version", "chunk_set", "chunk", "metadata_field",
    "chunk_embedding", "item_embedding", "space_alignment", "projection", "projection_point",
    "topic_set", "topic_node", "topic_member", "item_topic_extraction",
    "job", "dataset_event", "dataset_event_seq",
)
# Every fixed-name table the transfer reads or writes (reflected in one pass);
# the per-dataset ``metadata-table-{id}`` tables are reflected on demand.
KNOWN_TABLES = LEGACY_TABLES + V2_TABLES


class PgVectorText(sa.types.UserDefinedType):
    """pgvector's ``vector`` as the text pg8000 already gives us: ``[1.0,2.0]``
    in, the same string out. Registered for reflection so a copy never has
    to parse an embedding."""

    cache_ok = True

    def get_col_spec(self, **kw) -> str:
        return "vector"


try:  # register once, only when the PostgreSQL dialect is importable
    from sqlalchemy.dialects.postgresql.base import ischema_names as _pg_ischema_names

    _pg_ischema_names.setdefault("vector", PgVectorText)
except Exception:  # pragma: no cover
    pass


# --------------------------------------------------------------------------
# env + logging
# --------------------------------------------------------------------------


def load_env(path: str) -> dict[str, str]:
    env: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):]
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            env[key.strip()] = value
    return env


class Log:
    def __init__(self, names: bool = False, out=None):
        self.names = names
        self.out = out or sys.stdout
        self.t0 = time.time()

    def __call__(self, msg: str) -> None:
        print(f"[{time.time() - self.t0:7.1f}s] {msg}", file=self.out, flush=True)

    def name(self, value: Optional[str]) -> str:
        """A slug / name / email, redacted unless --log-names."""
        if value is None:
            return "<none>"
        return value if self.names else "<redacted>"


# --------------------------------------------------------------------------
# object storage
# --------------------------------------------------------------------------


class Bucket:
    name: str
    public_base: str  # ends with '/'; the URL base of the bucket's objects — what
    # object.link of a folder dataset began with before ADR-083 (legacy rows)

    def list(self, prefix: str) -> Iterator[tuple[str, int]]:
        raise NotImplementedError

    def get(self, key: str) -> Optional[bytes]:
        raise NotImplementedError

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        raise NotImplementedError

    def delete(self, key: str) -> None:
        raise NotImplementedError

    def copy_to(self, key: str, dest: "Bucket", dest_key: str) -> None:
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        dest.put(dest_key, data, guess_content_type(key))

    def same_store(self, other: "Bucket") -> bool:
        return type(self) is type(other) and self.name == other.name and self.public_base == other.public_base


def guess_content_type(key: str) -> str:
    lower = key.lower()
    for ext, ct in ((".png", "image/png"), (".json", "application/json"), (".csv", "text/csv"),
                    (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".pdf", "application/pdf"),
                    (".txt", "text/plain"), (".md", "text/plain"), (".pkl", "application/octet-stream")):
        if lower.endswith(ext):
            return ct
    return "application/octet-stream"


class LocalBucket(Bucket):
    """A directory on disk (tests and dry runs against a local tree)."""

    def __init__(self, root: str, name: str, public_base: Optional[str] = None):
        self.root = os.path.abspath(root)
        self.name = name
        self.public_base = public_base or f"file://{self.root}/"
        os.makedirs(self.root, exist_ok=True)

    def _path(self, key: str) -> str:
        return os.path.join(self.root, key)

    def list(self, prefix: str) -> Iterator[tuple[str, int]]:
        base = self._path(prefix)
        if os.path.isfile(base):
            yield prefix, os.path.getsize(base)
            return
        if not os.path.isdir(base):
            return
        for dirpath, _dirs, files in os.walk(base):
            for f in sorted(files):
                full = os.path.join(dirpath, f)
                yield os.path.relpath(full, self.root).replace(os.sep, "/"), os.path.getsize(full)

    def get(self, key: str) -> Optional[bytes]:
        p = self._path(key)
        if not os.path.isfile(p):
            return None
        with open(p, "rb") as fh:
            return fh.read()

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        p = self._path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)

    def delete(self, key: str) -> None:
        p = self._path(key)
        if os.path.isfile(p):
            os.remove(p)


class GcsBucket(Bucket):
    def __init__(self, client: Any, name: str):
        self.client = client
        self.name = name
        self.bucket = client.bucket(name)
        self.public_base = f"https://storage.googleapis.com/{name}/"

    def list(self, prefix: str) -> Iterator[tuple[str, int]]:
        for blob in self.client.list_blobs(self.name, prefix=prefix):
            yield blob.name, int(blob.size or 0)

    @staticmethod
    def _is_404(exc: Exception) -> bool:
        return "404" in str(exc) or exc.__class__.__name__ == "NotFound"

    def get(self, key: str) -> Optional[bytes]:
        try:
            return self.bucket.blob(key).download_as_bytes()
        except Exception as exc:
            if self._is_404(exc):
                return None
            raise

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.bucket.blob(key).upload_from_string(data, content_type=content_type)

    def delete(self, key: str) -> None:
        try:
            self.bucket.blob(key).delete()
        except Exception as exc:
            if not self._is_404(exc):
                raise

    def copy_to(self, key: str, dest: Bucket, dest_key: str) -> None:
        if isinstance(dest, GcsBucket):
            self.bucket.copy_blob(self.bucket.blob(key), dest.bucket, dest_key)  # server side
            return
        super().copy_to(key, dest, dest_key)


class S3Bucket(Bucket):
    """Any S3-compatible store through the MinIO SDK (Versity Gateway, MinIO, S3)."""

    def __init__(self, client: Any, name: str, public_base: str):
        self.client = client
        self.name = name
        self.public_base = public_base

    def list(self, prefix: str) -> Iterator[tuple[str, int]]:
        for obj in self.client.list_objects(self.name, prefix=prefix, recursive=True):
            if obj.object_name.endswith("/"):
                continue
            yield obj.object_name, int(obj.size or 0)

    def get(self, key: str) -> Optional[bytes]:
        try:
            resp = self.client.get_object(self.name, key)
            try:
                return resp.read()
            finally:
                resp.close()
                resp.release_conn()
        except Exception as exc:
            if getattr(exc, "code", "") in ("NoSuchKey", "NoSuchObject"):
                return None
            raise

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        import io

        self.client.put_object(self.name, key, io.BytesIO(data), len(data), content_type=content_type)

    def delete(self, key: str) -> None:
        self.client.remove_object(self.name, key)


def make_bucket(env: dict[str, str]) -> Bucket:
    kind = (env.get("OBJECT_STORAGE_TYPE") or "minio").lower()
    name = env.get("STORAGE_NAME") or ""
    if kind == "local":
        return LocalBucket(env["STORAGE_LOCAL_DIR"], name or "local", env.get("STORAGE_PUBLIC_BASE"))
    if not name:
        raise SystemExit("STORAGE_NAME is not set")
    if kind == "gcp":
        from google.cloud import storage

        creds_json = env.get("GOOGLE_APPLICATION_CREDENTIALS_JSON")
        if creds_json:
            from google.oauth2 import service_account

            info = json.loads(creds_json)
            creds = service_account.Credentials.from_service_account_info(
                info, scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            client = storage.Client(credentials=creds, project=info.get("project_id"))
        else:
            client = storage.Client()
        return GcsBucket(client, name)
    if kind in ("minio", "s3"):
        from minio import Minio

        host = env.get("STORAGE_HOST", "localhost:9000")
        port = env.get("STORAGE_PORT")
        endpoint = host if (":" in host or not port) else f"{host}:{port}"
        secure = env.get("STORAGE_SSL_MODE", "false").lower() == "true"
        client = Minio(endpoint, access_key=env.get("STORAGE_USER"), secret_key=env.get("STORAGE_PASSWORD"), secure=secure)
        proto = "https" if secure else "http"
        return S3Bucket(client, name, f"{proto}://{endpoint}/{name}/")
    raise SystemExit(f"Unsupported OBJECT_STORAGE_TYPE {kind!r}")


# --------------------------------------------------------------------------
# database
# --------------------------------------------------------------------------


def make_engine(env: dict[str, str]) -> sa.Engine:
    if env.get("DATABASE_URL"):
        return sa.create_engine(env["DATABASE_URL"])
    if env.get("DB_LOCAL", "false").lower() == "true":
        url = sa.URL.create(
            "postgresql+pg8000",
            username=env.get("DB_USER"),
            password=env.get("DB_PASSWORD"),
            host=env.get("DB_HOST", "localhost"),
            port=int(env.get("DB_PORT", "5432")),
            database=env.get("DB_NAME"),
        )
        return sa.create_engine(url)
    instance = env.get("DB_CONNECTION_NAME")
    if not instance:
        raise SystemExit("DB_CONNECTION_NAME (or DB_LOCAL=true / DATABASE_URL) is required")
    from google.cloud.sql.connector import Connector, IPTypes

    creds = None
    creds_json = env.get("GOOGLE_APPLICATION_CREDENTIALS_JSON")
    if creds_json:
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(
            json.loads(creds_json), scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    connector = Connector(credentials=creds) if creds else Connector()
    ip_type = IPTypes.PRIVATE if env.get("DB_IP_TYPE", "public").lower() == "private" else IPTypes.PUBLIC

    def creator():
        return connector.connect(
            instance, "pg8000", user=env.get("DB_USER"), password=env.get("DB_PASSWORD"),
            db=env.get("DB_NAME"), ip_type=ip_type,
        )

    return sa.create_engine("postgresql+pg8000://", creator=creator, pool_pre_ping=True)


@dataclass
class Deployment:
    label: str
    env: dict[str, str]
    engine: sa.Engine
    bucket: Bucket
    _tables: dict[str, sa.Table] = field(default_factory=dict)
    _reflected: bool = False
    _table_names: set = field(default_factory=set)

    @classmethod
    def from_env_file(cls, path: str, label: Optional[str] = None) -> "Deployment":
        env = load_env(path)
        label = label or os.path.basename(path).replace(".env.", "").replace(".env", "") or "deployment"
        return cls(label=label, env=env, engine=make_engine(env), bucket=make_bucket(env))

    def table(self, name: str) -> Optional[sa.Table]:
        if name not in self._tables:
            if not self._reflected:
                # One reflection pass for every table the transfer touches:
                # per-table autoload is several round trips each, which over a
                # Cloud SQL public IP turned a 5-row copy into minutes.
                self._reflected = True
                names = set(sa.inspect(self.engine).get_table_names())
                wanted = [n for n in KNOWN_TABLES if n in names]
                md = sa.MetaData()
                md.reflect(bind=self.engine, only=wanted)
                for n in KNOWN_TABLES:
                    self._tables[n] = none_as_sql_null(md.tables.get(n))  # type: ignore[assignment]
                self._table_names = names
                if name in self._tables:
                    return self._tables[name]
            if name not in self._table_names and not sa.inspect(self.engine).has_table(name):
                self._tables[name] = None  # type: ignore[assignment]
            else:
                self._tables[name] = none_as_sql_null(sa.Table(name, sa.MetaData(), autoload_with=self.engine))
        return self._tables[name]

    def forget_table(self, name: str) -> None:
        """After creating or dropping a table: re-check it on next use."""
        self._tables.pop(name, None)
        self._table_names.discard(name)

    def db_identity(self) -> str:
        e = self.env
        if e.get("DATABASE_URL"):
            return e["DATABASE_URL"]
        if e.get("DB_LOCAL", "false").lower() == "true":
            return f"{e.get('DB_HOST', 'localhost')}:{e.get('DB_PORT', '5432')}/{e.get('DB_NAME')}"
        return f"{e.get('DB_CONNECTION_NAME')}/{e.get('DB_NAME')}"

    def alembic_head(self) -> Optional[str]:
        t = self.table("alembic_version")
        if t is None:
            return None
        with self.engine.connect() as c:
            return c.execute(sa.select(t.c.version_num)).scalar()


def iter_pages(conn: sa.Connection, table: sa.Table, where: Any, batch: int, key: str = "id") -> Iterator[list[dict]]:
    """Keyset pages by ``key`` (pg8000 has no server-side cursor; one big
    SELECT over 100k JSON embeddings is one statement)."""
    col = table.c[key]
    last = None
    while True:
        stmt = sa.select(table).where(where).order_by(col).limit(batch)
        if last is not None:
            stmt = stmt.where(col > last)
        rows = [dict(r) for r in conn.execute(stmt).mappings()]
        if not rows:
            return
        yield rows
        last = rows[-1][key]


def chunked(seq: list, n: int) -> Iterator[list]:
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


PG_MAX_BIND_PARAMS = 65535


def insert_returning_ids(conn: sa.Connection, table: sa.Table, rows: list[dict]) -> list[int]:
    """Multi-row INSERT … RETURNING id per chunk, ids paired with the rows
    in order. A serial / identity key is assigned in VALUES order within one
    statement on PostgreSQL and SQLite (the same assumption SQLAlchemy's
    "insertmanyvalues" sentinel makes), so sorting the returned ids restores
    the row order. SQLAlchemy's own batching degraded to one INSERT per row
    on reflected tables (no usable sentinel), which is what made a 1,800-row
    copy take six minutes over a public Cloud SQL IP."""
    if not rows:
        return []
    keys = sorted({k for r in rows for k in r})
    rows = [{k: r.get(k) for k in keys} for r in rows]
    per = max(1, min(1000, PG_MAX_BIND_PARAMS // max(1, len(keys))))
    out: list[int] = []
    for chunk in chunked(rows, per):
        ids = sorted(int(r[0]) for r in conn.execute(table.insert().values(chunk).returning(table.c.id)))
        if len(ids) != len(chunk):
            raise RuntimeError(f"{table.name}: inserted {len(chunk)} rows but RETURNING gave {len(ids)} ids")
        out.extend(ids)
    return out



def bulk_insert(conn: sa.Connection, table: sa.Table, rows: list[dict]) -> None:
    """One multi-row INSERT per chunk. A DBAPI ``executemany`` is one round
    trip PER ROW on pg8000, which over a public Cloud SQL IP turned a
    1,500-row copy into minutes (and a 800k-row one into days)."""
    if not rows:
        return
    keys = sorted({k for r in rows for k in r})
    rows = [{k: r.get(k) for k in keys} for r in rows]
    per = max(1, min(1000, PG_MAX_BIND_PARAMS // max(1, len(keys))))
    for chunk in chunked(rows, per):
        conn.execute(table.insert().values(chunk))


def bulk_update_column(conn: sa.Connection, table: sa.Table, column: str, mapping: dict[int, Any]) -> None:
    """``UPDATE t SET col = CASE id WHEN … END WHERE id IN (…)``, chunked —
    the same one-statement-per-chunk rule as ``bulk_insert``."""
    items = list(mapping.items())
    for chunk in chunked(items, 500):
        case = sa.case(dict(chunk), value=table.c.id)
        conn.execute(sa.update(table).where(table.c.id.in_([k for k, _ in chunk])).values({column: case}))


def none_as_sql_null(table: Optional[sa.Table]) -> Optional[sa.Table]:
    """Make a Python ``None`` in a JSON column land as SQL NULL.

    SQLAlchemy's JSON type serialises ``None`` as the JSON literal ``null``
    unless ``none_as_null`` is set, and a reflected table does not set it.
    The app writes these columns through the ORM, where an attribute that
    was never assigned is omitted from the INSERT and the column is SQL
    NULL — and it filters on that: ``get_primary_reducer`` is
    ``projection_variant_metadata IS NULL``. A copied layout whose primary
    reducer carried ``'null'`` instead had no primary reducer on the target,
    so ``/data/bounds`` answered ``total: 0`` and the map drew no points."""
    if table is not None:
        for c in table.c:
            if isinstance(c.type, sa.JSON):
                c.type.none_as_null = True
    return table


def project_row(row: dict, target: sa.Table, drop: Iterable[str] = ("id",)) -> dict:
    cols = set(target.c.keys())
    return {k: v for k, v in row.items() if k in cols and k not in drop}


def as_json(value: Any) -> Any:
    """JSON columns come back as dicts on PG and as str on some SQLite paths."""
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


# --------------------------------------------------------------------------
# plan / options / result
# --------------------------------------------------------------------------


# What a missing owner is created with from the source's user row.
_OWNER_IDENTITY_COLUMNS = ("email", "username", "full_name", "image", "is_active")


@dataclass
class Options:
    dataset: str
    mode: str = "copy"  # copy | move
    dry_run: bool = False
    owner_email: Optional[str] = None
    slug: Optional[str] = None
    allow_incomplete: bool = False
    copy_password: bool = False
    batch_size: int = 2000
    workers: int = 16
    verify_base_url: Optional[str] = None
    verify_api_key: Optional[str] = None
    confirm_move: Optional[str] = None


@dataclass
class Result:
    source_id: int
    target_id: Optional[int] = None
    target_slug: Optional[str] = None
    engine: str = "legacy"
    created_rows: bool = False
    already_present: bool = False
    skipped_identical: bool = False
    verified: Optional[bool] = None
    counts: dict[str, tuple[int, int]] = field(default_factory=dict)
    bucket: dict[str, tuple[int, int]] = field(default_factory=dict)
    moved: bool = False
    plan: dict[str, Any] = field(default_factory=dict)


@dataclass
class Maps:
    """old id → new id, per table, for one copy."""
    dataset: tuple[int, int]
    reducer: dict[int, int] = field(default_factory=dict)
    object: dict[int, int] = field(default_factory=dict)      # legacy objects
    item: dict[int, int] = field(default_factory=dict)        # v2 items
    chunk: dict[int, int] = field(default_factory=dict)
    projection: dict[int, int] = field(default_factory=dict)
    concept: dict[int, int] = field(default_factory=dict)

    @property
    def unit(self) -> dict[int, int]:
        """What legacy-shaped id holders (cluster labels, concept exemplars,
        thumbnail names) are keyed by: object ids, or wire ids on v2."""
        if self.object:
            return self.object
        return {WIRE_ID_OFFSET + a: WIRE_ID_OFFSET + b for a, b in self.item.items()}


class Refused(Exception):
    """A pre-condition failed; nothing was written."""


class VerificationFailed(Exception):
    pass


def is_v2(settings: Any) -> bool:
    return isinstance(settings, dict) and settings.get("engine") == ENGINE_V2


# --------------------------------------------------------------------------
# the transfer
# --------------------------------------------------------------------------


class Transfer:
    def __init__(self, src: Deployment, dst: Deployment, opts: Options, log: Log):
        self.src, self.dst, self.opts, self.log = src, dst, opts, log
        self.shared_bucket = src.bucket.same_store(dst.bucket)
        self._owner: Optional[dict] = None

    # ---- lookups -----------------------------------------------------

    def find_source_dataset(self) -> dict:
        t = self.src.table("dataset")
        with self.src.engine.connect() as c:
            if self.opts.dataset.isdigit():
                row = c.execute(sa.select(t).where(t.c.id == int(self.opts.dataset))).mappings().first()
            else:
                row = c.execute(sa.select(t).where(t.c.slug == self.opts.dataset)).mappings().first()
        if row is None:
            raise Refused(f"dataset {self.opts.dataset!r} not found on {self.src.label}")
        row = dict(row)
        row["settings"] = as_json(row.get("settings")) or {}
        return row

    def unit_count(self, dep: Deployment, dataset_id: int, v2: bool) -> int:
        t = dep.table("item" if v2 else "object")
        if t is None:
            return 0
        with dep.engine.connect() as c:
            return int(c.execute(sa.select(sa.func.count()).select_from(t).where(t.c.dataset_id == dataset_id)).scalar() or 0)

    def existing_copy(self, src_row: dict) -> Optional[dict]:
        """A target dataset stamped as a copy of this source row."""
        t = self.dst.table("dataset")
        with self.dst.engine.connect() as c:
            for r in c.execute(sa.select(t.c.id, t.c.slug, t.c.settings).where(t.c.settings.isnot(None))).mappings():
                s = as_json(r["settings"]) or {}
                stamp = s.get(COPIED_FROM_KEY) if isinstance(s, dict) else None
                if stamp and stamp.get("deployment") == self.src.label and int(stamp.get("dataset_id", -1)) == int(src_row["id"]):
                    return {"id": int(r["id"]), "slug": r["slug"]}
        return None

    def identical_on_target(self, src_row: dict, src_units: int, v2: bool) -> Optional[dict]:
        """Same slug, same creation time, same unit count: the two
        deployments were cloned from one another and already share it."""
        t = self.dst.table("dataset")
        with self.dst.engine.connect() as c:
            cand = c.execute(sa.select(t.c.id, t.c.created_at).where(t.c.slug == src_row["slug"])).mappings().first()
        if cand is None:
            return None
        a, b = src_row.get("created_at"), cand["created_at"]
        if a is not None and b is not None and abs((a - b).total_seconds()) > 1:
            return None
        if self.unit_count(self.dst, int(cand["id"]), v2) != src_units:
            return None
        return {"id": int(cand["id"])}

    def pick_slug(self, wanted: str) -> str:
        t = self.dst.table("dataset")
        with self.dst.engine.connect() as c:
            taken = {r[0] for r in c.execute(sa.select(t.c.slug).where(t.c.slug.like(f"{wanted}%")))}
        if wanted not in taken:
            return wanted
        n = 2
        while f"{wanted}-{n}" in taken:
            n += 1
        return f"{wanted}-{n}"

    def resolve_owner(self, src_row: dict) -> dict:
        """What owner the copy gets: ``{'email', 'target_user_id'|None, 'create': row|None}``."""
        email = (self.opts.owner_email or src_row.get("owner_email") or "").strip()
        if not email:
            raise Refused("the source dataset has no owner email; pass --owner-email")
        users_dst = self.dst.table("users")
        users_src = self.src.table("users")
        with self.dst.engine.connect() as c:
            existing = c.execute(
                sa.select(users_dst).where(sa.func.lower(users_dst.c.email) == email.lower())
            ).mappings().first()
        if existing is not None:
            return {"email": email, "target_user_id": int(existing["id"]), "create": None}
        source_user = None
        if users_src is not None:
            with self.src.engine.connect() as c:
                source_user = c.execute(
                    sa.select(users_src).where(sa.func.lower(users_src.c.email) == email.lower())
                ).mappings().first()
        row: dict[str, Any]
        if source_user is not None:
            # Identity fields only: never the role, tenant pin, settings or
            # verification state of the source account, and the password
            # hash only on explicit request (``--copy-password``).
            source = dict(source_user)
            row = {k: source.get(k) for k in _OWNER_IDENTITY_COLUMNS if k in users_dst.c}
            if self.opts.copy_password and "hashed_password" in users_dst.c:
                row["hashed_password"] = source.get("hashed_password")
            if row.get("username"):
                with self.dst.engine.connect() as c:
                    clash = c.execute(sa.select(users_dst.c.id).where(users_dst.c.username == row["username"])).first()
                if clash:
                    row["username"] = None
        else:
            row = {"email": email, "is_active": True}
        if "role" in users_dst.c:
            row["role"] = "user"
        if "settings" in users_dst.c:
            row["settings"] = {}
        row["email"] = email
        return {"email": email, "target_user_id": None, "create": row}

    # ---- plan --------------------------------------------------------

    def plan(self) -> tuple[dict, Result]:
        src_row = self.find_source_dataset()
        sid = int(src_row["id"])
        settings = src_row.get("settings") or {}
        v2 = is_v2(settings)
        res = Result(source_id=sid, engine=ENGINE_V2 if v2 else "legacy")
        if src_row.get("status") != "complete" and not self.opts.allow_incomplete:
            raise Refused(f"dataset {sid} has status {src_row.get('status')!r}; pass --allow-incomplete to copy it anyway")
        if self.opts.mode == "move" and self.opts.confirm_move != str(sid) and not self.opts.dry_run:
            raise Refused(f"--mode move needs --confirm-move {sid}")
        if self.src.db_identity() == self.dst.db_identity():
            raise Refused("source and target are the same database")
        a, b = self.src.alembic_head(), self.dst.alembic_head()
        if a and b and a != b:
            raise Refused(f"Alembic heads differ ({self.src.label}={a}, {self.dst.label}={b}); migrate first")
        if v2 and self.dst.table("item") is None:
            raise Refused(f"{self.dst.label} has no v2 schema; migrate first")

        n_units = self.unit_count(self.src, sid, v2)
        existing = self.existing_copy(src_row)
        identical = None if existing else self.identical_on_target(src_row, n_units, v2)
        counts = table_counts(self.src, sid)
        wanted_slug = self.opts.slug or src_row["slug"]
        target_slug = existing["slug"] if existing else self.pick_slug(wanted_slug)
        owner = self.resolve_owner(src_row) if not (existing or identical) else None
        self._owner = owner
        bucket_plan = self.bucket_plan(sid, src_row["slug"], target_slug)
        plan = {
            "source": {"deployment": self.src.label, "id": sid, "slug": src_row["slug"], "status": src_row.get("status"),
                       "engine": res.engine, "source_type": src_row.get("source_type"), "owner_email": src_row.get("owner_email")},
            "target": {"deployment": self.dst.label, "slug": target_slug, "slug_changed": target_slug != src_row["slug"],
                       "owner_email": owner["email"] if owner else None,
                       "owner_exists": bool(owner and owner["target_user_id"]) if owner else None},
            "rows": counts,
            "bucket": bucket_plan,
            "shared_bucket": self.shared_bucket,
            "existing_copy": existing,
            "identical_on_target": identical,
            "mode": self.opts.mode,
        }
        res.plan = plan
        res.target_slug = target_slug
        if existing:
            res.already_present = True
            res.target_id = existing["id"]
        if identical:
            res.skipped_identical = True
            res.target_id = identical["id"]
        self.log(
            f"plan: {self.src.label} dataset {sid} ({res.engine}, {n_units} {'items' if v2 else 'objects'}, "
            f"status={src_row.get('status')}) → {self.dst.label} slug={self.log.name(target_slug)}"
            + (" (slug changed)" if target_slug != src_row["slug"] else "")
            + (f"; owner {self.log.name(owner['email'])} {'exists' if owner['target_user_id'] else 'will be created'}" if owner else "")
            + (f"; already copied as dataset {existing['id']}" if existing else "")
            + (f"; identical dataset {identical['id']} already on target" if identical else "")
        )
        self.log(f"rows: {json.dumps({k: v for k, v in counts.items() if v})}")
        self.log(f"bucket: {json.dumps(bucket_plan)}" + (" (same bucket on both sides)" if self.shared_bucket else ""))
        return src_row, res

    def bucket_plan(self, sid: int, src_slug: str, dst_slug: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for label, prefix in (("data", f"data/{src_slug}/"), ("thumbnails", f"thumbnails/{src_slug}/"),
                              ("v2_raw", f"v2/raw/{sid}/"), ("v2_projections", f"v2/projections/{sid}/")):
            objs = list(self.src.bucket.list(prefix))
            out[f"{label}_objects"] = len(objs)
            out[f"{label}_bytes"] = sum(s for _, s in objs)
        out["data_prefix_shared"] = self.shared_bucket and src_slug == dst_slug
        return out

    # ---- rows --------------------------------------------------------

    def copy_rows(self, src_row: dict, target_slug: str, owner: dict) -> Maps:
        """Copy every row the dataset owns inside ONE target transaction."""
        src, dst, opts, log = self.src, self.dst, self.opts, self.log
        sid = int(src_row["id"])
        src_slug = src_row["slug"]
        v2 = is_v2(src_row.get("settings"))
        T, S = dst.table, src.table
        with src.engine.connect() as sc, dst.engine.begin() as dc:
            # owner
            if owner["target_user_id"] is None:
                owner_id = insert_returning_ids(dc, T("users"), [owner["create"]])[0]
                log(f"created owner user {owner_id} on {dst.label}")
            else:
                owner_id = owner["target_user_id"]

            # dataset
            ds_d = T("dataset")
            row = project_row(src_row, ds_d)
            row["slug"] = target_slug
            row["owner_id"] = str(owner_id)
            row["owner_email"] = owner["email"]
            settings = dict(src_row.get("settings") or {})
            settings[COPIED_FROM_KEY] = {
                "deployment": src.label, "dataset_id": sid, "slug": src_slug,
                "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            row["settings"] = settings
            live = bool(row.get("source_type"))
            if live and "sync_paused" in ds_d.c:
                row["sync_paused"] = True  # a live copy must not start syncing on its own
            new_id = insert_returning_ids(dc, ds_d, [row])[0]
            maps = Maps(dataset=(sid, new_id))
            log(f"dataset {sid} → {new_id} on {dst.label}")

            # reducers + association (legacy layouts; v2 concept variants)
            assoc_s, assoc_d = S("reducer_association_table"), T("reducer_association_table")
            red_s, red_d = S("reducer"), T("reducer")
            reducer_ids = [int(r[0]) for r in sc.execute(
                sa.select(assoc_s.c.reducer_id).where(assoc_s.c.dataset_id == sid).order_by(assoc_s.c.reducer_id))]
            if reducer_ids:
                rows = [dict(r) for r in sc.execute(sa.select(red_s).where(red_s.c.id.in_(reducer_ids)).order_by(red_s.c.id)).mappings()]
                new = insert_returning_ids(dc, red_d, [project_row(r, red_d) for r in rows])
                maps.reducer = {int(r["id"]): n for r, n in zip(rows, new)}
                bulk_insert(dc, assoc_d, [{"dataset_id": new_id, "reducer_id": n} for n in new])
            log(f"reducers: {len(maps.reducer)}")

            if v2:
                self._copy_v2_plane(sc, dc, sid, new_id, maps, live)
            else:
                self._copy_legacy_plane(sc, dc, sid, new_id, src_slug, target_slug, maps)

            self._copy_labels_and_concepts(sc, dc, sid, new_id, maps)

            if not v2:
                self._copy_metadata_table(sc, dc, sid, new_id, maps)
        return maps

    def _copy_legacy_plane(self, sc, dc, sid: int, new_id: int, src_slug: str, target_slug: str, maps: Maps) -> None:
        src, dst, opts, log = self.src, self.dst, self.opts, self.log
        T, S = dst.table, src.table
        obj_d, obj_s = T("object"), S("object")
        cen_s, cen_d = S("centroid_embedding"), T("centroid_embedding")

        # sister groups: renumber above the target's highest
        sister_base = int(dc.execute(sa.select(sa.func.coalesce(sa.func.max(obj_d.c.sisters), 0))).scalar() or 0)
        if cen_d is not None:
            sister_base = max(sister_base, int(dc.execute(
                sa.select(sa.func.coalesce(sa.func.max(cen_d.c.sister_group_id), 0))).scalar() or 0))
        sister_map: dict[int, int] = {}

        def map_sister(v: Any) -> Any:
            if v is None:
                return None
            v = int(v)
            if v not in sister_map:
                sister_map[v] = sister_base + len(sister_map) + 1
            return sister_map[v]

        # objects — a folder dataset's links name its stored files and carry
        # the slug (``/dataset/<slug>/files/<name>``, ADR-083); a legacy link
        # straight into the bucket is rewritten to that path too, because no
        # bucket is readable by URL any more.
        done = 0
        for page in iter_pages(sc, obj_s, obj_s.c.dataset_id == sid, opts.batch_size):
            out = []
            for r in page:
                p = project_row(r, obj_d)
                p["dataset_id"] = new_id
                if "sisters" in p:
                    p["sisters"] = map_sister(p.get("sisters"))
                if isinstance(p.get("link"), str):
                    p["link"] = reslug_content_link(p["link"], src_slug, target_slug)
                out.append(p)
            new = insert_returning_ids(dc, obj_d, out)
            for r, n in zip(page, new):
                maps.object[int(r["id"])] = n
            # thumbnail URLs carry slug + object id → second pass now the ids exist
            updates: dict[int, str] = {}
            for r, n in zip(page, new):
                img = r.get("image")
                if isinstance(img, str):
                    m = THUMB_RE.match(img)
                    if m and m.group("slug") == src_slug:
                        updates[n] = f"/dataset/{target_slug}/thumbnail/{n}.png"
                    elif f"/dataset/{src_slug}/thumbnail/" in img and target_slug != src_slug:
                        updates[n] = img.replace(f"/dataset/{src_slug}/thumbnail/", f"/dataset/{target_slug}/thumbnail/")
            if updates:
                bulk_update_column(dc, obj_d, "image", updates)
            done += len(page)
            log(f"objects: {done}")
        log(f"objects: {len(maps.object)} copied, {len(sister_map)} sister groups")

        # topics
        top_s, top_d = S("topic"), T("topic")
        topic_map: dict[int, int] = {}
        for page in iter_pages(sc, top_s, top_s.c.dataset_id == sid, opts.batch_size):
            out = []
            for r in page:
                p = project_row(r, top_d)
                p["dataset_id"] = new_id
                out.append(p)
            for r, n in zip(page, insert_returning_ids(dc, top_d, out)):
                topic_map[int(r["id"])] = n
        log(f"topics: {len(topic_map)}")

        # object ↔ topic associations (composite key: walk by object id chunks)
        ta_s, ta_d = S("topic_association_table"), T("topic_association_table")
        n_assoc = 0
        for chunk in chunked(sorted(maps.object), opts.batch_size):
            rows = [dict(r) for r in sc.execute(sa.select(ta_s).where(ta_s.c.object_id.in_(chunk))).mappings()]
            out = [{"object_id": maps.object[int(r["object_id"])], "topic_id": topic_map[int(r["topic_id"])]}
                   for r in rows if int(r["topic_id"]) in topic_map]
            if out:
                bulk_insert(dc, ta_d, out)
                n_assoc += len(out)
        log(f"topic associations: {n_assoc}")

        # reduced objects
        ro_s, ro_d = S("reduced_object"), T("reduced_object")
        n_ro = 0
        skipped_ro = 0
        for page in iter_pages(sc, ro_s, ro_s.c.dataset_id == sid, opts.batch_size):
            out = []
            for r in page:
                oid, rid = int(r["object_id"]), int(r["reducer_id"])
                if oid not in maps.object or rid not in maps.reducer:
                    skipped_ro += 1
                    continue
                p = project_row(r, ro_d)
                p["dataset_id"], p["object_id"], p["reducer_id"] = new_id, maps.object[oid], maps.reducer[rid]
                if "sisters" in p:
                    p["sisters"] = map_sister(p.get("sisters"))
                out.append(p)
            if out:
                bulk_insert(dc, ro_d, out)
            n_ro += len(out)
            log(f"reduced objects: {n_ro}")
        if skipped_ro:
            log(f"reduced objects: skipped {skipped_ro} stale rows on reducers or objects outside the dataset")

        # reduced topics
        rt_s, rt_d = S("reduced_topic"), T("reduced_topic")
        n_rt = 0
        skipped_rt = 0
        for page in iter_pages(sc, rt_s, rt_s.c.dataset_id == sid, opts.batch_size):
            out = []
            for r in page:
                tid, rid = int(r["topic_id"]), int(r["reducer_id"])
                if tid not in topic_map or rid not in maps.reducer:
                    skipped_rt += 1
                    continue
                p = project_row(r, rt_d)
                p["dataset_id"], p["topic_id"], p["reducer_id"] = new_id, topic_map[tid], maps.reducer[rid]
                out.append(p)
            if out:
                bulk_insert(dc, rt_d, out)
            n_rt += len(out)
        log(f"reduced topics: {n_rt}" + (f" (skipped {skipped_rt} stale rows)" if skipped_rt else ""))

        # centroid embeddings (keyed by sister group)
        n_cen = 0
        if cen_s is not None and cen_d is not None:
            for page in iter_pages(sc, cen_s, cen_s.c.dataset_id == sid, opts.batch_size):
                out = []
                for r in page:
                    p = project_row(r, cen_d)
                    p["dataset_id"] = new_id
                    p["sister_group_id"] = map_sister(r["sister_group_id"])
                    out.append(p)
                if out:
                    bulk_insert(dc, cen_d, out)
                n_cen += len(out)
        log(f"centroid embeddings: {n_cen}")

    def _copy_v2_plane(self, sc, dc, sid: int, new_id: int, maps: Maps, live: bool) -> None:
        src, dst, opts, log = self.src, self.dst, self.opts, self.log
        T, S = dst.table, src.table
        raw_from, raw_to = f"v2/raw/{sid}/", f"v2/raw/{new_id}/"

        def reref(value: Any) -> Any:
            """A storage ref under the dataset's raw prefix → the new prefix."""
            if isinstance(value, str) and value.startswith(raw_from):
                return raw_to + value[len(raw_from):]
            return value

        # sources
        so_s, so_d = S("source"), T("source")
        source_map: dict[int, int] = {}
        rows = [dict(r) for r in sc.execute(sa.select(so_s).where(so_s.c.dataset_id == sid).order_by(so_s.c.id)).mappings()]
        out = []
        for r in rows:
            p = project_row(r, so_d)
            p["dataset_id"] = new_id
            if live and "paused" in p:
                p["paused"] = True
            out.append(p)
        for r, n in zip(rows, insert_returning_ids(dc, so_d, out)):
            source_map[int(r["id"])] = n
        log(f"sources: {len(source_map)}")

        # embedding spaces
        sp_s, sp_d = S("embedding_space"), T("embedding_space")
        space_map: dict[int, int] = {}
        rows = [dict(r) for r in sc.execute(sa.select(sp_s).where(sp_s.c.dataset_id == sid).order_by(sp_s.c.id)).mappings()]
        out = []
        for r in rows:
            p = project_row(r, sp_d)
            p["dataset_id"] = new_id
            out.append(p)
        for r, n in zip(rows, insert_returning_ids(dc, sp_d, out)):
            space_map[int(r["id"])] = n
        log(f"embedding spaces: {len(space_map)}")

        # items
        it_s, it_d = S("item"), T("item")
        for page in iter_pages(sc, it_s, it_s.c.dataset_id == sid, opts.batch_size):
            out = []
            for r in page:
                p = project_row(r, it_d)
                p["dataset_id"] = new_id
                p["source_id"] = source_map.get(int(r["source_id"]))
                p["raw_ref"] = reref(p.get("raw_ref"))
                out.append(p)
            for r, n in zip(page, insert_returning_ids(dc, it_d, out)):
                maps.item[int(r["id"])] = n
            log(f"items: {len(maps.item)}")

        def by_items(table_s: sa.Table, col: str) -> Iterator[list[dict]]:
            for chunk in chunked(sorted(maps.item), opts.batch_size):
                yield [dict(r) for r in sc.execute(sa.select(table_s).where(table_s.c[col].in_(chunk)).order_by(table_s.c[col])).mappings()]

        # item versions
        iv_s, iv_d = S("item_version"), T("item_version")
        n = 0
        for rows in by_items(iv_s, "item_id"):
            out = []
            for r in rows:
                p = project_row(r, iv_d)
                p["item_id"] = maps.item[int(r["item_id"])]
                for k in ("raw_ref", "parsed_ref"):
                    if k in p:
                        p[k] = reref(p[k])
                out.append(p)
            if out:
                bulk_insert(dc, iv_d, out)
                n += len(out)
        log(f"item versions: {n}")

        # chunk sets → chunks
        cs_s, cs_d = S("chunk_set"), T("chunk_set")
        chunk_set_map: dict[int, int] = {}
        for rows in by_items(cs_s, "item_id"):
            rows.sort(key=lambda r: int(r["id"]))
            out = []
            for r in rows:
                p = project_row(r, cs_d)
                p["item_id"] = maps.item[int(r["item_id"])]
                out.append(p)
            for r, nn in zip(rows, insert_returning_ids(dc, cs_d, out)):
                chunk_set_map[int(r["id"])] = nn
        log(f"chunk sets: {len(chunk_set_map)}")

        ch_s, ch_d = S("chunk"), T("chunk")
        for chunk_ids in chunked(sorted(chunk_set_map), opts.batch_size):
            rows = [dict(r) for r in sc.execute(sa.select(ch_s).where(ch_s.c.chunk_set_id.in_(chunk_ids)).order_by(ch_s.c.id)).mappings()]
            out = []
            for r in rows:
                p = project_row(r, ch_d)
                p["chunk_set_id"] = chunk_set_map[int(r["chunk_set_id"])]
                if "media_ref" in p:
                    p["media_ref"] = reref(p["media_ref"])
                out.append(p)
            for r, nn in zip(rows, insert_returning_ids(dc, ch_d, out)):
                maps.chunk[int(r["id"])] = nn
        log(f"chunks: {len(maps.chunk)}")

        # metadata fields
        mf_s, mf_d = S("metadata_field"), T("metadata_field")
        n = 0
        if mf_s is not None and mf_d is not None:
            rows = [dict(r) for r in sc.execute(sa.select(mf_s).where(mf_s.c.dataset_id == sid).order_by(mf_s.c.id)).mappings()]
            out = []
            for r in rows:
                p = project_row(r, mf_d)
                p["dataset_id"] = new_id
                out.append(p)
            if out:
                bulk_insert(dc, mf_d, out)
                n = len(out)
        log(f"metadata fields: {n}")

        # embeddings (composite keys; vectors travel as text)
        ce_s, ce_d = S("chunk_embedding"), T("chunk_embedding")
        n = 0
        for chunk_ids in chunked(sorted(maps.chunk), opts.batch_size):
            rows = [dict(r) for r in sc.execute(sa.select(ce_s).where(ce_s.c.chunk_id.in_(chunk_ids))).mappings()]
            out = []
            for r in rows:
                if int(r["space_id"]) not in space_map:
                    continue
                p = project_row(r, ce_d, drop=())
                p["chunk_id"], p["space_id"] = maps.chunk[int(r["chunk_id"])], space_map[int(r["space_id"])]
                out.append(p)
            if out:
                bulk_insert(dc, ce_d, out)
                n += len(out)
        log(f"chunk embeddings: {n}")
        ie_s, ie_d = S("item_embedding"), T("item_embedding")
        n = 0
        for rows in by_items(ie_s, "item_id"):
            out = []
            for r in rows:
                if int(r["space_id"]) not in space_map:
                    continue
                p = project_row(r, ie_d, drop=())
                p["item_id"], p["space_id"] = maps.item[int(r["item_id"])], space_map[int(r["space_id"])]
                out.append(p)
            if out:
                bulk_insert(dc, ie_d, out)
                n += len(out)
        log(f"item embeddings: {n}")

        # space alignments
        al_s, al_d = S("space_alignment"), T("space_alignment")
        n = 0
        if al_s is not None and al_d is not None and space_map:
            rows = [dict(r) for r in sc.execute(sa.select(al_s).where(
                al_s.c.space_a_id.in_(list(space_map)) | al_s.c.space_b_id.in_(list(space_map))).order_by(al_s.c.id)).mappings()]
            out = []
            for r in rows:
                if int(r["space_a_id"]) not in space_map or int(r["space_b_id"]) not in space_map:
                    continue
                p = project_row(r, al_d)
                p["space_a_id"], p["space_b_id"] = space_map[int(r["space_a_id"])], space_map[int(r["space_b_id"])]
                out.append(p)
            if out:
                bulk_insert(dc, al_d, out)
                n = len(out)
        log(f"space alignments: {n}")

        # projections (self-referencing aligned_to; params name reducers / concepts;
        # model_ref points into v2/projections/{dataset}/{projection}/)
        pr_s, pr_d = S("projection"), T("projection")
        rows = [dict(r) for r in sc.execute(sa.select(pr_s).where(pr_s.c.dataset_id == sid).order_by(pr_s.c.id)).mappings()]
        out = []
        for r in rows:
            p = project_row(r, pr_d)
            p["dataset_id"] = new_id
            p["space_id"] = space_map.get(int(r["space_id"]))
            p["aligned_to"] = None
            params = as_json(r.get("params"))
            if isinstance(params, dict) and params.get("reducer_id") is not None:
                params = dict(params)
                params["reducer_id"] = maps.reducer.get(int(params["reducer_id"]), params["reducer_id"])
                p["params"] = params
            out.append(p)
        for r, nn in zip(rows, insert_returning_ids(dc, pr_d, out)):
            maps.projection[int(r["id"])] = nn
        fixes = []
        for r in rows:
            nn = maps.projection[int(r["id"])]
            values: dict[str, Any] = {}
            if r.get("aligned_to") is not None and int(r["aligned_to"]) in maps.projection:
                values["aligned_to"] = maps.projection[int(r["aligned_to"])]
            ref = r.get("model_ref")
            if isinstance(ref, str) and ref.startswith(f"v2/projections/{sid}/{int(r['id'])}/"):
                values["model_ref"] = f"v2/projections/{new_id}/{nn}/" + ref[len(f"v2/projections/{sid}/{int(r['id'])}/"):]
            if values:
                fixes.append((nn, values))
        for nn, values in fixes:
            dc.execute(sa.update(pr_d).where(pr_d.c.id == nn).values(**values))
        log(f"projections: {len(maps.projection)}")

        # projection points (unit = item or chunk per projection.unit_type)
        pp_s, pp_d = S("projection_point"), T("projection_point")
        unit_type = {int(r["id"]): r.get("unit_type") or "item" for r in rows}
        n = 0
        for r in rows:
            pid, unit_map = int(r["id"]), (maps.chunk if unit_type[int(r["id"])] == "chunk" else maps.item)
            for page in iter_pages(sc, pp_s, pp_s.c.projection_id == pid, opts.batch_size, key="unit_id"):
                out = []
                for pt in page:
                    uid = int(pt["unit_id"])
                    if uid not in unit_map:
                        continue
                    p = project_row(pt, pp_d, drop=())
                    p["projection_id"], p["unit_id"] = maps.projection[pid], unit_map[uid]
                    out.append(p)
                if out:
                    bulk_insert(dc, pp_d, out)
                    n += len(out)
        log(f"projection points: {n}")

        # topic sets → nodes (self-referencing parent) → members
        ts_s, ts_d = S("topic_set"), T("topic_set")
        tn_s, tn_d = S("topic_node"), T("topic_node")
        tm_s, tm_d = S("topic_member"), T("topic_member")
        topic_set_map: dict[int, int] = {}
        node_map: dict[int, int] = {}
        n_members = 0
        if ts_s is not None and ts_d is not None:
            rows = [dict(r) for r in sc.execute(sa.select(ts_s).where(ts_s.c.dataset_id == sid).order_by(ts_s.c.id)).mappings()]
            out = []
            for r in rows:
                p = project_row(r, ts_d)
                p["dataset_id"] = new_id
                if r.get("projection_id") is not None:
                    p["projection_id"] = maps.projection.get(int(r["projection_id"]))
                out.append(p)
            for r, nn in zip(rows, insert_returning_ids(dc, ts_d, out)):
                topic_set_map[int(r["id"])] = nn
            if topic_set_map:
                nodes = [dict(r) for r in sc.execute(sa.select(tn_s).where(tn_s.c.topic_set_id.in_(list(topic_set_map))).order_by(tn_s.c.id)).mappings()]
                out = []
                for r in nodes:
                    p = project_row(r, tn_d)
                    p["topic_set_id"] = topic_set_map[int(r["topic_set_id"])]
                    p["parent_id"] = None
                    out.append(p)
                for r, nn in zip(nodes, insert_returning_ids(dc, tn_d, out)):
                    node_map[int(r["id"])] = nn
                parents = {node_map[int(r["id"])]: node_map[int(r["parent_id"])]
                           for r in nodes if r.get("parent_id") is not None and int(r["parent_id"]) in node_map}
                if parents:
                    bulk_update_column(dc, tn_d, "parent_id", parents)
                for node_ids in chunked(sorted(node_map), opts.batch_size):
                    members = [dict(r) for r in sc.execute(sa.select(tm_s).where(tm_s.c.topic_id.in_(node_ids))).mappings()]
                    out = []
                    for r in members:
                        uid = int(r["unit_id"])
                        new_uid = maps.item.get(uid, maps.chunk.get(uid))
                        if new_uid is None:
                            continue
                        p = project_row(r, tm_d, drop=())
                        p["topic_id"], p["unit_id"] = node_map[int(r["topic_id"])], new_uid
                        out.append(p)
                    if out:
                        bulk_insert(dc, tm_d, out)
                        n_members += len(out)
        log(f"topic sets: {len(topic_set_map)}, nodes: {len(node_map)}, members: {n_members}")

        # per-item topic extraction cache
        ite_s, ite_d = S("item_topic_extraction"), T("item_topic_extraction")
        n = 0
        if ite_s is not None and ite_d is not None:
            for rows in by_items(ite_s, "item_id"):
                out = []
                for r in rows:
                    p = project_row(r, ite_d, drop=())
                    p["item_id"] = maps.item[int(r["item_id"])]
                    out.append(p)
                if out:
                    bulk_insert(dc, ite_d, out)
                    n += len(out)
        log(f"topic extractions: {n}")

    def _copy_labels_and_concepts(self, sc, dc, sid: int, new_id: int, maps: Maps) -> None:
        """Legacy-shaped analysis rows both engines write: hierarchical cluster
        labels (member ids are object ids, or WIRE ids on v2) and concept
        projections with their variants + the reducer metadata naming them."""
        src, dst, opts, log = self.src, self.dst, self.opts, self.log
        T, S = dst.table, src.table
        unit = maps.unit

        cl_s, cl_d = S("cluster_label"), T("cluster_label")
        label_map: dict[int, int] = {}
        parents: dict[int, int] = {}
        if cl_s is not None and cl_d is not None:
            for page in iter_pages(sc, cl_s, cl_s.c.dataset_id == sid, opts.batch_size):
                out = []
                for r in page:
                    p = project_row(r, cl_d)
                    p["dataset_id"] = new_id
                    p["parent_label_id"] = None
                    if r.get("reducer_id") is not None:
                        p["reducer_id"] = maps.reducer.get(int(r["reducer_id"]))
                    members = as_json(r.get("member_object_ids"))
                    if isinstance(members, list):
                        p["member_object_ids"] = [unit[int(m)] for m in members if int(m) in unit]
                    out.append(p)
                for r, n in zip(page, insert_returning_ids(dc, cl_d, out)):
                    label_map[int(r["id"])] = n
                    if r.get("parent_label_id") is not None:
                        parents[n] = int(r["parent_label_id"])
            fixes = {n: label_map[old] for n, old in parents.items() if old in label_map}
            if fixes:
                bulk_update_column(dc, cl_d, "parent_label_id", fixes)
        log(f"cluster labels: {len(label_map)}")

        cp_s, cp_d = S("concept_projection"), T("concept_projection")
        cv_s, cv_d = S("concept_projection_variant"), T("concept_projection_variant")
        red_d = T("reducer")
        pr_d = T("projection")
        n_var = 0
        if cp_s is not None and cp_d is not None:
            rows = [dict(r) for r in sc.execute(sa.select(cp_s).where(cp_s.c.dataset_id == sid).order_by(cp_s.c.id)).mappings()]
            out = []
            for r in rows:
                p = project_row(r, cp_d)
                p["dataset_id"] = new_id
                spec = as_json(r.get("exemplar_spec"))
                if isinstance(spec, dict) and isinstance(spec.get("object_ids"), list):
                    spec = dict(spec)
                    spec["object_ids"] = [unit[int(o)] for o in spec["object_ids"] if int(o) in unit]
                    p["exemplar_spec"] = spec
                out.append(p)
            for r, n in zip(rows, insert_returning_ids(dc, cp_d, out)):
                maps.concept[int(r["id"])] = n
            if maps.concept and cv_s is not None and cv_d is not None:
                vrows = [dict(r) for r in sc.execute(
                    sa.select(cv_s).where(cv_s.c.concept_projection_id.in_(list(maps.concept))).order_by(cv_s.c.id)).mappings()]
                vout = []
                for r in vrows:
                    if int(r["reducer_id"]) not in maps.reducer:
                        continue
                    p = project_row(r, cv_d)
                    p["concept_projection_id"] = maps.concept[int(r["concept_projection_id"])]
                    p["reducer_id"] = maps.reducer[int(r["reducer_id"])]
                    vout.append(p)
                if vout:
                    bulk_insert(dc, cv_d, vout)
                n_var = len(vout)
            if maps.concept and maps.reducer and "projection_variant_metadata" in red_d.c:
                for r in dc.execute(sa.select(red_d.c.id, red_d.c.projection_variant_metadata)
                                    .where(red_d.c.id.in_(list(maps.reducer.values())))).mappings().all():
                    meta = as_json(r["projection_variant_metadata"])
                    if isinstance(meta, dict) and meta.get("concept_projection_id") in maps.concept:
                        meta = dict(meta)
                        meta["concept_projection_id"] = maps.concept[int(meta["concept_projection_id"])]
                        dc.execute(sa.update(red_d).where(red_d.c.id == r["id"]).values(projection_variant_metadata=meta))
            if maps.concept and maps.projection and pr_d is not None:
                # v2 concept-variant projections name the concept in params
                for r in dc.execute(sa.select(pr_d.c.id, pr_d.c.params).where(pr_d.c.id.in_(list(maps.projection.values())))).mappings().all():
                    params = as_json(r["params"])
                    if isinstance(params, dict) and params.get("concept_projection_id") in maps.concept:
                        params = dict(params)
                        params["concept_projection_id"] = maps.concept[int(params["concept_projection_id"])]
                        dc.execute(sa.update(pr_d).where(pr_d.c.id == r["id"]).values(params=params))
        log(f"concept projections: {len(maps.concept)} (+{n_var} variants)")

    def _copy_metadata_table(self, sc, dc, sid: int, new_id: int, maps: Maps) -> None:
        mt_s = self.src.table(f"metadata-table-{sid}")
        n_meta = 0
        if mt_s is not None:
            new_name = f"metadata-table-{new_id}"
            # Same columns and types, rebuilt without the source's foreign
            # keys (object / dataset ids are rewritten below).
            mt_d = sa.Table(
                new_name, sa.MetaData(),
                *[sa.Column(c.name, c.type, primary_key=c.primary_key, nullable=c.nullable) for c in mt_s.columns],
            )
            none_as_sql_null(mt_d)
            if "dataset_id" in mt_d.c:
                sa.Index(f"ix_{new_name}_dataset_id", mt_d.c.dataset_id)
            mt_d.create(dc, checkfirst=True)
            self.dst.forget_table(new_name)
            for chunk in chunked(sorted(maps.object), self.opts.batch_size):
                rows = [dict(r) for r in sc.execute(sa.select(mt_s).where(mt_s.c.object_id.in_(chunk))).mappings()]
                out = []
                for r in rows:
                    p = dict(r)
                    p["object_id"] = maps.object[int(r["object_id"])]
                    if "dataset_id" in p:
                        p["dataset_id"] = new_id
                    out.append(p)
                if out:
                    bulk_insert(dc, mt_d, out)
                    n_meta += len(out)
        self.log(f"metadata rows: {n_meta}")

    # ---- bucket ------------------------------------------------------

    def maps_for_existing(self, sid: int, new_id: int, v2: bool) -> Maps:
        """Rebuild the id maps for a copy made earlier: rows were inserted in
        ascending source-id order inside one transaction, so the two id
        sequences pair up positionally (guarded by equal counts)."""
        maps = Maps(dataset=(sid, new_id))

        def pair(name: str, where_col: str = "dataset_id") -> dict[int, int]:
            ts, td = self.src.table(name), self.dst.table(name)
            if ts is None or td is None:
                return {}
            with self.src.engine.connect() as sc, self.dst.engine.connect() as dc:
                a = [int(r[0]) for r in sc.execute(sa.select(ts.c.id).where(ts.c[where_col] == sid).order_by(ts.c.id))]
                b = [int(r[0]) for r in dc.execute(sa.select(td.c.id).where(td.c[where_col] == new_id).order_by(td.c.id))]
            if len(a) != len(b):
                raise VerificationFailed(f"{name} counts differ ({len(a)} vs {len(b)}); cannot pair ids for the bucket sync")
            return dict(zip(a, b))

        if v2:
            maps.item = pair("item")
            maps.projection = pair("projection")
        else:
            maps.object = pair("object")
        return maps

    def sync_bucket(self, sid: int, src_slug: str, dst_slug: str, maps: Maps) -> dict[str, tuple[int, int]]:
        """Idempotent: copies what is missing, re-keys the atlas metadata."""
        sb, db, log = self.src.bucket, self.dst.bucket, self.log
        new_id = maps.dataset[1]
        stats: dict[str, tuple[int, int]] = {}
        share_data = self.shared_bucket and src_slug == dst_slug

        # data/{slug}/ (converted_data.csv, content/ files)
        if share_data:
            n = sum(1 for _ in sb.list(f"data/{src_slug}/"))
            stats["data"] = (n, n)
            log(f"data/: shared prefix, {n} objects left in place")
        else:
            stats["data"] = self._copy_prefix(f"data/{src_slug}/", f"data/{dst_slug}/")
            log(f"data/: {stats['data'][1]}/{stats['data'][0]} objects present on target")

        # thumbnails/{slug}/: per-unit PNGs renamed, atlas PNGs copied, metadata re-keyed
        unit = maps.unit
        src_prefix, dst_prefix = f"thumbnails/{src_slug}/", f"thumbnails/{dst_slug}/"
        existing_dst = {k: s for k, s in db.list(dst_prefix)}
        jobs: list[tuple[str, str]] = []
        n_src = 0
        atlas_meta_key = None
        for key, size in sb.list(src_prefix):
            name = key[len(src_prefix):]
            if name == "atlas_metadata.json":
                atlas_meta_key = key
                continue
            n_src += 1
            m = ATLAS_KEY_RE.match(name)
            if m:
                old = int(m.group("id"))
                if old not in unit:
                    continue
                target = f"{dst_prefix}{unit[old]}.png"
            else:
                target = f"{dst_prefix}{name}"  # atlas_N.png and anything else
            if existing_dst.get(target) == size:
                continue
            jobs.append((key, target))
        if jobs:
            with ThreadPoolExecutor(max_workers=self.opts.workers) as pool:
                list(pool.map(lambda kv: sb.copy_to(kv[0], db, kv[1]), jobs))
        if atlas_meta_key:
            meta = json.loads(sb.get(atlas_meta_key) or b"{}")
            dest_key = f"{dst_prefix}atlas_metadata.json"
            current = {}
            if share_data:
                current = meta  # same file: keep every existing entry
            else:
                raw = db.get(dest_key)
                if raw:
                    try:
                        current = json.loads(raw)
                    except ValueError:
                        current = {}
            merged = {k: dict(v) for k, v in current.items()}
            for atlas, entries in meta.items():
                out = merged.setdefault(atlas, {})
                for name, box in entries.items():
                    m = ATLAS_KEY_RE.match(name)
                    if m:
                        old = int(m.group("id"))
                        if old in unit:
                            out[f"{unit[old]}.png"] = box
                    else:
                        out.setdefault(name, box)  # "default" placeholder
            db.put(dest_key, json.dumps(merged, indent=4).encode("utf-8"), "application/json")
        n_dst = sum(1 for k, _ in db.list(dst_prefix) if not k.endswith("atlas_metadata.json"))
        stats["thumbnails"] = (n_src, n_dst)
        log(f"thumbnails/: {len(jobs)} copied now, {n_dst} on target for {n_src} at source")

        # v2: raw batches and projection models are keyed by dataset / projection id
        if maps.item or maps.projection:
            stats["v2_raw"] = self._copy_prefix(f"v2/raw/{sid}/", f"v2/raw/{new_id}/")
            log(f"v2/raw/: {stats['v2_raw'][1]}/{stats['v2_raw'][0]} objects present on target")
            n_src = n_dst = 0
            for old_pid, new_pid in maps.projection.items():
                a, b = self._copy_prefix(f"v2/projections/{sid}/{old_pid}/", f"v2/projections/{new_id}/{new_pid}/")
                n_src += a
                n_dst += b
            stats["v2_projections"] = (n_src, n_dst)
            log(f"v2/projections/: {n_dst}/{n_src} objects present on target")
        return stats

    def _copy_prefix(self, src_prefix: str, dst_prefix: str) -> tuple[int, int]:
        sb, db = self.src.bucket, self.dst.bucket
        existing = {k: s for k, s in db.list(dst_prefix)}
        jobs = []
        n = 0
        for key, size in sb.list(src_prefix):
            n += 1
            target = dst_prefix + key[len(src_prefix):]
            if existing.get(target) == size:
                continue
            jobs.append((key, target))
        if jobs:
            with ThreadPoolExecutor(max_workers=self.opts.workers) as pool:
                list(pool.map(lambda kv: sb.copy_to(kv[0], db, kv[1]), jobs))
        return n, sum(1 for _ in db.list(dst_prefix))

    # ---- verify ------------------------------------------------------

    def verify(self, sid: int, new_id: int, dst_slug: str, bucket_stats: dict) -> dict[str, tuple[int, int]]:
        a, b = table_counts(self.src, sid), table_counts(self.dst, new_id)
        counts = {k: (a.get(k, 0), b.get(k, 0)) for k in sorted(set(a) | set(b))}
        bad = [k for k, (x, y) in counts.items() if x != y]
        for k, (x, y) in bucket_stats.items():
            if y < x:
                bad.append(f"bucket:{k}")
        self.log("verify rows: " + ", ".join(f"{k}={x}/{y}" for k, (x, y) in counts.items() if x or y))
        if self.opts.verify_base_url:
            self._verify_http(dst_slug, sum(y for _, y in counts.values()))
        if bad:
            raise VerificationFailed("mismatch in " + ", ".join(bad))
        return counts

    def _verify_http(self, slug: str, expected_points: int) -> None:
        import urllib.request

        base = self.opts.verify_base_url.rstrip("/")
        url = f"{base}/dataset/slug/{quote(slug)}/data/bounds"
        req = urllib.request.Request(url)
        if self.opts.verify_api_key:
            req.add_header("Authorization", f"Bearer {self.opts.verify_api_key}")
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 — operator-supplied URL
            body = json.loads(resp.read().decode("utf-8"))
        total = int(body.get("total") or 0)
        self.log(f"verify http: bounds total={total}")
        if expected_points and total == 0:
            raise VerificationFailed("the target deployment serves no points for the copy")

    # ---- move: delete at the source ------------------------------------

    def delete_source(self, sid: int, src_slug: str, dst_slug: str, v2: bool) -> None:
        src, log = self.src, self.log
        S = src.table
        with src.engine.begin() as c:
            mt = S(f"metadata-table-{sid}")
            if mt is not None:
                mt.drop(c, checkfirst=True)
                src.forget_table(f"metadata-table-{sid}")
            cp, cv = S("concept_projection"), S("concept_projection_variant")
            if cp is not None:
                cids = [int(r[0]) for r in c.execute(sa.select(cp.c.id).where(cp.c.dataset_id == sid))]
                if cids and cv is not None:
                    c.execute(sa.delete(cv).where(cv.c.concept_projection_id.in_(cids)))
                c.execute(sa.delete(cp).where(cp.c.dataset_id == sid))
            cl = S("cluster_label")
            if cl is not None:
                c.execute(sa.delete(cl).where(cl.c.dataset_id == sid))
            if v2:
                self._purge_v2(c, sid)
            else:
                cen = S("centroid_embedding")
                if cen is not None:
                    c.execute(sa.delete(cen).where(cen.c.dataset_id == sid))
                for name in ("reduced_topic", "reduced_object"):
                    t = S(name)
                    c.execute(sa.delete(t).where(t.c.dataset_id == sid))
                obj, ta = S("object"), S("topic_association_table")
                oids = [int(r[0]) for r in c.execute(sa.select(obj.c.id).where(obj.c.dataset_id == sid))]
                for chunk in chunked(oids, 5000):
                    c.execute(sa.delete(ta).where(ta.c.object_id.in_(chunk)))
                c.execute(sa.delete(S("topic")).where(S("topic").c.dataset_id == sid))
                c.execute(sa.delete(obj).where(obj.c.dataset_id == sid))
            assoc, red = S("reducer_association_table"), S("reducer")
            rids = [int(r[0]) for r in c.execute(sa.select(assoc.c.reducer_id).where(assoc.c.dataset_id == sid))]
            c.execute(sa.delete(assoc).where(assoc.c.dataset_id == sid))
            if rids:
                still_used = {int(r[0]) for r in c.execute(sa.select(assoc.c.reducer_id).where(assoc.c.reducer_id.in_(rids)))}
                orphan = [r for r in rids if r not in still_used]
                if orphan:
                    c.execute(sa.delete(red).where(red.c.id.in_(orphan)))
            c.execute(sa.delete(S("dataset")).where(S("dataset").c.id == sid))
        log(f"deleted dataset {sid} rows on {src.label}")
        prefixes = []
        if v2:
            prefixes += [f"v2/raw/{sid}/", f"v2/projections/{sid}/"]  # id-keyed: never shared
        if self.shared_bucket and src_slug == dst_slug:
            log("bucket: slug prefixes are shared with the copy; left in place")
        else:
            prefixes += [f"data/{src_slug}/", f"thumbnails/{src_slug}/"]
        n = 0
        for prefix in prefixes:
            for key, _ in list(src.bucket.list(prefix)):
                src.bucket.delete(key)
                n += 1
        log(f"bucket: deleted {n} source objects")

    def _purge_v2(self, c: sa.Connection, sid: int) -> None:
        """The order of shared/database/v2/purge.py, on reflected tables."""
        S = self.src.table
        item, cs, ch = S("item"), S("chunk_set"), S("chunk")
        item_ids = sa.select(item.c.id).where(item.c.dataset_id == sid)
        cs_ids = sa.select(cs.c.id).where(cs.c.item_id.in_(item_ids))
        ch_ids = sa.select(ch.c.id).where(ch.c.chunk_set_id.in_(cs_ids))
        sp = S("embedding_space")
        sp_ids = sa.select(sp.c.id).where(sp.c.dataset_id == sid)
        pr = S("projection")
        pr_ids = sa.select(pr.c.id).where(pr.c.dataset_id == sid)
        pp = S("projection_point")
        c.execute(sa.delete(pp).where(pp.c.projection_id.in_(pr_ids)))
        c.execute(sa.delete(pr).where(pr.c.dataset_id == sid))
        ce, ie = S("chunk_embedding"), S("item_embedding")
        c.execute(sa.delete(ce).where(ce.c.chunk_id.in_(ch_ids)))
        c.execute(sa.delete(ie).where(ie.c.item_id.in_(item_ids)))
        c.execute(sa.delete(ch).where(ch.c.chunk_set_id.in_(cs_ids)))
        c.execute(sa.delete(cs).where(cs.c.item_id.in_(item_ids)))
        ts = S("topic_set")
        if ts is not None:
            tn, tm = S("topic_node"), S("topic_member")
            ts_ids = sa.select(ts.c.id).where(ts.c.dataset_id == sid)
            if tn is not None:
                tn_ids = sa.select(tn.c.id).where(tn.c.topic_set_id.in_(ts_ids))
                if tm is not None:
                    c.execute(sa.delete(tm).where(tm.c.topic_id.in_(tn_ids)))
                c.execute(sa.delete(tn).where(tn.c.topic_set_id.in_(ts_ids)))
            c.execute(sa.delete(ts).where(ts.c.dataset_id == sid))
        al = S("space_alignment")
        if al is not None:
            c.execute(sa.delete(al).where(al.c.space_a_id.in_(sp_ids) | al.c.space_b_id.in_(sp_ids)))
        mf = S("metadata_field")
        if mf is not None:
            c.execute(sa.delete(mf).where(mf.c.dataset_id == sid))
        for name, col in (("item_topic_extraction", "item_id"), ("item_version", "item_id")):
            t = S(name)
            if t is not None:
                c.execute(sa.delete(t).where(t.c[col].in_(item_ids)))
        c.execute(sa.delete(item).where(item.c.dataset_id == sid))
        c.execute(sa.delete(sp).where(sp.c.dataset_id == sid))
        so = S("source")
        c.execute(sa.delete(so).where(so.c.dataset_id == sid))
        for name in ("job", "dataset_event", "dataset_event_seq"):
            t = S(name)
            if t is not None:
                c.execute(sa.delete(t).where(t.c.dataset_id == sid))

    # ---- orchestration --------------------------------------------------

    def run(self) -> Result:
        src_row, res = self.plan()
        sid = int(src_row["id"])
        v2 = is_v2(src_row.get("settings"))
        if self.opts.dry_run:
            self.log("dry run: nothing written")
            return res
        if res.skipped_identical:
            self.log(f"dataset {sid} already exists on {self.dst.label} as {res.target_id}; nothing to do")
            return res
        src_slug = src_row["slug"]
        if res.already_present:
            new_id = int(res.target_id)
            maps = self.maps_for_existing(sid, new_id, v2)
            self.log(f"rows already copied as dataset {new_id}; syncing the bucket and verifying")
        else:
            owner = self._owner or self.resolve_owner(src_row)
            maps = self.copy_rows(src_row, res.target_slug, owner)
            new_id = maps.dataset[1]
            res.created_rows = True
            res.target_id = new_id
        res.bucket = self.sync_bucket(sid, src_slug, res.target_slug, maps)
        res.counts = self.verify(sid, new_id, res.target_slug, res.bucket)
        res.verified = True
        if self.opts.mode == "move":
            self.delete_source(sid, src_slug, res.target_slug, v2)
            res.moved = True
        return res


LEGACY_COUNTED = ("object", "topic", "reduced_object", "reduced_topic", "centroid_embedding",
                  "cluster_label", "concept_projection", "reducer_association_table")


def table_counts(dep: Deployment, dataset_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    with dep.engine.connect() as c:
        def count(stmt) -> int:
            return int(c.execute(stmt).scalar() or 0)

        def by_dataset(name: str) -> Optional[int]:
            t = dep.table(name)
            return None if t is None else count(sa.select(sa.func.count()).select_from(t).where(t.c.dataset_id == dataset_id))

        assoc = dep.table("reducer_association_table")
        own_reducers = sa.select(assoc.c.reducer_id).where(assoc.c.dataset_id == dataset_id)
        for name in LEGACY_COUNTED:
            if name == "reducer_association_table":
                out["reducer"] = by_dataset(name) or 0
            elif name in ("reduced_object", "reduced_topic"):
                # Only rows whose reducer belongs to the dataset: a source can
                # carry stale rows on another dataset's reducer (seen in the
                # wild), and the copy deliberately leaves those behind.
                t = dep.table(name)
                out[name] = count(sa.select(sa.func.count()).select_from(t).where(
                    t.c.dataset_id == dataset_id, t.c.reducer_id.in_(own_reducers)))
            else:
                n = by_dataset(name)
                if n is not None:
                    out[name] = n
        ta, obj = dep.table("topic_association_table"), dep.table("object")
        out["topic_association"] = count(
            sa.select(sa.func.count()).select_from(ta.join(obj, ta.c.object_id == obj.c.id)).where(obj.c.dataset_id == dataset_id))
        cv, cp = dep.table("concept_projection_variant"), dep.table("concept_projection")
        if cv is not None and cp is not None:
            out["concept_projection_variant"] = count(
                sa.select(sa.func.count()).select_from(cv.join(cp, cv.c.concept_projection_id == cp.c.id)).where(cp.c.dataset_id == dataset_id))
        mt = dep.table(f"metadata-table-{dataset_id}")
        out["metadata"] = count(sa.select(sa.func.count()).select_from(mt)) if mt is not None else 0

        # v2 plane (present on both engines' deployments; 0 for legacy datasets)
        item = dep.table("item")
        if item is not None:
            item_ids = sa.select(item.c.id).where(item.c.dataset_id == dataset_id)
            for name in ("source", "embedding_space", "item", "metadata_field", "projection", "topic_set"):
                n = by_dataset(name)
                if n is not None:
                    out[name] = n
            for name, col in (("item_version", "item_id"), ("chunk_set", "item_id"), ("item_embedding", "item_id"),
                              ("item_topic_extraction", "item_id")):
                t = dep.table(name)
                if t is not None:
                    out[name] = count(sa.select(sa.func.count()).select_from(t).where(t.c[col].in_(item_ids)))
            cs, ch, ce = dep.table("chunk_set"), dep.table("chunk"), dep.table("chunk_embedding")
            if cs is not None and ch is not None:
                cs_ids = sa.select(cs.c.id).where(cs.c.item_id.in_(item_ids))
                out["chunk"] = count(sa.select(sa.func.count()).select_from(ch).where(ch.c.chunk_set_id.in_(cs_ids)))
                if ce is not None:
                    ch_ids = sa.select(ch.c.id).where(ch.c.chunk_set_id.in_(cs_ids))
                    out["chunk_embedding"] = count(sa.select(sa.func.count()).select_from(ce).where(ce.c.chunk_id.in_(ch_ids)))
            pr, pp = dep.table("projection"), dep.table("projection_point")
            if pr is not None and pp is not None:
                pr_ids = sa.select(pr.c.id).where(pr.c.dataset_id == dataset_id)
                out["projection_point"] = count(sa.select(sa.func.count()).select_from(pp).where(pp.c.projection_id.in_(pr_ids)))
            ts, tn, tm = dep.table("topic_set"), dep.table("topic_node"), dep.table("topic_member")
            if ts is not None and tn is not None:
                ts_ids = sa.select(ts.c.id).where(ts.c.dataset_id == dataset_id)
                out["topic_node"] = count(sa.select(sa.func.count()).select_from(tn).where(tn.c.topic_set_id.in_(ts_ids)))
                if tm is not None:
                    tn_ids = sa.select(tn.c.id).where(tn.c.topic_set_id.in_(ts_ids))
                    out["topic_member"] = count(sa.select(sa.func.count()).select_from(tm).where(tm.c.topic_id.in_(tn_ids)))
            sp, al = dep.table("embedding_space"), dep.table("space_alignment")
            if sp is not None and al is not None:
                sp_ids = sa.select(sp.c.id).where(sp.c.dataset_id == dataset_id)
                out["space_alignment"] = count(sa.select(sa.func.count()).select_from(al).where(al.c.space_a_id.in_(sp_ids) | al.c.space_b_id.in_(sp_ids)))
    return out


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source-env", required=True, help="path to the source deployment's .env")
    ap.add_argument("--target-env", required=True, help="path to the target deployment's .env")
    ap.add_argument("--dataset", required=True, help="source dataset id or slug")
    ap.add_argument("--mode", choices=("copy", "move"), default="copy")
    ap.add_argument("--confirm-move", help="the source dataset id, required with --mode move")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    ap.add_argument("--owner-email", help="owner on the target (default: the source owner's email)")
    ap.add_argument("--slug", help="slug on the target (default: keep, suffix -2/-3… on collision)")
    ap.add_argument("--allow-incomplete", action="store_true", help="copy a dataset whose status is not 'complete'")
    ap.add_argument("--copy-password", action="store_true", help="create a missing owner WITH the source password hash (default: identity fields only, no password)")
    # The old default; kept so existing invocations still parse.
    ap.add_argument("--no-copy-password", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--batch-size", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=16, help="parallel object-store copies")
    ap.add_argument("--source-label", help="name recorded in settings.copied_from (default: from the env file name)")
    ap.add_argument("--target-label")
    ap.add_argument("--verify-base-url", help="the target deployment's API base, e.g. https://host/api, to fetch the copy's bounds")
    ap.add_argument("--verify-api-key", help="Bearer key for --verify-base-url (private datasets)")
    ap.add_argument("--log-names", action="store_true", help="include slugs, names and emails in the log (default: ids only)")
    ap.add_argument("--json", dest="json_out", help="write the result as JSON to this path")
    return ap


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    log = Log(names=args.log_names)
    opts = Options(
        dataset=args.dataset, mode=args.mode, dry_run=args.dry_run, owner_email=args.owner_email, slug=args.slug,
        allow_incomplete=args.allow_incomplete, copy_password=bool(args.copy_password) and not args.no_copy_password,
        batch_size=args.batch_size,
        workers=args.workers, verify_base_url=args.verify_base_url, verify_api_key=args.verify_api_key,
        confirm_move=args.confirm_move,
    )
    try:
        src = Deployment.from_env_file(args.source_env, args.source_label)
        dst = Deployment.from_env_file(args.target_env, args.target_label)
        res = Transfer(src, dst, opts, log).run()
    except Refused as exc:
        log(f"refused: {exc}")
        return 2
    except VerificationFailed as exc:
        log(f"VERIFICATION FAILED: {exc}")
        return 3
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(res.__dict__, fh, indent=2, default=str)
    if res.target_id and not args.dry_run:
        log(f"done: dataset {res.source_id} is dataset {res.target_id} on {dst.label}"
            + (" (moved)" if res.moved else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
