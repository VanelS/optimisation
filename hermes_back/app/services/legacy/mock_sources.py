"""Portage fidèle de `ui-reference/mock-data.js`.

⚠️ **Ne rien régénérer, ne rien « améliorer ».** L'axe 1 du barème de parité compare les
cellules une à une entre le template et l'application. La feuille JV est produite par un
générateur pseudo-aléatoire à graine fixe (`seed = 7`) : changer la graine, l'algorithme ou
**l'ordre des appels** décale toute la feuille sans qu'aucun test front ne casse.
"""
from app.schemas.sources import (
    CellValue,
    DatabaseRead,
    DbColumnRead,
    DbTableRead,
    SheetRead,
    SqlColumnRead,
    SqlResultRead,
    WorkbookRead,
)
COMPTES: list[list[str]] = [
    ["3010000", "Titres de transaction", "EUR"],
    ["3741100", "Dérivés de taux — actif", "EUR"],
    ["3741200", "Dérivés de change — actif", "USD"],
    ["4011000", "Contreparties — appels de marge", "EUR"],
    ["4670000", "Comptes de régularisation", "EUR"],
    ["5118000", "Effets à l'encaissement", "GBP"],
    ["6611000", "Charges d'intérêts", "EUR"],
    ["7021000", "Produit net bancaire — trading", "EUR"],
    ["7681000", "Produits financiers divers", "USD"],
    ["3741300", "Dérivés actions — actif", "EUR"],
]
BOOKS = ["MAT-RATES", "MAT-FX", "MAT-EQ", "EMATCH-01"]
LIBELLES = [
    "Valorisation MTM quotidienne",
    "Appel de marge initial",
    "Coupon couru — swap de taux",
    "Réévaluation position FX",
    "Cession titre — dénouement",
    "Commission de structuration",
    "Ajustement CVA/DVA",
    "Intérêts courus non échus",
]
class _Lcg:
    """Générateur congruentiel linéaire — réplique exacte de celui de `mock-data.js`."""
    def __init__(self, seed: int = 7) -> None:
        self._seed = seed
    def __call__(self) -> float:
        self._seed = (self._seed * 9301 + 49297) % 233280
        return self._seed / 233280
def _gen_jv() -> list[list[CellValue]]:
    rows: list[list[CellValue]] = [
        ["Journal des écritures — Matisse", "", "", "", "", "", "", ""],
        ["Période : Mai 2026", "Périmètre : CIB", "", "", "", "Export : 03/06/2026 06:12", "", ""],
        ["", "", "", "", "", "", "", ""],
        ["Date", "Pièce", "Compte", "Intitulé", "Book", "Devise", "Débit", "Crédit"],
    ]
    rnd = _Lcg(7)
    for i in range(38):
        compte = COMPTES[int(rnd() * len(COMPTES))]
        day = f"{2 + int(rnd() * 27):02d}"
        piece = "JV" + str(240500 + i)
        montant = rnd() * 4_800_000 + 12_000
        debit = rnd() > 0.5
        rows.append(
            [
                f"2026-05-{day}",
                piece,
                compte[0],
                LIBELLES[int(rnd() * len(LIBELLES))],
                BOOKS[int(rnd() * len(BOOKS))],
                compte[2],
                montant if debit else "",
                "" if debit else montant,
            ]
        )
    return rows
def _gen_cadrage() -> list[list[CellValue]]:
    """Feuille à **deux plages distinctes** : rapprochement A3:F13, synthèse H3:J13."""
    recon: list[list[CellValue]] = [
        ["3010000", "Titres de transaction", 18432900.5, 18432900.5, 0, "OK"],
        ["3741100", "Dérivés de taux — actif", 7720500.0, 7719980.0, 520.0, "Écart"],
        ["3741200", "Dérivés de change — actif", 4459120.3, 4459120.3, 0, "OK"],
        ["3741300", "Dérivés actions — actif", 2210775.0, 2210775.0, 0, "OK"],
        ["4011000", "Contreparties — appels de marge", 990430.0, 988900.0, 1530.0, "Écart"],
        ["4670000", "Comptes de régularisation", 145220.0, 145220.0, 0, "OK"],
        ["5118000", "Effets à l'encaissement", 60840.0, 60840.0, 0, "OK"],
        ["6611000", "Charges d'intérêts", 1208300.0, 1208300.0, 0, "OK"],
        ["7021000", "Produit net bancaire", 9043110.0, 9043110.0, 0, "OK"],
        ["7681000", "Produits financiers divers", 332905.0, 331200.0, 1705.0, "Écart"],
    ]
    synth: list[list[CellValue]] = [
        ["Total écart (EUR)", 3755.0, 5000.0],
        ["Comptes en écart", 3, 0],
        ["Taux de cadrage", "99,4 %", "99,0 %"],
        ["Lignes contrôlées", 10, ""],
        ["Statut global", "À revoir", ""],
    ]
    n = 10
    blank: list[CellValue] = [""] * n
    rows: list[list[CellValue]] = []
    titre = list(blank)
    titre[0] = "Cadrage Matisse / eMatch — Mai 2026"
    rows.append(titre)
    rows.append(list(blank))
    entete = list(blank)
    for i, v in enumerate(["Compte", "Intitulé", "Solde Matisse", "Solde eMatch", "Écart", "Statut"]):
        entete[i] = v
    entete[7], entete[8], entete[9] = "Indicateur", "Valeur", "Seuil"
    rows.append(entete)
    for i, rec in enumerate(recon):
        row = list(blank)
        row[0:6] = rec
        if i < len(synth):
            row[7], row[8], row[9] = synth[i]
        rows.append(row)
    return rows
