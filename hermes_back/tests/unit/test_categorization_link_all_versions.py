"""Le lien de catégorisation d'un run sans audit ne dépend pas de la version du contrôle.

Sans audit, l'écran d'évaluation des catégories lit les sorties du run (source « run_outputs ») : la trace de contrôle
et le lien `categorization-output-link.json`, écrit pendant l'exécution. Ce lien n'était écrit que pour les versions
v001 et v004, celles de l'audit pilote. Or chaque import de mapping ou enregistrement de règles crée une version :
dès la suivante, les routes d'évaluation répondaient 409 `audit_unavailable`, quels que soient les quotas.

L'audit réel, lui, reste réservé aux versions qualifiées : cette garde ne doit conditionner que l'audit.
"""

import json
from pathlib import Path

import pytest

from app.core import control_store
from app.services import audit_settings
from app.services import categorization_evaluation_source as source
from app.services.control_trace import LINK_FILENAME
from tests.unit import fused_run_support as support

ENTRIES = "Key;Department;PCI_Classification;Amount\nK1;FDI;Classified;10\nK2;FDI;Classified;20\n"


def _run_at_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int) -> tuple[dict, Path]:
    """Catégorisation seule (sans enrichissement, sans audit) lancée sur la `version`-ième version du contrôle."""
    definition = support.categorization_definition(enrichment=False)
    workspace = support.make_workspace(tmp_path, monkeypatch, entries=ENTRIES, categorization=definition)
    for _ in range(version - 1):
        control_store.save_version(workspace["controls"], support.CATEGORIZATION, definition)
    execution = support.launch(workspace, sources={"synthese_od": "entries.csv"})
    root = workspace["untracked"] / "runs" / support.CATEGORIZATION / execution["run_id"]
    return execution, root


# v001 et v004 : les versions de l'audit pilote. v002 et v006 : jamais vues par cette liste (v006 est celle de l'UAT).
@pytest.mark.parametrize("version", [1, 2, 4, 6])
def test_a_run_without_audit_keeps_its_evaluation_source_at_any_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int):
    execution, root = _run_at_version(tmp_path, monkeypatch, version)

    assert execution["status"] == "succeeded"
    assert execution["control_version"] == f"v{version:03d}"
    assert (root / LINK_FILENAME).is_file()
    manifest = json.loads((root / "control-trace" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["categorization_link"] == "verified"
    # Ce que les routes d'évaluation font avant de répondre : sans source, elles renvoient 409 `audit_unavailable`.
    assert source.select_mode(execution, root, execution["run_id"]).mode == "run_outputs"


def test_the_real_audit_stays_reserved_to_the_qualified_versions():
    """La liste des versions ne garde plus que l'audit : une version hors liste ne l'active jamais."""
    limits = audit_settings.AuditResourceLimits(
        batch_rows=1,
        batch_bytes=1,
        resource_bytes=1,
        staging_bytes=1,
        duckdb_memory_bytes=1,
        duckdb_temp_bytes=1,
        duckdb_threads=1,
        query_timeout_seconds=1,
        page_rows=1,
        response_bytes=1,
        concurrent_runs=1,
    )
    requested = audit_settings.AuditSettings(enabled=True, resource_limits=limits)

    assert audit_settings.audit_capture_eligible(support.CATEGORIZATION, "v004")
    assert not audit_settings.audit_capture_eligible(support.CATEGORIZATION, "v006")
    captured = audit_settings.capture_audit_settings(support.CATEGORIZATION, "v006", ("synthese_od",), requested)
    assert captured["requested_enabled"] is True
    assert captured["eligible"] is False
    assert captured["enabled"] is False
    qualified = audit_settings.capture_audit_settings(support.CATEGORIZATION, "v004", ("synthese_od",), requested)
    assert qualified["enabled"] is True
