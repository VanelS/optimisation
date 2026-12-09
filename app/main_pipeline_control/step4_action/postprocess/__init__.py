"""NŒUD 4 — restitution. L'Excel est écrit systématiquement, quel que soit `action`.

Ce paquet ne ré-exporte RIEN. Un `__init__.py` qui remonte un symbole par confort
fait exécuter ses imports à chaque accès au paquet : `from app.postprocess import
rows_view` chargeait ainsi `openpyxl` via `excel_report`, ce qui rendait impurs des
modules qui ne touchent aucun fichier. La pureté n'est pas une propriété d'un module
tant que son paquet peut la lui retirer.
"""
