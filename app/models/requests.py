"""Modèles Pydantic v2 pour les requêtes entrantes."""

from pydantic import BaseModel, Field


class RunRequest012(BaseModel):
    period: str = Field(
        ...,
        description="Période de contrôle au format DD-MM-YYYY (ex. '30-06-2025')",
        examples=["30-06-2025", "31-03-2025", "30-09-2025"],
    )
    comment: str | None = Field(
        default=None,
        description="Commentaire facultatif associé à cette exécution",
        max_length=500,
    )
