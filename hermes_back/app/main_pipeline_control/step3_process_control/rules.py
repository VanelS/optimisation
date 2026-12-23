"""Application des règles métier. Module PUR.

La première règle qui matche gagne : l'ordre de déclaration est l'ordre de priorité.

Écarté : « le statut le plus sévère gagne ». Plus intuitif au premier abord, mais ça
oblige à évaluer toutes les règles pour chaque ligne, ça rend `control_rule` ambigu
(laquelle citer ?), et surtout ça impose une hiérarchie universelle des statuts — or
l'utilisateur peut en déclarer d'autres que les trois de base.
"""
import datetime
from typing import Any
import pandas as pd
from app import config_control as cc
from app.core.utils_hash import business_identity_key
from app.main_pipeline_control.models.control_params import Condition, Operator, ProcessControlParams, Rule
class MissingColumnError(KeyError):
    """Une règle référence une colonne absente du DataFrame.

    Erreur FATALE, jamais un prédicat faux : un masque vide ferait tomber toutes les
    lignes en default_status, donc « ok », donc un contrôle qui ne contrôle rien et
    le dit vert (règle du vide : zéro ko sur zéro ligne).
    """
class NonUniqueIdentityError(ValueError):
    """Les identity_columns ne suffisent pas à identifier une ligne.

    Une disposition posée sur une clé en double s'appliquerait à plusieurs
    anomalies distinctes.
    """
def _require_column(df: pd.DataFrame, column: str, context: str) -> pd.Series:
    if column not in df.columns:
        raise MissingColumnError(f"{context} : colonne {column!r} absente. Colonnes présentes : {sorted(df.columns.tolist())}")
    series = df[column]
    if isinstance(series, pd.DataFrame):
        raise MissingColumnError(
            f"{context} : colonne {column!r} présente en double. Un nom dupliqué rend le masque bidimensionnel et le résultat faux."
        )
    return series
def _apply_condition(df: pd.DataFrame, cond: Condition, context: str) -> pd.Series:
    """Évalue un prédicat élémentaire et renvoie un masque booléen.

    Toute comparaison sur une valeur manquante est fausse — comportement pandas
    conservé délibérément. Une ligne dont la colonne testée est vide ne matche donc
    aucune règle de comparaison et tombe en default_status : c'est arbitrable par
    une règle `is_null` placée en tête.
    """
    # The additive categorization review flag is absent from persisted legacy rows.
    if cond.column == "categorization_review_required" and cond.column not in df.columns:
        series = pd.Series(False, index=df.index)
    else:
        series = _require_column(df, cond.column, context)
    op = cond.op
    if op is Operator.IS_NULL:
        return series.isna()
    if op is Operator.NOT_NULL:
        return series.notna()
    if op in {Operator.COL_EQ, Operator.COL_LT, Operator.COL_GT}:
        other = _require_column(df, str(cond.other_column), context)
        comparisons = {
            Operator.COL_EQ: series.eq,
            Operator.COL_LT: series.lt,
            Operator.COL_GT: series.gt,
        }
        return comparisons[op](other).fillna(False).astype(bool)
    return _apply_condition_with_value(series, cond)
def _apply_condition_with_value(series: pd.Series, cond: Condition) -> pd.Series:
    """Les opérateurs qui comparent à un littéral."""
    op, value = cond.op, cond.value
    if op in {Operator.CONTAINS, Operator.STARTS_WITH, Operator.MATCHES}:
        text = series.astype("string").str.slice(0, 4096)
        methods = {
            Operator.CONTAINS: lambda: text.str.contains(str(value), regex=False, na=False),
            Operator.STARTS_WITH: lambda: text.str.startswith(str(value), na=False),
            Operator.MATCHES: lambda: text.str.match(str(value), na=False),
        }
        return methods[op]().fillna(False).astype(bool)
    scalars = {
        Operator.EQ: series.eq,
        Operator.NE: series.ne,
        Operator.LT: series.lt,
        Operator.LE: series.le,
        Operator.GT: series.gt,
        Operator.GE: series.ge,
    }
    if op in scalars:
        # `& series.notna()` est indispensable et vaut pour TOUS les comparateurs.
        # pandas traite `ne` à part : `NaN != 10` vaut True, alors que `NaN < 10`
        # vaut False. Sans ce masque, une ligne au montant vide serait attrapée par
        # une règle `ne` et ignorée par une règle `lt` — le contrat annoncé
        # (« une comparaison sur une valeur manquante est fausse »)
        # ne serait vrai que pour cinq opérateurs sur six. Même piège qu'en SQL,
        # où `NULL <> 10` vaut NULL et non TRUE ; c'est le rôle de `is_null`.
        return (scalars[op](value) & series.notna()).fillna(False).astype(bool)
    if op is Operator.BETWEEN:
        return series.between(value[0], value[1], inclusive="both").fillna(False).astype(bool)
    if op is Operator.BETWEEN_EXCLUSIVE:
        return series.between(value[0], value[1], inclusive="neither").fillna(False).astype(bool)
    if op is Operator.IN:
        return series.isin(list(value))
    return ~series.isin(list(value))
