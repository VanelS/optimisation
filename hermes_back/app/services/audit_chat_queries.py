"""Closed deterministic audit tools, separate from the legacy route consultations.

``AuditChatQueries(resolve_publication).dispatch(capture, name, arguments)`` takes
an already verified AND authorized server capture. The resolver returns its
``(artifacts_root, publication_reference)``; authorize both captures before a
comparison. This service grants no access rights. It owns a synchronous DuckDB
operation and must run in a worker, never on an event-loop thread.

Only the returned JSON-safe projection may enter LLM prompts, logs or history.
Captured permissions are intersected with a freshly read server policy on every
call. No raw evidence is returned, even for administrators. Legacy declarations
without chatbot_policy have no value/category/explanation permissions.
"""
import json
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, ValidationError, model_validator
from app.domain.audit_identity import AuditIdentityError, BusinessKeyDeclaration, build_business_key
from app.domain.audit_queries import (
    AuditComparisonError,
    AuditQueryBudgetError,
    AuditQueryInputError,
    AuditQueryIntegrityError,
    AuditQueryTimeoutError,
)
from app.services import audit_queries as legacy
from app.services.audit_settings import AuditResourceLimits, capture_audit_chat_policy
class _Arguments(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
class _Page(_Arguments):
    limit: StrictInt | None = Field(default=None, ge=1)
    offset: StrictInt = Field(default=0, ge=0)
class _Bilan(_Arguments):
    macro: str | None = None
class _Search(_Page):
    source: str | None = None
    sheet: str | None = None
    physical_line: StrictInt | None = Field(default=None, ge=1)
    period: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    components: dict[str, str] | None = None
    columns: dict[str, str] | None = None
    @model_validator(mode="after")
    def one_mode(self):
        if sum((self.components is not None or self.period is not None, self.columns is not None, self.physical_line is not None)) != 1:
            raise ValueError("exactly one search mode required")
        if (self.components is None) != (self.period is None):
            raise ValueError("complete business period and components required")
        if self.sheet is not None and self.physical_line is None:
            raise ValueError("sheet belongs to physical coordinates")
        if self.columns == {} or self.components == {}:
            raise ValueError("nonempty search required")
        return self
class _Path(_Page):
    row_uid: str = Field(pattern=r"^[0-9a-f]{64}$")
    links_offset: StrictInt = Field(default=0, ge=0)
class _Rule(_Page):
    regle_id: str = Field(min_length=1, max_length=256)
    dimension: Literal["macro", "sous_macro"] | None = None
class _AI(_Page):
    seuil_confiance: StrictFloat | StrictInt = Field(ge=0, le=1, allow_inf_nan=False)
    dimension: Literal["macro", "sous_macro"] | None = None
class _Compare(_Page):
    other_execution_id: str = Field(min_length=1, max_length=256)
ARGUMENTS: dict[str, type[_Arguments]] = {
    "bilan_execution": _Bilan,
    "trouver_ligne": _Search,
    "parcours_ligne": _Path,
    "lignes_par_regle": _Rule,
    "decisions_ia": _AI,
    "comparer_executions": _Compare,
}
def normalize_search_value(value: object, declaration: Mapping) -> str:
    """Normalize only declared types; reject ambiguous dates and numeric floats."""
    if isinstance(value, dict) and set(value) in ({"decimal"}, {"iso8601"}):
        value = next(iter(value.values()))
    if not isinstance(value, str) or not value.strip():
        raise AuditQueryInputError("search requires declared nonblank textual values")
    value = value.strip()
    kind, normalization = declaration.get("type"), declaration.get("normalization")
    if (kind, normalization) == ("identifier", "trim@1"):
        return value
    if (kind, normalization) == ("text", "space-casefold@1"):
        return " ".join(value.split()).casefold()
    if (kind, normalization) == ("decimal", "decimal@1"):
        decimal, group = declaration.get("decimal_separator"), declaration.get("group_separator")
        if decimal not in (".", ",") or group not in ("", " ", ".", ",") or decimal == group:
            raise AuditQueryInputError("invalid amount declaration")
        integer = r"[0-9]+" if not group else rf"(?:[0-9]+|[0-9]{{1,3}}(?:{re.escape(group)}[0-9]{{3}})+)"
        if not re.fullmatch(rf"[+-]?{integer}(?:{re.escape(decimal)}[0-9]+)?", value):
            raise AuditQueryInputError("amount format unavailable or ambiguous")
        try:
            number = Decimal((value.replace(group, "") if group else value).replace(decimal, "."))
            result = format(number, "f")
            return result.rstrip("0").rstrip(".") if "." in result else result
        except InvalidOperation:
            raise AuditQueryInputError("invalid declared amount") from None
    if (kind, normalization) == ("date", "date@1"):
        formats = declaration.get("formats")
        if not isinstance(formats, list) or not formats or not all(isinstance(fmt, str) for fmt in formats):
            raise AuditQueryInputError("date formats must be declared")
        dates = set()
        for fmt in ("%Y-%m-%d", *formats):
            try:
                parsed = datetime.strptime(value, fmt).date()
                if parsed.strftime(fmt) == value:
                    dates.add(parsed.isoformat())
            except ValueError:
                continue
        if len(dates) == 1:
            return dates.pop()
        raise AuditQueryInputError("date format unavailable or ambiguous")
    raise AuditQueryInputError("search type or normalization undeclared")
def _pick(record: Mapping, fields: str) -> dict:
    return {field: record[field] for field in fields.split() if field in record}
def _permissions(capture: Mapping, current: Mapping) -> dict:
    captured = capture.get("audit", {}).get("settings", {}).get("chatbot_policy", {})
    result: dict[str, Any] = {"sources": {}, "display_categories": [], "rule_explanation_columns": []}
    if not isinstance(captured, Mapping) or captured.get("version") != "audit-chat-projection@1":
        return result
    if (
        captured.get("control") != "manual_entries_categorization@v001"
        or current.get("version") != captured["version"]
        or current.get("control") != captured["control"]
    ):
        return result
    for source, declaration in captured.get("sources", {}).items():
        ceiling = current.get("sources", {}).get(source, {})
        columns = {name: spec for name, spec in declaration.get("columns", {}).items() if spec == ceiling.get("columns", {}).get(name)}
        result["sources"][source] = {
            "columns": columns,
            "display_columns": [
                name for name in declaration.get("display_columns", []) if name in columns and name in ceiling.get("display_columns", [])
            ],
        }
    for field in ("display_categories", "rule_explanation_columns"):
        result[field] = [name for name in captured.get(field, []) if name in current.get(field, [])]
    return result
def _originals(line: Mapping) -> dict:
    values = json.loads(line.get("valeurs_originales_json") or "[]")
    return {item["name"]: item["value"] for item in values}
def _column_value(values: Mapping, name: str, spec: Mapping) -> object:
    present = [values[key] for key in (name, *spec.get("aliases", [])) if key in values]
    if not present:
        return None
    normalized = [normalize_search_value(value, spec) for value in present]
    if len(set(normalized)) != 1:
        raise AuditQueryInputError("contradictory declared column aliases")
    return normalized[0]
class AuditChatQueries:
    """Inject publication resolution and a live revocation policy, not route handlers."""
    def __init__(
        self,
        resolve_publication: Callable[[Mapping], tuple[Path, Mapping | None]],
        *,
        policy_provider: Callable[[], Mapping] = capture_audit_chat_policy,
        limits: AuditResourceLimits | None = None,
    ):
        self.resolve_publication = resolve_publication
        self.policy_provider = policy_provider
        self.limits = limits
    def dispatch(
        self,
        capture: Mapping,
        tool_name: str,
        arguments: Mapping,
        other_capture: Mapping | None = None,
        remaining_seconds: float | None = None,
    ) -> dict:
        """Return a closed projection; domain errors contain no input/evidence values.

        Arguments use source/sheet/physical_line, period/components or columns for
        search. Remaining seconds shortens the operation deadline, never extends
        publication limits. Missing trace returns unavailable, not zero counts.
        """
        legacy._worker()
        started = time.monotonic()
        try:
            if tool_name not in ARGUMENTS or not isinstance(arguments, Mapping):
                raise AuditQueryInputError("unknown audit tool or invalid arguments")
            args = ARGUMENTS[tool_name].model_validate(dict(arguments))
        except ValidationError:
            raise AuditQueryInputError("invalid audit tool arguments") from None
        if remaining_seconds is not None and (
            type(remaining_seconds) not in (float, int) or not math.isfinite(remaining_seconds) or remaining_seconds <= 0
        ):
            raise AuditQueryTimeoutError("audit query deadline exceeded")
        if (
            not isinstance(capture, Mapping)
            or capture.get("control_id") != "manual_entries_categorization"
            or capture.get("control_version") != "v001"
        ):
            raise AuditQueryInputError("audit pilot capture required")
        if isinstance(args, _Compare) and (other_capture is None or other_capture.get("run_id") != args.other_execution_id):
            raise AuditQueryInputError("authorized comparison capture required")
        if isinstance(args, _Compare) and (
            other_capture is None
            or other_capture.get("control_id") != "manual_entries_categorization"
            or other_capture.get("control_version") != "v001"
        ):
            raise AuditQueryInputError("audit pilot comparison capture required")
        permissions = _permissions(capture, self.policy_provider())
        root, reference = self.resolve_publication(capture)
        comparison = None
        if isinstance(args, _Compare):
            if other_capture is None:
                raise AuditQueryInputError("authorized comparison capture required")
            comparison = self.resolve_publication(other_capture)
        if reference is None or (comparison is not None and comparison[1] is None):
            return {"trace_available": False, "execution_id": capture.get("run_id"), "availability": "indisponible"}
        deadline = started + remaining_seconds if remaining_seconds is not None else None
        limits = self.limits
        try:
            for publication_root, publication_ref in ((root, reference), *((comparison,) if comparison else ())):
                if deadline is not None and time.monotonic() >= deadline:
                    raise AuditQueryTimeoutError("audit query deadline exceeded")
                published = legacy.verified_publication_manifest(publication_root, publication_ref)["resource_limits"]
                limits = AuditResourceLimits(
                    **{name: min(value, asdict(limits)[name]) if limits is not None else value for name, value in published.items()}
                )
        except legacy.AuditPublicationError:
            raise AuditQueryIntegrityError("audit publication verification failed") from None
        with legacy._operation(root, reference, limits, False, comparison, deadline=deadline) as reader:
            declarations = legacy._declarations(capture, reader)
            if isinstance(args, _Bilan):
                content = self._bilan(reader, args, permissions)
            elif isinstance(args, _Search):
                content = self._search(reader, args, declarations, permissions)
            elif isinstance(args, _Path):
                content = self._path(reader, args, permissions)
            elif isinstance(args, _Rule):
                content = self._rule(reader, args, permissions)
            elif isinstance(args, _AI):
                content = self._ai(reader, args, permissions)
            else:
                if comparison is None or other_capture is None:
                    raise AuditQueryInputError("authorized comparison capture required")
                content = self._compare(reader, args, capture, other_capture, comparison[0], permissions)
            return legacy._response(reader, availability="disponible", projection_version="audit-chat-projection@1", **content)
    @staticmethod
    def _line(line: Mapping, permissions: Mapping) -> dict:
        result = _pick(
            line,
            "execution_id row_uid source feuille_reelle ligne_physique type_coordonnee ordinal_enregistrement role admission cle_metier_disponible cle_metier_ambigue",
        )
        declaration = permissions["sources"].get(line["source"], {})
        originals = _originals(line)
        result["values"] = {}
        for name in declaration.get("display_columns", []):
            spec = declaration["columns"][name]
            try:
                value = _column_value(originals, name, spec)
            except AuditQueryInputError:
                continue
            if value is not None:
                result["values"][name] = value
        return result
    @staticmethod
    def _result(result: Mapping | None, permissions: Mapping) -> dict | None:
        if result is None:
            return None
        projected = _pick(result, "execution_id row_uid statut")
        if projected is not None:
            for dimension in permissions["display_categories"]:
                if dimension in legacy.DIMENSIONS:
                    projected[f"{dimension}_automatique"] = result.get(f"{dimension}_automatique")
        return projected
    @staticmethod
    def _page(reader, args, sql, parameters, order):
        page = reader.page(sql, parameters, order, args.limit, args.offset)
        page["remaining"] = max(0, page["total"] - page["offset"] - len(page["items"]))
        page["coverage"] = "complete" if page["offset"] == 0 and not page["remaining"] else "page"
        return page
    def _search(self, reader, args, declarations, permissions):
        sources = reader.rows("SELECT DISTINCT source FROM ligne_donnee WHERE role='ecriture' ORDER BY source")
        source = args.source
        if source is None:
            if len(sources) != 1:
                raise AuditQueryInputError("source precision required")
            source = sources[0]["source"]
        if source not in declarations:
            raise AuditQueryInputError("declared source required")
        where, parameters = "source=? AND role='ecriture'", [source]
        if args.components is not None:
            key = declarations[source].get("business_key")
            if not key:
                raise AuditQueryInputError("business identity unavailable")
            allowed = permissions["sources"].get(source, {}).get("columns", {})
            if not all(name in allowed for name in key["columns"]):
                raise AuditQueryInputError("business identity permission unavailable")
            declaration = BusinessKeyDeclaration(
                key["version"], tuple(key["columns"]), tuple((name, tuple(aliases)) for name, aliases in key.get("aliases", []))
            )
            values = {}
            for name in declaration.columns:
                spec = {"type": "identifier", "normalization": "trim@1", "aliases": list(dict(declaration.aliases).get(name, ()))}
                values[name] = _column_value(args.components, name, spec)
            permitted_names = set(declaration.columns) | {alias for _, aliases in declaration.aliases for alias in aliases}
            if (
                not set(args.components).issubset(permitted_names)
                or any(value is None for value in values.values())
                or args.period.startswith("0000")
            ):
                raise AuditQueryInputError("complete declared business key required")
            try:
                identity = build_business_key(values, declaration, business_period=args.period)
            except AuditIdentityError:
                raise AuditQueryInputError("invalid business identity") from None
            where += " AND cle_metier_disponible AND cle_metier_hash=?"
            parameters.append(identity.sha256)
        elif args.physical_line is not None:
            sheets = reader.rows("SELECT DISTINCT feuille_reelle FROM ligne_donnee WHERE source=?", [source])
            sheet = args.sheet
            if sheet is None:
                if len(sheets) != 1:
                    raise AuditQueryInputError("worksheet precision required")
                sheet = sheets[0]["feuille_reelle"]
            where += " AND feuille_reelle IS NOT DISTINCT FROM ? AND ligne_physique=? AND type_coordonnee='excel'"
            parameters.extend([sheet, args.physical_line])
        else:
            columns = permissions["sources"].get(source, {}).get("columns", {})
            canonical = {}
            for name, value in args.columns.items():
                targets = [target for target, spec in columns.items() if name == target or name in spec.get("aliases", [])]
                if len(targets) != 1 or targets[0] in canonical:
                    raise AuditQueryInputError("search columns undeclared or ambiguous")
                canonical[targets[0]] = normalize_search_value(value, columns[targets[0]])
            matches = []
            cursor = reader.execute(f"SELECT row_uid,valeurs_originales_json FROM ligne_donnee WHERE {where} ORDER BY row_uid", parameters)
            while record := cursor.fetchone():
                reader.check()
                values = _originals({"valeurs_originales_json": record[1]})
                try:
                    matched = all(_column_value(values, name, columns[name]) == value for name, value in canonical.items())
                except AuditQueryInputError:
                    matched = False
                if matched:
                    matches.append(record[0])
                    if len(matches) * 64 > reader.limits.response_bytes:
                        raise AuditQueryBudgetError("audit search match budget exceeded")
            where += " AND list_contains(?,row_uid)"
            parameters.append(matches)
        # Select raw values internally only; the closed projection is applied before returning.
        page = self._page(reader, args, f"SELECT * FROM ligne_donnee WHERE {where}", parameters, "row_uid")
        for item in page["items"]:
            raw = reader.rows("SELECT * FROM ligne_donnee WHERE row_uid=?", [item["row_uid"]])[0]
            item.clear()
            item.update(self._line(raw, permissions))
        page["qualification"] = "aucun" if page["total"] == 0 else "unique" if page["total"] == 1 else "ambigu"
        return page
    @staticmethod
    def _proofs(reader, result, prefix=""):
        proofs = reader.final_proofs(result)
        for dimension, proof in proofs.items():
            parameters = []
            if proof.get("assignment_id"):
                sql = f"""SELECT DISTINCT e.evaluation_id,e.row_uid,e.etape_id,e.etape_type,c.regle_id
                    FROM {prefix}lignage l JOIN {prefix}evaluation e ON e.evaluation_id=l.evaluation_id
                    LEFT JOIN {prefix}evaluation_regle c ON c.evaluation_id=e.evaluation_id
                    WHERE l.result_uid=? AND l.artifact_id=? AND l.dimension=? AND list_contains(e.champs_attribues,?)"""
                parameters = [proof["assignment_id"], proof["artifact_id"], dimension, dimension]
            else:
                sql = f"SELECT e.evaluation_id,e.row_uid,e.etape_id,e.etape_type,c.regle_id FROM {prefix}evaluation e LEFT JOIN {prefix}evaluation_regle c USING(evaluation_id) WHERE e.evaluation_id=?"
                parameters = [proof.get("evaluation_id")]
            proof["producteurs"] = reader.rows(sql + " ORDER BY e.evaluation_id", parameters)
            for producer in proof["producteurs"]:
                producer["execution_id"] = reader.manifest["execution_id"]
        return proofs
    def _path(self, reader, args, permissions):
        lines = reader.rows("SELECT * FROM ligne_donnee WHERE row_uid=?", [args.row_uid])
        if not lines:
            raise AuditQueryInputError("line unavailable in this execution")
        evaluations = self._page(reader, args, *reader.row_evaluations(args.row_uid), "etape_rang,rang,evaluation_id")
        # Q-1 and IA must remain visible even behind hundreds of rule evaluations.
        decisions = reader.rows(
            "SELECT * FROM evaluation WHERE row_uid=? AND etape_type<>'regles' ORDER BY etape_rang,rang,evaluation_id LIMIT ?",
            [args.row_uid, reader.limits.page_rows + 1],
        )
        page_ids = {item["evaluation_id"] for item in evaluations["items"]}
        decision_coverage = "partial" if len(decisions) > reader.limits.page_rows else "complete"
        separate_decisions = [item for item in decisions[: reader.limits.page_rows] if item["evaluation_id"] not in page_ids]
        projected = []
        for evaluation in evaluations["items"] + separate_decisions:
            item = _pick(
                evaluation,
                "execution_id evaluation_id row_uid etape_id etape_rang etape_type rang dimension statut champs_attribues champs_proposes",
            )
            table = {"regles": "evaluation_regle", "historique": "evaluation_historique", "ia": "evaluation_ia", "ml": "evaluation_ml"}[
                item["etape_type"]
            ]
            children = reader.evaluation_children(table, item["evaluation_id"], 1)
            child = children[0] if children else {}
            if item["etape_type"] == "regles":
                item["preuve"] = _pick(child, "evaluation_id regle_id regle_version passe dimension condition_ref")
                item["preuve"]["branches"] = legacy._branches(json.loads(child.get("tests_executes_json", "[]")))
                item["preuve"]["explication"] = "masquee"
                self._rule_conditions(reader, evaluation, child, item["preuve"], permissions, lines[0]["source"])
            elif item["etape_type"] == "historique":
                item["preuve"] = _pick(child, "evaluation_id normalisation_version nombre_correspondances resolution preuve_retenue_ref")
                item["preuve"]["correspondances"] = []
                if child.get("preuve_retenue_ref"):
                    selection = reader.resource(child["preuve_retenue_ref"])
                    for matched in selection.get("matched_rows", [])[: reader.limits.page_rows]:
                        if matched["source"] not in permissions["sources"]:
                            continue
                        projected_match = _pick(matched, "row_uid source")
                        for dimension in permissions["display_categories"]:
                            projected_match[dimension] = matched.get(dimension)
                        item["preuve"]["correspondances"].append(projected_match)
                    item["preuve"]["correspondances_coverage"] = (
                        "complete"
                        if len(item["preuve"]["correspondances"]) == len(selection.get("matched_rows", [])) and "matched_rows" in selection
                        else "partial"
                    )
            elif item["etape_type"] == "ml":
                item["preuve"] = _pick(child, "evaluation_id modele_id confiance seuil type_score decision")
            else:
                item["preuve"] = _pick(child, "evaluation_id confiance seuil issue_technique decision explication_ref")
            projected.append(item)
        decisions_projected = [item for item in projected if item["etape_type"] != "regles"]
        evaluations["items"] = [item for item in projected if item["evaluation_id"] in page_ids]
        links_args = args.model_copy(update={"offset": args.links_offset})
        links = self._page(
            reader,
            links_args,
            "SELECT * FROM lignage WHERE row_uid_source=? OR row_uid_cible=?",
            [args.row_uid, args.row_uid],
            "etape_id,dimension,lien_id",
        )
        links["items"] = [
            _pick(item, "execution_id lien_id etape_id artifact_id result_uid row_uid_source row_uid_cible evaluation_id dimension nature")
            for item in links["items"]
        ]
        result = reader.result(args.row_uid)
        return {
            "ligne": self._line(lines[0], permissions),
            "resultat": self._result(result, permissions),
            "preuves_finales": self._proofs(reader, result),
            "evaluations": evaluations,
            "liens": links,
            "decisions_etapes": {"coverage": decision_coverage, "items": decisions_projected},
            "parcours": self._journey(reader, args.row_uid, permissions),
        }
    @staticmethod
    def _rule_conditions(reader, evaluation, child, proof, permissions, source):
        allowed = set(permissions["rule_explanation_columns"]) & set(permissions["sources"].get(source, {}).get("columns", {}))
        if not allowed or not child.get("condition_ref"):
            return
        rule = reader.resource(child["condition_ref"]).get("rule", {})
        dimension = "macro" if evaluation["dimension"] == "macro" else "submacro"
        conditions = rule.get("conditions", []) + rule.get(f"{dimension}_conditions", [])
        events = json.loads(child.get("tests_executes_json") or "{}").get("events", [])
        operands = json.loads(child.get("valeurs_avant_json") or "{}").get("columns", {})
        executed = {event["index"]: event["matched"] for event in events if event.get("kind") == "condition"}
        proof["conditions"] = []
        for index, condition in enumerate(conditions):
            column = condition.get("column")
            if column not in allowed or "op" not in condition or "value" not in condition:
                proof["conditions"].append({"index": index, "access": "masquee"})
                continue
            item = {
                "index": index,
                "column": column,
                "operator": condition["op"],
                "expected": condition["value"],
                "executed": index in executed,
                "matched": executed.get(index),
            }
            if index in executed and column in operands:
                item["operand"] = operands[column]
            proof["conditions"].append(item)
        proof["explication"] = "conditions_projetees"
    @staticmethod
    def _journey(reader, row_uid, permissions):
        evaluations_sql, evaluations_parameters = reader.row_evaluations(row_uid)
        counts = reader.rows(
            f"""SELECT e.etape_id,e.etape_rang,e.etape_type,count(*) evaluations,
                count(*) FILTER(WHERE len(e.champs_proposes)>0) propositions,
                count(*) FILTER(WHERE len(e.champs_attribues)>0) producteurs_attribues,
                count(*) FILTER(WHERE e.statut='erreur') erreurs
                FROM ({evaluations_sql}) e GROUP BY ALL ORDER BY etape_rang,etape_id""",
            evaluations_parameters,
        )
        for stage in counts:
            hits = reader.rows(
                """SELECT DISTINCT c.regle_id FROM evaluation e JOIN evaluation_regle c USING(evaluation_id)
                    WHERE e.row_uid=? AND e.etape_id=? AND
                    (coalesce(e.macro_proposee,'')<>'' OR coalesce(e.sous_macro_proposee,'')<>'')
                    ORDER BY c.regle_id LIMIT ?""",
                [row_uid, stage["etape_id"], reader.limits.page_rows + 1],
            )
            stage["hits_coverage"] = "partial" if len(hits) > reader.limits.page_rows else "complete"
            stage["regles_hit"] = [hit["regle_id"] for hit in hits[: reader.limits.page_rows]]
            attributed = reader.rows(
                """SELECT DISTINCT dimension FROM lignage WHERE row_uid_cible=? AND etape_id=?
                    AND nature IN ('contribution','propagation_key')
                    UNION SELECT DISTINCT dimension FROM evaluation WHERE row_uid=? AND etape_id=?
                    AND etape_type<>'regles' AND len(champs_attribues)>0 ORDER BY dimension""",
                [row_uid, stage["etape_id"], row_uid, stage["etape_id"]],
            )
            stage["attributions"] = [item["dimension"] for item in attributed]
        frontiers: list[dict] = []
        boundary_coverage = "non_documente"
        for ref, entry in reader.resources.items():
            if entry.get("resource_version") not in legacy.ROW_STAGE_VERSIONS:
                continue
            if entry.get("row_uid") is not None and entry["row_uid"] != row_uid:
                continue
            try:
                boundaries = reader.row_stage_documents(ref)
            except AuditQueryBudgetError:
                boundary_coverage = "partial"
                break
            budget_exhausted = False
            for proof_ref, boundary in boundaries:
                if boundary.get("execution_id") != reader.manifest["execution_id"]:
                    raise AuditQueryIntegrityError("foreign stage boundary")
                if boundary.get("row_uid") != row_uid:
                    continue
                if len(frontiers) >= reader.limits.page_rows:
                    boundary_coverage = "partial"
                    budget_exhausted = True
                    break
                projected = _pick(boundary, "row_uid invocation_id sequence stage eligible executed entry_reason outcome_reason conflicts")
                for state in ("before", "after"):
                    projected[state] = {dimension: boundary[state].get(dimension) for dimension in permissions["display_categories"]}
                projected["preuve_ref"] = proof_ref
                frontiers.append(projected)
                boundary_coverage = "complete"
            if budget_exhausted:
                break
        frontiers.sort(key=lambda item: (item["invocation_id"], item["sequence"]))
        if len({item["invocation_id"] for item in frontiers}) > 1:
            boundary_coverage = "partial"
        if frontiers and (
            [item["sequence"] for item in frontiers] != list(range(len(frontiers)))
            or {item["stage"] for item in frontiers} - {"ml"} != {"rules_pass1", "rules_pass2", "q1", "ai", "preexisting"}
        ):
            boundary_coverage = "partial"
        return {
            "version": "audit-row-journey@1",
            "row_uid": row_uid,
            "evaluation_count": sum(stage["evaluations"] for stage in counts),
            "evaluation_coverage": "complete",
            "boundary_coverage": boundary_coverage,
            "etapes": counts,
            "frontieres": frontiers,
        }
    def _bilan(self, reader, args, permissions):
        if args.macro is not None and "macro" not in permissions["display_categories"]:
            raise AuditQueryInputError("category permission unavailable")
        parameters = [] if args.macro is None else [args.macro]
        population = "SELECT l.row_uid FROM ligne_donnee l LEFT JOIN resultat r USING(row_uid) WHERE l.role='ecriture'" + (
            " AND r.macro_automatique=?" if args.macro is not None else ""
        )
        reader.execute("CREATE TEMP TABLE chat_population AS " + population, parameters)
        reader.execute("""CREATE TEMP TABLE chat_assigned AS
            SELECT e.etape_id,e.etape_rang,e.etape_type,e.row_uid,unnest(e.champs_attribues) dimension FROM evaluation e
            WHERE e.etape_type <> 'regles'
            UNION
            SELECT e.etape_id,e.etape_rang,e.etape_type,l.row_uid_cible,l.dimension FROM lignage l JOIN evaluation e USING(evaluation_id)
            WHERE l.nature IN ('contribution','propagation_key') AND l.row_uid_cible IS NOT NULL AND list_contains(e.champs_attribues,l.dimension)""")
        stages = reader.rows("""WITH beneficiaries AS (
            SELECT etape_id,etape_rang,etape_type,row_uid,bool_or(dimension='macro') m,bool_or(dimension='sous_macro') s
            FROM chat_assigned JOIN chat_population USING(row_uid) GROUP BY ALL
        ) SELECT etape_id,etape_rang,etape_type,count(*) total,count(*) FILTER(WHERE m AND NOT s) macro_seule,
            count(*) FILTER(WHERE s AND NOT m) sous_macro_seule,count(*) FILTER(WHERE m AND s) les_deux
            FROM beneficiaries GROUP BY etape_id,etape_rang,etape_type ORDER BY etape_rang,etape_id""")
        finals = []
        for dimension in legacy.DIMENSIONS:
            finals.extend(
                reader.rows(
                    f"SELECT ? dimension,r.{dimension}_origine origine,r.{dimension}_etape_id etape_id,count(DISTINCT r.row_uid) nombre FROM resultat r JOIN chat_population USING(row_uid) GROUP BY ALL ORDER BY origine NULLS LAST,etape_id",
                    [dimension],
                )
            )
        return {
            "total": reader.execute("SELECT count(*) FROM chat_population").fetchone()[0],
            "macro": args.macro,
            "etapes": stages,
            "producteurs_finaux": finals,
            "champs_remplaces_par_etape_finale": reader.rows("""SELECT a.etape_id,a.dimension,count(DISTINCT a.row_uid) nombre
                FROM chat_assigned a JOIN chat_population USING(row_uid) LEFT JOIN resultat r USING(row_uid)
                WHERE a.etape_id IS DISTINCT FROM CASE WHEN a.dimension='macro' THEN r.macro_etape_id ELSE r.sous_macro_etape_id END
                GROUP BY a.etape_id,a.dimension ORDER BY a.etape_id,a.dimension"""),
            "totaux_etapes_non_additifs": True,
        }
    def _rule(self, reader, args, permissions):
        sql = """WITH producers AS (
            SELECT e.*,c.regle_id FROM evaluation e JOIN evaluation_regle c USING(evaluation_id) WHERE c.regle_id=?
        ), assigned AS (
            SELECT e.evaluation_id,e.etape_id,e.regle_id,e.row_uid row_uid_producteur,e.row_uid,unnest(e.champs_attribues) dimension,NULL::VARCHAR assignment_id,NULL::VARCHAR artifact_id FROM producers e
            WHERE e.etape_type <> 'regles'
            UNION
            SELECT e.evaluation_id,e.etape_id,e.regle_id,e.row_uid,l.row_uid_cible,l.dimension,l.result_uid,l.artifact_id FROM producers e JOIN lignage l USING(evaluation_id)
            WHERE l.nature IN ('contribution','propagation_key') AND list_contains(e.champs_attribues,l.dimension) AND l.row_uid_cible IS NOT NULL
        ) SELECT DISTINCT a.* FROM assigned a JOIN ligne_donnee l USING(row_uid) WHERE l.role='ecriture'"""
        parameters = [args.regle_id]
        if args.dimension:
            sql += " AND a.dimension=?"
            parameters.append(args.dimension)
        # Retain the lineage assignment for a producer when present, not a duplicate direct occurrence.
        sql = f"SELECT * FROM ({sql}) a QUALIFY assignment_id IS NOT NULL OR count(assignment_id) OVER(PARTITION BY evaluation_id,row_uid,dimension)=0"
        page = self._page(reader, args, sql, parameters, "dimension,row_uid,evaluation_id,assignment_id NULLS LAST")
        for item in page["items"]:
            proof = self._proofs(reader, reader.result(item["row_uid"])).get(item["dimension"], {})
            item["preuve_finale"] = proof
            item["role_ligne"] = "producteur" if item["row_uid"] == item["row_uid_producteur"] else "beneficiaire"
            item["retenue_finale"] = (
                proof.get("assignment_id") == item["assignment_id"]
                if item["assignment_id"]
                else proof.get("evaluation_id") == item["evaluation_id"]
            )
            item["remplacee"] = not item["retenue_finale"]
        return page
    def _ai(self, reader, args, permissions):
        sql = """SELECT e.row_uid,e.dimension,e.etape_id,e.etape_rang,e.rang,i.evaluation_id,i.confiance,i.seuil,i.decision,i.issue_technique,i.explication_ref,
            coalesce(json_extract_string(i.proposition_assainie_json,'$.score_status'),CASE WHEN i.confiance IS NULL THEN 'unknown' ELSE 'known' END) score_status
            FROM evaluation e JOIN evaluation_ia i USING(evaluation_id) WHERE true"""
        parameters = []
        if args.dimension:
            sql += " AND e.dimension=?"
            parameters.append(args.dimension)
        qualification = "score_status='known' AND confiance IS NOT NULL AND isfinite(confiance) AND confiance BETWEEN 0 AND 1"
        counts = reader.rows(
            f"SELECT count(*) FILTER(WHERE score_status IN ('absent','unknown') AND confiance IS NULL) scores_inconnus,count(*) FILTER(WHERE NOT ({qualification}) AND NOT (score_status IN ('absent','unknown') AND confiance IS NULL)) scores_invalides FROM ({sql}) q",
            parameters,
        )[0]
        page = self._page(
            reader,
            args,
            f"SELECT * FROM ({sql}) q WHERE {qualification} AND confiance < ?",
            [*parameters, args.seuil_confiance],
            "etape_rang,rang,evaluation_id",
        )
        for item in page["items"]:
            proof = self._proofs(reader, reader.result(item["row_uid"])).get(item["dimension"], {})
            item["preuve_finale"] = proof
            item["retenue_finale"] = proof.get("evaluation_id") == item["evaluation_id"]
        return {**page, **counts, "seuil_confiance": args.seuil_confiance, "corrections_humaines": "indisponibles"}
    def _compare(self, reader, args, capture, other_capture, other_root, permissions):
        other = reader.other_manifest
        owner = legacy._Reader(Path(other_root).resolve(strict=True), other, reader.limits, False)
        owner.connection, owner.expired, owner.deadline = reader.connection, reader.expired, reader.deadline
        owner.resource_bytes = reader.resource_bytes
        other_permissions = _permissions(other_capture, self.policy_provider())
        if not all(
            dimension in permissions["display_categories"] and dimension in other_permissions["display_categories"]
            for dimension in legacy.DIMENSIONS
        ):
            raise AuditQueryInputError("comparison category permissions unavailable")
        source, after_source = reader.manifest["primary_source"], other["primary_source"]
        before_decl = legacy._declarations(capture, reader).get(source, {})
        after_decl = legacy._declarations(other_capture, owner).get(after_source, {})
        if (
            reader.manifest["execution_snapshot"]["controle_id"] != other["execution_snapshot"]["controle_id"]
            or not before_decl.get("business_key")
            or any(before_decl.get(key) != after_decl.get(key) for key in ("business_key", "period", "role"))
        ):
            raise AuditComparisonError("compatible captured business identity required")
        sql = """WITH b AS (SELECT *,count(*) OVER(PARTITION BY cle_metier_hash) n FROM ligne_donnee WHERE role='ecriture' AND source=?),
            a AS (SELECT *,count(*) OVER(PARTITION BY cle_metier_hash) n FROM after_ligne_donnee WHERE role='ecriture' AND source=?),
            bad AS (SELECT cle_metier_hash FROM b WHERE n>1 OR cle_metier_ambigue UNION SELECT cle_metier_hash FROM a WHERE n>1 OR cle_metier_ambigue),
            pairs AS (
                SELECT b.row_uid before_uid,a.row_uid after_uid,CASE WHEN b.row_uid IS NULL THEN 'ajoutee' WHEN a.row_uid IS NULL THEN 'supprimee' ELSE 'rapprochee' END classe
                FROM (SELECT * FROM b WHERE cle_metier_disponible AND cle_metier_hash NOT IN (SELECT cle_metier_hash FROM bad WHERE cle_metier_hash IS NOT NULL)) b
                FULL JOIN (SELECT * FROM a WHERE cle_metier_disponible AND cle_metier_hash NOT IN (SELECT cle_metier_hash FROM bad WHERE cle_metier_hash IS NOT NULL)) a USING(cle_metier_hash)
                UNION ALL SELECT row_uid,NULL,CASE WHEN NOT cle_metier_disponible THEN 'non_rapprochable' ELSE 'ambigue' END FROM b WHERE NOT cle_metier_disponible OR cle_metier_hash IN (SELECT cle_metier_hash FROM bad)
                UNION ALL SELECT NULL,row_uid,CASE WHEN NOT cle_metier_disponible THEN 'non_rapprochable' ELSE 'ambigue' END FROM a WHERE NOT cle_metier_disponible OR cle_metier_hash IN (SELECT cle_metier_hash FROM bad)
            ) SELECT p.*,b.macro_automatique IS DISTINCT FROM a.macro_automatique macro_changee,b.sous_macro_automatique IS DISTINCT FROM a.sous_macro_automatique sous_macro_changee
                FROM pairs p LEFT JOIN resultat b ON b.row_uid=p.before_uid LEFT JOIN after_resultat a ON a.row_uid=p.after_uid"""
        parameters = [source, after_source]
        totals = reader.rows(
            f"SELECT count(*) FILTER(WHERE classe='ajoutee') ajoutees,count(*) FILTER(WHERE classe='supprimee') supprimees,count(*) FILTER(WHERE classe='ambigue') ambigues,count(*) FILTER(WHERE classe='non_rapprochable') non_rapprochables,count(*) FILTER(WHERE classe='rapprochee' AND macro_changee) macro_changee,count(*) FILTER(WHERE classe='rapprochee' AND sous_macro_changee) sous_macro_changee FROM ({sql}) q",
            parameters,
        )[0]
        page = self._page(reader, args, sql, parameters, "classe,before_uid NULLS LAST,after_uid NULLS LAST")
        for item in page["items"]:
            for side, prefix, holder, policy, uid in (
                ("avant", "", reader, permissions, item["before_uid"]),
                ("apres", "after_", owner, other_permissions, item["after_uid"]),
            ):
                results = reader.rows(f"SELECT * FROM {prefix}resultat WHERE row_uid=?", [uid]) if uid else []
                result = results[0] if results else None
                item[side] = {
                    "execution_id": holder.manifest["execution_id"],
                    "row_uid": uid,
                    "resultat": self._result(result, policy),
                    "preuves_finales": self._proofs(holder, result, prefix),
                }
            item["changements"] = {
                dimension: item.pop(f"{dimension}_changee") if item["classe"] == "rapprochee" else None for dimension in legacy.DIMENSIONS
            }
            item.pop("macro_changee", None)
            item.pop("sous_macro_changee", None)
        return {**page, "other_execution_id": other["execution_id"], "totaux": totals, "cause": "non_etablie"}
