"""
Hermès Back — Structured activity logging
==========================================
SQLite-backed action-level logging for all FastAPI endpoints.
14 actions, encodage base64 des données personnelles (conformité RGPD).
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

from app.utils.miscellaneous import str_to_base64

try:
    from loguru import logger  # type: ignore[import-untyped]
except ImportError:
    import logging as _logging

    logger = _logging.getLogger(__name__)  # type: ignore[assignment]


_raw = os.getenv("DATA_BASE_PATH", "")
_DATA_BASE_PATH = Path(_raw) if _raw else None

if _DATA_BASE_PATH:
    _DB_PATH = _DATA_BASE_PATH / "data" / "db" / "activity_logs.db"
else:
    # Valeur par défaut de secours si pas de variable d'environnement (dans le répertoire du script)
    _DB_PATH = Path(__file__).resolve().parent / "data" / "db" / "activity_logs.db"
_APP_NAME = os.getenv("APP_NAME", "HERMES")
_APP_VERSION = os.getenv("VERSION", "unknown")


class LogAction(str, Enum):
    """Actions loggables dans Hermès Back. PascalCase, verb-first."""

    Login = "Login"
    Logout = "Logout"
    RunCtrl012 = "RunCtrl012"
    UploadWorkbook = "UploadWorkbook"
    DeleteWorkbook = "DeleteWorkbook"
    UploadDatabase = "UploadDatabase"
    DeleteDatabase = "DeleteDatabase"
    CreateDataset = "CreateDataset"
    UpdateDataset = "UpdateDataset"
    DeleteDataset = "DeleteDataset"
    ExportLogs = "ExportLogs"
    DeleteLogs = "DeleteLogs"
    CreateControl = "CreateControl"
    DeleteControl = "DeleteControl"
    GenerateSql = "GenerateSql"
    StartExecution = "StartExecution"
    UpdatePlanning = "UpdatePlanning"
    OverridePlanningStep = "OverridePlanningStep"
    ClearPlanningStepOverride = "ClearPlanningStepOverride"
    UpdateSchedule = "UpdateSchedule"
    UpdateOccurrence = "UpdateOccurrence"


def init_logs_table() -> None:
    """Crée la table logs et ses index si inexistants (idempotent)."""
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(_DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            full_name TEXT,
            action TEXT NOT NULL,
            action_start_time TEXT NOT NULL,
            action_end_time TEXT,
            version TEXT,
            description TEXT
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_email ON logs(email)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_action ON logs(action)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_start_time ON logs(action_start_time)")
    conn.commit()
    conn.close()
    logger.info("Logs table initialized at %s", _DB_PATH)


def parse_usage_metadata(metadata: Any | None) -> dict[str, Any]:
    """Parse usage metadata from an LLM response object into a plain dict."""
    if metadata is None:
        return {}
    if isinstance(metadata, dict):
        return metadata
    result: dict[str, Any] = {}
    for attr in ("input_tokens", "output_tokens", "total_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        val = getattr(metadata, attr, None)
        if val is not None:
            result[attr] = val
    return result


# def parse_agent_usage(usage: Optional[Any]) -> Dict[str, Any]:
#     """Parse usage from an agent/chain response object into a plain dict."""
#     if usage is None:
#         return {}
#     if isinstance(usage, dict):
#         return usage
#     result: Dict[str, Any] = {}
#     for attr in ("input_tokens", "output_tokens", "total_tokens"):
#         val = getattr(usage, attr, None)
#         if val is not None:
#             result[attr] = val
#     return result


def merge_llm_usage(usages: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge a list of usage dicts into a single aggregated dict."""
    merged: dict[str, Any] = {}
    for usage in usages:
        for key, val in usage.items():
            if isinstance(val, (int, float)):
                merged[key] = merged.get(key, 0) + val
            elif key not in merged:
                merged[key] = val
    return merged


