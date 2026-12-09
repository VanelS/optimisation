"""Construction de la documentation.

Le HTML est produit par Jinja2 sandboxé — la même chaîne de rendu que les rapports
de contrôle, sans l'étape de conversion PDF. Cela supprime la dépendance à
xhtml2pdf (et ses sous-dépendances) pour la commande `docs`, tout en gardant la
garantie : si la chaîne de rendu casse, la documentation casse avec elle.
"""

from datetime import UTC, datetime
from pathlib import Path

from app import config
from app.core.utils_io import confine
from app.main_pipeline_control.step4_action.postprocess.diagrams import mermaid_execution_graph, write_diagrams
from app.main_pipeline_control.step4_action.postprocess.render import render_html

# parents[4] remonte de postprocess → step4_action → step3 → … → src → hermes_back
DOCS_ROOT = Path(__file__).resolve().parents[4] / "docs"
DOCUMENTS = ("guide_utilisateur", "technique")


def documentation_context() -> dict[str, object]:
    """Le contexte injecté dans les deux documents.

    `version` vient de config.VERSION, donc de pyproject.toml : une version écrite
    en dur dans un document se désynchronise dès la release suivante.
    """
    return {
        "version": config.VERSION,
        "date": datetime.now(UTC).strftime("%d/%m/%Y"),
        "css": (DOCS_ROOT / "templates" / "_style.css").read_text(encoding="utf-8"),
        "mermaid_graph": mermaid_execution_graph(),
        "report_max_rows": config.get_report_max_rows(),
    }


def build_documentation(destination: Path | None = None) -> dict[str, Path]:
    """Génère les diagrammes puis les deux HTML. Rend le mapping nom → chemin."""
    output_dir = destination or confine(config.get_untracked_dir(), "docs")
    output_dir.mkdir(parents=True, exist_ok=True)

    write_diagrams(DOCS_ROOT / "diagrams")
    context = documentation_context()

    outputs: dict[str, Path] = {}
    for name in DOCUMENTS:
        source = (DOCS_ROOT / "templates" / f"{name}.html.j2").read_text(encoding="utf-8")
        html = render_html(source, context)
        out_path = output_dir / f"{name}.html"
        out_path.write_text(html, encoding="utf-8")
        outputs[name] = out_path
    return outputs
