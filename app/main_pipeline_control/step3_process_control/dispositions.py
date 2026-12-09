"""Rapprochement des anomalies avec les jugements déjà portés. Module PUR.

La lecture SQLite ne franchit jamais la frontière du juge : le nœud va chercher les
dispositions en base et les passe ici sous forme de DataFrame.
"""

import pandas as pd

from app import config_control as cc

EXPECTED_DISPOSITION_COLUMNS = ("identity_key", "rule_name", "judgment", "author", "created_at")


def attach_dispositions(df: pd.DataFrame, dispositions: pd.DataFrame) -> pd.DataFrame:
    """Ajoute les colonnes de disposition aux lignes déjà jugées.

    Le rapprochement porte sur (identity_key, rule_name) : une filiale dont on a
    accepté l'écart de 12 % en juillet ne doit pas voir son revenu négatif d'août
    passer inaperçu. Une disposition couvre UNE anomalie précise, pas une ligne
    en bloc.
    """
    result = df.copy()
    for column in cc.DISPOSITION_COLUMNS:
        result[column] = None

    if dispositions.empty or cc.COL_IDENTITY_KEY not in result.columns:
        return result

    missing = set(EXPECTED_DISPOSITION_COLUMNS) - set(dispositions.columns)
    if missing:
        raise ValueError(f"dispositions : colonnes manquantes {sorted(missing)}")

    # Jointure plutôt qu'affectations par position. Une boucle sur `iloc` dépend de
    # l'ordre des colonnes ET de l'ordre des lignes ; or la clé du rapprochement est
    # (identity_key, rule_name) et rien d'autre. Le merge dit exactement ça, il ne
    # se trompe pas de ligne si l'index n'est pas contigu, et il est linéaire au
    # lieu d'être quadratique.
    contributed = dispositions.drop_duplicates(subset=["identity_key", "rule_name"]).rename(
        columns={
            "judgment": cc.COL_DISPOSITION_JUDGMENT,
            "author": cc.COL_DISPOSITION_AUTHOR,
            "created_at": cc.COL_DISPOSITION_DATE,
        }
    )[["identity_key", "rule_name", *cc.DISPOSITION_COLUMNS]]

    merged = result.drop(columns=list(cc.DISPOSITION_COLUMNS)).merge(
        contributed,
        how="left",
        left_on=[cc.COL_IDENTITY_KEY, cc.COL_CONTROL_RULE],
        right_on=["identity_key", "rule_name"],
    )
    merged.index = result.index
    # SEULEMENT `rule_name`, qui vient du côté droit et n'a rien à faire dans le
    # résultat. Surtout PAS `identity_key` : c'est une colonne réservée de la trame
    # (cc.COL_IDENTITY_KEY), pas un artefact de jointure. pandas n'en produit qu'un
    # exemplaire parce que le nom est le même des deux côtés — la supprimer faisait
    # donc disparaître la clé métier de tout run où au moins une disposition existe,
    # c'est-à-dire de tous sauf le premier. L'artefact d'audit perdait alors ce qui
    # permet justement de rattacher une anomalie à son jugement.
    merged = merged.drop(columns=["rule_name"], errors="ignore")

    # Une absence de disposition doit s'écrire de la même façon dans les deux
    # chemins : `None`. Le merge produit NaN, la branche « aucune disposition »
    # produisait None — deux valeurs pour la même absence, donc deux comparaisons
    # à écrire partout en aval.
    for column in cc.DISPOSITION_COLUMNS:
        merged[column] = merged[column].astype("object").where(merged[column].notna(), None)
    return merged


def count_statuses(df: pd.DataFrame, declared_statuses: tuple[str, ...]) -> dict[str, int]:
    """Effectifs par statut, y compris personnalisés.

    Les statuts déclarés apparaissent même à zéro : une clé qui disparaît quand le
    compte tombe à zéro fait croire que le statut n'existe pas, et le total cesse
    de tomber juste dans la synthèse.
    """
    if cc.COL_CONTROL_STATUS not in df.columns:
        return dict.fromkeys(declared_statuses, 0)
    observed = df[cc.COL_CONTROL_STATUS].value_counts().to_dict()
    counts = {status: int(observed.get(status, 0)) for status in declared_statuses}
    for status, count in observed.items():
        counts.setdefault(str(status), int(count))
    return counts


def count_new_ko(df: pd.DataFrame) -> int:
    """« ko » sans disposition active — le chiffre que le contrôleur regarde.

    C'est ce nombre, et non le total, qui dit s'il y a du travail ce mois-ci.
    """
    if cc.COL_CONTROL_STATUS not in df.columns:
        return 0
    is_ko = df[cc.COL_CONTROL_STATUS] == cc.STATUS_KO
    if cc.COL_DISPOSITION_JUDGMENT not in df.columns:
        return int(is_ko.sum())
    return int((is_ko & df[cc.COL_DISPOSITION_JUDGMENT].isna()).sum())