def _readable(value: Any) -> str:
    """Une valeur telle qu'elle doit apparaître dans un libellé d'anomalie.

    Le `repr` est VOULU : il met les chaînes entre guillemets, ce qui distingue le
    nombre 0 de la chaîne « 0 » — deux causes d'anomalie très différentes.

    Ce qui ne l'est pas, c'est le type. Depuis numpy 2, `repr(np.int64(-50))` rend
    « np.int64(-50) », et ce libellé est lu par un contrôleur puis imprimé dans le
    rapport PDF : il se mettrait à parler de types Python. `.item()` ramène au
    scalaire natif ; les dates passent en ISO, où leur `repr` dirait
    « Timestamp('2026-07-01 00:00:00') ».
    """
    if hasattr(value, "item"):  # scalaire numpy
        value = value.item()
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    return repr(value)
def _label(cond: Condition, series: pd.Series, index: Any) -> str:
    """Libellé lisible d'une condition qui a mordu.

    Sans lui, un « ko » oblige à rejouer la règle mentalement pour comprendre
    laquelle des conditions a mordu.
    """
    value = series.get(index, "?")
    if cond.op in {Operator.IS_NULL, Operator.NOT_NULL}:
        return f"{cond.column} {cond.op.value}"
    if cond.other_column:
        return f"{cond.column}={_readable(value)} {cond.op.value} {cond.other_column}"
    return f"{cond.column}={_readable(value)} {cond.op.value} {_readable(cond.value)}"
def _rule_mask(df: pd.DataFrame, rule: Rule, *, condition_masks: list[pd.Series] | None = None) -> pd.Series:
    """Masque d'une règle entière, selon son mode de composition."""
    context = f"règle {rule.name!r}"
    masks = [_apply_condition(df, c, context) for c in rule.conditions]
    if condition_masks is not None:
        condition_masks.extend(masks)
    combined = masks[0]
    if rule.mode == "any_of":
        for m in masks[1:]:
            combined = combined | m
        return combined
    for m in masks[1:]:
        combined = combined & m
    return combined if rule.mode == "all_of" else ~combined
def rule_predicate(df: pd.DataFrame, rule: Rule) -> pd.Series:
    """Écritures qu'une règle retient, prise seule : sans l'ordre des règles ni le « première qui matche gagne ».

    Pour qui annonce ce qu'une règle va trouver (les contrôles de cohérence de l'enrichissement) : même évaluation
    que le juge, donc pas d'écart entre le décompte annoncé et le statut jugé.
    """
    return _rule_mask(df, rule)
def _row_detail(df: pd.DataFrame, rule: Rule, index: pd.Index) -> pd.Series:
    """Construit `control_detail` pour les lignes retenues par une règle.

    Each condition is evaluated once on the whole frame (elementwise, so the same answer per row as on a one-row
    frame), then the text of each row is written by `_label`, exactly as the row-by-row computation wrote it.
    """
    if rule.mode == "none_of":
        label = f"aucune de : {', '.join(c.column + ' ' + c.op.value for c in rule.conditions)}"
        return pd.Series(label, index=index, dtype="object")
    if not df.index.is_unique:
        return _row_detail_by_row(df, rule, index)
    bitten = []
    for cond in rule.conditions:
        flags = _apply_condition(df, cond, rule.name).loc[index].to_numpy(dtype=bool)
        # The column is read only if the condition bites somewhere (an absent review flag never does).
        bitten.append((cond, df[cond.column] if flags.any() else pd.Series(dtype="object"), flags))
    separator = " et " if rule.mode == "all_of" else " ; "
    details = [
        separator.join(_label(cond, series, idx) for cond, series, flags in bitten if flags[position])
        for position, idx in enumerate(index)
    ]
    return pd.Series(details, index=index, dtype="object")
