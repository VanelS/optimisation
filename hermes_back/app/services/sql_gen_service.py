"""Compatibility re-export for the relocated SQL generation service."""
from app.services.ai.sql_gen_service import SqlGenService, _stub_sql
__all__ = ["SqlGenService", "_stub_sql"]
