"""Résolution et validation de la source Section Setting pour l'assistant V1.

Responsabilités :
  - Sélectionner le dernier run ``succeeded`` exploitable pour ``section_setting``
    (``processed_path`` valide, contenu lisible, contrat de données minimal).
  - Calculer l'empreinte SHA-256 du parquet pour détecter toute modification
    ultérieure.
  - Vérifier, à chaque tour, que la source figée d'une conversation V1 est
    toujours intègre avant d'autoriser l'envoi.

Ce module n'exécute AUCUN appel réseau et ne lit jamais de chemin fourni par
le client ou le LLM : les chemins sont toujours construits côté serveur depuis
le répertoire racine confiné.

Constantes publiques
--------------------
ASSISTANT_VERSION_V1 : str
    Valeur persistée dans ``ChatConversation.assistant_version`` pour toutes les
    conversations créées par ce module.
CAN_SEND_REASONS : frozenset[str]
    Codes de blocage possibles dans ``ChatConversation.can_send_reason``.
"""
from __future__ import annotations
import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
logger = logging.getLogger(__name__)
ASSISTANT_VERSION_V1 = "1"
CAN_SEND_REASONS: frozenset[str] = frozenset(
    {
        "source_missing",
        "source_changed",
        "source_incompatible",
        "pre_v1",
        "no_exploitable_run",
    }
)
_CONTROL_ID = "section_setting"
_PROCESSED_STEP = "processed"
# ---------------------------------------------------------------------------
# Dataclass de résultat
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ResolvedSource:
    """Source figée sélectionnée pour une nouvelle conversation V1."""
    run_id: str
    """run_id du run source sélectionné (peut être différent du run demandé)."""
    parquet_path: Path
    """Chemin absolu du parquet processed (pour chargement immédiat)."""
    artifact_rel: str
    """Chemin relatif depuis le répertoire du run (persisté dans la BDD)."""
    sha256: str
    """Empreinte SHA-256 hex du parquet."""
    started_at: str | None
    """Date/heure de lancement du run source (ISO-8601, pour affichage)."""
    control_date: str | None
    """Date métier du run source (pour affichage)."""
# ---------------------------------------------------------------------------
# SHA-256
# ---------------------------------------------------------------------------
def compute_sha256(path: Path) -> str:
    """Calcule le SHA-256 hex d'un fichier par blocs de 1 Mio."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
# ---------------------------------------------------------------------------
# Sélection du run exploitable
# ---------------------------------------------------------------------------
def _glob_processed_parquet(run_dir: Path) -> Path | None:
    """Retourne le dernier parquet ``processed`` trouvé, ou None."""
    matches = sorted(run_dir.glob(f"*_{_PROCESSED_STEP}_*.parquet"))
    return matches[-1] if matches else None
def _is_schema_compatible(parquet_path: Path) -> bool:
    """Vérifie que le parquet contient le minimum requis pour le contrat V1.

    Critères bloquants :
      - Colonne ``section_code`` présente.
      - Au moins une colonne de contrôle ``ctrl_*_ok`` présente.
      - Pas de ``section_code`` nul ou de doublons stricts de (section_code).

    En cas d'erreur de lecture, le parquet est considéré incompatible.
    """
    try:
        import pandas as pd
        df = pd.read_parquet(parquet_path, columns=None)
        if "section_code" not in df.columns:
            logger.debug("Parquet %s : colonne section_code absente", parquet_path.name)
            return False
        ctrl_cols = [c for c in df.columns if c.startswith("ctrl_") and c.endswith("_ok")]
        if not ctrl_cols:
            logger.debug("Parquet %s : aucune colonne ctrl_*_ok", parquet_path.name)
            return False
        # section_code ne doit pas être nul et doit être unique
        if df["section_code"].isna().any():
            logger.debug("Parquet %s : section_code contient des valeurs nulles", parquet_path.name)
            return False
        if df["section_code"].duplicated().any():
            logger.debug("Parquet %s : section_code contient des doublons", parquet_path.name)
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Parquet %s illisible : %s", parquet_path.name, exc)
        return False
def resolve_latest_exploitable_source(
    db_path: Path,
    untracked_dir: Path,
    *,
    max_candidates: int = 10,
) -> ResolvedSource | None:
    """Sélectionne le dernier run ``section_setting`` succeeded exploitable.

    Itère sur les ``max_candidates`` derniers runs succeeded par
    ``started_at DESC, run_id DESC`` et retourne le premier dont :
      - ``processed_path`` est renseigné **ou** un parquet peut être trouvé
        par glob dans le répertoire du run ;
      - le fichier existe et est confiné dans le répertoire du run ;
      - le contrat de données minimal est satisfait.

    Retourne ``None`` si aucun run exploitable n'est trouvé.
    """
    from app.core import repository
    from app.core.utils_io import confine, validate_identifier
    candidates = repository.list_executions(
        db_path,
        control_id=_CONTROL_ID,
        status=repository.STATUS_SUCCEEDED,
        limit=max_candidates,
    )
    for run in candidates:
        run_id: str = str(run["run_id"])
        control_id_val: str = str(run.get("control_id", ""))
        try:
            control_id_safe = validate_identifier(control_id_val, field="control_id")
        except Exception:  # noqa: BLE001
            continue
        if control_id_safe != _CONTROL_ID:
            continue
        run_dir = confine(untracked_dir, "runs", control_id_safe, run_id)
        # --- Résoudre le chemin du parquet ---
        parquet_path: Path | None = None
        processed_path_str: str | None = run.get("processed_path")
        if processed_path_str:
            candidate = Path(processed_path_str)
            try:
                # Confiner : le chemin doit rester dans run_dir
                rel = candidate.relative_to(run_dir)
                parquet_path = run_dir / rel
            except ValueError:
                logger.warning(
                    "run %s : processed_path '%s' hors du répertoire du run — glob fallback",
                    run_id,
                    processed_path_str,
                )
        if parquet_path is None:
            parquet_path = _glob_processed_parquet(run_dir)
        if parquet_path is None or not parquet_path.is_file():
            logger.debug("run %s : parquet introuvable, candidat ignoré", run_id)
            continue
        if not _is_schema_compatible(parquet_path):
            logger.info("run %s : schéma incompatible, candidat ignoré", run_id)
            continue
        # --- SHA-256 ---
        try:
            sha256 = compute_sha256(parquet_path)
        except OSError as exc:
            logger.warning("run %s : impossible de lire le parquet pour SHA-256 : %s", run_id, exc)
            continue
        artifact_rel = parquet_path.name
        logger.info(
            "Source V1 résolue : run=%s, fichier=%s, sha256=%s…",
            run_id,
            artifact_rel,
            sha256[:8],
        )
        return ResolvedSource(
            run_id=run_id,
            parquet_path=parquet_path,
            artifact_rel=artifact_rel,
            sha256=sha256,
            started_at=run.get("started_at"),
            control_date=run.get("control_date"),
        )
    logger.info("Aucun run section_setting succeeded exploitable trouvé")
    return None
# ---------------------------------------------------------------------------
# Vérification d'intégrité à chaque tour
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SourceCheckResult:
    """Résultat de la vérification d'intégrité de la source figée."""
    ok: bool
    """True si la source est intègre et l'envoi est autorisé."""
    reason: str | None
    """Code de blocage (None si ok=True)."""
    parquet_path: Path | None
    """Chemin résolu (None si source introuvable ou bloquée)."""
