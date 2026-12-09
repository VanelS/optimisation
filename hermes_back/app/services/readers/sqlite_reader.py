"""Lecture réelle de bases SQLite téléversées — introspection et exécution bornée.

⚠️ **Frontière de sécurité du projet.** L'IHM offre un champ de SQL libre : tout ce qui
n'est pas une lecture bornée doit être refusé *ici*, pas plus haut ni plus loin. Trois
défenses indépendantes, dans cet ordre :

1. **Syntaxique** — une seule instruction, commençant par `SELECT` ou `WITH`, commentaires
   retirés avant analyse.
2. **Connexion** — ouverte en `mode=ro&immutable=1` : le moteur lui-même refuse toute
   écriture, même si le contrôle syntaxique était contourné.
3. **Ressources** — interruption au-delà du délai, plafond de lignes retournées.

Chacune seule serait insuffisante : un contrôle par mots-clés se contourne, une connexion
en lecture seule n'empêche pas une requête interminable, et un plafond de lignes n'empêche
pas un `DROP`.
"""
from __future__ import annotations
import os
import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
CellValue = int | float | str
EN_TETE_SQLITE = b"SQLite format 3\x00"
DEBUTS_AUTORISES = ("select", "with")
class SqliteReadError(ValueError):
    """Base illisible, requête refusée ou hors limites. Traduit en 422 par le router."""
@dataclass(frozen=True)
class SqliteLimits:
    max_bytes: int = 50 * 1024 * 1024
    timeout_seconds: float = 5.0
    max_rows: int = 5_000
DEFAULT_LIMITS = SqliteLimits()
@dataclass(frozen=True)
class ParsedColumn:
    nom: str
    type: str
    cle: str | None = None
@dataclass(frozen=True)
class ParsedTable:
    nom: str
    cols: list[ParsedColumn]
    lignes: int
@dataclass(frozen=True)
class ParsedDatabase:
    tables: list[ParsedTable] = field(default_factory=list)
@dataclass(frozen=True)
class QueryColumn:
    nom: str
    type: str
@dataclass(frozen=True)
class QueryResult:
    colonnes: list[QueryColumn]
    lignes: list[list[CellValue]]
    duree_ms: int
    tronque: bool = False
# ─────────────────────────── Validation de la requête ────────────────────────
def _sans_commentaires(sql: str) -> str:
    """Retire commentaires de ligne et de bloc."""
    sans_bloc = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sans_bloc)
def valider(sql: str) -> str:
    """Retourne la requête nettoyée, ou lève `SqliteReadError`."""
    nettoye = _sans_commentaires(sql).strip().rstrip(";").strip()
    if not nettoye:
        raise SqliteReadError("Requête vide.")
    if not sqlite3.complete_statement(nettoye + ";"):
        raise SqliteReadError("Requête incomplète.")
    if ";" in nettoye:
        premiere, reste = nettoye.split(";", 1)
        if reste.strip():
            raise SqliteReadError("Une seule instruction est acceptée — les requêtes multiples sont refusées.")
        nettoye = premiere.strip()
    if not nettoye.lower().startswith(DEBUTS_AUTORISES):
        raise SqliteReadError("Seules les requêtes de lecture (SELECT, WITH) sont autorisées.")
    return nettoye
# ──────────────────────────────── Connexion ──────────────────────────────────
def _verifier(data: bytes, limits: SqliteLimits) -> None:
    if len(data) > limits.max_bytes:
        raise SqliteReadError(f"Fichier trop volumineux : {len(data)} octets pour un maximum de {limits.max_bytes}.")
    if not data.startswith(EN_TETE_SQLITE):
        raise SqliteReadError("Le fichier n'est pas une base SQLite.")
