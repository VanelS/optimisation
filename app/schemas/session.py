from pydantic import BaseModel, ConfigDict, Field


class SessionStatus(BaseModel):
    status: str
    user: dict | None = None
    idle_expires_at: str | None = None
    absolute_expires_at: str | None = None


class DraftEncryptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_type: str = Field(min_length=1, max_length=100)
    schema_version: int = Field(ge=1, le=1000)
    label: str | None = Field(default=None, max_length=200)
    payload: dict = Field(default_factory=dict)


class DraftDecryptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    envelope: dict
