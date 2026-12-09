"""Génération des diagrammes de documentation.

Le diagramme du graphe est **généré depuis `build_graph()`**, jamais dessiné à la
main : dessiné, il décrirait le graphe d'il y a six mois et personne ne s'en
apercevrait. Un test vérifie qu'il est à jour — même principe que
`pipeline_definition.txt`.

Les autres diagrammes décrivent des concepts, pas du code : ils sont écrits ici en
Mermaid, et rendus en SVG par un mini-moteur maison pour que la chaîne PDF n'ait
aucune dépendance Node.
"""

from pathlib import Path

MERMAID_HEADER = "%% Généré par src/main_pipeline_control/step4_action/postprocess/diagrams.py — ne pas éditer à la main\n"


def mermaid_execution_graph() -> str:
    """Le graphe des 4 nœuds, GÉNÉRÉ depuis build_graph().

    On ne recopie pas la topologie : on la demande à LangGraph, qui la tient du
    code réellement exécuté.
    """
    # pylint: disable=import-outside-toplevel
    # Import local : sans lui, diagrams importerait tout le graphe, donc
    # langgraph, dans un module que la doc appelle pour cinq figures.
    from app.main_pipeline_control.graph.builder import build_graph

    raw = build_graph().compile().get_graph().draw_mermaid()
    return MERMAID_HEADER + raw


CONCEPTUAL_DIAGRAMS: dict[str, str] = {
    "execution_lifecycle": """flowchart LR
    Q[queued] --> R[running]
    R --> S[succeeded]
    R --> F[failed]
    R -. redémarrage du backend .-> B["balayage au démarrage<br/>error = interrompu par un redémarrage"]
    B --> F
""",
    "two_identities": """flowchart TB
    subgraph technique["Identité TECHNIQUE — où est la ligne"]
        T1["_source_name<br/>_source_sheet<br/>_source_row"]
        T1 --> T2["remonter à la cellule du classeur"]
    end
    subgraph metier["Identité MÉTIER — quelle ligne c'est"]
        M1["identity_columns<br/>ex. filiale + mois"]
        M1 --> M2["identity_key = sha256"]
        M2 --> M3["rapprocher deux exécutions<br/>+ dispositions"]
    end
    X["Une filiale insérée en position 3<br/>décale tous les _source_row"]
    X -. casse .-> T1
    X -. sans effet .-> M1
""",
    "versioning": """flowchart LR
    subgraph controle["data/controls/&lt;id&gt;/"]
        C1[v001.json] --- C2[v002.json] --- C3[v003.json]
        CH[CHAMPION → v003]
    end
    subgraph sql["src/transform/sql/&lt;nom&gt;/"]
        S1[v001.sql] --- S2[v002.sql]
        SH[CHAMPION → v002]
    end
    subgraph prompt["src/prompts/&lt;famille&gt;/"]
        P1[v001/] --- P2[v002/]
        PH[CHAMPION → v002]
    end
    N["Une version publiée<br/>ne se modifie JAMAIS"]
""",
    "ko_path": """flowchart LR
    A["Cellule Excel<br/>Ventes!C4 = 2000"] --> B["Nœud 1<br/>_source_row = 4"]
    B --> C["Nœud 2<br/>JOIN avec le grand livre<br/>ecart_relatif = 0,17"]
    C --> D["Nœud 3<br/>règle ecart_significatif<br/>control_status = ko"]
    D --> E{disposition<br/>active ?}
    E -- non --> F["n_new_ko + 1"]
    E -- oui --> G["déjà jugé le …<br/>par …"]
    F --> H["Excel + rapport PDF<br/>avec _source_row = 4"]
    G --> H
""",
}


def write_diagrams(destination: Path) -> dict[str, Path]:
    """Écrit tous les .mmd et rend le mapping nom → chemin."""
    destination.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    file = destination / "execution_graph.mmd"
    file.write_text(mermaid_execution_graph(), encoding="utf-8")
    written["execution_graph"] = file
    for name, body in CONCEPTUAL_DIAGRAMS.items():
        file = destination / f"{name}.mmd"
        file.write_text(MERMAID_HEADER + body, encoding="utf-8")
        written[name] = file
    return written
