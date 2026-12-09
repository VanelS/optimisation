"""Plafonds de dépense LLM - obligation n°4 de CLAUDE.md §13, côté backend.

Le hook `bash-guard.py` intercepte des COMMANDES SHELL : il ne voit rien de ce qui
part par l'API HTTP ou par l'UI. Le plafond dur du produit est donc ici, et c'est ce
que `.claude/couteux.txt` dit en tête de fichier.

Deux plafonds, et il en faut deux : `BUDGET_MAX_EUR_PER_RUN` seul se contourne en
lançant N exécutions sous le seuil unitaire. Le cumul journalier ferme cette porte.

Les appels sont journalisés en base : un plafond qui compte en mémoire redevient
vierge à chaque redémarrage du backend, donc ne plafonne rien.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.core import database
from app.core.utils_io import now_iso

logger = logging.getLogger(__name__)


class BudgetExceededError(RuntimeError):
    """La dépense dépasserait un plafond. Levée AVANT l'appel, jamais après.

    Après, l'argent est parti - et c'est exactement le sinistre que §13 existe pour
    empêcher. Le message porte les trois chiffres (déjà dépensé, estimé, plafond)
    parce qu'un refus sans montant ne permet pas de décider.
    """


@dataclass(frozen=True)
class BudgetLimits:
    """Les deux plafonds, en euros."""

    per_run: float
    per_day: float


def spent_today(path: Path) -> float:
    """Cumul dépensé depuis minuit UTC."""
    database.initialize_raw_db(path)
    day = datetime.now(UTC).date().isoformat()
    row = database.fetch_one(
        path,
        "SELECT COALESCE(SUM(cost_eur), 0) AS total FROM llm_calls WHERE called_at >= ?",
        (f"{day}T00:00:00+00:00",),
    )
    return float(row["total"]) if row is not None else 0.0


def spent_for_run(path: Path, run_id: str) -> float:
    """Cumul dépensé par une exécution."""
    database.initialize_raw_db(path)
    row = database.fetch_one(
        path,
        "SELECT COALESCE(SUM(cost_eur), 0) AS total FROM llm_calls WHERE run_id = ?",
        (run_id,),
    )
    return float(row["total"]) if row is not None else 0.0


def check_before_spending(
    path: Path,
    *,
    run_id: str,
    estimated_eur: float,
    limits: BudgetLimits,
) -> None:
    """Refuse AVANT l'appel si l'estimation ferait franchir un plafond."""
    already_run = spent_for_run(path, run_id)
    already_day = spent_today(path)

    if already_run + estimated_eur > limits.per_run:
        raise BudgetExceededError(
            f"plafond par exécution atteint : {already_run:.4f} € déjà dépensés + "
            f"{estimated_eur:.4f} € estimés > {limits.per_run:.2f} € "
            "(BUDGET_MAX_EUR_PER_RUN). Relever le plafond est une DÉCISION, pas un "
            "réglage : le contrôle s'arrête ici."
        )
    if already_day + estimated_eur > limits.per_day:
        raise BudgetExceededError(
            f"plafond journalier atteint : {already_day:.4f} € déjà dépensés aujourd'hui + "
            f"{estimated_eur:.4f} € estimés > {limits.per_day:.2f} € (BUDGET_MAX_EUR_PER_DAY)."
        )


def record_call(
    path: Path,
    *,
    run_id: str,
    model: str,
    purpose: str,
    tokens_in: int,
    tokens_out: int,
    cost_eur: float,
    cached: bool,
) -> None:
    """Journalise un appel - payé ou servi par le cache.

    Les appels CACHÉS sont journalisés avec `cost_eur = 0` plutôt qu'omis : c'est ce
    qui permet de mesurer ce que le cache a évité, donc de savoir si une
    optimisation a fait baisser la facture (CLAUDE.md §13.5).
    """
    database.initialize_raw_db(path)
    database.execute(
        path,
        "INSERT INTO llm_calls (run_id, model, purpose, tokens_in, tokens_out, cost_eur, "
        "cached, called_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            model,
            purpose,
            tokens_in,
            tokens_out,
            0.0 if cached else cost_eur,
            1 if cached else 0,
            now_iso(),
        ),
    )


def run_summary(path: Path, run_id: str) -> dict[str, float]:
    """Ce qu'une exécution a coûté et ce que le cache lui a évité."""
    database.initialize_raw_db(path)
    row = database.fetch_one(
        path,
        "SELECT COUNT(*) AS n_calls, "
        "COALESCE(SUM(CASE WHEN cached = 0 THEN 1 ELSE 0 END), 0) AS n_paid, "
        "COALESCE(SUM(cost_eur), 0) AS cost_eur FROM llm_calls WHERE run_id = ?",
        (run_id,),
    )
    if row is None:  # pragma: no cover - la table existe toujours après initialize
        return {"n_calls": 0.0, "n_paid": 0.0, "cost_eur": 0.0}
    return {
        "n_calls": float(row["n_calls"]),
        "n_paid": float(row["n_paid"]),
        "cost_eur": round(float(row["cost_eur"]), 6),
    }