def check_conversation_source(
    conv: Any,
    untracked_dir: Path,
) -> SourceCheckResult:
    """Vérifie l'intégrité de la source figée d'une conversation V1.

    Args:
        conv: Instance ``ChatConversation`` (ORM).
        untracked_dir: Répertoire racine des artefacts non versionnés.

    Returns:
        ``SourceCheckResult`` avec ``ok=True`` si l'envoi est autorisé.
    """
    from app.core.utils_io import confine, validate_identifier
    # Conversations pré-V1 : lecture seule
    if conv.assistant_version is None:
        return SourceCheckResult(ok=False, reason="pre_v1", parquet_path=None)
    # Champs obligatoires
    if not conv.source_run_id or not conv.source_artifact_rel or not conv.source_sha256:
        logger.warning("Conversation V1 %s : métadonnées source incomplètes", conv.id)
        return SourceCheckResult(ok=False, reason="source_missing", parquet_path=None)
    try:
        control_id_safe = validate_identifier(_CONTROL_ID, field="control_id")
        run_dir = confine(untracked_dir, "runs", control_id_safe, conv.source_run_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Conversation %s : chemin non confinable : %s", conv.id, exc)
        return SourceCheckResult(ok=False, reason="source_missing", parquet_path=None)
    parquet_path = run_dir / conv.source_artifact_rel
    if not parquet_path.is_file():
        logger.info("Conversation %s : source %s introuvable", conv.id, parquet_path.name)
        return SourceCheckResult(ok=False, reason="source_missing", parquet_path=None)
    # Vérification SHA-256
    try:
        current_sha = compute_sha256(parquet_path)
    except OSError as exc:
        logger.warning("Conversation %s : lecture SHA-256 impossible : %s", conv.id, exc)
        return SourceCheckResult(ok=False, reason="source_missing", parquet_path=None)
    if current_sha != conv.source_sha256:
        logger.warning(
            "Conversation %s : empreinte source modifiée (attendu %s…, obtenu %s…)",
            conv.id,
            conv.source_sha256[:8],
            current_sha[:8],
        )
        return SourceCheckResult(ok=False, reason="source_changed", parquet_path=None)
    return SourceCheckResult(ok=True, reason=None, parquet_path=parquet_path)