class LogService:
    def __init__(self, db_path: Path = _DB_PATH):
        self._db_path = db_path

    def _connect(self):
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_table(self) -> None:
        """Ensure the logs table exists (used when db_path differs from global _DB_PATH)."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                full_name TEXT,
                action TEXT NOT NULL,
                action_start_time TEXT NOT NULL,
                action_end_time TEXT,
                version TEXT,
                description TEXT
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_email ON logs(email)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_action ON logs(action)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_start_time ON logs(action_start_time)")
        conn.commit()
        conn.close()

    def add_log(
        self,
        email: str,
        full_name: str | None,
        action: LogAction | str,
        description: Any | None = None,
        version: str = "",
    ) -> int | None:
        try:
            # ✅ Sérialisation propre — toujours du JSON
            if isinstance(description, dict):
                desc_str = json.dumps(description, ensure_ascii=False)
            elif description is None:
                desc_str = json.dumps(
                    {
                        "app_name": _APP_NAME,
                        "version": _APP_VERSION,
                        "status": "Ongoing",
                    }
                )
            else:
                desc_str = str(description)

            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO logs
                    (email, full_name, action, action_start_time, version, description)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        email,
                        full_name,
                        action.value if isinstance(action, LogAction) else str(action),
                        datetime.now().isoformat(),
                        version or _APP_VERSION,
                        desc_str,
                    ),
                )
                log_id = cursor.lastrowid
            logger.debug("Log #{} : {} — {}", log_id, email, action)
            return log_id
        except Exception as exc:
            logger.error("Erreur add_log : {}", exc)
            return None

    def end_action(
        self,
        email: str,
        action: LogAction | str,
        description: Any | None = None,
    ) -> None:
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM logs WHERE email = ? AND action = ? ORDER BY action_start_time DESC, id DESC LIMIT 1",
                (email, action.value if isinstance(action, LogAction) else str(action)),
            )
            row = cursor.fetchone()
            if not row:
                logger.warning("No log entry found for %s/%s", email, action)
                conn.close()
                return
            log_id = row["id"]
            if isinstance(description, dict):
                desc_str = json.dumps(description, ensure_ascii=False)
            elif description is not None:
                desc_str = str(description)
            else:
                desc_str = None
            if desc_str is not None:
                cursor.execute(
                    "UPDATE logs SET action_end_time = ?, description = ? WHERE id = ?",
                    (datetime.now().isoformat(), desc_str, log_id),
                )
            else:
                cursor.execute("UPDATE logs SET action_end_time = ? WHERE id = ?", (datetime.now().isoformat(), log_id))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error("Error ending action for %s/%s: %s", email, action, e)

    def end_action_by_id(self, log_id: int | None, description: Any | None = None) -> None:
        if log_id is None:
            return
        try:
            if isinstance(description, dict):
                desc_str = json.dumps(description, ensure_ascii=False)
            elif description is not None:
                desc_str = str(description)
            else:
                desc_str = None
            conn = self._connect()
            cursor = conn.cursor()
            if desc_str is not None:
                cursor.execute(
                    "UPDATE logs SET action_end_time = ?, description = ? WHERE id = ?",
                    (datetime.now().isoformat(), desc_str, log_id),
                )
            else:
                cursor.execute("UPDATE logs SET action_end_time = ? WHERE id = ?", (datetime.now().isoformat(), log_id))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error("Error ending log #%s: %s", log_id, e)

    def get_logs(
        self,
        actions: list[str] | None = None,
        email: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
        search: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> dict[str, Any]:
        try:
            conn = self._connect()
            cursor = conn.cursor()

            conditions: list[str] = []
            params: list[Any] = []

            if actions:
                placeholders = ",".join("?" * len(actions))
                conditions.append(f"action IN ({placeholders})")
                params.extend(actions)

            if email:
                conditions.append("email LIKE ?")
                params.append(f"%{email}%")

            if from_date:
                conditions.append("action_start_time >= ?")
                params.append(from_date)

            if to_date:
                conditions.append("action_start_time <= ?")
                params.append(to_date)

            if search:
                conditions.append("(email LIKE ? OR full_name LIKE ? OR description LIKE ?)")
                params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

            where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

            # Count total
            count_sql = f"SELECT COUNT(*) FROM logs {where_clause}"
            cursor.execute(count_sql, params)
            total = cursor.fetchone()[0]

            # Fetch rows
            data_sql = f"SELECT * FROM logs {where_clause} ORDER BY action_start_time DESC LIMIT ? OFFSET ?"
            cursor.execute(data_sql, params + [limit, offset])
            rows = cursor.fetchall()
            conn.close()

            logs = []
            for row in rows:
                duration_ms = self._compute_duration_ms(
                    row["action_start_time"],
                    row["action_end_time"],
                )
                logs.append(
                    {
                        # --- Identité (RGPD : encodage base64) ---
                        "id": row["id"],
                        # Encodage base64 pour conformité RGPD
                        "email": row["email"] or "",
                        "username": str_to_base64(row["email"] or ""),
                        "full_name": str_to_base64(row["full_name"] or ""),
                        # --- Action ---
                        "action": row["action"],
                        "action_start_time": row["action_start_time"],
                        "action_end_time": row["action_end_time"],
                        "duration_ms": duration_ms,
                        # --- Contexte applicatif ---
                        "app_name": _APP_NAME,
                        "version": row["version"],
                        # --- Description brute ---
                        "description": row["description"],
                    }
                )

            return {"total": total, "limit": limit, "offset": offset, "logs": logs}
        except Exception as e:
            logger.error("Error fetching logs: %s", e)
            return {"total": 0, "limit": limit, "offset": offset, "logs": []}

    def get_logs_stats(self) -> dict[str, Any]:
        try:
            conn = self._connect()
            cursor = conn.cursor()

            # Total
            cursor.execute("SELECT COUNT(*) FROM logs")
            total = cursor.fetchone()[0]

            # Today count
            today = datetime.now().strftime("%Y-%m-%d")
            cursor.execute("SELECT COUNT(*) FROM logs WHERE action_start_time >= ?", (today,))
            today_count = cursor.fetchone()[0]

            # Per action
            cursor.execute("SELECT action, COUNT(*) as cnt FROM logs GROUP BY action")
            per_action: dict[str, int] = {row["action"]: row["cnt"] for row in cursor.fetchall()}

            # Daily counts for last 30 days
            thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            cursor.execute(
                "SELECT substr(action_start_time, 1, 10) as day, COUNT(*) as cnt FROM logs WHERE action_start_time >= ? GROUP BY day ORDER BY day",
                (thirty_days_ago,),
            )
            daily_counts: dict[str, int] = {row["day"]: row["cnt"] for row in cursor.fetchall()}

            conn.close()
            return {
                "total": total,
                "today_count": today_count,
                "per_action": per_action,
                "daily_counts": daily_counts,
            }
        except Exception as e:
            logger.error("Error fetching log stats: %s", e)
            return {"total": 0, "today_count": 0, "per_action": {}, "daily_counts": {}}

    def purge_old_logs(self, ttl_days: int = 90) -> int:
        """Supprime les logs plus anciens que `ttl_days` jours.

        Appelé au démarrage du serveur (lifespan) et exposé via DELETE /api/logs/purge.
        La durée de rétention est configurable via la variable d'environnement LOG_TTL_DAYS.
        """
        import os
        from datetime import timedelta

        effective_ttl = int(os.getenv("LOG_TTL_DAYS", str(ttl_days)))
        cutoff = (datetime.now(tz=None) - timedelta(days=effective_ttl)).isoformat()
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM logs WHERE action_start_time < ?", (cutoff,))
            deleted = cursor.rowcount
            conn.commit()
            conn.close()
            if deleted:
                logger.info(
                    "Rotation des logs : %s entrées supprimées (rétention %s j, avant %s)",
                    deleted,
                    effective_ttl,
                    cutoff[:10],
                )
            return deleted
        except Exception as e:
            logger.error("Erreur lors de la purge des logs : %s", e)
            return 0

    def delete_logs(self, from_date: str | None = None, to_date: str | None = None) -> int:
        try:
            conn = self._connect()
            cursor = conn.cursor()

            conditions: list[str] = []
            params: list[Any] = []

            if from_date:
                conditions.append("action_start_time >= ?")
                params.append(from_date)

            if to_date:
                conditions.append("action_start_time <= ?")
                params.append(to_date)

            where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""
            cursor.execute(f"DELETE FROM logs {where_clause}", params)
            deleted = cursor.rowcount
            conn.commit()
            conn.close()
            logger.info("Deleted %s log entries", deleted)
            return deleted
        except Exception as e:
            logger.error("Error deleting logs: %s", e)
            return 0

    def _compute_duration_ms(
        self,
        start: str | None,
        end: str | None,
    ) -> int | None:
        """Calcule la durée en millisecondes entre deux ISO datetime strings.

        Retourne None si l'un des deux est absent ou mal formé.
        """
        if not start or not end:
            return None

        def _parse_dt(s: str) -> datetime | None:
            for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
                try:
                    return datetime.strptime(s, fmt)
                except ValueError:
                    continue
            return None

        dt_start = _parse_dt(start)
        dt_end = _parse_dt(end)
        if dt_start is None or dt_end is None:
            return None
        return int((dt_end - dt_start).total_seconds() * 1000)


# Singleton – instance partagée dans toute l'application
log_service = LogService()
