"""Configuration centralisée de la base de données.
Gère deux approches complémentaires :
1. SQLAlchemy ORM pour le modèle de données legacy (engine, sessions, Base)
2. SQLite3 natif pour l'accès direct à hermes.db (connexion par thread)
⚠️ Les sessions SQLAlchemy sont synchrones. Les routes qui en dépendent se déclarent `def`, jamais `async def`.
"""
import sqlite3
import threading
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from app.config import settings
# --- Base : classe parente de tous les modèles ---
class Base(DeclarativeBase):
    pass
# =============================================================================
# SQLAlchemy ORM — Engine, Sessions, Modèles
# =============================================================================
def _create_engine(url: str) -> Engine:
    """Construit un moteur SQLAlchemy configuré."""
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        echo=settings.is_dev_mode,
    )
    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _record) -> None:
        """Configure le dialecte SQLite pour la performance et la fiabilité."""
        if not url.startswith("sqlite"):
            return
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()
    return engine
def creer_moteur(url: str) -> Engine:
    """Compatibility alias for the historical French factory name."""
    if url.startswith("sqlite:///:memory:"):
        from sqlalchemy.pool import StaticPool
        return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    return _create_engine(url)
# Instance globale du moteur
engine = _create_engine(settings.database_url)
# Usine à sessions SQLAlchemy
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)
def get_db() -> Generator[Session, None, None]:
    """Dépendance FastAPI : fournit une session SQLAlchemy par requête.
    La session est fermée automatiquement, même en cas d'exception.
    """
    with SessionLocal() as session:
        yield session
def init_db() -> None:
    """Crée le schéma au démarrage.
    Les modèles sont enregistrés sur la Base via app/models/__init__.py
    qui les importe au chargement du package. Aucun import local nécessaire ici.
    """
    import app.models  # noqa: F401 — déclenche l'enregistrement de tous les modèles
    Base.metadata.create_all(engine)
    _migrate_orm_tables(engine)
def _migrate_orm_tables(target_engine: Engine) -> None:
    """Migrations défensives pour les tables ORM (SQLAlchemy).
    ``create_all`` ne modifie pas les tables existantes. Cette fonction ajoute
    les colonnes manquantes de façon idempotente (ALTER TABLE ... ADD COLUMN),
    similaire au runner de migrations pour hermes.db.
    """
    import logging
    _log = logging.getLogger(__name__)
    _COLUMN_MIGRATIONS: list[tuple[str, str, str]] = [
        # (table, column, DDL type)
        ("chat_messages", "artifacts_json", "TEXT"),
        ("chat_messages", "audit_details_json", "TEXT"),
        # V1 section_setting — NULL sur les conversations pré-V1 (lecture seule).
        ("chat_conversations", "assistant_version", "TEXT"),
        ("chat_conversations", "source_run_id", "TEXT"),
        ("chat_conversations", "source_artifact_rel", "TEXT"),
        ("chat_conversations", "source_sha256", "TEXT"),
        ("chat_conversations", "can_send_reason", "TEXT"),
        ("encrypted_drafts", "label", "TEXT"),
    ]
    with target_engine.connect() as conn:
        for table, column, ddl_type in _COLUMN_MIGRATIONS:
            rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            existing_cols = {row[1] for row in rows}
            if existing_cols and column not in existing_cols:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")
                conn.commit()
                _log.info("ORM migration: added column %s.%s", table, column)
        # Nettoyage des doublons historiques sur encrypted_drafts s'il existe
        table_rows = conn.exec_driver_sql("PRAGMA table_info(encrypted_drafts)").fetchall()
        if table_rows:
            conn.exec_driver_sql("""
                DELETE FROM encrypted_drafts
                WHERE id NOT IN (
                    SELECT id FROM (
                        SELECT id,
                               ROW_NUMBER() OVER (
                                   PARTITION BY owner_sub, draft_type
                                   ORDER BY updated_at DESC, id DESC
                               ) as rn
                        FROM encrypted_drafts
                    ) WHERE rn = 1
                )
            """)
            conn.commit()
