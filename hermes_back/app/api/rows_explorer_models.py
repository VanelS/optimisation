"""Réponses de l'explorateur des lignes d'une exécution (`/api/executions/{run_id}/rows-explorer`)."""

from typing import Any, Literal

from pydantic import Field

from app.api.schemas import Body, JudgedRow


class ExplorerColumn(Body):
    """Une colonne du résultat : son groupe d'affichage, sa nature (filtre adapté) et sa visibilité par défaut."""

    name: str
    group: str
    kind: str
    default_visible: bool


class ExplorerRow(JudgedRow):
    """Une ligne jugée, avec les valeurs des colonnes demandées (dates Excel converties en AAAA-MM-JJ)."""

    values: dict[str, Any]


class ExplorerPageResponse(Body):
    """Une page de lignes filtrées et triées côté serveur.

    `total` compte les lignes qui passent les filtres, `total_all` toutes celles de l'exécution : le front affiche
    « 12 340 lignes sur 186 797 » et l'action par lot porte sur `total`.
    """

    run_id: str
    control_id: str
    control_version: str
    identity_columns: list[str]
    columns: list[ExplorerColumn]
    selected: list[str]
    total: int
    total_all: int
    limit: int
    offset: int
    rows: list[ExplorerRow]


class ExplorerValue(Body):
    value: Any
    count: int


class ExplorerValuesResponse(Body):
    """Valeurs d'une colonne, les plus fréquentes d'abord, sous les autres filtres actifs."""

    column: str
    values: list[ExplorerValue]
    empty: int
    truncated: bool


class ExplorerJudgeRequest(Body):
    """Jugement de TOUTES les lignes encore à juger sous ces filtres (bouton « Juger le lot »).

    `expected_count` est le nombre affiché au contrôleur avant qu'il valide : si le lot a changé entre-temps
    (quelqu'un a jugé une ligne, un filtre a bougé), le serveur refuse plutôt que de juger un autre ensemble.
    """

    status: str | None = None
    rule_name: str | None = None
    filters: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    judgment: Literal["accepted", "rejected", "to_follow"]
    reason: str = Field(min_length=1, max_length=2000)
    author: str = Field(min_length=1, max_length=200)
    reason_category: Literal["incorrect_data", "obsolete_rule", "authorised_exception"] | None = None
    expected_count: int = Field(ge=1)


class ExplorerJudgeResponse(Body):
    created: int
    conflicts: int
