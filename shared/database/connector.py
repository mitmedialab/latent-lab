import os
import json
import logging
import pg8000.dbapi
import sqlalchemy
import pg8000
from sqlalchemy import event
from sqlalchemy.engine import Engine
from google.cloud.sql.connector import Connector, IPTypes
from google.oauth2 import service_account
from dotenv import load_dotenv
from threading import Lock

load_dotenv()
logger = logging.getLogger(__name__)


# Server-side guardrails so a hung Cloud SQL socket can't block the
# processing server forever. Both values are deliberately generous —
# legitimate transactions in this codebase do not span long compute
# (UMAP/HDBSCAN/LLM calls all run outside a session). See ADR-style note in
# `_writeback_variant_clusters` for the bug these protect against.
_STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "600000"))
_IDLE_IN_TX_TIMEOUT_MS = int(os.getenv("DB_IDLE_IN_TX_TIMEOUT_MS", "600000"))
# Client-side socket timeout: any single recv() that blocks longer than this
# raises, instead of hanging indefinitely on a half-open Cloud SQL connection.
# Tuned slightly longer than the statement timeout so the server-side abort
# normally lands first and surfaces a real error message.
_SOCKET_RECV_TIMEOUT_S = int(os.getenv("DB_SOCKET_RECV_TIMEOUT_S", "660"))


def _install_session_guards(dbapi_conn) -> None:
    """Set per-session timeouts + a socket recv timeout on a freshly opened
    pg8000 connection. Runs once per physical connection (engine 'connect'
    event), so the cost is negligible compared to checkout.

    The SETs run under driver-level autocommit: pg8000 implicitly opens a
    transaction on the first execute, and without a commit every fresh
    connection would enter the pool ALREADY inside an open transaction.
    Ordinary ORM traffic masks that (SQLAlchemy's begin/rollback discipline
    absorbs it), but a connection checked out with the AUTOCOMMIT isolation
    option cannot escape the pre-existing transaction — which made
    transaction-forbidden statements (CREATE/DROP DATABASE in
    sql/scripts/manage_db.py) fail with Postgres error 25001 under
    SQLAlchemy 2.x, breaking db-init on freshly built images. SET is
    transactional in Postgres, so a rollback would undo the guards;
    autocommit applies them session-level with nothing left open."""
    try:
        prev_autocommit = getattr(dbapi_conn, "autocommit", False)
        dbapi_conn.autocommit = True
        try:
            cur = dbapi_conn.cursor()
            try:
                cur.execute(f"SET statement_timeout = {_STATEMENT_TIMEOUT_MS}")
                cur.execute(
                    f"SET idle_in_transaction_session_timeout = {_IDLE_IN_TX_TIMEOUT_MS}"
                )
            finally:
                cur.close()
        finally:
            dbapi_conn.autocommit = prev_autocommit
    except Exception as e:
        # Don't poison the pool if a guard can't be set — log and continue.
        logger.warning(f"failed to set session timeouts: {e}")

    # pg8000 stores its socket as `_usock`. The Cloud SQL Python Connector
    # wraps it via the same attribute. Guard against either being absent on
    # future driver versions.
    sock = getattr(dbapi_conn, "_usock", None) or getattr(dbapi_conn, "sock", None)
    if sock is not None:
        try:
            sock.settimeout(_SOCKET_RECV_TIMEOUT_S)
        except Exception as e:
            logger.warning(f"failed to set socket timeout: {e}")

