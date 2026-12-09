"""Production du rapport : template résolu, contexte construit, moteur choisi.

Le point d'entrée unique du nœud 4 pour `create_report=true`. Trois responsabilités
séparées et testables une par une : `templates.resolve_template` trouve le fichier,
`report_context.build_report_context` construit ce que le template verra, et `render`
rend dans le bac à sable. Les assembler ici plutôt que dans le nœud garde le nœud
lisible et rend la chaîne testable sans graphe.
"""

from pathlib import Path
from typing import Any

import pandas as pd

from app.core.mem_debug import log_mem
from app.main_pipeline_control.models.control_params import ControlParams
from app.main_pipeline_control.step4_action.postprocess import render, templates
from app.main_pipeline_control.step4_action.postprocess.report_context import RunSummary, build_report_context


class ReportFormatMismatchError(ValueError):
    """Le format demandé ne correspond pas au template résolu.

    Un `format: "pdf"` servi par un `.docx` ne peut produire qu'un fichier au mauvais
    contenu sous la mauvaise extension. Lever ici transforme un rapport illisible
    envoyé à un destinataire en incident visible avant l'envoi.
    """


def _check_format(template_path: Path, requested: str) -> None:
    actual = templates.ALLOWED_EXTENSIONS.get(template_path.suffix.lower())
    if actual != requested:
        raise ReportFormatMismatchError(
            f"format demandé {requested!r} mais le template {template_path.name} produit "
            f"du {actual!r}. Corriger `action.format` ou `action.template_id`."
        )


def create_report(
    df: pd.DataFrame,
    params: ControlParams,
    summary: RunSummary,
    *,
    destination: Path,
    templates_root: Path,
    max_rows: int,
) -> tuple[Path, dict[str, Any]]:
    """Rend le rapport et renvoie son chemin plus le contexte utilisé.

    Le contexte est RENDU à l'appelant, pas seulement consommé : c'est lui qu'on
    journalise dans MLflow, et sans lui on ne peut pas rejouer un rapport douteux
    sans relancer tout le contrôle.
    """
    action = params.action
    if not action.template_id or not action.format:
        raise ReportFormatMismatchError(
            "create_report=true sans template_id ni format — la validation Pydantic aurait dû l'attraper au build."
        )

    template_path = templates.resolve_template(templates_root, action.template_id)
    _check_format(template_path, action.format)

    log_mem("create_report:avant_build_context")
    context = build_report_context(df, params, summary, max_rows=max_rows)
    log_mem("create_report:après_build_context")

    if action.format == "pdf":
        log_mem("create_report:avant_render_html")
        html = render.render_html(template_path.read_text(encoding="utf-8"), context)
        log_mem("create_report:après_render_html")
        # `base_url=None` : sans lui, WeasyPrint résout les chemins relatifs contre le
        # répertoire courant. L'url_fetcher refuse déjà tout ce qui n'est pas `data:`,
        # mais ne rien donner à résoudre est la barrière qui ne dépend d'aucune autre.
        log_mem("create_report:avant_html_to_pdf")
        render.html_to_pdf(html, destination, base_url=None)
        log_mem("create_report:après_html_to_pdf")
    else:
        log_mem("create_report:avant_render_docx")
        render.render_docx(template_path, destination, context)
        log_mem("create_report:après_render_docx")
    return destination, context
