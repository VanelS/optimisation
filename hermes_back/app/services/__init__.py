"""Ré-exports de compatibilité — permettent aux anciens imports de continuer à fonctionner
pendant la transition vers la nouvelle structure en sous-dossiers.

Ancien : from app.services import excel_reader
Nouveau : from app.services.readers import excel_reader
"""
# readers
# ai
from app.services.ai import chat_service, rule_suggestion_service, sql_gen_service  # noqa: F401
# auth
from app.services.auth import auth_service, oauth_client, security, setup  # noqa: F401
from app.services.readers import excel_reader, pdf_reader, sqlite_reader  # noqa: F401
# stores
from app.services.stores import (  # noqa: F401
    database_store,
    dataset_descriptors,
    sql_query_store,
    workbook_store,
)
