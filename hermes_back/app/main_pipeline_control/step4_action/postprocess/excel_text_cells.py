"""Un texte reste un texte dans un classeur écrit par pandas et openpyxl.

openpyxl écrit comme une formule toute chaîne de plus d'un caractère qui commence par « = ». Une valeur venue d'un
fichier source ou saisie par un utilisateur (« => voir ticket », « =cmd|... ») devenait ainsi une formule : exécutée à
l'ouverture du classeur, ou signalée comme un fichier corrompu par le tableur.

Les classeurs écrits avec xlsxwriter règlent le même point à la création (``strings_to_formulas: False``).
"""

import numpy as np
import pandas as pd
from openpyxl.worksheet.worksheet import Worksheet

# Types pandas qui ne portent jamais de texte : entiers, flottants, complexes, booléens, dates et durées.
_NEVER_TEXT = "biufcmM"


def _reads_as_formula(value: object) -> bool:
    return isinstance(value, str) and len(value) > 1 and value.startswith("=")


def keep_texts_as_texts(sheet: Worksheet, frame: pd.DataFrame) -> None:
    """Remet en texte les cellules qu'openpyxl a prises pour des formules.

    À appeler juste après ``frame.to_excel(writer, sheet_name=..., index=False)`` : en-têtes en ligne 1, données à
    partir de la ligne 2. Seules les cellules concernées sont touchées.
    """
    for column, name in enumerate(frame.columns, start=1):
        if _reads_as_formula(name):
            sheet.cell(row=1, column=column).data_type = "s"
        values = frame.iloc[:, column - 1]
        if values.dtype.kind in _NEVER_TEXT:
            continue
        for position in np.flatnonzero(values.map(_reads_as_formula).to_numpy(dtype=bool)):
            sheet.cell(row=int(position) + 2, column=column).data_type = "s"
