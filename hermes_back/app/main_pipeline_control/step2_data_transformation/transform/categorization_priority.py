"""Priorité entre la passe 2 et les étapes qui la suivent (Q-1, ML, IA).

Seule responsabilité : tenir les propositions de la passe 2 à part des résultats. Tant qu'elles sont à part, les
étapes suivantes voient la macro à sa valeur par défaut : elles ne sont donc pas influencées par la passe 2 et
traitent ces lignes comme toute ligne que la passe 1 n'a pas résolue. Une étape qui répond remplace la proposition ;
les propositions encore en place après la dernière étape sont écrites dans les résultats.

Aucune copie des données : seulement des listes de la taille du résultat, comme celles du moteur.
"""

from __future__ import annotations

from collections import Counter
from typing import Any


class Pass2Proposals:
    """Macros proposées par la passe 2, avec leur règle et leurs conflits, pour les lignes qu'elle pouvait traiter."""

    def __init__(self, size: int, default_category: str) -> None:
        self.default_category = default_category
        self.eligible = [False] * size
        self.macro = [default_category] * size
        self.rule_id: list[int | None] = [None] * size
        self.conflict = [False] * size
        self.macro_conflict = [False] * size
        #: Proposition encore en place : ni remplacée par une étape, ni écrite dans les résultats.
        self.standing = [False] * size
        #: Origine (`Q1`, `ML`, `AI`) de l'étape qui a remplacé la proposition, vide sinon.
        self.replaced_by = [""] * size

    def record(
        self, eligible: list[bool], macros: list[str], rule_ids: list[int | None], conflicts: list[bool], macro_conflicts: list[bool]
    ) -> None:
        """Retient ce que la passe 2 vient d'écrire dans ses tableaux de travail, pour ses seules lignes éligibles."""
        for idx, taken in enumerate(eligible):
            if not taken:
                continue
            self.eligible[idx] = True
            self.conflict[idx] = conflicts[idx]
            self.macro_conflict[idx] = macro_conflicts[idx]
            if macros[idx] != self.default_category:
                self.macro[idx] = macros[idx]
                self.rule_id[idx] = rule_ids[idx]
                self.standing[idx] = True

    def settle(self, result_macro: list[str], origin: str) -> list[int]:
        """Lignes dont la proposition vient d'être remplacée : une étape leur a donné une macro. Rend leurs positions."""
        replaced = [idx for idx, standing in enumerate(self.standing) if standing and result_macro[idx] != self.default_category]
        for idx in replaced:
            self.standing[idx] = False
            self.replaced_by[idx] = origin
        return replaced

    def overlay(self, macros: list[str]) -> list[str]:
        """Les macros telles que le résumé les montre : les résultats, plus les propositions encore en place."""
        return [self.macro[idx] if self.standing[idx] else macro for idx, macro in enumerate(macros)]

    def apply(
        self, result_macro: list[str], result_rule_id: list[int | None], result_conflict: list[bool], result_macro_conflict: list[bool]
    ) -> list[int]:
        """Écrit dans les résultats ce qui reste de la passe 2 : ses propositions en place et ses conflits non résolus."""
        kept = []
        for idx, eligible in enumerate(self.eligible):
            if not eligible or result_macro[idx] != self.default_category:
                continue
            result_conflict[idx] = self.conflict[idx]
            result_macro_conflict[idx] = self.macro_conflict[idx]
            if self.standing[idx]:
                result_macro[idx] = self.macro[idx]
                result_rule_id[idx] = self.rule_id[idx]
                self.standing[idx] = False
                kept.append(idx)
        return kept

    def summary(self) -> dict[str, Any]:
        """Compteurs du résumé : propositions, propositions gardées, remplacements par étape."""
        replaced = Counter(origin for origin in self.replaced_by if origin)
        proposed = sum(macro != self.default_category for macro in self.macro)
        return {"proposed": proposed, "kept": proposed - sum(replaced.values()), "replaced": dict(sorted(replaced.items()))}