def checkpoint(target_engine: Engine | None = None) -> None:
    """Rapatrie le journal WAL dans le fichier principal (SQLite uniquement).
    Utile pour forcer la fusion des fichiers WAL après un run long.
    """
    target = target_engine or engine
    if not target.url.drivername.startswith("sqlite"):
        return
    try:
        with target.connect() as cx:
            cx.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:  # noqa: BLE001
        pass
# =============================================================================
# SQLite3 Natif — Accès direct par thread
# =============================================================================
# Utilisé pour l'accès bas niveau à hermes.db (budget, repository, etc.)
# Gère une connexion par thread avec WAL, busy_timeout, row_factory.
_local = threading.local()
def get_connection(path: Path) -> sqlite3.Connection:
    """Renvoie la connexion SQLite3 du thread courant, la créant au besoin.
    - Une connexion par thread (sqlite3 n'est pas thread-safe)
    - Configurée avec WAL, busy_timeout=5s, foreign keys activées
    - Cachée dans threading.local() pour isolation parfaite
    """
    cache: dict[str, sqlite3.Connection] = getattr(_local, "connections", None) or {}
    key = str(path)
    existing = cache.get(key)
    if existing is not None:
        return existing
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    cache[key] = conn
    _local.connections = cache
    return conn
# Chemins dont les migrations ont déjà été appliquées dans ce processus.
# Sans ce cache, chaque lecture (ex. le polling du statut d'un run) rouvrait une
# connexion et exécutait un CREATE TABLE + commit, donc une prise du verrou
# d'écriture SQLite en concurrence avec les écritures du run.
_migrated_paths: set[str] = set()
_migration_lock = threading.Lock()
def _forget_migrated(path: Path) -> None:
    """Oublie l'état migré d'un chemin (base supprimée ou recréée)."""
    with _migration_lock:
        _migrated_paths.discard(str(path))
def initialize_raw_db(path: Path) -> None:
    """Initialise la base SQLite3 en appliquant les migrations.
    Délègue au runner de migrations qui maintient une table schema_migrations
    et garantit l'idempotence de chaque migration. Les migrations ne sont jouées
    qu'une fois par processus et par chemin ; un échec n'est pas mémorisé.
    Si le fichier a été supprimé depuis, il est migré à nouveau.
    """
    from app.core.migrations.runner import run_migrations
    key = str(path)
    if key in _migrated_paths and not path.exists():
        _forget_migrated(path)
    if key not in _migrated_paths:
        with _migration_lock:
            if key not in _migrated_paths:
                run_migrations(path)
                _migrated_paths.add(key)
    # Ré-ouvre via get_connection pour que le thread courant dispose
    # de la connexion configurée (WAL, busy_timeout, row_factory).
    get_connection(path)
def close_all() -> None:
    """Ferme toutes les connexions SQLite3 du thread courant.
    Utile en test et à l'arrêt de l'application.
    """
    cache: dict[str, sqlite3.Connection] = getattr(_local, "connections", None) or {}
    for conn in cache.values():
        conn.close()
    _local.connections = {}
@contextmanager
def transaction(path: Path) -> Iterator[sqlite3.Connection]:
    """Gestionnaire de contexte : transaction SQLite3 sur le thread courant.
    Usage :
        with transaction(db_path) as conn:
            conn.execute("INSERT INTO ...", ...)
    """
    conn = get_connection(path)
    with conn:
        yield conn
def execute(path: Path, query: str, params: tuple[Any, ...] = ()) -> None:
    """Écriture simple en SQLite3 (with auto-commit)."""
    with transaction(path) as conn:
        conn.execute(query, params)
def fetch_all(path: Path, query: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    """Lecture de toutes les lignes SQLite3."""
    return list(get_connection(path).execute(query, params).fetchall())
def fetch_one(path: Path, query: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
    """Lecture d'une ligne SQLite3 au plus."""
    row: sqlite3.Row | None = get_connection(path).execute(query, params).fetchone()
    return row

