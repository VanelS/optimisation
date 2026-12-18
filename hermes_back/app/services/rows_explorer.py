"""Explorateur des lignes d'une exécution : toutes les colonnes, filtres et tri côté serveur, valeurs, export.

Le parquet jugé d'une exécution d'écritures manuelles fait couramment 150 000 à 200 000 lignes et plus de cent
colonnes. Le filtrer en mémoire avec pandas à chaque page relirait tout le fichier ; DuckDB l'interroge sur place
et ne lit que les colonnes demandées. Tout ce que reçoit cette couche depuis l'URL (colonnes, opérateurs,
valeurs) est vérifié contre le catalogue de l'exécution : aucun nom ni valeur n'entre dans le SQL autrement que
comme identifiant vérifié et cité, ou comme paramètre.

Le jugement affiché et filtré est le jugement COURANT (dispositions actives), comme sur la page de jugement, et
non celui figé dans le parquet au moment du run.
"""

from __future__ import annotations

import csv
import json
import math
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from app import config_control as cc
from app.main_pipeline_control.step4_action.postprocess import rows_catalog as catalog
from app.main_pipeline_control.step4_action.postprocess.rows_view import _clean

MAX_FILTERS = 40
MAX_FILTER_VALUES = 1000
MAX_TEXT = 200
MAX_VALUES_LIMIT = 200
_OPERATORS = frozenset({"in", "not_in", "contains", "between", "empty", "not_empty"})
_JUDGMENT = "__judgment"
_CACHE: dict[tuple[str, int, int], list[catalog.ColumnInfo]] = {}
_CACHE_LOCK = threading.Lock()


class ExplorerInputError(ValueError):
    """Paramètre refusé (colonne inconnue, opérateur, valeur) : réponse 422, sans détail sur le fichier."""


@dataclass(frozen=True)
class Filter:
    column: str
    op: str
    values: tuple[Any, ...] = ()
    minimum: Any = None
    maximum: Any = None
    include_empty: bool = False  # « (vide) » coché avec d'autres valeurs dans la liste


@dataclass(frozen=True)
class ExplorerQuery:
    status: str | None = None
    rule_name: str | None = None
    filters: Sequence[Filter] = ()
    sort: str | None = None
    desc: bool = False
    columns: Sequence[str] | None = None  # None : les colonnes visibles par défaut
    # Seulement les lignes que l'écran de jugement accepte : non OK, avec clé et règle, sans jugement actif.
    judgeable: bool = False


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _connect(parquet: Path) -> duckdb.DuckDBPyConnection:
    connection = duckdb.connect(":memory:")
    path = str(parquet).replace("'", "''")
    connection.execute(f"CREATE VIEW rows_raw AS SELECT * FROM read_parquet('{path}')")
    return connection


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
def _excel_dates(connection: duckdb.DuckDBPyConnection, schema: Sequence[tuple[str, str]]) -> list[str]:
    candidates = [name for name, type_name in schema if catalog.may_be_excel_date(name, catalog.kind_of(type_name))]
    if not candidates:
        return []
    parts = []
    for name in candidates:
        value = f"TRY_CAST({_quote(name)} AS DOUBLE)"
        parts.append(
            f"min({value}), max({value}), count(NULLIF(trim(CAST({_quote(name)} AS VARCHAR)), '')), count({value}), "
            f"count(CASE WHEN {value} = floor({value}) THEN 1 END)"
        )
    stats = connection.execute(f"SELECT {', '.join(parts)} FROM rows_raw").fetchone() or ()
    found = []
    for position, name in enumerate(candidates):
        minimum, maximum, non_null, numeric, integral = stats[position * 5 : position * 5 + 5]
        if catalog.is_excel_date(minimum, maximum, int(non_null or 0), int(numeric or 0), int(integral or 0)):
            found.append(name)
    return found


def catalog_for(parquet: Path) -> list[catalog.ColumnInfo]:
    """Catalogue des colonnes d'un parquet, gardé tant que le fichier ne change pas."""
    stat = parquet.stat()
    key = (str(parquet), stat.st_mtime_ns, stat.st_size)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
    if cached is not None:
        return cached
    with _connect(parquet) as connection:
        schema = [(str(row[0]), str(row[1])) for row in connection.execute("DESCRIBE rows_raw").fetchall()]
        columns = catalog.build_catalog(schema, _excel_dates(connection, schema))
    with _CACHE_LOCK:
        if len(_CACHE) > 32:
            _CACHE.clear()
        _CACHE[key] = columns
    return columns