class _BaseTemporaire:
    """Matérialise les octets sur disque le temps d'une opération, puis efface."""
    def __init__(self, data: bytes, limits: SqliteLimits) -> None:
        _verifier(data, limits)
        self._limits = limits
        fd, self._path = tempfile.mkstemp(suffix=".sqlite", prefix="hermes-")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    def __enter__(self) -> sqlite3.Connection:
        self._cx = sqlite3.connect(f"file:{self._path}?mode=ro&immutable=1", uri=True)
        self._cx.text_factory = str
        limite = time.monotonic() + self._limits.timeout_seconds
        self._depasse = False
        def _interrompre() -> int:
            if time.monotonic() > limite:
                self._depasse = True
                return 1
            return 0
        self._cx.set_progress_handler(_interrompre, 10_000)
        return self._cx
    def __exit__(self, *_exc) -> None:
        try:
            self._cx.close()
        finally:
            for attempt in range(3):
                try:
                    os.unlink(self._path)
                    break
                except PermissionError:
                    if attempt < 2:
                        time.sleep(0.05)
    @property
    def delai_depasse(self) -> bool:
        return self._depasse
# ────────────────────────────── Introspection ────────────────────────────────
def read_schema(data: bytes, limits: SqliteLimits = DEFAULT_LIMITS) -> ParsedDatabase:
    """Tables réelles, leurs colonnes et leur nombre de lignes."""
    base = _BaseTemporaire(data, limits)
    with base as cx:
        try:
            noms = [
                r[0] for r in cx.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
            ]
            tables: list[ParsedTable] = []
            for nom in noms:
                cols = [
                    ParsedColumn(nom=r[1], type=(r[2] or "").upper(), cle="pk" if r[5] else None)
                    for r in cx.execute("SELECT * FROM pragma_table_info(?)", (nom,))
                ]
                echappe = '"' + nom.replace('"', '""') + '"'
                lignes = cx.execute(f"SELECT COUNT(*) FROM {echappe}").fetchone()[0]
                tables.append(ParsedTable(nom=nom, cols=cols, lignes=lignes))
            return ParsedDatabase(tables=tables)
        except sqlite3.DatabaseError as exc:
            if base.delai_depasse:
                raise SqliteReadError("Délai dépassé pendant la lecture du schéma.") from exc
            raise SqliteReadError("Le fichier n'est pas une base SQLite lisible.") from exc
# ──────────────────────────────── Exécution ──────────────────────────────────
def _type_de(valeur: object) -> str:
    if isinstance(valeur, bool):
        return "TEXT"
    if isinstance(valeur, int):
        return "INTEGER"
    if isinstance(valeur, float):
        return "REAL"
    if isinstance(valeur, (bytes, bytearray)):
        return "BLOB"
    return "TEXT"
def _valeur(v: object) -> CellValue:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} octets>"
    return str(v)
def execute(data: bytes, sql: str, limits: SqliteLimits = DEFAULT_LIMITS) -> QueryResult:
    """Exécute une requête de lecture. Lève `SqliteReadError` sur tout refus."""
    requete = valider(sql)
    base = _BaseTemporaire(data, limits)
    with base as cx:
        debut = time.perf_counter()
        try:
            cur = cx.execute(requete)
            brut = cur.fetchmany(limits.max_rows + 1)
        except sqlite3.DatabaseError as exc:
            if base.delai_depasse:
                raise SqliteReadError(f"Délai dépassé : la requête a été interrompue après {limits.timeout_seconds} s.") from exc
            raise SqliteReadError(f"Erreur SQL : {exc}") from exc
        duree_ms = round((time.perf_counter() - debut) * 1000)
        tronque = len(brut) > limits.max_rows
        lignes = brut[: limits.max_rows]
        echantillon = lignes[0] if lignes else ()
        colonnes = [
            QueryColumn(
                nom=description[0],
                type=_type_de(echantillon[i]) if i < len(echantillon) else "TEXT",
            )
            for i, description in enumerate(cur.description or ())
        ]
        return QueryResult(
            colonnes=colonnes,
            lignes=[[_valeur(v) for v in ligne] for ligne in lignes],
            duree_ms=duree_ms,
            tronque=tronque,
        )
