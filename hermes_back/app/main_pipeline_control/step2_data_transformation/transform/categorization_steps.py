"""Étapes de la catégorisation des écritures manuelles qu'une exécution choisit de jouer.

Seule responsabilité : dire quelles étapes sont choisies. La passe 1 l'est toujours ; les cinq autres sont décochées
par défaut et se cochent une à une. Le moteur (`manual_entries_categorization.apply_rules`) reçoit cette sélection ;
sans sélection (`None`), il garde son comportement historique.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any

PASS1 = "rules_pass1"
PASS2 = "rules_pass2"
Q1 = "q1"
ML = "ml"
AI = "ai"
PREEXISTING = "preexisting"
#: Les six étapes, dans l'ordre où elles sont jouées et présentées.
ORDER: tuple[str, ...] = (PASS1, PASS2, Q1, ML, AI, PREEXISTING)


#: Source de l'historique Q-1 : l'étape `q1` n'a de sens que si elle a été déposée.
Q1_SOURCE = "synthese_od_q1"


class StepSelectionError(ValueError):
    """La sélection demandée n'est pas valide : le message est montré à l'utilisateur."""


@dataclass(frozen=True)
class StepSelection:
    """Étapes cochées. La passe 1 n'a pas de champ : elle ne se décoche pas."""

    rules_pass2: bool = False
    q1: bool = False
    ml: bool = False
    ai: bool = False
    preexisting: bool = False

    def as_dict(self) -> dict[str, bool]:
        """Les six étapes et leur état, dans l'ordre : la forme écrite dans le résumé et dans l'audit."""
        return {step: step == PASS1 or bool(getattr(self, step)) for step in ORDER}


#: Choix par défaut : la passe 1 seule.
DEFAULT = StepSelection()
_OPTIONAL = frozenset(field.name for field in fields(StepSelection))


def parse(value: Any) -> StepSelection | None:
    """Sélection validée, ou `None` quand aucune n'est donnée (comportement historique du moteur).

    Accepte un dictionnaire `étape -> booléen` ; une étape absente est décochée. Refuse une étape inconnue, une
    valeur qui n'est pas un booléen et la passe 1 décochée.
    """
    if value is None or isinstance(value, StepSelection):
        return value
    if not isinstance(value, Mapping):
        raise StepSelectionError("La sélection des étapes doit associer chaque étape à vrai ou faux.")
    unknown = sorted(str(step) for step in value if step != PASS1 and step not in _OPTIONAL)
    if unknown:
        raise StepSelectionError(f"Étape de catégorisation inconnue : {', '.join(unknown)}.")
    if any(type(checked) is not bool for checked in value.values()):
        raise StepSelectionError("Chaque étape doit valoir vrai ou faux.")
    if value.get(PASS1) is False:
        raise StepSelectionError("La passe 1 ne peut pas être décochée.")
    return StepSelection(**{step: checked for step, checked in value.items() if step != PASS1})
