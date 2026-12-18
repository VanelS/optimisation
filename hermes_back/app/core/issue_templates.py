"""Deterministic French explanations, available without a language model."""
from __future__ import annotations
from app.core.data_issues import MAX_EXAMPLES, PERSONAL_DATA_SOURCES, DataIssue, IssueCode
_STEPS = {
    "data_ingestion": "lecture des fichiers",
    "data_transformation": "enrichissement des données",
    "process_control": "contrôle des données",
    "action": "production des résultats",
}
def render_issue(issue: DataIssue) -> str:
    source = f'"{issue.source}"' if issue.source else "concernée"
    columns = ", ".join(f'"{column}"' for column in issue.columns) or "attendue"
    count = str(issue.count) if issue.count is not None else "plusieurs"
    examples = ""
    if issue.source not in PERSONAL_DATA_SOURCES and issue.examples:
        examples = " (exemples : " + ", ".join(example[:80] for example in issue.examples[:MAX_EXAMPLES]) + ")"
    templates = {
        IssueCode.MISSING_SOURCES: lambda: (
            "Des sources nécessaires au contrôle OD sont absentes"
            + examples
            + ". Déposez tous les fichiers requis avant de relancer le contrôle."
        ),
        IssueCode.MISSING_COLUMNS: lambda: (
            f"Le fichier de la source {source} ne contient pas les colonnes attendues : {columns} ({count}). "
            "Vérifiez que vous avez déposé le bon fichier et que les en-têtes n'ont pas été modifiés."
        ),
        IssueCode.NON_UNIQUE_KEY: lambda: (
            f"La source {source} contient {count} valeurs en double sur la clé ({columns}){examples}. "
            "Chaque valeur doit apparaître une seule fois : supprimez ou fusionnez les doublons."
        ),
        IssueCode.CONTRADICTORY_USER_MAPPING: lambda: (
            f"Le mapping utilisateurs/départements donne plusieurs affectations différentes pour un même identifiant ({count} identifiants concernés). "
            "Harmonisez les lignes concernées."
        ),
        IssueCode.DUPLICATE_OD_KEYS: lambda: (
            f"La source {source} contient {count} clés d'écritures OD en double{examples}. "
            "Vérifiez les numéros de documents et de lignes, puis supprimez ou corrigez les doublons."
        ),
        IssueCode.EMPTY_SYNTHESIS: lambda: (
            f"Aucune écriture de la source {source} ne subsiste après les filtres métier"
            + (" et la liste d'entités" if "n_synthesis_entities" in issue.context else "")
            + ". "
            "Vérifiez la période du fichier OD et le périmètre du contrôle."
        ),
        IssueCode.RESOURCE_LIMIT: lambda: (
            "Un fichier est trop volumineux pour être traité avec les ressources disponibles. Réduisez sa taille ou contactez le support."
        ),
        IssueCode.UNKNOWN: lambda: (
            f"Une erreur technique est survenue à l'étape {_STEPS.get(issue.node or '', 'du traitement')}. "
            "Transmettez la référence du run au support."
        ),
    }
    return templates.get(issue.code, templates[IssueCode.UNKNOWN])()

