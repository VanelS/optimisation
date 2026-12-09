"""Routes de démonstration — sources de données simulées.
Ces routes servent les données du prototype UI (référence visuelle) sans
aucune base de données réelle. Elles sont montées sur `/api` et peuvent
être consommées par le front pour la démo ou les tests d'intégration.
"""
from fastapi import APIRouter, Depends
from app.schemas.sources import (
    DatabaseRead,
    DefaultSqlRead,
    SqlQueryRun,
    SqlResultRead,
    WorkbookRead,
)
from app.services.auth.security import get_current_user
from app.services.legacy import mock_sources
router = APIRouter(tags=["sources-demo"], dependencies=[Depends(get_current_user)])
@router.get("/workbook", response_model=WorkbookRead)
def get_workbook() -> WorkbookRead:
    """Retourne le classeur de démonstration (JV Matisse mai 2026)."""
    return mock_sources.workbook()
@router.get("/detection")
def get_detection() -> dict[str, str]:
    """Retourne les plages auto-détectées par feuille."""
    return mock_sources.detection()
@router.get("/database", response_model=DatabaseRead)
def get_database() -> DatabaseRead:
    """Retourne la base SQLite de démonstration (référentiel Matisse)."""
    return mock_sources.database()
@router.get("/sql/default", response_model=DefaultSqlRead)
def get_default_sql() -> DefaultSqlRead:
    """Retourne la requête SQL de démonstration."""
    return DefaultSqlRead(sql=mock_sources.default_sql())
@router.post("/sql/execute", response_model=SqlResultRead)
def execute_sql(body: SqlQueryRun) -> SqlResultRead:
    """Retourne le jeu de résultats de démonstration — la requête SQL n'est pas exécutée.
    IMPORTANT: Ce endpoint accepte un body SQL mais ne l'exécute PAS. Il retourne
    toujours des données simulées. Ne jamais connecter ce handler à un vrai moteur SQL
    sans validation et paramétrage rigoureux des requêtes.
    """
    # body.sql is intentionally ignored — demo data only, never executed.
    return mock_sources.sql_result()