class PostgreSQLConnector:
    """Safe PostgreSQL connector with correct Cloud SQL pooling behavior."""

    _connector_lock = Lock()       # Prevent race condition
    _global_connector = None       # Shared Cloud SQL connector instance

    def __init__(self):
        self.engine: Engine | None = None

    # ---------------------------
    # Shared connector initializer
    # ---------------------------
    @classmethod
    def _get_cloudsql_connector(cls, credentials_json: str | None):
        """Return a SINGLE shared Connector() instance."""

        with cls._connector_lock:
            if cls._global_connector is None:
                if credentials_json:
                    creds = service_account.Credentials.from_service_account_info(
                        json.loads(credentials_json),
                        scopes=["https://www.googleapis.com/auth/cloud-platform"]
                    )
                    cls._global_connector = Connector(credentials=creds)
                    logger.info("Initialized global Cloud SQL connector with JSON credentials")
                else:
                    cls._global_connector = Connector()
                    logger.info("Initialized global Cloud SQL connector with ADC")

        return cls._global_connector

    # ---------------------------
    # Engine creator
    # ---------------------------
    def connect(self) -> Engine:
        if self.engine:
            return self.engine

        cfg = self._load_config()

        if cfg["local"]:
            self.engine = self._create_local_engine(cfg)
        else:
            self.engine = self._create_cloudsql_engine(cfg)

        return self.engine

    def _load_config(self):
        return {
            "local": os.getenv("DB_LOCAL", "false").lower() == "true",
            "host": os.getenv("DB_HOST"),
            "port": os.getenv("DB_PORT", "5432"),
            "user": os.getenv("DB_USER"),
            "password": os.getenv("DB_PASSWORD"),
            "name": os.getenv("DB_NAME"),
            "instance": os.getenv("DB_CONNECTION_NAME"),
            "ip_type": os.getenv("DB_IP_TYPE", "public").lower(),
            "credentials_json": os.getenv("GOOGLE_APPLICATION_CREDENTIALS_JSON"),
        }

    # ---------------------------
    # Local engine
    # ---------------------------
    def _create_local_engine(self, cfg):
        engine = sqlalchemy.create_engine(
            "postgresql+pg8000://",
            creator=lambda: pg8000.dbapi.connect(
                host=cfg["host"],
                port=int(cfg["port"]),
                user=cfg["user"],
                password=cfg["password"],
                database=cfg["name"],
            ),
            pool_size=20,
            max_overflow=40,       # Increased from 30 for consistency
            pool_recycle=180,       # Avoid stale connections
            pool_pre_ping=True,
        )
        event.listen(engine, "connect", lambda c, _r: _install_session_guards(c))
        return engine

    # ---------------------------
    # Cloud SQL engine
    # ---------------------------
    def _create_cloudsql_engine(self, cfg):

        if not cfg["instance"]:
            raise ValueError("DB_CONNECTION_NAME required for Cloud SQL")

        # Get shared connector (thread-safe)
        cloudsql_connector = self._get_cloudsql_connector(cfg["credentials_json"])

        ip_type = IPTypes.PRIVATE if cfg["ip_type"] == "private" else IPTypes.PUBLIC

        def getconn():
            return cloudsql_connector.connect(
                cfg["instance"],
                "pg8000",
                user=cfg["user"],
                db=cfg["name"],
                password=cfg["password"] if cfg["password"] else None,
                enable_iam_auth=False if cfg["password"] else True,
                ip_type=ip_type,
            )

        engine = sqlalchemy.create_engine(
            "postgresql+pg8000://",
            creator=getconn,
            pool_size=20,          # Increased from 10 for bulk operations
            max_overflow=40,       # Increased from 20
            pool_timeout=60,
            pool_recycle=180,      # Cloud SQL drops idle connections → keep <10 min
            pool_pre_ping=True,
        )
        event.listen(engine, "connect", lambda c, _r: _install_session_guards(c))
        return engine

    # ---------------------------
    # Cleanup
    # ---------------------------
    def close(self):
        if PostgreSQLConnector._global_connector:
            logger.info("Closing global Cloud SQL connector")
            PostgreSQLConnector._global_connector.close()
            PostgreSQLConnector._global_connector = None


# Global instance
_connector_instance = None

def connect() -> Engine:
    global _connector_instance
    if _connector_instance is None:
        _connector_instance = PostgreSQLConnector()
    return _connector_instance.connect()

def close_connector():
    global _connector_instance
    if _connector_instance:
        _connector_instance.close()
        _connector_instance = None
