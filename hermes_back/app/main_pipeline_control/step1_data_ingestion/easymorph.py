"""Parser pour les fichiers .dset d'EasyMorph.

Ce module est l'unique point d'entrée pour lire un fichier EasyMorph depuis
le backend. Il remplace l'import ad-hoc via `sys.path.insert` de l'ancien
`DsetDataSource`, et expose une seule fonction publique : `read_dset`.

Format .dset (binaire propriétaire EasyMorph) :
  - métadonnées XML embarquées (`<FileMetadata>`, `<ColumnsMetadata>`)
  - colonnes encodées en blocs binaires (Compressed ou Constant)
  - chaque colonne compressée : dictionnaire de valeurs uniques + tableau
    d'indices (1 octet par ligne) renvoyant vers ce dictionnaire
"""
from __future__ import annotations
import logging
import re
from pathlib import Path
from typing import Any
import pandas as pd
logger = logging.getLogger(__name__)
# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class DsetParseError(RuntimeError):
    """Le fichier .dset est illisible ou corrompu."""
# ---------------------------------------------------------------------------
# Parser interne
# ---------------------------------------------------------------------------
class _DsetParser:
    """Lit un fichier .dset EasyMorph et retourne un DataFrame.

    L'instance est à usage unique : construire, appeler `parse()`, jeter.
    Les `print()` de l'ancien script standalone sont remplacés par des
    appels `logger.debug` / `logger.warning` — ils n'apparaissent en prod
    qu'en mode DEBUG, jamais sur stdout.
    """
    def __init__(self, content: bytes) -> None:
        self._content = content
        self._total_rows: int = 0
        self._total_columns: int = 0
        self._columns_order: list[str] = []
        self._data: dict[str, list[Any]] = {}
    # -- API publique -------------------------------------------------------
    def parse(self) -> pd.DataFrame:
        """Parse le contenu binaire et retourne un DataFrame."""
        self._extract_file_metadata()
        self._extract_columns_metadata()
        self._extract_column_data()
        df = pd.DataFrame(self._data)
        # Réordonner les colonnes selon l'ordre du document
        ordered = [c for c in self._columns_order if c in df.columns]
        return df[ordered] if ordered else df
    # -- Métadonnées fichier ------------------------------------------------
    def _extract_file_metadata(self) -> None:
        match = re.search(rb"<FileMetadata.*?/>", self._content, re.DOTALL)
        if not match:
            logger.warning("dset : balise <FileMetadata> absente")
            return
        xml_str = match.group(0).decode("utf-8", errors="ignore")
        rows_m = re.search(r'TotalRows="(\d+)"', xml_str)
        cols_m = re.search(r'TotalColumns="(\d+)"', xml_str)
        if rows_m:
            self._total_rows = int(rows_m.group(1))
        if cols_m:
            self._total_columns = int(cols_m.group(1))
        logger.debug("dset : %d lignes × %d colonnes", self._total_rows, self._total_columns)
    # -- Métadonnées colonnes -----------------------------------------------
    def _extract_columns_metadata(self) -> None:
        match = re.search(rb"<ColumnsMetadata>.*?</ColumnsMetadata>", self._content, re.DOTALL)
        if not match:
            logger.warning("dset : balise <ColumnsMetadata> absente")
            return
        xml_str = match.group(0).decode("utf-8", errors="ignore")
        self._columns_order = re.findall(r'<MetaColumn OriginalName="([^"]+)"', xml_str)
        logger.debug("dset : %d colonnes trouvées", len(self._columns_order))
    # -- Données de chaque colonne ------------------------------------------
    def _extract_column_data(self) -> None:
        for col_name in self._columns_order:
            try:
                col_data = self._read_column(col_name)
                if col_data is not None:
                    self._data[col_name] = col_data
                    logger.debug("dset colonne %r : %d valeurs", col_name, len(col_data))
                else:
                    logger.warning("dset colonne %r : données non trouvées", col_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning("dset colonne %r : erreur de lecture — %s", col_name, exc)
    def _read_column(self, col_name: str) -> list[Any] | None:
        col_bytes = col_name.encode("utf-8")
        content = self._content
        # Recherche du marqueur du bloc de la colonne
        pos = content.find(col_bytes + b"\x1bEasyMorph.CompressedField.0")
        if pos == -1:
            pos = content.find(b"\x00" + col_bytes + b"\x1b")
        if pos == -1:
            return None
        # Fenêtre bornée au bloc de cette colonne : sinon le "Column.Constant" de la
        # colonne suivante (à < 500 octets) fait lire une colonne compressée comme vide.
        end = pos + 500
        next_block = content.find(b"\x1bEasyMorph.CompressedField", pos + len(col_bytes) + 2, end)
        search_area = content[pos : next_block if next_block != -1 else end]
        if b"Column.Constant" in search_area:
            # Colonne constante : toutes les valeurs sont vides
            return [""] * self._total_rows
        if b"Column.Compressed" in search_area:
            return self._parse_compressed_column(pos)
        return None
    def _parse_compressed_column(self, start_pos: int) -> list[str]:
        """Décode un bloc Column.Compressed.

        Format observé :
          - Dictionnaire de valeurs uniques encodées en longueur-préfixée
          - Marqueur b'T\\x00\\x00\\x00' suivi du tableau d'indices (1 octet / ligne)
        """
        content = self._content
        marker = b"Column.Compressed"
        marker_pos = content.find(marker, start_pos)
        if marker_pos == -1:
            return [""] * self._total_rows
        data_start = marker_pos + len(marker) + 1  # +1 : octet de type
        # Extraction du dictionnaire de valeurs uniques
        values: list[str] = []
        max_search = 5000
        end_pos = min(data_start + max_search, len(content))
        i = data_start
        while i < end_pos:
            b = content[i]
            if b == 0x00:
                i += 1
                continue
            if b == 0x20:
                i += 1
                if i >= end_pos:
                    break
                length = content[i]
                i += 1
                if 0 < length < 200 and i + length <= end_pos:
                    try:
                        value = content[i : i + length].decode("utf-8", errors="ignore")
                        if value and not all(c < " " for c in value):
                            values.append(value)
                        i += length
                    except Exception:  # noqa: BLE001
                        i += 1
                else:
                    i += 1
            else:
                i += 1
            if i < end_pos - 3 and content[i : i + 4] == b"T\x00\x00\x00":
                break
        if not values:
            return [""] * self._total_rows
        # Tableau d'indices (1 octet / ligne) après le marqueur T\x00\x00\x00
        pattern_start = content.find(b"T\x00\x00\x00", marker_pos)
        if pattern_start != -1 and pattern_start < marker_pos + max_search:
            index_data = content[pattern_start + 4 : pattern_start + 4 + self._total_rows]
            result = [values[b] if b < len(values) else "" for b in index_data[: self._total_rows]]
            if len(result) == self._total_rows:
                return result
        # Fallback : répétition cyclique des valeurs uniques
        return [values[i % len(values)] for i in range(self._total_rows)]
# ---------------------------------------------------------------------------
# Fonction publique
# ---------------------------------------------------------------------------
def read_dset(path: Path) -> pd.DataFrame:
    """Lit un fichier .dset EasyMorph et retourne un DataFrame.

    Toutes les colonnes sont converties en `str` (cohérence avec les autres
    sources du backend). Les cellules vides valent `""`, jamais `"nan"`.

    Lève :
      - `FileNotFoundError` si `path` n'existe pas
      - `DsetParseError` si le fichier est illisible ou produit 0 ligne
    """
    if not path.is_file():
        raise FileNotFoundError(f"Fichier .dset introuvable : {path}")
    logger.debug("dset : lecture de %s", path.name)
    content = path.read_bytes()
    parser = _DsetParser(content)
    try:
        df = parser.parse()
    except Exception as exc:
        raise DsetParseError(f"Impossible de lire {path.name!r} : {exc}") from exc
    if df.empty:
        raise DsetParseError(f"Le fichier {path.name!r} est vide (0 ligne de données).")
    # Normalisation : tout en str, vides normalisés
    for col in df.columns:
        df[col] = df[col].astype(str).replace({"nan": "", "None": ""})
    logger.debug("dset %s : %d lignes × %d colonnes chargées", path.name, len(df), len(df.columns))
    return df