def _expression(column: catalog.ColumnInfo) -> str:
    if column.name == catalog.DISPOSITION:
        return "coalesce(d.judgment, 'none')"
    if column.excel_date:
        value = f"TRY_CAST(r.{_quote(column.name)} AS DOUBLE)"
        return f"CASE WHEN {value} BETWEEN {catalog.EXCEL_DATE_MIN} AND {catalog.EXCEL_DATE_MAX} THEN DATE '1899-12-30' + CAST({value} AS INTEGER) END"
    return f"r.{_quote(column.name)}"


# ---------------------------------------------------------------------------
# Filtres
# ---------------------------------------------------------------------------
def _number(value: Any, label: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ExplorerInputError(f"{label} : nombre attendu") from None
    if not math.isfinite(number):
        raise ExplorerInputError(f"{label} : nombre attendu")
    return number


def _date(value: Any, label: str) -> str | None:
    if value is None or value == "":
        return None
    try:
        return pd.Timestamp(str(value)).date().isoformat()
    except (TypeError, ValueError):
        raise ExplorerInputError(f"{label} : date attendue (AAAA-MM-JJ)") from None


def _text(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ExplorerInputError(f"{label} : valeur texte ou nombre attendue")
    text = str(value)
    if len(text) > MAX_TEXT:
        raise ExplorerInputError(f"{label} : valeur trop longue")
    return text


def parse_filters(raw: str | None, columns: Sequence[catalog.ColumnInfo]) -> list[Filter]:
    """Filtres reçus en JSON, vérifiés colonne par colonne contre le catalogue de l'exécution."""
    if raw is None or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        raise ExplorerInputError("filters : JSON invalide") from None
    if not isinstance(data, list) or len(data) > MAX_FILTERS:
        raise ExplorerInputError(f"filters : liste d'au plus {MAX_FILTERS} filtres attendue")
    known = {column.name: column for column in columns}
    parsed = []
    for item in data:
        if not isinstance(item, dict):
            raise ExplorerInputError("filters : chaque filtre est un objet")
        name, op = item.get("column"), item.get("op")
        if not isinstance(name, str) or name not in known:
            raise ExplorerInputError("filters : colonne inconnue")
        if op not in _OPERATORS:
            raise ExplorerInputError("filters : opérateur inconnu")
        kind = known[name].kind
        if op in ("in", "not_in"):
            values = item.get("values")
            if not isinstance(values, list) or not values or len(values) > MAX_FILTER_VALUES:
                raise ExplorerInputError(f"filters : de 1 à {MAX_FILTER_VALUES} valeurs attendues")
            # `null` dans la liste désigne les cellules vides : seules, c'est le filtre « vide » / « non vide ».
            include_empty = any(value is None for value in values)
            values = [value for value in values if value is not None]
            if not values:
                parsed.append(Filter(name, "empty" if op == "in" else "not_empty"))
                continue
            if kind == "bool":
                cleaned: tuple[Any, ...] = tuple(
                    bool(value) if isinstance(value, bool) else str(value).casefold() == "true" for value in values
                )
            else:
                cleaned = tuple(_text(value, name) for value in values)
            parsed.append(Filter(name, op, cleaned, include_empty=include_empty))
        elif op == "contains":
            parsed.append(Filter(name, op, (_text(item.get("value"), name),)))
        elif op == "between":
            low: float | str | None
            high: float | str | None
            if kind == "number":
                low, high = _number(item.get("min"), name), _number(item.get("max"), name)
            elif kind == "date":
                low, high = _date(item.get("min"), name), _date(item.get("max"), name)
            else:
                raise ExplorerInputError("filters : une plage ne s'applique qu'aux nombres et aux dates")
            if low is None and high is None:
                raise ExplorerInputError("filters : plage vide")
            parsed.append(Filter(name, op, (), low, high))
        else:
            parsed.append(Filter(name, op))
    return parsed


def _where(query: ExplorerQuery, columns: Mapping[str, catalog.ColumnInfo], skip: str | None = None) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    parameters: list[Any] = []
    if query.status:
        clauses.append(f"r.{_quote(cc.COL_CONTROL_STATUS)} = ?")
        parameters.append(query.status)
    if query.rule_name:
        clauses.append(f"r.{_quote(cc.COL_CONTROL_RULE)} = ?")
        parameters.append(query.rule_name)
    if query.judgeable:
        clauses.append(_judgeable(columns))
    for item in query.filters:
        if item.column == skip:
            continue
        column = columns[item.column]
        expression = _expression(column)
        as_text = f"CAST({expression} AS VARCHAR)"
        if item.op in ("in", "not_in"):
            marks = ", ".join("?" for _ in item.values)
            target = expression if column.kind == "bool" else as_text
            test = f"{target} IN ({marks})"
            empty = f"({expression} IS NULL OR trim({as_text}) = '')"
            if item.op == "in":
                clauses.append(f"({test} OR {empty})" if item.include_empty else test)
            else:
                clauses.append(f"(NOT {empty} AND NOT {test})" if item.include_empty else f"({expression} IS NULL OR NOT {test})")
            parameters.extend(item.values)
        elif item.op == "contains":
            clauses.append(f"{as_text} ILIKE ? ESCAPE '\\'")
            escaped = str(item.values[0]).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parameters.append(f"%{escaped}%")
        elif item.op == "between":
            cast = "DOUBLE" if column.kind == "number" else "DATE"
            if item.minimum is not None:
                clauses.append(f"TRY_CAST({expression} AS {cast}) >= CAST(? AS {cast})")
                parameters.append(item.minimum)
            if item.maximum is not None:
                clauses.append(f"TRY_CAST({expression} AS {cast}) <= CAST(? AS {cast})")
                parameters.append(item.maximum)
        elif item.op == "empty":
            clauses.append(f"({expression} IS NULL OR trim({as_text}) = '')")
        else:
            clauses.append(f"NOT ({expression} IS NULL OR trim({as_text}) = '')")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", parameters


def where_clause(filters: Sequence[Filter], columns: Sequence[catalog.ColumnInfo]) -> tuple[str, list[Any]]:
    """Clause WHERE (alias ``r``) des seuls filtres de colonnes, pour un autre tableau qui lit le même parquet jugé."""
    return _where(ExplorerQuery(filters=tuple(filters)), {column.name: column for column in columns})


def _judgeable(columns: Mapping[str, catalog.ColumnInfo]) -> str:
    """Même règle que `isJudgeable` côté front : une clé, une règle, pas OK, pas de jugement actif."""
    if cc.COL_IDENTITY_KEY not in columns or cc.COL_CONTROL_RULE not in columns:
        return "FALSE"
    filled = " AND ".join(
        f"coalesce(trim(CAST(r.{_quote(name)} AS VARCHAR)), '') <> ''" for name in (cc.COL_IDENTITY_KEY, cc.COL_CONTROL_RULE)
    )
    status = f"coalesce(CAST(r.{_quote(cc.COL_CONTROL_STATUS)} AS VARCHAR), '') <> 'ok'" if cc.COL_CONTROL_STATUS in columns else "TRUE"
    return f"({filled} AND {status} AND d.judgment IS NULL)"


def _from(columns: Mapping[str, catalog.ColumnInfo]) -> str:
    if catalog.DISPOSITION not in columns:
        return "FROM rows_raw r LEFT JOIN dispositions d ON FALSE"
    return (
        f"FROM rows_raw r LEFT JOIN dispositions d ON d.identity_key = CAST(r.{_quote(cc.COL_IDENTITY_KEY)} AS VARCHAR) "
        f"AND d.rule_name = CAST(r.{_quote(cc.COL_CONTROL_RULE)} AS VARCHAR)"
    )


def _register_dispositions(connection: duckdb.DuckDBPyConnection, dispositions: Mapping[tuple[str, str], Mapping[str, Any]]) -> None:
    frame = pd.DataFrame(
        [
            {
                "identity_key": key,
                "rule_name": rule,
                "judgment": value.get("judgment"),
                "author": value.get("author"),
                "date": str(value.get("date") or ""),
            }
            for (key, rule), value in dispositions.items()
        ],
        columns=["identity_key", "rule_name", "judgment", "author", "date"],
    ).astype(str)
    connection.register("dispositions", frame)


def _order(query: ExplorerQuery, columns: Mapping[str, catalog.ColumnInfo], present: set[str]) -> str:
    stable = [f"r.{_quote(name)}" for name in (cc.COL_SOURCE_NAME, cc.COL_SOURCE_ROW) if name in present]
    if query.sort is None:
        keys = stable
    else:
        if query.sort not in columns:
            raise ExplorerInputError("sort : colonne inconnue")
        keys = [f"{_expression(columns[query.sort])} {'DESC' if query.desc else 'ASC'} NULLS LAST", *stable]
    return (" ORDER BY " + ", ".join(keys)) if keys else ""


def _selected(query: ExplorerQuery, columns: Sequence[catalog.ColumnInfo]) -> list[catalog.ColumnInfo]:
    by_name = {column.name: column for column in columns}
    if query.columns is None:
        return [column for column in columns if column.default_visible]
    unknown = [name for name in query.columns if name not in by_name]
    if unknown:
        raise ExplorerInputError("columns : colonne inconnue")
    return [by_name[name] for name in dict.fromkeys(query.columns)]


def _value(value: Any) -> Any:
    """Valeur JSON : celles de pandas via ``rows_view._clean``, plus les décimaux SQL en nombres."""
    if isinstance(value, Decimal):
        return float(value)
    return _clean(value)


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def page(
    parquet: Path,
    dispositions: Mapping[tuple[str, str], Mapping[str, Any]],
    identity_columns: Sequence[str],
    query: ExplorerQuery,
    *,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    """Une page de lignes filtrées et triées, avec les champs de la page de jugement et les colonnes demandées."""
    columns = catalog_for(parquet)
    by_name = {column.name: column for column in columns}
    present = set(by_name)
    selected = [column for column in _selected(query, columns) if column.name != catalog.DISPOSITION]
    where, parameters = _where(query, by_name)
    order = _order(query, by_name, present)
    fixed = {
        "__key": cc.COL_IDENTITY_KEY,
        "__status": cc.COL_CONTROL_STATUS,
        "__rule": cc.COL_CONTROL_RULE,
        "__detail": cc.COL_CONTROL_DETAIL,
        "__source_name": cc.COL_SOURCE_NAME,
        "__source_sheet": cc.COL_SOURCE_SHEET,
        "__source_row": cc.COL_SOURCE_ROW,
    }
    identity = [name for name in identity_columns if name in present]
    projections = [f"r.{_quote(name)} AS {alias}" if name in present else f"NULL AS {alias}" for alias, name in fixed.items()]
    projections += ["d.judgment AS __judgment", "d.author AS __author", "d.date AS __date"]
    projections += [f"{_expression(column)} AS {_quote('v:' + column.name)}" for column in selected]
    projections += [f"r.{_quote(name)} AS {_quote('i:' + name)}" for name in identity]
    with _connect(parquet) as connection:
        _register_dispositions(connection, dispositions)
        source = _from(by_name)
        total = int((connection.execute(f"SELECT count(*) {source}{where}", parameters).fetchone() or (0,))[0])
        total_all = int((connection.execute("SELECT count(*) FROM rows_raw").fetchone() or (0,))[0])
        cursor = connection.execute(
            f"SELECT {', '.join(projections)} {source}{where}{order} LIMIT ? OFFSET ?", [*parameters, limit, offset]
        )
        names = [str(item[0]) for item in cursor.description or ()]
        records = [dict(zip(names, values, strict=True)) for values in cursor.fetchall()]
    rows = []
    for record in records:
        judgment = _value(record.get("__judgment"))
        rows.append(
            {
                "identity_key": _value(record["__key"]),
                "identity": {name: _value(record["i:" + name]) for name in identity},
                "source": {
                    "name": _value(record["__source_name"]),
                    "sheet": _value(record["__source_sheet"]),
                    "row": _value(record["__source_row"]),
                },
                "control_status": _value(record["__status"]),
                "control_rule": _value(record["__rule"]),
                "control_detail": _value(record["__detail"]),
                "disposition": (
                    {"judgment": judgment, "author": _value(record.get("__author")) or None, "date": _value(record.get("__date")) or None}
                    if judgment not in (None, "", "None")
                    else None
                ),
                "values": {column.name: _value(record["v:" + column.name]) for column in selected},
            }
        )
    return {
        "columns": columns,
        "selected": [column.name for column in _selected(query, columns)],
        "total": total,
        "total_all": total_all,
        "limit": limit,
        "offset": offset,
        "rows": rows,
    }


def values(
    parquet: Path,
    dispositions: Mapping[tuple[str, str], Mapping[str, Any]],
    query: ExplorerQuery,
    column_name: str,
    *,
    search: str | None,
    limit: int,
) -> dict[str, Any]:
    """Valeurs d'une colonne et leur nombre de lignes, sous tous les filtres sauf celui de cette colonne."""
    columns = {column.name: column for column in catalog_for(parquet)}
    if column_name not in columns:
        raise ExplorerInputError("column : colonne inconnue")
    limit = max(1, min(limit, MAX_VALUES_LIMIT))
    column = columns[column_name]
    expression = _expression(column)
    as_text = f"CAST({expression} AS VARCHAR)"
    where, parameters = _where(query, columns, skip=column_name)
    with _connect(parquet) as connection:
        _register_dispositions(connection, dispositions)
        source = _from(columns)
        empty_test = f"({expression} IS NULL OR trim({as_text}) = '')"
        empty = int(
            (
                connection.execute(f"SELECT count(*) {source}{where}{' AND ' if where else ' WHERE '}{empty_test}", parameters).fetchone()
                or (0,)
            )[0]
        )
        clauses = [f"NOT {empty_test}"]
        extra: list[Any] = []
        if search:
            clauses.append(f"{as_text} ILIKE ? ESCAPE '\\'")
            escaped = _text(search, "search").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            extra.append(f"%{escaped}%")
        condition = (" AND " if where else " WHERE ") + " AND ".join(clauses)
        rows = connection.execute(
            f"SELECT {as_text} AS value, count(*) AS n {source}{where}{condition} GROUP BY 1 ORDER BY n DESC, value LIMIT ?",
            [*parameters, *extra, limit + 1],
        ).fetchall()
    found = [{"value": value, "count": int(count)} for value, count in rows[:limit]]
    if column.kind == "bool":
        found = [{"value": str(item["value"]).casefold() == "true", "count": item["count"]} for item in found]
    return {"column": column_name, "values": found, "empty": empty, "truncated": len(rows) > limit}


def export_csv(
    parquet: Path,
    dispositions: Mapping[tuple[str, str], Mapping[str, Any]],
    query: ExplorerQuery,
    target: Path,
) -> int:
    """Écrit les lignes filtrées dans ``target`` (CSV UTF-8 avec BOM, séparateur « ; », lisible par Excel)."""
    columns = catalog_for(parquet)
    by_name = {column.name: column for column in columns}
    control = [name for name in (cc.COL_CONTROL_STATUS, cc.COL_CONTROL_RULE, cc.COL_CONTROL_DETAIL, catalog.DISPOSITION) if name in by_name]
    chosen = [column.name for column in _selected(query, columns) if column.name not in control]
    exported = [by_name[name] for name in [*control, *chosen]]
    where, parameters = _where(query, by_name)
    order = _order(query, by_name, set(by_name))
    projections = ", ".join(f"{_expression(column)} AS {_quote(column.name)}" for column in exported)
    count = 0
    with _connect(parquet) as connection, target.open("w", encoding="utf-8-sig", newline="") as handle:
        _register_dispositions(connection, dispositions)
        cursor = connection.execute(f"SELECT {projections} {_from(by_name)}{where}{order}", parameters)
        writer = csv.writer(handle, delimiter=";")
        writer.writerow([column.name for column in exported])
        while batch := cursor.fetchmany(5000):
            for record in batch:
                writer.writerow(["" if value is None else _value(value) for value in record])
            count += len(batch)
    return count


def judgeable_keys(
    parquet: Path,
    dispositions: Mapping[tuple[str, str], Mapping[str, Any]],
    query: ExplorerQuery,
) -> list[tuple[str, str]]:
    """(clé métier, règle) de toutes les lignes filtrées encore à juger, dans l'ordre du fichier source."""
    by_name = {column.name: column for column in catalog_for(parquet)}
    where, parameters = _where(replace(query, judgeable=True, sort=None), by_name)
    order = _order(replace(query, sort=None), by_name, set(by_name))
    key, rule = (f"CAST(r.{_quote(name)} AS VARCHAR)" for name in (cc.COL_IDENTITY_KEY, cc.COL_CONTROL_RULE))
    with _connect(parquet) as connection:
        _register_dispositions(connection, dispositions)
        rows = connection.execute(f"SELECT {key}, {rule} {_from(by_name)}{where}{order}", parameters).fetchall()
    return list(dict.fromkeys((str(identity), str(rule_name)) for identity, rule_name in rows))
