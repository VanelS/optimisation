"""Seuils et conventions métier. Module PUR : aucun os.getenv, aucun load_dotenv.

C'est ce qui permet à src/eval/ (le juge) de l'importer sans devenir impur.
Ce qui vit ici ne change qu'avec un motif écrit ; ce qui change d'un
environnement à l'autre vit dans config.py.
"""

from typing import Final

# --- Statuts de base. L'utilisateur peut en déclarer d'autres. ---
STATUS_OK: Final = "ok"
STATUS_KO: Final = "ko"
STATUS_PENDING: Final = "pending"
BASE_STATUSES: Final = (STATUS_OK, STATUS_KO, STATUS_PENDING)

# --- Colonnes réservées : ni ciblables par une règle, ni supprimables par une
# transformation (contrat n°4 : colonnes réservées, ni ciblables ni supprimables). ---
COL_SOURCE_NAME: Final = "_source_name"
COL_SOURCE_SHEET: Final = "_source_sheet"
COL_SOURCE_ROW: Final = "_source_row"
COL_SOURCE_ROWS: Final = "_source_rows"
COL_IDENTITY_KEY: Final = "identity_key"
COL_CONTROL_STATUS: Final = "control_status"
COL_CONTROL_RULE: Final = "control_rule"
COL_CONTROL_DETAIL: Final = "control_detail"

TECHNICAL_IDENTITY_COLUMNS: Final = (COL_SOURCE_NAME, COL_SOURCE_SHEET, COL_SOURCE_ROW)
CONTROL_COLUMNS: Final = (COL_CONTROL_STATUS, COL_CONTROL_RULE, COL_CONTROL_DETAIL)
RESERVED_COLUMNS: Final = (
    *TECHNICAL_IDENTITY_COLUMNS,
    COL_SOURCE_ROWS,
    COL_IDENTITY_KEY,
    *CONTROL_COLUMNS,
)

# --- Colonnes ajoutées quand une disposition existe. ---
COL_DISPOSITION_JUDGMENT: Final = "disposition_judgment"
COL_DISPOSITION_AUTHOR: Final = "disposition_author"
COL_DISPOSITION_DATE: Final = "disposition_date"
DISPOSITION_COLUMNS: Final = (
    COL_DISPOSITION_JUDGMENT,
    COL_DISPOSITION_AUTHOR,
    COL_DISPOSITION_DATE,
)

# --- Jugements possibles sur une anomalie. ---
JUDGMENT_ACCEPTED: Final = "accepted"
JUDGMENT_REJECTED: Final = "rejected"
JUDGMENT_TO_FOLLOW: Final = "to_follow"
JUDGMENTS: Final = (JUDGMENT_ACCEPTED, JUDGMENT_REJECTED, JUDGMENT_TO_FOLLOW)

# --- Nom sous lequel une source unique est exposée par défaut. ---
DEFAULT_SOURCE: Final = "data"

# --- Ingestion. ---
DEFAULT_HEADER_SEPARATOR: Final = " / "
DEFAULT_VOLUME_TOLERANCE: Final = 0.20
"""Écart de volume toléré avant échec. Une égalité stricte échouerait tous les mois
sur un contrôle mensuel, et on apprendrait à ignorer l'alerte - le pire résultat
possible pour un garde-fou."""

TOTAL_ROW_PATTERN: Final = r"^\s*(TOTAL|SOUS-TOTAL|TOTAUX)"

# --- Statut d'exécution en base. ---
EXEC_QUEUED: Final = "queued"
EXEC_RUNNING: Final = "running"
EXEC_SUCCEEDED: Final = "succeeded"
EXEC_FAILED: Final = "failed"
EXEC_TERMINAL_STATUSES: Final = (EXEC_SUCCEEDED, EXEC_FAILED)

# --- Envoi. ---
SEND_SENT: Final = "sent"
SEND_SKIPPED: Final = "skipped"
SEND_FAILED: Final = "failed"
