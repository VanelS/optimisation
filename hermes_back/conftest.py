"""Conftest racine — bootstrapping avant tout import applicatif.

Ce fichier est chargé par pytest AVANT tests/conftest.py, donc avant que
``from app.api.app import create_app`` ne déclenche app/config.py au niveau
module.  On positionne IS_DEV_MODE=True ici pour court-circuiter les
validators Pydantic qui exigent SECRET_KEY, SESSION_PEPPER, etc. en production.

Sans cela, Jenkins (qui n'a pas de .env) échoue à l'import avec :
  ValidationError: SECRET_KEY est toujours à sa valeur par défaut …
"""
import os
# Positionné avant tout import de app.* pour que pydantic_settings le lise.
os.environ.setdefault("IS_DEV_MODE", "true")
collect_ignore = [
    "tests/equivalence",
    "tests/test_ingestion.py",
    "tests/test_rules.py",
]