def _row_detail_by_row(df: pd.DataFrame, rule: Rule, index: pd.Index) -> pd.Series:
    """The reference computation, one row at a time (index with repeated labels, and tests)."""
    if rule.mode == "none_of":
        label = f"aucune de : {', '.join(c.column + ' ' + c.op.value for c in rule.conditions)}"
        return pd.Series(label, index=index, dtype="object")
    details: list[str] = []
    for idx in index:
        bites = [
            _label(cond, df[cond.column], idx) for cond in rule.conditions if bool(_apply_condition(df.loc[[idx]], cond, rule.name).iloc[0])
        ]
        details.append(" et ".join(bites) if rule.mode == "all_of" else " ; ".join(bites))
    return pd.Series(details, index=index, dtype="object")
def _compute_identity(df: pd.DataFrame, columns: list[str]) -> pd.Series:
    """Clé métier de chaque ligne, avec désambiguïsation automatique des doublons.

    Quand les *identity_columns* ne suffisent pas à distinguer chaque ligne, un
    compteur interne (``_dup_seq``) est injecté dans le dictionnaire haché afin de
    rendre chaque clé unique.  Ce compteur n'apparaît dans aucune colonne du
    DataFrame : il ne sert qu'au calcul du hash et reste donc invisible pour
    l'utilisateur et le front.
    """
    for column in columns:
        _require_column(df, column, "identity_columns")
    keys = df[columns].apply(lambda row: business_identity_key(row.to_dict()), axis=1)
    if keys.duplicated().any():
        # Désambiguïsation : pour chaque groupe de doublons, on recalcule le hash
        # en ajoutant un compteur séquentiel (_dup_seq) au dictionnaire d'entrée.
        # La première occurrence garde _dup_seq=0, la deuxième _dup_seq=1, etc.
        seq = keys.groupby(keys).cumcount()
        needs_fix = seq > 0
        keys[needs_fix] = df.loc[needs_fix, columns].apply(
            lambda row, _seq=seq: business_identity_key({**row.to_dict(), "_dup_seq": int(_seq.loc[row.name])}),
            axis=1,
        )
    return keys
def apply_control(df: pd.DataFrame, *, trace_observer: Any | None = None, **business_rules: Any) -> pd.DataFrame:
    """Applique les règles métier et ajoute les colonnes de statut.

    Appelée par dépaquetage du bloc « process_control » du JSON :
        apply_control(df, **params.process_control.model_dump())
    """
    params = ProcessControlParams.model_validate(business_rules)
    result = df.copy()
    result[cc.COL_CONTROL_STATUS] = params.default_status
    result[cc.COL_CONTROL_RULE] = None
    result[cc.COL_CONTROL_DETAIL] = None
    if params.identity_columns:
        result[cc.COL_IDENTITY_KEY] = _compute_identity(result, params.identity_columns)
    undecided = pd.Series(True, index=result.index)
    for rule_order, rule in enumerate(params.rules):
        condition_masks: list[pd.Series] | None = [] if trace_observer is not None else None
        predicate = _rule_mask(result, rule, condition_masks=condition_masks) if rule.enabled else None
        mask = predicate & undecided if predicate is not None else pd.Series(False, index=result.index)
        if trace_observer is not None:
            try:
                trace_observer.observe_rule(
                    rule_order=rule_order,
                    rule=rule,
                    predicate=predicate,
                    eligible=undecided,
                    assigned=mask,
                    status_before=result[cc.COL_CONTROL_STATUS],
                    conditions=condition_masks,
                )
            except (OSError, ValueError, TypeError, RuntimeError, LookupError) as error:
                trace_observer.fail(error)
                trace_observer = None
        if not rule.enabled:
            continue
        if not mask.any():
            continue
        matched_index = result.index[mask]
        result.loc[matched_index, cc.COL_CONTROL_STATUS] = rule.status
        result.loc[matched_index, cc.COL_CONTROL_RULE] = rule.name
        result.loc[matched_index, cc.COL_CONTROL_DETAIL] = _row_detail(result, rule, matched_index)
        undecided = undecided & ~mask
    return result
