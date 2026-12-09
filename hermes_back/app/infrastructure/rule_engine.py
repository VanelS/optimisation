"""Moteur de règles – registre injecté (OCP + DIP).

Pour ajouter une règle : créer un fichier dans domain/rules/ et l'enregistrer
dans main.py. Ce fichier n'a jamais besoin d'être modifié.
  # app"""

from __future__ import annotations

import pandas as pd

from app.domain.models import RuleContext
from app.domain.ports import IRuleEngine
from app.domain.rules.base import Rule


class RuleEngine(IRuleEngine):
    """Applique une liste de Rule injectée – extensible sans modification (OCP)."""

    def __init__(self, rules: list[Rule]) -> None:
        self._rules = rules

    def apply(self, analysis_base: pd.DataFrame, context: RuleContext) -> list[dict]:
        anomalies: list[dict] = []
        for rule in self._rules:
            anomalies.extend(rule.apply(analysis_base, context))
        return anomalies