def _gen_seuils() -> list[list[CellValue]]:
    return [
        ["Paramètres de contrôle — seuils", "", "", ""],
        ["", "", "", ""],
        ["Contrôle", "Libellé", "Seuil alerte", "Seuil blocage"],
        ["CTRL-002", "Cadrage soldes Matisse/eMatch", 5000, 25000],
        ["CTRL-012", "Complétude des écritures", 0.99, 0.95],
        ["CTRL-018", "Cohérence devise / book", 0, 3],
        ["CTRL-024", "Appels de marge non rapprochés", 1000, 10000],
    ]
def _gen_comptes() -> list[list[CellValue]]:
    rows: list[list[CellValue]] = [
        ["Référentiel comptes", "", "", ""],
        ["", "", "", ""],
        ["Numéro", "Intitulé", "Devise pivot", "Classe"],
    ]
    rows.extend([c[0], c[1], c[2], c[0][0]] for c in COMPTES)
    return rows
def workbook() -> WorkbookRead:
    return WorkbookRead(
        fichier="JV3_Matisse_2026-05.xlsx",
        taille="284 Ko",
        feuilles=[
            SheetRead(nom="JV", rows=_gen_jv()),
            SheetRead(nom="Cadrage", rows=_gen_cadrage()),
            SheetRead(nom="Seuils", rows=_gen_seuils()),
            SheetRead(nom="Comptes", rows=_gen_comptes()),
        ],
    )
def detection() -> dict[str, str]:
    """Plages auto-détectées par feuille — bouton « Détecter la plage »."""
    return {"JV": "A4:H42", "Cadrage": "A3:F13", "Seuils": "A3:D7", "Comptes": "A3:D13"}
_TABLES: list[tuple[str, list[tuple[str, str, str | None]], int]] = [
    (
        "ecritures",
        [
            ("id", "INTEGER", "pk"),
            ("date_compta", "DATE", None),
            ("piece", "TEXT", None),
            ("compte", "TEXT", None),
            ("libelle", "TEXT", None),
            ("book", "TEXT", None),
            ("devise", "TEXT", None),
            ("debit", "REAL", None),
            ("credit", "REAL", None),
            ("perimetre", "TEXT", None),
        ],
        48213,
    ),
    (
        "comptes",
        [
            ("numero", "TEXT", "pk"),
            ("intitule", "TEXT", None),
            ("classe", "TEXT", None),
            ("devise_pivot", "TEXT", None),
        ],
        312,
    ),
    (
        "books",
        [
            ("code", "TEXT", "pk"),
            ("libelle", "TEXT", None),
            ("entite", "TEXT", None),
            ("desk", "TEXT", None),
        ],
        24,
    ),
    ("perimetres", [("code", "TEXT", "pk"), ("libelle", "TEXT", None)], 6),
    (
        "seuils_controle",
        [
            ("controle", "TEXT", "pk"),
            ("libelle", "TEXT", None),
            ("seuil_alerte", "REAL", None),
            ("seuil_blocage", "REAL", None),
        ],
        18,
    ),
]
def database() -> DatabaseRead:
    return DatabaseRead(
        fichier="matisse_referentiel.sqlite",
        taille="1,9 Mo",
        tables=[
            DbTableRead(
                nom=nom,
                cols=[DbColumnRead(nom=c, type=t, cle=k) for c, t, k in cols],
                lignes=lignes,
            )
            for nom, cols, lignes in _TABLES
        ],
    )
def default_sql() -> str:
    return """SELECT  e.compte,
        c.intitule,
        SUM(e.debit)  AS total_debit,
        SUM(e.credit) AS total_credit,
        SUM(e.debit) - SUM(e.credit) AS solde
FROM    ecritures e
JOIN    comptes  c ON c.numero = e.compte
WHERE   e.perimetre = 'CIB'
  AND   e.date_compta BETWEEN '2026-05-01' AND '2026-05-31'
GROUP BY e.compte, c.intitule
ORDER BY ABS(solde) DESC;"""
def sql_result() -> SqlResultRead:
    """Résultat simulé, constant quelle que soit la requête — comme le prototype."""
    return SqlResultRead(
        colonnes=[
            SqlColumnRead(nom="compte", type="TEXT"),
            SqlColumnRead(nom="intitule", type="TEXT"),
            SqlColumnRead(nom="total_debit", type="REAL"),
            SqlColumnRead(nom="total_credit", type="REAL"),
            SqlColumnRead(nom="solde", type="REAL"),
        ],
        lignes=[
            ["3010000", "Titres de transaction", 24180900.5, 5748000.0, 18432900.5],
            ["7021000", "Produit net bancaire — trading", 1320440.0, 10363550.0, -9043110.0],
            ["3741100", "Dérivés de taux — actif", 9012300.0, 1291800.0, 7720500.0],
            ["3741200", "Dérivés de change — actif", 5102440.3, 643320.0, 4459120.3],
            ["3741300", "Dérivés actions — actif", 2710775.0, 500000.0, 2210775.0],
            ["6611000", "Charges d'intérêts", 1208300.0, 0.0, 1208300.0],
            ["4011000", "Contreparties — appels de marge", 1502430.0, 512000.0, 990430.0],
            ["7681000", "Produits financiers divers", 41205.0, 374110.0, -332905.0],
            ["4670000", "Comptes de régularisation", 290220.0, 145000.0, 145220.0],
            ["5118000", "Effets à l'encaissement", 60840.0, 0.0, 60840.0],
        ],
        duree_ms=38,
    )
