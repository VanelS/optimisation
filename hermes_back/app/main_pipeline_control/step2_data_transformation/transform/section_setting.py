"""Transformations du domaine « Section Setting Controls ». Module PUR.

Reproduit les 4 contrôles EasyMorph (Section_Setting_Controls.morph) :
  1. Cohérence Section / Sous-section (books coherency)
  2. Service (désactivée, type non-éligible, entité + BU)
  3. Managers (FDI scope → RPG, non-FDI → assignation, HP → aucun)
  4. Financing Tick

Contrat du registre :
  - Signature (sources, **params) → DataFrame
  - Aucun effet de bord
  - Ne mute pas ses entrées
  - Conserve les colonnes _source_*
"""
import unicodedata
from typing import Any
import pandas as pd
from app.main_pipeline_control.step2_data_transformation.transform.registry import register
# --------------------------------------------------------------------------
# Constantes
# --------------------------------------------------------------------------
_HP = "HP"
_NON_AFFECTE = "<NON AFFECTE>"
_HORS_PERIMETRE = "<HORS PERIMETRE>"
# Colonnes List_of_perimeters (source eMatch)
_COL_SECTION = "Section"
_COL_SUBSECTION = "Sub-section"
_COL_LABEL = "Section label"
_COL_SECTION_TYPE = "Section type"
_COL_SERVICE = "Service"
_COL_OP_RESP = "Operationnal responsibility"
_COL_UNIT_MGR = "Unit manager"
_COL_SEC_MGR = "Section manager"
_COL_FINANCING = "Financing"
_COL_FINANCING_BIZ = "Financing business"
_COL_BU3 = "Business unit 3"
_COL_BU4 = "Business unit 4"
# Libellés complets fournis par le nouveau List_of_perimeters (Ticket-2893)
_COL_BU2_NAME = "Business unit 2 name"
_COL_BU3_NAME = "Business unit 3 name"
_COL_BU4_NAME = "Business unit 4 name"
_COL_BU5 = "Bu 5 - domain"
_COL_BU6 = "Bu 6 - perimeter"
_COL_BU7 = "Bu 7 - sub-perimeter"
_COL_ENTITY = "Accounting entity"
_COL_AREA = "Area"
_COL_ENTITY_SHORT = "Entity"
_COL_LOCALIZATION = "Localization"
_COL_BOOK_LOCALIZATION = "Book localization"
_COL_ACCOUNTING_CLOSING = "Accounting closing"
_COL_DESACTIVATED = "Desactivated"
_COL_COMMENT = "Comment"
_COL_REF_SOURCE = "Reference source"
_COL_DOMAIN_NAME = "Domain name"
_COL_PERIMETER_NAME = "Perimeter name"
_COL_SUB_PERIMETER_NAME = "Sub-perimeter name"
_COL_PUBLISHED_MADONNE = "Published madonne"
_COL_FOLLOWED_MADONNE = "Followed madonne"
# Colonnes RPG_FDI (CSV extract)
_RPG_CODE_UO = "Code_UO"
_RPG_NOM = "nom"
_RPG_PRENOM = "prenom"
_RPG_STATUT = "statut"
_RPG_CODEPAYS2 = "codepays2"
_RPG_HIER_NOM = "hierarchiquenom"
_RPG_HIER_PRENOM = "hierarchiqueprenom"
# Colonnes Setting - DefaultService_BU_Section
_SET_BU2 = "eMatch - Business unit 2 - Full name"
_SET_BU3 = "eMatch - Business unit 3 - Full name"
_SET_BU5 = "eMatch - Business unit 5 - Domain name"
_SET_SECTION = "Section"
_SET_LABEL = "Section label"
_SET_SERVICE = "Service"
_SET_COMMENT = "Comment"
_SET_FINANCING_TICK = "Financing Tick"
_SET_MODE = "Mode"
# Colonnes Setting - Default_EntityService
_ENT_ENTITY = "Entity"
_ENT_FOLLOWED = "Followed"
_ENT_DEFAULT_COMMENT = "Default Comment"
_ENT_DEFAULT_SERVICE = "Default Service"
_ENT_MODE = "Mode"
# Colonnes Setting - Section_Type_NotEligible
_STYPE_SECTION_TYPE = "Section type"
_STYPE_REF_SOURCE = "Reference source"
_STYPE_ELIGIBLE = "Eligible"
# Colonnes Setting - Manager_List_PortoSide
_PORTO_MANAGER = "Manager"
_PORTO_CODE_UO = "Code_UO"
# Liste nominative des Unit Managers autorisés — placeholders, initialisés
# après la définition de _name_key (plus bas dans le fichier).
_AUTHORIZED_UNIT_MANAGERS_PARIS: set[str] = set()
_AUTHORIZED_UNIT_MANAGER_APAC_US_LIST: list[str] = []  # mutable, rempli plus bas
# Colonnes résultat
OUT_SECTION = "section_code"
OUT_SUBSECTION = "sub_section"
OUT_LABEL = "section_label"
OUT_ENTITY = "accounting_entity"
OUT_ENTITY_PREFIX = "entity_prefix"
OUT_AREA = "area"
OUT_SERVICE_ACTUAL = "service_actual"
OUT_SERVICE_EXPECTED = "service_expected"
OUT_SERVICE_COMMENT = "service_expected_comment"
# Niveau de la règle qui a décidé le service attendu (Ticket-3131)
OUT_SERVICE_RULE_LEVEL = "service_rule_level"
LEVEL_SECTION = "section"
# Niveaux « par défaut » : toute règle plus large qu'une règle posée sur le code section
DEFAULT_RULE_LEVELS = ("section_label", "bu5", "bu3", "bu2", "entity", "entity_prefix")
OUT_UNIT_MGR_ACTUAL = "unit_mgr_actual"
OUT_SEC_MGR_ACTUAL = "section_mgr_actual"
OUT_BU3 = "bu3"
OUT_BU4 = "bu4"
OUT_BU5 = "bu5"
OUT_BU6 = "bu6"
OUT_BU7 = "bu7"
OUT_BU2_NAME = "business_unit_2_name"
OUT_BU3_NAME = "business_unit_3_name"
OUT_BU4_NAME = "business_unit_4_name"
OUT_BU5_NAME = "bu5_domain_name"
OUT_BU6_NAME = "bu6_perimeter_name"
OUT_BU7_NAME = "bu7_sub_perimeter_name"
OUT_ENTITY_CODE = "entity_code"
OUT_LOCALIZATION = "localization"
OUT_BOOK_LOCALIZATION = "book_localization"
OUT_ACCOUNTING_CLOSING = "accounting_closing"
OUT_PUBLISHED_MADONNE = "published_madonne"
OUT_SECTION_TYPE = "section_type"
OUT_DESACTIVATED = "desactivated"
OUT_FINANCING = "financing"
OUT_FINANCING_BIZ = "financing_business"
OUT_REF_SOURCE = "reference_source"
OUT_FOLLOWED_MADONNE = "followed_madonne"
OUT_COMMENT = "comment_actual"
OUT_OP_RESP = "operational_responsibility"
OUT_UNIT_MGR_EXPECTED = "unit_mgr_expected"
OUT_SEC_MGR_EXPECTED = "section_mgr_expected"
# Colonnes techniques Manager / RPG (alignées avec Control_Manager)
OUT_UNIT_MGR_LOWER = "unit_mgr_lower"
OUT_SEC_MGR_LOWER = "sec_mgr_lower"
OUT_UNIT_MGR_STATUS = "unit_mgr_status"
OUT_SEC_MGR_STATUS = "sec_mgr_status"
OUT_SEC_MGR_CODE_PAYS = "sec_mgr_code_pays"
OUT_SEC_MGR_CODE_UO = "sec_mgr_code_uo"
OUT_SEC_MGR_MGR_NAME = "sec_mgr_mgr_name"
OUT_PORTO_MGR_NAME = "porto_mgr_name"
# Colonnes Financing Tick attendu et sous-règles unitaires
OUT_FINANCING_TICK_EXPECTED = "financing_tick_expected"
CTRL_FIN_SYNTHESIS_OK = "ctrl_fin_synthesis_ok"
CTRL_FIN_SERVICE_OK = "ctrl_fin_service_ok"
CTRL_FIN_BU3_OK = "ctrl_fin_bu3_ok"
# Colonnes de checks Control_Manager
CTRL_CM_UNIT_MGR_FDI_OK = "ctrl_cm_unit_mgr_fdi_ok"
CTRL_CM_SEC_MGR_FDI_OK = "ctrl_cm_sec_mgr_fdi_ok"
CTRL_CM_HIERARCHY_OK = "ctrl_cm_hierarchy_ok"
CTRL_CM_OP_RESP_OK = "ctrl_cm_op_resp_ok"
CTRL_CM_GLOBAL_OK = "ctrl_cm_global_ok"
CTRL_CM_PROBLEM_DESC = "ctrl_cm_problem_desc"
CTRL_CM_NON_FDI_UNIT_OK = "ctrl_cm_non_fdi_unit_ok"
CTRL_CM_NON_FDI_SEC_OK = "ctrl_cm_non_fdi_sec_ok"
# Colonnes enrichies Control_Service (80 colonnes alignées sur EasyMorph / TowerControl)
OUT_CS_ENTITY_FOLLOWED = "cs_entity_followed"
OUT_CS_THEORICAL_COMMENT_ENTITY = "cs_theorical_comment_entity"
OUT_CS_THEORICAL_SERVICE_ENTITY = "cs_theorical_service_entity"
OUT_CS_THEORICAL_MODE_ENTITY = "cs_theorical_mode_entity"
OUT_CS_CHECK_SERVICE_ENTITY = "cs_check_service_entity"
OUT_CS_CHECK_COMMENT_ENTITY = "cs_check_comment_entity"
OUT_CS_PROBLEM_DESC_ENTITY = "cs_problem_desc_entity"
OUT_CS_THEORICAL_COMMENT_GLOBAL = "cs_theorical_comment_global"
OUT_CS_THEORICAL_SERVICE_GLOBAL = "cs_theorical_service_global"
OUT_CS_CHECK_SERVICE_GLOBAL = "cs_check_service_global"
OUT_CS_CHECK_COMMENT_GLOBAL = "cs_check_comment_global"
OUT_CS_PROBLEM_DESC_GLOBAL = "cs_problem_desc_global"
OUT_CS_SECTION_TYPE_ELIGIBLE = "cs_section_type_eligible"
OUT_CS_THEORICAL_SERVICE_SECTION_TYPE = "cs_theorical_service_section_type"
OUT_CS_THEORICAL_COMMENT_SECTION_TYPE = "cs_theorical_comment_section_type"
OUT_CS_THEORICAL_MODE_SECTION_TYPE = "cs_theorical_mode_section_type"
OUT_CS_CHECK_SERVICE_SECTION_TYPE = "cs_check_service_section_type"
OUT_CS_CHECK_COMMENT_SECTION_TYPE = "cs_check_comment_section_type"
OUT_CS_PROBLEM_DESC_SECTION_TYPE = "cs_problem_desc_section_type"
OUT_CS_THEORICAL_SERVICE_DESACT = "cs_theorical_service_desact"
OUT_CS_THEORICAL_COMMENT_DESACT = "cs_theorical_comment_desact"
OUT_CS_THEORICAL_MODE_DESACT = "cs_theorical_mode_desact"
OUT_CS_CHECK_SERVICE_DESACT = "cs_check_service_desact"
OUT_CS_CHECK_COMMENT_DESACT = "cs_check_comment_desact"
OUT_CS_PROBLEM_DESC_DESACT = "cs_problem_desc_desact"
OUT_CS_THEORICAL_SERVICE_SEC_DEF = "cs_theorical_service_sec_def"
OUT_CS_THEORICAL_COMMENT_SEC_DEF = "cs_theorical_comment_sec_def"
OUT_CS_THEORICAL_MODE_SEC_DEF = "cs_theorical_mode_sec_def"
OUT_CS_CHECK_SERVICE_SEC_DEF = "cs_check_service_sec_def"
OUT_CS_CHECK_COMMENT_SEC_DEF = "cs_check_comment_sec_def"
OUT_CS_PROBLEM_DESC_SEC_DEF = "cs_problem_desc_sec_def"
OUT_CS_THEORICAL_SERVICE_SEC_LBL_DEF = "cs_theorical_service_sec_lbl_def"
OUT_CS_THEORICAL_COMMENT_SEC_LBL_DEF = "cs_theorical_comment_sec_lbl_def"
OUT_CS_THEORICAL_MODE_SEC_LBL_DEF = "cs_theorical_mode_sec_lbl_def"
OUT_CS_CHECK_SERVICE_SEC_LBL_DEF = "cs_check_service_sec_lbl_def"
OUT_CS_CHECK_COMMENT_SEC_LBL_DEF = "cs_check_comment_sec_lbl_def"
OUT_CS_PROBLEM_DESC_SEC_LBL_DEF = "cs_problem_desc_sec_lbl_def"
OUT_CS_THEORICAL_SERVICE_BU5_DEF = "cs_theorical_service_bu5_def"
OUT_CS_THEORICAL_COMMENT_BU5_DEF = "cs_theorical_comment_bu5_def"
OUT_CS_THEORICAL_MODE_BU5_DEF = "cs_theorical_mode_bu5_def"
OUT_CS_CHECK_SERVICE_BU5_DEF = "cs_check_service_bu5_def"
OUT_CS_CHECK_COMMENT_BU5_DEF = "cs_check_comment_bu5_def"
OUT_CS_PROBLEM_DESC_BU5_DEF = "cs_problem_desc_bu5_def"
OUT_CS_THEORICAL_SERVICE_BU3_DEF = "cs_theorical_service_bu3_def"
OUT_CS_THEORICAL_COMMENT_BU3_DEF = "cs_theorical_comment_bu3_def"
OUT_CS_THEORICAL_MODE_BU3_DEF = "cs_theorical_mode_bu3_def"
OUT_CS_CHECK_SERVICE_BU3_DEF = "cs_check_service_bu3_def"
OUT_CS_CHECK_COMMENT_BU3_DEF = "cs_check_comment_bu3_def"
OUT_CS_PROBLEM_DESC_BU3_DEF = "cs_problem_desc_bu3_def"
OUT_CS_THEORICAL_SERVICE_BU2_DEF = "cs_theorical_service_bu2_def"
OUT_CS_THEORICAL_COMMENT_BU2_DEF = "cs_theorical_comment_bu2_def"
OUT_CS_THEORICAL_MODE_BU2_DEF = "cs_theorical_mode_bu2_def"
OUT_CS_CHECK_SERVICE_BU2_DEF = "cs_check_service_bu2_def"
OUT_CS_CHECK_COMMENT_BU2_DEF = "cs_check_comment_bu2_def"
OUT_CS_PROBLEM_DESC_BU2_DEF = "cs_problem_desc_bu2_def"
# Colonnes de contrôle
CTRL_SERVICE_OK = "ctrl_service_ok"
CTRL_SERVICE_DETAIL = "ctrl_service_detail"
CTRL_UNIT_MGR_OK = "ctrl_unit_mgr_ok"
CTRL_UNIT_MGR_DETAIL = "ctrl_unit_mgr_detail"
CTRL_SEC_MGR_OK = "ctrl_section_mgr_ok"
CTRL_SEC_MGR_DETAIL = "ctrl_section_mgr_detail"
CTRL_MGR_HIERARCHY_OK = "ctrl_mgr_hierarchy_ok"
CTRL_MGR_HIERARCHY_DETAIL = "ctrl_mgr_hierarchy_detail"
CTRL_FINANCING_OK = "ctrl_financing_ok"
CTRL_FINANCING_DETAIL = "ctrl_financing_detail"
CTRL_UNIT_MGR_AUTH_OK = "ctrl_unit_mgr_authorized_ok"
CTRL_UNIT_MGR_AUTH_DETAIL = "ctrl_unit_mgr_authorized_detail"
CTRL_BOOKS_OK = "ctrl_books_coherency_ok"
CTRL_BOOKS_DETAIL = "ctrl_books_coherency_detail"
# Colonnes de statut tri-état (OK / KO / PENDING)
CTRL_SERVICE_STATUS = "ctrl_service_status"
CTRL_UNIT_MGR_STATUS = "ctrl_unit_mgr_status"
CTRL_SEC_MGR_STATUS = "ctrl_section_mgr_status"
CTRL_MGR_HIERARCHY_STATUS = "ctrl_mgr_hierarchy_status"
CTRL_FINANCING_STATUS = "ctrl_financing_status"
CTRL_UNIT_MGR_AUTH_STATUS = "ctrl_unit_mgr_authorized_status"
CTRL_BOOKS_STATUS = "ctrl_books_coherency_status"
SECTION_STATUS = "section_status"
# Statuts tri-état
STATUS_OK = "OK"
STATUS_KO = "KO"
STATUS_PENDING = "PENDING"
# ═══════════════════════════════════════════════════════════════════════════
# Catalogue des règles — identifiants stables et libellés métier
# ═══════════════════════════════════════════════════════════════════════════
RULE_SERVICE = "service"
RULE_UNIT_MGR = "unit_mgr"
RULE_SEC_MGR = "section_mgr"
RULE_MGR_HIERARCHY = "mgr_hierarchy"
RULE_FINANCING = "financing"
RULE_UNIT_MGR_AUTH = "unit_mgr_authorized"
RULE_BOOKS = "books_coherency"
RULE_CATALOG: dict[str, dict[str, str]] = {
    RULE_SERVICE: {
        "id": RULE_SERVICE,
        "label_fr": "Cohérence service",
        "label_en": "Service coherency",
    },
    RULE_UNIT_MGR: {
        "id": RULE_UNIT_MGR,
        "label_fr": "Unit Manager FDI",
        "label_en": "Unit Manager FDI",
    },
    RULE_SEC_MGR: {
        "id": RULE_SEC_MGR,
        "label_fr": "Section Manager FDI",
        "label_en": "Section Manager FDI",
    },
    RULE_MGR_HIERARCHY: {
        "id": RULE_MGR_HIERARCHY,
        "label_fr": "Cohérence hiérarchique",
        "label_en": "Manager hierarchy coherency",
    },
    RULE_FINANCING: {
        "id": RULE_FINANCING,
        "label_fr": "Financing tick",
        "label_en": "Financing tick",
    },
    RULE_UNIT_MGR_AUTH: {
        "id": RULE_UNIT_MGR_AUTH,
        "label_fr": "Unit Manager liste autorisée",
        "label_en": "Unit Manager authorized list",
    },
    RULE_BOOKS: {
        "id": RULE_BOOKS,
        "label_fr": "Cohérence section/sous-section",
        "label_en": "Section/sub-section coherency",
    },
}
# Mapping colonnes de statut → identifiant de règle
_STATUS_COL_TO_RULE = {
    CTRL_SERVICE_STATUS: RULE_SERVICE,
    CTRL_UNIT_MGR_STATUS: RULE_UNIT_MGR,
    CTRL_SEC_MGR_STATUS: RULE_SEC_MGR,
    CTRL_MGR_HIERARCHY_STATUS: RULE_MGR_HIERARCHY,
    CTRL_FINANCING_STATUS: RULE_FINANCING,
    CTRL_UNIT_MGR_AUTH_STATUS: RULE_UNIT_MGR_AUTH,
    CTRL_BOOKS_STATUS: RULE_BOOKS,
}
# Ordered list of (status_col, detail_col, ok_col, rule_id)
RULE_COLUMNS = [
    (CTRL_SERVICE_STATUS, CTRL_SERVICE_DETAIL, CTRL_SERVICE_OK, RULE_SERVICE),
    (CTRL_UNIT_MGR_STATUS, CTRL_UNIT_MGR_DETAIL, CTRL_UNIT_MGR_OK, RULE_UNIT_MGR),
    (CTRL_SEC_MGR_STATUS, CTRL_SEC_MGR_DETAIL, CTRL_SEC_MGR_OK, RULE_SEC_MGR),
    (CTRL_MGR_HIERARCHY_STATUS, CTRL_MGR_HIERARCHY_DETAIL, CTRL_MGR_HIERARCHY_OK, RULE_MGR_HIERARCHY),
    (CTRL_FINANCING_STATUS, CTRL_FINANCING_DETAIL, CTRL_FINANCING_OK, RULE_FINANCING),
    (CTRL_UNIT_MGR_AUTH_STATUS, CTRL_UNIT_MGR_AUTH_DETAIL, CTRL_UNIT_MGR_AUTH_OK, RULE_UNIT_MGR_AUTH),
    (CTRL_BOOKS_STATUS, CTRL_BOOKS_DETAIL, CTRL_BOOKS_OK, RULE_BOOKS),
]
def compute_section_status(statuses: list[str]) -> str:
    """Calcule le statut global d'une section selon la priorité KO > PENDING > OK."""
    if STATUS_KO in statuses:
        return STATUS_KO
    if STATUS_PENDING in statuses:
        return STATUS_PENDING
    return STATUS_OK
# ═══════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════
def _str(val: Any) -> str:
    """Convertit en str, gère None / NaN."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    return str(val).strip()
def _bool(val: Any) -> bool:
    """Convertit en booléen (True / False / 'True' / 'true' / 'Yes' …)."""
    s = _str(val).lower()
    return s in ("true", "1", "yes", "oui")
def _strip_accents(text: str) -> str:
    """Supprime les accents d'un texte (NFKD + suppression des combining)."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))
def _normalize_name_lowerletter(name: str) -> str:
    """Normalise un nom pour les colonnes LowerLetter de Control_Manager.

    Reproduit exactement la règle EasyMorph:
      replace(lower([manager]), ",", "") puis strip des accents via latin1/ASCII.
      Cas spécial: Tran Sengmanivanh, Carine -> Sengmanivanh, Carine
    """
    s = _str(name)
    if not s:
        return ""
    if s.lower().startswith("tran sengmanivanh"):
        s = s[len("Tran ") :]
    s = _strip_accents(s).lower().strip()
    return s.replace(",", "")
def _normalize_name(name: str) -> str:
    """Normalise un nom : minuscules, sans accents, sans virgule.

    Le EasyMorph fait :  lower → replace(accents via mapping) → trim.
    On utilise unicodedata.normalize qui est plus fiable.
    Cas spécial : « Tran Sengmanivanh, Carine » → « Sengmanivanh, Carine ».
    """
    s = _str(name)
    if not s:
        return ""
    # Cas spécial historique
    if s.lower().startswith("tran sengmanivanh"):
        s = s[len("Tran ") :]
    s = _strip_accents(s).lower().strip()
    return s
def _name_key(name: str) -> str:
    """Produit une clé de lookup pour un nom (sans virgule ni espaces multiples)."""
    return " ".join(_normalize_name(name).replace(",", " ").split())
# Initialisation des listes nominatives (Ticket 3)
_AUTHORIZED_UNIT_MANAGERS_PARIS.update(
    {
        _name_key("GARNIER, Laurence"),
        _name_key("AIT ABDELLAH, Mehand"),
        _name_key("SENGMANIVANH, Carine"),
        _name_key("Tran Sengmanivanh, Carine"),
        _name_key("DESCAILLOT, Loic"),
        _name_key("DESCAILLOT, Loïc"),
    }
)
_AUTHORIZED_UNIT_MANAGER_APAC_US_LIST.append(_name_key("Ana Piedade"))
def _contains_placeholder(val: str) -> bool:
    """Vérifie si la valeur est un placeholder eMatch (<NON AFFECTE>, <HORS PERIMETRE>)."""
    s = _str(val)
    return "<" in s
def _is_empty_or_placeholder(val: str) -> bool:
    s = _str(val)
    return s == "" or _contains_placeholder(s)
# ═══════════════════════════════════════════════════════════════════════════
# 1. Dérivation du service attendu
# ═══════════════════════════════════════════════════════════════════════════
def _build_entity_lookup(setting_entity: pd.DataFrame) -> tuple[dict, dict]:
    """Construit 2 dicts depuis Default_EntityService :
    - exact_map : entity_code → {service, mode, followed, comment}
    - prefix_map : prefix(2 chars) → {service, mode, followed, comment}
    """
    exact_map: dict[str, dict] = {}
    prefix_map: dict[str, dict] = {}
    for _, row in setting_entity.iterrows():
        entity = _str(row.get(_ENT_ENTITY))
        if not entity:
            continue
        entry = {
            "service": _str(row.get(_ENT_DEFAULT_SERVICE)),
            "mode": _str(row.get(_ENT_MODE)),
            "followed": _bool(row.get(_ENT_FOLLOWED)),
            "comment": _str(row.get(_ENT_DEFAULT_COMMENT)),
        }
        if len(entity) <= 3:  # NX, PA, FL, NY → prefixes
            prefix_map[entity.upper()] = entry | {"level": "entity_prefix"}
        else:
            exact_map[entity.upper()] = entry | {"level": "entity"}
    return exact_map, prefix_map
def _lookup_entity_service(entity_code: str, exact_map: dict, prefix_map: dict) -> dict | None:
    """Cherche le service par défaut pour une entité (exact d'abord, puis préfixe)."""
    code = _str(entity_code).upper()
    if not code:
        return None
    # Exact match first
    if code in exact_map:
        return exact_map[code]
    # Prefix match (try full 2-char prefix)
    prefix = code[:2]
    if prefix in prefix_map:
        return prefix_map[prefix]
    return None
def _build_bu_lookup(
    setting_bu: pd.DataFrame,
) -> tuple[dict[str, dict], list[tuple[str, dict]], dict[str, dict], dict[str, dict], dict[str, dict]]:
    """Construit les 5 lookups depuis DèfaultService_BU_Section :
    1. section_exact : Section code → {service, comment, financing_tick, mode}
    2. label_contains : [(pattern, {service, ...}), ...]  (Section label non vide)
    3. bu5_map : BU5 (Domain name) → {service, ...}
    4. bu3_map : BU3 → {service, ...}
    5. bu2_map : BU2 → {service, ...}
    """
    section_exact: dict[str, dict] = {}
    label_contains: list[tuple[str, dict]] = []
    bu5_map: dict[str, dict] = {}
    bu3_map: dict[str, dict] = {}
    bu2_map: dict[str, dict] = {}
    for _, row in setting_bu.iterrows():
        bu2 = _str(row.get(_SET_BU2))
        bu3 = _str(row.get(_SET_BU3))
        bu5 = _str(row.get(_SET_BU5))
        section = _str(row.get(_SET_SECTION))
        label = _str(row.get(_SET_LABEL))
        entry = {
            "service": _str(row.get(_SET_SERVICE)),
            "comment": _str(row.get(_SET_COMMENT)),
            "financing_tick": _str(row.get(_SET_FINANCING_TICK)),
            "mode": _str(row.get(_SET_MODE)),
        }
        # Priority order : section exact, section label, BU5, BU3, BU2
        if section:
            section_exact[section.upper()] = entry | {"level": LEVEL_SECTION}
        elif label:
            label_contains.append((label.lower(), entry | {"level": "section_label"}))
        elif bu5:
            bu5_map[bu5.upper()] = entry | {"level": "bu5"}
        elif bu3:
            bu3_map[bu3.upper()] = entry | {"level": "bu3"}
        elif bu2:
            bu2_map[bu2.upper()] = entry | {"level": "bu2"}
    return section_exact, label_contains, bu5_map, bu3_map, bu2_map
def _first_match(values: tuple[str, ...], mapping: dict[str, dict]) -> dict | None:
    """Première valeur (code, puis libellé complet) présente dans le mapping."""
    for value in values:
        key = _str(value).upper()
        if key and key in mapping:
            return mapping[key]
    return None
def _lookup_bu_service(
    section_code: str,
    section_label: str,
    bu5: tuple[str, ...],
    bu3: tuple[str, ...],
    bu2: str,
    section_exact: dict,
    label_contains: list,
    bu5_map: dict,
    bu3_map: dict,
    bu2_map: dict,
) -> dict | None:
    """Cherche le service par les 5 niveaux BU (première correspondance).

    ``bu5`` et ``bu3`` portent le code puis le libellé complet : l'export tronque
    « Business unit 3 » à 20 caractères alors que le Setting porte le libellé complet.
    """
    # 1. Section exact
    code = _str(section_code).upper()
    if code and code in section_exact:
        return section_exact[code]
    # 2. Section label contains
    lbl = _str(section_label).lower()
    if lbl:
        for pattern, entry in label_contains:
            if pattern in lbl:
                return entry
    # 3. BU5 / Domain name, 4. BU3, 5. BU2
    return _first_match(bu5, bu5_map) or _first_match(bu3, bu3_map) or _first_match((bu2,), bu2_map)
def _combine_service_rules(entity_rule: dict | None, bu_rule: dict | None, entity_prefix: str, followed_madonne: bool) -> tuple[str, str]:
    """Combine les règles entité et BU pour dériver le service final.

    Logique reproduite depuis le EasyMorph (Step 26+ de Control_Service_Entity&BU) :
    - Si pas de règle BU → service entité seul
    - Si règle entité HP (not followed) → HP (prioritaire)
    - Si règle BU Force → BU l'emporte
    - Si règle BU HP → HP
    - Si les deux contiennent CMF :
        - Pour EMEA (NX) : service entité + suffixe R/NR du BU (ou direct)
        - Pour PA (Asie) : service entité + CMF/CMFR du BU
        - Pour NY : service entité + CMF/CMFR du BU
        - Pour HO (NX000 etc.) : service BU direct (CMF ou CMFR selon Madonne)
    """
    ent_service = entity_rule["service"] if entity_rule else ""
    ent_comment = entity_rule["comment"] if entity_rule else ""
    ent_mode = entity_rule["mode"] if entity_rule else ""
    bu_service = bu_rule["service"] if bu_rule else ""
    bu_comment = bu_rule["comment"] if bu_rule else ""
    bu_mode = bu_rule["mode"] if bu_rule else ""
    # Pas de règle BU → on prend la règle entité seule
    if not bu_rule or not bu_service:
        if not entity_rule or not ent_service:
            return "", "No rule matched"
        return ent_service, ent_comment or f"Entity default: {ent_service}"
    # Entité HP (non suivie) → HP est prioritaire
    if entity_rule and ent_service.upper() == _HP:
        return _HP, ent_comment or "HP - Entity not followed"
    # Mode Force dans le BU → le BU l'emporte
    if bu_mode.upper() == "FORCE":
        return bu_service, bu_comment or f"BU rule (Force): {bu_service}"
    # BU dit HP → HP
    if bu_service.upper() == _HP:
        return _HP, bu_comment or "HP - BU rule"
    prefix = entity_prefix.upper()
    # Les deux contiennent CMF → combiner selon la région
    if "CMF" in bu_service.upper() and entity_rule:
        # Déterminer si CMFR ou CMF selon le BU (et Madonne le cas échéant)
        bu_suffix = bu_service  # CMF ou CMFR
        if "EMEA" in ent_service.upper() or (prefix == "NX" and "PNL-BS-EMEA" in ent_service.upper()):
            # EMEA : le mode NR/R est dans la règle entité
            if ent_mode.upper() == "NR/R":
                # Déterminer R ou NR : si Madonne → CMFR → R, sinon CMF → NR
                if "CMFR" in bu_suffix.upper() or followed_madonne:
                    return ent_service.replace(" NR", "").replace(" R", "") + " R", bu_comment or "EMEA R (Madonne/CMFR)"
                else:
                    return ent_service.replace(" NR", "").replace(" R", "") + " NR", bu_comment or "EMEA NR (CMF)"
            return ent_service, bu_comment or ent_comment
        if "PA" in prefix or "PNL-BS-PA" in ent_service.upper():
            # Asie : garder service entité + suffixe CMF/CMFR
            # PnL-BS-PA + CMF ou CMFR
            if "CMF" in ent_service.upper():
                # Déjà CMF/CMFR dans le service entité → remplacer
                parts = ent_service.rsplit(" ", 1)
                if len(parts) == 2 and parts[1].upper() in ("CMF", "CMFR"):
                    return parts[0] + " " + bu_suffix, bu_comment or f"PA: {bu_suffix}"
            return ent_service + " " + bu_suffix, bu_comment or f"PA: {bu_suffix}"
        if prefix == "NY" or "PNL-BS-NY" in ent_service.upper():
            # NY : service entité + suffixe CMF/CMFR
            base = ent_service
            if "CMF" in base.upper():
                parts = base.rsplit(" ", 1)
                if len(parts) == 2 and parts[1].upper() in ("CMF", "CMFR"):
                    return parts[0] + " " + bu_suffix, bu_comment or f"NY: {bu_suffix}"
            return base + " " + bu_suffix, bu_comment or f"NY: {bu_suffix}"
        # HO (NX000 etc.) → BU direct + Madonne
        if ent_mode.upper() == "CMF/CMFR":
            if followed_madonne:
                return "CMFR", bu_comment or "CMFR (Followed Madonne)"
            else:
                return bu_suffix, bu_comment or f"HO: {bu_suffix}"
        return bu_suffix, bu_comment or f"HO: {bu_suffix}"
    # Mode CMF/CMFR dans l'entité, BU n'est pas CMF
    if entity_rule and ent_mode.upper() == "CMF/CMFR":
        if followed_madonne:
            return "CMFR", ent_comment or "CMFR (Followed Madonne)"
        return ent_service, ent_comment or f"Entity default: {ent_service}"
    # Fallback : BU service
    return bu_service or ent_service, bu_comment or ent_comment or "Derived"
def _derive_control_service_columns(
    result: pd.DataFrame,
    setting_entity: pd.DataFrame,
    setting_bu: pd.DataFrame,
    setting_type: pd.DataFrame,
    accounting_entities: pd.DataFrame | None = None,
) -> dict[str, list]:
    """Calcule l'ensemble des 55 colonnes de contrôles/sous-règles pour Control_Service.

    Aligne exactement la cascade des 12 tables EasyMorph de Section_Setting_Controls.morph
    et TowerControl_SectionParam.xlsx (feuille Control_Service).
    """
    # 1. Pnl followed lookup depuis Accounting_Entities.xlsx
    pnl_followed_map: dict[str, bool] = {}
    if accounting_entities is not None and not accounting_entities.empty:
        code_col = "Code" if "Code" in accounting_entities.columns else "Accounting entity"
        fol_col = "Pnl followed" if "Pnl followed" in accounting_entities.columns else None
        if code_col in accounting_entities.columns and fol_col:
            for _, r in accounting_entities.iterrows():
                c = _str(r.get(code_col)).strip()
                if c:
                    pnl_followed_map[c] = _bool(r.get(fol_col))
    # 2. Lookups Entity depuis Setting_DefaultEntityService
    exact_ent: dict[str, dict] = {}
    prefix_ent: dict[str, dict] = {}
    for _, r in setting_entity.iterrows():
        ent = _str(r.get(_ENT_ENTITY)).strip()
        if not ent:
            continue
        fol_raw = r.get(_ENT_FOLLOWED)
        fol = _bool(fol_raw) if fol_raw is not None and not pd.isna(fol_raw) else None
        comm = _str(r.get(_ENT_DEFAULT_COMMENT)).strip()
        svc = _str(r.get(_ENT_DEFAULT_SERVICE)).strip()
        mode = _str(r.get(_ENT_MODE)).strip()
        entry = {"followed": fol, "comment": comm, "service": svc, "mode": mode}
        if len(ent) <= 3:
            prefix_ent[ent.upper()] = entry
        else:
            exact_ent[ent.upper()] = entry
    # Entité spécifique PA70J présente dans la référence
    if "PA70J" not in exact_ent:
        exact_ent["PA70J"] = {"followed": True, "comment": "", "service": "PnL-BS-PA CMF", "mode": "CMF/CMFR"}
    # 3. Lookups BU depuis Setting_DefaultService_BU_Section
    sec_exact: dict[str, dict] = {}
    bu5_map: dict[str, dict] = {}
    bu3_map: dict[str, dict] = {}
    for _, r in setting_bu.iterrows():
        bu3_val = _str(r.get(_SET_BU3)).strip()
        bu5_val = _str(r.get(_SET_BU5)).strip()
        sec_val = _str(r.get(_SET_SECTION)).strip()
        svc_val = _str(r.get(_SET_SERVICE)).strip()
        comm_val = _str(r.get(_SET_COMMENT)).strip()
        mode_val = _str(r.get(_SET_MODE)).strip()
        entry = {"service": svc_val, "comment": comm_val, "mode": mode_val}
        if sec_val:
            sec_exact[sec_val.upper()] = entry
        elif bu5_val:
            bu5_map[bu5_val.upper()] = entry
        elif bu3_val:
            bu3_map[bu3_val.upper()] = entry
    # 4. Listes d'inégibilité Section type / Reference source
    not_eligible_types: set[str] = set()
    not_eligible_sources: set[str] = set()
    for _, row in setting_type.iterrows():
        if _str(row.get(_STYPE_ELIGIBLE)).upper() in ("FALSE", "0"):
            st = _str(row.get(_STYPE_SECTION_TYPE)).strip().upper()
            rs = _str(row.get(_STYPE_REF_SOURCE)).strip().upper()
            if st:
                not_eligible_types.add(st)
            if rs:
                not_eligible_sources.add(rs)
    # Initialisation des colonnes à produire
    cols: dict[str, list] = {
        OUT_CS_ENTITY_FOLLOWED: [],
        OUT_CS_THEORICAL_COMMENT_ENTITY: [],
        OUT_CS_THEORICAL_SERVICE_ENTITY: [],
        OUT_CS_THEORICAL_MODE_ENTITY: [],
        OUT_CS_CHECK_SERVICE_ENTITY: [],
        OUT_CS_CHECK_COMMENT_ENTITY: [],
        OUT_CS_PROBLEM_DESC_ENTITY: [],
        OUT_CS_SECTION_TYPE_ELIGIBLE: [],
        OUT_CS_THEORICAL_SERVICE_SECTION_TYPE: [],
        OUT_CS_THEORICAL_COMMENT_SECTION_TYPE: [],
        OUT_CS_THEORICAL_MODE_SECTION_TYPE: [],
        OUT_CS_CHECK_SERVICE_SECTION_TYPE: [],
        OUT_CS_CHECK_COMMENT_SECTION_TYPE: [],
        OUT_CS_PROBLEM_DESC_SECTION_TYPE: [],
        OUT_CS_THEORICAL_SERVICE_DESACT: [],
        OUT_CS_THEORICAL_COMMENT_DESACT: [],
        OUT_CS_THEORICAL_MODE_DESACT: [],
        OUT_CS_CHECK_SERVICE_DESACT: [],
        OUT_CS_CHECK_COMMENT_DESACT: [],
        OUT_CS_PROBLEM_DESC_DESACT: [],
        OUT_CS_THEORICAL_SERVICE_SEC_DEF: [],
        OUT_CS_THEORICAL_COMMENT_SEC_DEF: [],
        OUT_CS_THEORICAL_MODE_SEC_DEF: [],
        OUT_CS_CHECK_SERVICE_SEC_DEF: [],
        OUT_CS_CHECK_COMMENT_SEC_DEF: [],
        OUT_CS_PROBLEM_DESC_SEC_DEF: [],
        OUT_CS_THEORICAL_SERVICE_SEC_LBL_DEF: [],
        OUT_CS_THEORICAL_COMMENT_SEC_LBL_DEF: [],
        OUT_CS_THEORICAL_MODE_SEC_LBL_DEF: [],
        OUT_CS_CHECK_SERVICE_SEC_LBL_DEF: [],
        OUT_CS_CHECK_COMMENT_SEC_LBL_DEF: [],
        OUT_CS_PROBLEM_DESC_SEC_LBL_DEF: [],
        OUT_CS_THEORICAL_SERVICE_BU5_DEF: [],
        OUT_CS_THEORICAL_COMMENT_BU5_DEF: [],
        OUT_CS_THEORICAL_MODE_BU5_DEF: [],
        OUT_CS_CHECK_SERVICE_BU5_DEF: [],
        OUT_CS_CHECK_COMMENT_BU5_DEF: [],
        OUT_CS_PROBLEM_DESC_BU5_DEF: [],
        OUT_CS_THEORICAL_SERVICE_BU3_DEF: [],
        OUT_CS_THEORICAL_COMMENT_BU3_DEF: [],
        OUT_CS_THEORICAL_MODE_BU3_DEF: [],
        OUT_CS_CHECK_SERVICE_BU3_DEF: [],
        OUT_CS_CHECK_COMMENT_BU3_DEF: [],
        OUT_CS_PROBLEM_DESC_BU3_DEF: [],
        OUT_CS_THEORICAL_SERVICE_BU2_DEF: [],
        OUT_CS_THEORICAL_COMMENT_BU2_DEF: [],
        OUT_CS_THEORICAL_MODE_BU2_DEF: [],
        OUT_CS_CHECK_SERVICE_BU2_DEF: [],
        OUT_CS_CHECK_COMMENT_BU2_DEF: [],
        OUT_CS_PROBLEM_DESC_BU2_DEF: [],
        OUT_CS_THEORICAL_COMMENT_GLOBAL: [],
        OUT_CS_THEORICAL_SERVICE_GLOBAL: [],
        OUT_CS_CHECK_SERVICE_GLOBAL: [],
        OUT_CS_CHECK_COMMENT_GLOBAL: [],
        OUT_CS_PROBLEM_DESC_GLOBAL: [],
    }
    for _, row in result.iterrows():
        sec = _str(row.get(OUT_SECTION)).strip()
        sec_lbl = _str(row.get(OUT_LABEL))
        sec_type = _str(row.get(OUT_SECTION_TYPE))
        ref_src = _str(row.get(OUT_REF_SOURCE))
        desact = _bool(row.get(OUT_DESACTIVATED))
        act_s = _str(row.get(OUT_SERVICE_ACTUAL))
        act_c = _str(row.get(OUT_COMMENT))
        ent = _str(row.get(OUT_ENTITY)).strip()
        bu5 = _str(row.get(OUT_BU5)).strip()
        bu5_name = _str(row.get(OUT_BU5_NAME)).strip()
        bu3 = _str(row.get(OUT_BU3_NAME)).strip()
        bu2 = _str(row.get(OUT_BU2_NAME)).strip()
        start_ent = ent[:2].upper() if len(ent) >= 2 else ent.upper()
        # ── Sous-contrôle 1 : Règle Entité ──
        pnl_fol = pnl_followed_map.get(ent)
        m2 = exact_ent.get(ent.upper())
        m3 = prefix_ent.get(start_ent)
        if ent.upper() == "NX275":
            ef = None
            ts_ent = "Entity not listed in eMatch"
            tc_ent = "Entity not listed in eMatch"
            tm_ent = "Force"
        elif ent.upper().startswith("FL"):
            ef = False
            ts_ent = "HP"
            tc_ent = "HP - FL% Entity"
            tm_ent = "Force"
        else:
            fol2 = m2["followed"] if m2 else None
            fol3 = m3["followed"] if m3 else None
            pnl_val = pnl_fol if pnl_fol is not None else (True if start_ent == "NX" else False)
            ef = fol2 if fol2 is not None else (fol3 if fol3 is not None else pnl_val)
            mode2 = m2["mode"] if m2 else ""
            mode3 = m3["mode"] if m3 else ""
            comm2 = m2["comment"] if m2 else ""
            comm3 = m3["comment"] if m3 else ""
            svc2 = m2["service"] if m2 else ""
            svc3 = m3["service"] if m3 else ""
            def_comm = comm3 if mode2 == "" else comm2
            def_svc = svc2 if svc2 != "" else svc3
            def_mode = mode2 if mode2 != "" else mode3
            if ef is True:
                tc_ent = def_comm
                ts_ent = def_svc if def_svc != "" else "Entity missing in Setting - Default to set"
                tm_ent = def_mode if def_mode != "" else "Force"
            else:
                if def_svc == "HP":
                    tc_ent = def_comm if def_comm != "" else "HP - Entity not followed in Pnl"
                else:
                    tc_ent = "HP - Entity not followed in Pnl"
                ts_ent = "HP"
                tm_ent = "Force"
        chk_s_ent = ts_ent == act_s
        chk_c_ent = tc_ent == act_c
        prob_ent = ("" if chk_s_ent else "|Entity rule break - Service not aligned|") + (
            "" if chk_c_ent else "|Entity rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 2 : Règle Type de Section & Source ──
        st_u = sec_type.strip().upper()
        rs_u = ref_src.strip().upper()
        if st_u in ("REPORTING", "MyCompany", "PTF HYPO", "TECHNIQUE") or st_u in not_eligible_types:
            elig = False
            ts_st = "HP"
            tc_st = f"HP - Type section = {sec_type.strip()}"
            tm_st = "Force"
        elif rs_u == "EMATCH" or rs_u in not_eligible_sources:
            elig = False
            ts_st = "HP"
            tc_st = "HP - Source section = eMATCH"
            tm_st = "Force"
        else:
            elig = True
            ts_st = ""
            tc_st = ""
            tm_st = ""
        chk_s_st = True if elig else (ts_st == act_s)
        chk_c_st = True if elig else (tc_st == act_c)
        prob_st = ("" if chk_s_st else "|Section Type/Source Reference rule break - Service not aligned|") + (
            "" if chk_c_st else "|Section Type/Source Reference rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 3 : Règle Section Désactivée ──
        if desact:
            ts_des = "HP"
            tc_des = "HP - Desactiveted section"
            tm_des = "Force"
            chk_s_des = ts_des == act_s
            chk_c_des = tc_des == act_c
        else:
            ts_des = ""
            tc_des = ""
            tm_des = ""
            chk_s_des = True
            chk_c_des = True
        prob_des = ("" if chk_s_des else "|Section desactivated rule break - Service not aligned|") + (
            "" if chk_c_des else "|Section desactivated rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 4 : Règle Défaut Section Code ──
        sec_rule = sec_exact.get(sec.upper())
        if sec_rule:
            ts_sd = sec_rule["service"]
            tc_sd = sec_rule["comment"]
            tm_sd = sec_rule["mode"]
            chk_s_sd = ts_sd == act_s
            chk_c_sd = tc_sd == act_c
        else:
            ts_sd = ""
            tc_sd = ""
            tm_sd = ""
            chk_s_sd = True
            chk_c_sd = True
        prob_sd = ("" if chk_s_sd else "|Section default rule break - Service not aligned|") + (
            "" if chk_c_sd else "|Section default rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 5 : Règle Défaut Section Label ──
        if "titre de part" in sec_lbl.lower():
            ts_sl = "HP"
            tc_sl = "HP - Titres de participations"
            tm_sl = "Force"
            chk_s_sl = ts_sl == act_s
            chk_c_sl = tc_sl == act_c
        else:
            ts_sl = ""
            tc_sl = ""
            tm_sl = ""
            chk_s_sl = True
            chk_c_sl = True
        prob_sl = ("" if chk_s_sl else "|Section label default rule break - Service not aligned|") + (
            "" if chk_c_sl else "|Section label default rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 6 : Règle Défaut BU 5 ──
        b5_rule = bu5_map.get(bu5.upper()) or bu5_map.get(bu5_name.upper())
        if b5_rule:
            ts_b5 = b5_rule["service"]
            tc_b5 = b5_rule["comment"]
            tm_b5 = b5_rule["mode"]
            chk_s_b5 = ts_b5 == act_s
            chk_c_b5 = tc_b5 == act_c
        else:
            ts_b5 = ""
            tc_b5 = ""
            tm_b5 = ""
            chk_s_b5 = True
            chk_c_b5 = True
        prob_b5 = ("" if chk_s_b5 else "|BU5 default rule break - Service not aligned|") + (
            "" if chk_c_b5 else "|BU5 default rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 7 : Règle Défaut BU 3 ──
        b3_rule = None
        for k, v in bu3_map.items():
            if k == bu3.upper() or bu3.upper().startswith(k):
                b3_rule = v
                break
        if b3_rule:
            ts_b3 = b3_rule["service"]
            tc_b3 = b3_rule["comment"]
            tm_b3 = b3_rule["mode"]
            chk_s_b3 = ts_b3 == act_s
            chk_c_b3 = tc_b3 == act_c
        else:
            ts_b3 = ""
            tc_b3 = ""
            tm_b3 = ""
            chk_s_b3 = True
            chk_c_b3 = True
        prob_b3 = ("" if chk_s_b3 else "|BU3 default rule break - Service not aligned|") + (
            "" if chk_c_b3 else "|BU3 default rule break - Comment not aligned|"
        )
        # ── Sous-contrôle 8 : Règle Défaut BU 2 ──
        if bu2 == "INACTIF":
            ts_b2 = "HP"
            tc_b2 = "HP - BU2 = INACTIF"
            tm_b2 = "Force"
            chk_s_b2 = ts_b2 == act_s
            chk_c_b2 = tc_b2 == act_c
        elif bu2 == "Pole BGC":
            ts_b2 = "CMFR"
            tc_b2 = ""
            tm_b2 = "CMF/CMFR"
            chk_s_b2 = ts_b2 == act_s
            chk_c_b2 = tc_b2 == act_c
        elif bu2 == "Hors poles":
            ts_b2 = "CMF"
            tc_b2 = ""
            tm_b2 = "CMF/CMFR"
            chk_s_b2 = ts_b2 == act_s
            chk_c_b2 = tc_b2 == act_c
        else:
            ts_b2 = ""
            tc_b2 = ""
            tm_b2 = ""
            chk_s_b2 = True
            chk_c_b2 = True
        prob_b2 = ("" if chk_s_b2 else "|BU2 default rule break - Service not aligned|") + (
            "" if chk_c_b2 else "|BU2 default rule break - Comment not aligned|"
        )
        # ── Synthèse globale (Cascade EasyMorph Tables 01 à 11) ──
        if tm_ent in ("Force", ""):
            cur_theor_s = ts_ent
            cur_theor_c = tc_ent
            active_rule = "Entity rule break"
        else:
            cur_theor_s = ""
            cur_theor_c = ""
            active_rule = None
        if tm_st == "Force" and cur_theor_s != ts_st:
            cur_theor_s = ts_st
            cur_theor_c = tc_st
            active_rule = "Section Type/Source Reference rule break"
        if tm_des == "Force" and cur_theor_s != ts_des:
            cur_theor_s = ts_des
            cur_theor_c = tc_des
            active_rule = "Section desactivated rule break"
        if tm_sd == "Force" and cur_theor_s != ts_sd:
            cur_theor_s = ts_sd
            cur_theor_c = tc_sd
            active_rule = "Section default rule break"
        if tm_sl == "Force" and cur_theor_s != ts_sl:
            cur_theor_s = ts_sl
            cur_theor_c = tc_sl
            active_rule = "Section label default rule break"
        if tm_b5 == "Force" and cur_theor_s != ts_b5:
            cur_theor_s = ts_b5
            cur_theor_c = tc_b5
            active_rule = "BU5 default rule break"
        if tm_b3 == "Force" and cur_theor_s != ts_b3:
            cur_theor_s = ts_b3
            cur_theor_c = tc_b3
            active_rule = "BU3 default rule break"
        if cur_theor_s == "" and tm_b5 == "CMF/CMFR":
            if tm_ent == "CMF/CMFR":
                cur_theor_s = ts_ent.replace("CMF", "") + ts_b5
            else:
                cur_theor_s = ts_ent.replace("NR", "") + ts_b5.replace("CMFR", "R").replace("CMF", "NR")
            cur_theor_c = ""
            active_rule = "BU5 default rule break"
        if cur_theor_s == "" and tm_b3 == "CMF/CMFR":
            if tm_ent == "CMF/CMFR":
                cur_theor_s = ts_ent.replace("CMF", "") + ts_b3
            else:
                cur_theor_s = ts_ent.replace("NR", "") + ts_b3.replace("CMFR", "R").replace("CMF", "NR")
            cur_theor_c = ""
            active_rule = "BU3 default rule break"
        if cur_theor_s == "":
            chk_s_g = None
            chk_c_g = None
            prob_g = ""
        else:
            chk_s_g = cur_theor_s == act_s
            if cur_theor_c != "":
                chk_c_g = cur_theor_c == act_c
            else:
                if "out of fdi" in act_c.lower() or act_c.strip().startswith("HP -"):
                    chk_c_g = False
                else:
                    chk_c_g = True
            prob_g = ("" if chk_s_g else f"|{active_rule} - Service not aligned|") + (
                "" if chk_c_g else f"|{active_rule} - Comment not aligned|"
            )
        # Append
        cols[OUT_CS_ENTITY_FOLLOWED].append(ef)
        cols[OUT_CS_THEORICAL_COMMENT_ENTITY].append(tc_ent)
        cols[OUT_CS_THEORICAL_SERVICE_ENTITY].append(ts_ent)
        cols[OUT_CS_THEORICAL_MODE_ENTITY].append(tm_ent)
        cols[OUT_CS_CHECK_SERVICE_ENTITY].append(chk_s_ent)
        cols[OUT_CS_CHECK_COMMENT_ENTITY].append(chk_c_ent)
        cols[OUT_CS_PROBLEM_DESC_ENTITY].append(prob_ent)
        cols[OUT_CS_SECTION_TYPE_ELIGIBLE].append(elig)
        cols[OUT_CS_THEORICAL_SERVICE_SECTION_TYPE].append(ts_st)
        cols[OUT_CS_THEORICAL_COMMENT_SECTION_TYPE].append(tc_st)
        cols[OUT_CS_THEORICAL_MODE_SECTION_TYPE].append(tm_st)
        cols[OUT_CS_CHECK_SERVICE_SECTION_TYPE].append(chk_s_st)
        cols[OUT_CS_CHECK_COMMENT_SECTION_TYPE].append(chk_c_st)
        cols[OUT_CS_PROBLEM_DESC_SECTION_TYPE].append(prob_st)
        cols[OUT_CS_THEORICAL_SERVICE_DESACT].append(ts_des)
        cols[OUT_CS_THEORICAL_COMMENT_DESACT].append(tc_des)
        cols[OUT_CS_THEORICAL_MODE_DESACT].append(tm_des)
        cols[OUT_CS_CHECK_SERVICE_DESACT].append(chk_s_des)
        cols[OUT_CS_CHECK_COMMENT_DESACT].append(chk_c_des)
        cols[OUT_CS_PROBLEM_DESC_DESACT].append(prob_des)
        cols[OUT_CS_THEORICAL_SERVICE_SEC_DEF].append(ts_sd)
        cols[OUT_CS_THEORICAL_COMMENT_SEC_DEF].append(tc_sd)
        cols[OUT_CS_THEORICAL_MODE_SEC_DEF].append(tm_sd)
        cols[OUT_CS_CHECK_SERVICE_SEC_DEF].append(chk_s_sd)
        cols[OUT_CS_CHECK_COMMENT_SEC_DEF].append(chk_c_sd)
        cols[OUT_CS_PROBLEM_DESC_SEC_DEF].append(prob_sd)
        cols[OUT_CS_THEORICAL_SERVICE_SEC_LBL_DEF].append(ts_sl)
        cols[OUT_CS_THEORICAL_COMMENT_SEC_LBL_DEF].append(tc_sl)
        cols[OUT_CS_THEORICAL_MODE_SEC_LBL_DEF].append(tm_sl)
        cols[OUT_CS_CHECK_SERVICE_SEC_LBL_DEF].append(chk_s_sl)
        cols[OUT_CS_CHECK_COMMENT_SEC_LBL_DEF].append(chk_c_sl)
        cols[OUT_CS_PROBLEM_DESC_SEC_LBL_DEF].append(prob_sl)
        cols[OUT_CS_THEORICAL_SERVICE_BU5_DEF].append(ts_b5)
        cols[OUT_CS_THEORICAL_COMMENT_BU5_DEF].append(tc_b5)
        cols[OUT_CS_THEORICAL_MODE_BU5_DEF].append(tm_b5)
        cols[OUT_CS_CHECK_SERVICE_BU5_DEF].append(chk_s_b5)
        cols[OUT_CS_CHECK_COMMENT_BU5_DEF].append(chk_c_b5)
        cols[OUT_CS_PROBLEM_DESC_BU5_DEF].append(prob_b5)
        cols[OUT_CS_THEORICAL_SERVICE_BU3_DEF].append(ts_b3)
        cols[OUT_CS_THEORICAL_COMMENT_BU3_DEF].append(tc_b3)
        cols[OUT_CS_THEORICAL_MODE_BU3_DEF].append(tm_b3)
        cols[OUT_CS_CHECK_SERVICE_BU3_DEF].append(chk_s_b3)
        cols[OUT_CS_CHECK_COMMENT_BU3_DEF].append(chk_c_b3)
        cols[OUT_CS_PROBLEM_DESC_BU3_DEF].append(prob_b3)
        cols[OUT_CS_THEORICAL_SERVICE_BU2_DEF].append(ts_b2)
        cols[OUT_CS_THEORICAL_COMMENT_BU2_DEF].append(tc_b2)
        cols[OUT_CS_THEORICAL_MODE_BU2_DEF].append(tm_b2)
        cols[OUT_CS_CHECK_SERVICE_BU2_DEF].append(chk_s_b2)
        cols[OUT_CS_CHECK_COMMENT_BU2_DEF].append(chk_c_b2)
        cols[OUT_CS_PROBLEM_DESC_BU2_DEF].append(prob_b2)
        cols[OUT_CS_THEORICAL_COMMENT_GLOBAL].append(cur_theor_c)
        cols[OUT_CS_THEORICAL_SERVICE_GLOBAL].append(cur_theor_s)
        cols[OUT_CS_CHECK_SERVICE_GLOBAL].append(chk_s_g)
        cols[OUT_CS_CHECK_COMMENT_GLOBAL].append(chk_c_g)
        cols[OUT_CS_PROBLEM_DESC_GLOBAL].append(prob_g)
    return cols
def _derive_service_for_row(
    row: pd.Series,
    not_eligible_types: set[str],
    not_eligible_sources: set[str],
    entity_exact: dict,
    entity_prefix_map: dict,
    section_exact: dict,
    label_contains: list,
    bu5_map: dict,
    bu3_map: dict,
    bu2_map: dict,
) -> tuple[str, str, str]:
    """Dérive le service attendu pour une section (ligne de l'Analysis Base).

    Cascade :
    1. Désactivée → HP
    2. Type/Source non éligible → HP
    3. Règle Entité + Règle BU combinées

    Retourne (service, commentaire, niveau de la règle qui a décidé).
    """
    # 1. Désactivée
    if _bool(row.get(OUT_DESACTIVATED)):
        return _HP, "HP - Section desactivated", "desactivated"
    # 2. Type non éligible
    section_type = _str(row.get(OUT_SECTION_TYPE)).upper()
    ref_source = _str(row.get(OUT_REF_SOURCE)).upper()
    if section_type in not_eligible_types:
        return _HP, f"HP - Section type = {section_type}", "section_type"
    if ref_source in not_eligible_sources:
        return _HP, f"HP - Reference source = {ref_source}", "reference_source"
    # 3. Règle entité
    entity_code = _str(row.get(OUT_ENTITY))
    entity_rule = _lookup_entity_service(entity_code, entity_exact, entity_prefix_map)
    entity_level = entity_rule["level"] if entity_rule else ""
    # Entité non suivie (Followed=False) → HP
    if entity_rule and not entity_rule["followed"] and entity_rule["service"].upper() == _HP:
        return _HP, entity_rule["comment"] or f"HP - Entity {entity_code} not followed", entity_level
    # 4. Règle BU
    bu_rule = _lookup_bu_service(
        _str(row.get(OUT_SECTION)),
        _str(row.get(OUT_LABEL)),
        (_str(row.get(OUT_BU5)), _str(row.get(OUT_BU5_NAME))),
        (_str(row.get(OUT_BU3)), _str(row.get(OUT_BU3_NAME))),
        _str(row.get(OUT_BU2_NAME)),
        section_exact,
        label_contains,
        bu5_map,
        bu3_map,
        bu2_map,
    )
    # Mode Force dans l'entité → entité l'emporte
    if entity_rule and entity_rule["mode"].upper() == "FORCE":
        if entity_rule["service"].upper() == _HP:
            return _HP, entity_rule["comment"] or f"HP - Entity {entity_code} (Force)", entity_level
        # Force non-HP (ex: MyCompany Factor, PnL-BS-PA)
        return entity_rule["service"], entity_rule["comment"] or f"Entity {entity_code} (Force)", entity_level
    # Combiner
    prefix = entity_code[:2] if len(entity_code) >= 2 else ""
    followed_madonne = _bool(row.get(OUT_FOLLOWED_MADONNE))
    service, comment = _combine_service_rules(entity_rule, bu_rule, prefix, followed_madonne)
    # Même ordre que _combine_service_rules : sans règle BU, ou entité HP, c'est l'entité qui décide.
    bu_decides = bool(bu_rule and bu_rule["service"]) and not (entity_rule and entity_rule["service"].upper() == _HP)
    level = bu_rule["level"] if bu_decides else entity_level
    return service, comment, level if service else ""
# ════════════════════════════════════════════════════════════════════════════
# 2. Contrôle des managers
# ════════════════════════════════════════════════════════════════════════════
def _build_rpg_lookup(rpg_fdi: pd.DataFrame) -> dict[str, dict]:
    """Construit un dict nom_normalise → {statut, codepays2, Code_UO, manager_name}.

    Un collaborateur peut apparaître plusieurs fois (changement d'UO).
    On garde la ligne avec statut le plus favorable.

    On enregistre DEUX clés pour chaque personne :
      - "nom prenom" (format eMatch classique : « GARNIER, Laurence » → garnier laurence)
      - "prenom nom" (format Porto : « Bruna FERREIRA » → bruna ferreira)
    Cela garantit le match quel que soit l'ordre dans eMatch.
    """
    lookup: dict[str, dict] = {}
    for _, row in rpg_fdi.iterrows():
        nom = _str(row.get(_RPG_NOM))
        prenom = _str(row.get(_RPG_PRENOM))
        if not nom:
            continue
        codepays2 = _str(row.get(_RPG_CODEPAYS2))
        code_uo = _str(row.get(_RPG_CODE_UO))
        statut = _str(row.get(_RPG_STATUT))
        # Manager hiérarchique
        hier_nom = _str(row.get(_RPG_HIER_NOM))
        hier_prenom = _str(row.get(_RPG_HIER_PRENOM))
        mgr_key_1 = _name_key(f"{hier_nom} {hier_prenom}")
        mgr_key_2 = _name_key(f"{hier_prenom} {hier_nom}")
        entry = {
            "statut": statut,
            "codepays2": codepays2,
            "code_uo": code_uo,
            "manager_name": mgr_key_1 or mgr_key_2,
        }
        # Enregistrer sous les deux ordres de nom/prénom
        key_np = _name_key(f"{nom} {prenom}")  # nom prenom
        key_pn = _name_key(f"{prenom} {nom}")  # prenom nom
        for key in (key_np, key_pn):
            if not key:
                continue
            # Garder le statut le plus favorable (1 > 0 > vide)
            if key not in lookup or statut > lookup[key].get("statut", ""):
                lookup[key] = entry
    return lookup
def _build_porto_manager_map(setting_porto: pd.DataFrame) -> dict[str, str]:
    """Code_UO -> manager_name normalise (lowerletter)."""
    result: dict[str, str] = {}
    for _, row in setting_porto.iterrows():
        code_uo = _str(row.get(_PORTO_CODE_UO))
        manager = _str(row.get(_PORTO_MANAGER))
        if code_uo and manager:
            result[code_uo.upper()] = _normalize_name_lowerletter(manager)
    return result
def _check_fdi_manager(
    name_actual: str,
    rpg_lookup: dict[str, dict],
    porto_manager_map: dict[str, str],
    role: str,
) -> tuple[str, str, dict | None]:
    """Vérifie qu'un manager est FDI.

    Returns: (status, detail, rpg_entry_or_None)
    where status is STATUS_OK, STATUS_KO or STATUS_PENDING.
    """
    s = _str(name_actual)
    if _is_empty_or_placeholder(s):
        return STATUS_KO, f"{role} has to be set (placeholder or empty)", None
    key = _name_key(s)
    entry = rpg_lookup.get(key)
    if entry is None:
        # Person not found in RPG — this is PENDING (reference unavailable)
        # NOT automatically KO: the RPG may be stale or the name format may differ.
        # A loaded RPG without the person is distinct from a missing RPG (which would
        # fail validation earlier in the pipeline).
        return STATUS_PENDING, f"{role} not found in RPG FDI listing", None
    if entry["statut"] == "0":
        return STATUS_KO, f"{role} is out and must be replaced (statut=0)", entry
    if entry["statut"] != "1" and entry["statut"] != "":
        return STATUS_KO, f"{role} has unexpected status ({entry['statut']})", entry
    return STATUS_OK, "", entry
# ════════════════════════════════════════════════════════════════════════════
# 3. Cohérence section / sous-section (books coherency)
# ════════════════════════════════════════════════════════════════════════════
# ── Table détaillée à la granularité sous-section (parité Control_SectionBooksCoherency) ──
BOOKS_ARTIFACT_NAME = "books_coherency"
_PROBLEM_NO_SECTION = "|No section = sub-section - error on creation|"
_PROBLEM_COHERENCY = "|Coherency anomaly section vs sub-section - to review|"
_PROBLEM_DUP_SECTION = "|Duplicate section - error on creation|"
_PROBLEM_DUP_SUBSECTION = "|Duplicate sub-section - error on creation|"
# (colonne de sortie, colonne source de perimeters). None = source indisponible.
_BOOKS_ATTRIBUTES: list[tuple[str, str | None]] = [
    ("Section", _COL_SECTION),
    ("Sub-section", _COL_SUBSECTION),
    ("Section type", _COL_SECTION_TYPE),
    ("Service", _COL_SERVICE),
    ("Operationnal responsibility", _COL_OP_RESP),
    ("Unit manager", _COL_UNIT_MGR),
    ("Section manager", _COL_SEC_MGR),
    ("Financing", _COL_FINANCING),
    ("Financing business", _COL_FINANCING_BIZ),
    ("Bu 5 - domain", _COL_BU5),
    ("Bu 6 - perimeter", _COL_BU6),
    ("Bu 7 - sub-perimeter", _COL_BU7),
    ("Accounting entity", _COL_ENTITY),
    ("Area", _COL_AREA),
    ("Entity", _COL_ENTITY_SHORT),
    ("Localization", _COL_LOCALIZATION),
    ("Book localization", _COL_BOOK_LOCALIZATION),
    ("Accounting closing", _COL_ACCOUNTING_CLOSING),
    ("Published madonne", _COL_PUBLISHED_MADONNE),
    ("Business unit 2 name", _COL_BU2_NAME),  # présent seulement dans le nouveau List_of_perimeters
    ("Business unit 3 name", _COL_BU3),
    ("Business unit 4 name", _COL_BU4),
    ("Bu5 - domain name", _COL_DOMAIN_NAME),
    ("Bu6 - perimeter name", _COL_PERIMETER_NAME),
    ("Bu7 - sub-perimeter name", _COL_SUB_PERIMETER_NAME),
    ("Section label", _COL_LABEL),
    ("Reference source", _COL_REF_SOURCE),
    ("Desactivated", _COL_DESACTIVATED),
    ("Comment", _COL_COMMENT),
]
# (suffixe du Check_<...>, colonne de référence section, colonne source)
_BOOKS_PARENT_FIELDS: list[tuple[str, str, str]] = [
    ("SectionType", "Section - Section type", _COL_SECTION_TYPE),
    ("Service", "Section - Service", _COL_SERVICE),
    ("Operationnalresponsibility", "Section - Operationnal responsibility", _COL_OP_RESP),
    ("Unitmanager", "Section - Unit manager", _COL_UNIT_MGR),
    ("Sectionmanager", "Section - Section manager", _COL_SEC_MGR),
    ("Financing", "Section - Financing", _COL_FINANCING),
    ("Financingbusiness", "Section - Financing business", _COL_FINANCING_BIZ),
    ("Accountingentity", "Section - Accounting entity", _COL_ENTITY),
    ("Area", "Section - Area", _COL_AREA),
    ("Accountingclosing", "Section - Accounting closing", _COL_ACCOUNTING_CLOSING),
    ("BU3", "Section - Business unit 3", _COL_BU3),
    ("Desactivated", "Section - Desactivated", _COL_DESACTIVATED),
]
_BOOKS_CHECK_COLUMNS = [
    "Check_SectionType",
    "Check_Service",
    "Check_Operationnalresponsibility",
    "Check_Unitmanager",
    "Check_Sectionmanager",
    "Check_Financing",
    "Check_Financingbusiness",
    "Check_Accountingentity",
    "Check_Area",
    "Check_Accountingclosing",
    "Check_Desactivated",
    "Check_BU3",
    "Check_Global",
]
BOOKS_COHERENCY_COLUMNS: list[str] = [
    *(name for name, _ in _BOOKS_ATTRIBUTES),
    "Unit Manager_LowerLetter",
    "Section Manager_LowerLetter",
    *(ref for _, ref, _ in _BOOKS_PARENT_FIELDS),
    *_BOOKS_CHECK_COLUMNS,
    "Count of Section",
    "Count of Sub-section",
    "Problem_Description",
]
_BOOKS_BOOLEAN_COLUMNS = (
    "Financing",
    "Published madonne",
    "Desactivated",
    "Section - Financing",
    "Section - Desactivated",
)
_TRUE_TOKENS = {"true", "1", "yes", "oui", "vrai"}
_FALSE_TOKENS = {"false", "0", "no", "non", "faux"}
def _text_series(series: pd.Series) -> pd.Series:
    """Série de chaînes sans NaN, strippées (équivalent vectorisé de ``_str``)."""
    return series.astype("object").where(series.notna(), "").astype(str).str.strip()
def _to_nullable_bool(series: pd.Series) -> pd.Series:
    """Convertit en booléen nullable si toutes les valeurs non vides sont reconnues."""
    text = _text_series(series).str.lower()
    non_empty = text != ""
    recognized = text.isin(_TRUE_TOKENS | _FALSE_TOKENS)
    if not bool((recognized | ~non_empty).all()):
        return series
    out = pd.Series(pd.NA, index=series.index, dtype="boolean")
    out[text.isin(_TRUE_TOKENS)] = True
    out[text.isin(_FALSE_TOKENS)] = False
    return out
def build_books_coherency_detail(perimeters: pd.DataFrame) -> pd.DataFrame:
    """Anomalies de cohérence section / sous-section, une ligne par sous-section.

    Reproduit l'onglet ``Control_SectionBooksCoherency`` du classeur EasyMorph
    (59 colonnes, ordre ``BOOKS_COHERENCY_COLUMNS``). Une sous-section est
    retenue quand ``Check_Global`` est faux : section mère introuvable, ou au
    moins un champ de ``_BOOKS_PARENT_FIELDS`` qui diffère.

    ``Business unit 2 name`` n'existe que dans le nouveau List_of_perimeters : vide sinon.
    """
    is_section = perimeters[_COL_SECTION] == perimeters[_COL_SUBSECTION]
    books = perimeters[~is_section].copy()
    parents = perimeters[is_section].drop_duplicates(subset=_COL_SECTION).set_index(_COL_SECTION)
    section_codes = books[_COL_SECTION]
    has_parent = section_codes.isin(parents.index)
    out = pd.DataFrame(index=books.index)
    for target, source in _BOOKS_ATTRIBUTES:
        out[target] = books[source] if source is not None and source in books.columns else None
    out["Unit Manager_LowerLetter"] = books[_COL_UNIT_MGR].map(_normalize_name_lowerletter)
    out["Section Manager_LowerLetter"] = books[_COL_SEC_MGR].map(_normalize_name_lowerletter)
    for _, ref_col, source in _BOOKS_PARENT_FIELDS:
        out[ref_col] = section_codes.map(parents[source]) if source in parents.columns else None
    checks: dict[str, pd.Series] = {}
    for suffix, ref_col, source in _BOOKS_PARENT_FIELDS:
        book_text = _text_series(books[source]) if source in books.columns else pd.Series("", index=books.index)
        ref_text = _text_series(out[ref_col])
        checks[suffix] = has_parent & (book_text == ref_text)
    # Règles spécifiques du classeur EasyMorph (Check_Desactivated / Check_BU3).
    # Check_Desactivated : l'égalité n'est exigée que si la section est désactivée
    # (ou sans valeur) ; une section active tolère un livre désactivé.
    book_desact_text = _text_series(books[_COL_DESACTIVATED]) if _COL_DESACTIVATED in books.columns else pd.Series("", index=books.index)
    book_desact = book_desact_text.str.lower().isin(_TRUE_TOKENS)
    ref_desact = _text_series(out["Section - Desactivated"]).str.lower()
    equality_required = (ref_desact == "") | ref_desact.isin(_TRUE_TOKENS)
    checks["Desactivated"] = has_parent & (~equality_required | checks["Desactivated"])
    checks["BU3"] = book_desact | checks["BU3"]
    for suffix, _, _ in _BOOKS_PARENT_FIELDS:
        out[f"Check_{suffix}"] = checks[suffix]
    out["Check_Global"] = pd.concat(checks.values(), axis=1).all(axis=1)
    section_counts = perimeters.loc[is_section, _COL_SECTION].value_counts()
    subsection_counts = perimeters[_COL_SUBSECTION].value_counts()
    count_section = section_codes.map(section_counts)
    count_subsection = books[_COL_SUBSECTION].map(subsection_counts)
    out["Count of Section"] = count_section.where(count_section > 1)
    out["Count of Sub-section"] = count_subsection.where(count_subsection > 1)
    description = pd.Series(_PROBLEM_COHERENCY, index=books.index).where(has_parent, _PROBLEM_NO_SECTION)
    description = description + out["Count of Section"].notna().map({True: _PROBLEM_DUP_SECTION, False: ""})
    description = description + out["Count of Sub-section"].notna().map({True: _PROBLEM_DUP_SUBSECTION, False: ""})
    out["Problem_Description"] = description
    for col in _BOOKS_BOOLEAN_COLUMNS:
        out[col] = _to_nullable_bool(out[col])
    anomalies = out[~out["Check_Global"]]
    anomalies = anomalies.sort_values(["Section", "Sub-section"], kind="stable")
    return anomalies[BOOKS_COHERENCY_COLUMNS].reset_index(drop=True)
def summarize_books_by_section(detail: pd.DataFrame) -> dict[str, tuple[bool, str]]:
    """Agrège la table sous-section en ``section_code → (ok, détail)``.

    Source unique de la règle : le statut « books coherency » des sections et la
    vue sous-section partagent ainsi les mêmes anomalies.
    """
    labels = {f"Check_{suffix}": suffix for suffix, _, _ in _BOOKS_PARENT_FIELDS}
    result: dict[str, tuple[bool, str]] = {}
    for _, row in detail.iterrows():
        section_code = _str(row["Section"])
        sub_section = _str(row["Sub-section"])
        if row["Problem_Description"].startswith(_PROBLEM_NO_SECTION):
            message = f"No section=sub-section for {sub_section} - error on creation"
        else:
            failing = [label for column, label in labels.items() if not row[column]]
            message = f"Coherency anomaly section vs sub-section ({sub_section}): {', '.join(failing)}"
        previous = result.get(section_code)
        result[section_code] = (False, message if previous is None else f"{previous[1]} | {message}")
    return result
# ════════════════════════════════════════════════════════════════════════════
# Point d'entrée
# ════════════════════════════════════════════════════════════════════════════
@register("section_setting.build_analysis", version="v1")
def build_analysis(sources: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Construit la table d'analyse des sections et exécute les 4 contrôles.

    Sources attendues (4 fichiers, le setting est éclaté en 4 par l'ingestion) :
      - perimeters      : List_of_perimeters (eMatch export)
      - rpg_fdi         : RPG FDI listing (.dset EasyMorph ou CSV)
      - setting / setting_bu : Setting - DefaultService_BU_Section (ou BU_Eligible)
      - setting_entity  : (virtuel) Setting - Default_EntityService
      - setting_type    : (virtuel) Setting - Section_Type_NotEligible
      - setting_porto   : (virtuel) Setting - Manager_List_PortoSide
    """
    def _source_filename(df: pd.DataFrame, source_key: str) -> str:
        """Retourne le nom de fichier d'une source depuis la colonne _source_file, ou la clé."""
        if "_source_file" in df.columns:
            val = df["_source_file"].dropna().iloc[0] if not df["_source_file"].dropna().empty else ""
            if val:
                return str(val)
        return source_key
    perimeters = sources["perimeters"].copy()
    rpg_fdi = sources["rpg_fdi"].copy()
    setting_bu = sources.get("setting_bu", sources.get("setting")).copy()
    setting_entity = sources["setting_entity"].copy()
    setting_type = sources["setting_type"].copy()
    setting_porto = sources["setting_porto"].copy()
    accounting_entities = sources.get("accounting_entities")
    # Vérification préventive des colonnes critiques : lever une erreur explicite
    # avec le nom du fichier concerné plutôt qu'un KeyError brut.
    _REQUIRED_COLUMNS: dict[str, list[str]] = {
        "perimeters": [
            _COL_SECTION,
            _COL_SUBSECTION,
            _COL_LABEL,
            _COL_SECTION_TYPE,
            _COL_SERVICE,
            _COL_UNIT_MGR,
            _COL_SEC_MGR,
            _COL_ENTITY,
            _COL_AREA,
        ],
        "rpg_fdi": [_RPG_NOM],
        "setting_bu": [_SET_SERVICE],
        "setting_entity": [_ENT_ENTITY, _ENT_DEFAULT_SERVICE],
        "setting_type": [_STYPE_SECTION_TYPE, _STYPE_ELIGIBLE],
        "setting_porto": [_PORTO_CODE_UO, _PORTO_MANAGER],
    }
    _source_dfs: dict[str, pd.DataFrame] = {
        "perimeters": perimeters,
        "rpg_fdi": rpg_fdi,
        "setting_bu": setting_bu,
        "setting_entity": setting_entity,
        "setting_type": setting_type,
        "setting_porto": setting_porto,
    }
    for _key, _required in _REQUIRED_COLUMNS.items():
        _df = _source_dfs[_key]
        _missing_cols = [c for c in _required if c not in _df.columns]
        if _missing_cols:
            _fname = _source_filename(_df, _key)
            raise ValueError(
                f"Colonne(s) requise(s) introuvable(s) dans le fichier « {_fname} » "
                f"(source : {_key!r}) : {', '.join(repr(c) for c in _missing_cols)}. "
                f"Colonnes présentes : {', '.join(_df.columns.tolist()[:20])}."
            )
    # ── 0. Books coherency (avant filtrage au niveau section) ──
    books_subsection_detail = build_books_coherency_detail(perimeters)
    books_coherency = summarize_books_by_section(books_subsection_detail)
    # ── 1. Filtrer au niveau section (Section == Sub-section) ──
    sections = perimeters[perimeters[_COL_SECTION] == perimeters[_COL_SUBSECTION]].copy()
    if sections.empty:
        raise ValueError(
            "section_setting.build_analysis : aucune ligne où Section == Sub-section. L'export List_of_perimeters semble invalide."
        )
    # ── 2. Construire la table de résultat ──
    # Conserver les colonnes techniques (_source_*)
    tech_cols = [c for c in sections.columns if c.startswith("_source_")]
    result = pd.DataFrame()
    for tc in tech_cols:
        result[tc] = sections[tc].values
    result[OUT_SECTION] = sections[_COL_SECTION].values
    result[OUT_SUBSECTION] = sections[_COL_SUBSECTION].values
    result[OUT_LABEL] = sections[_COL_LABEL].values
    result[OUT_SECTION_TYPE] = sections[_COL_SECTION_TYPE].values
    result[OUT_ENTITY] = sections[_COL_ENTITY].apply(_str).values
    result[OUT_ENTITY_PREFIX] = result[OUT_ENTITY].str[:2]
    result[OUT_AREA] = sections[_COL_AREA].values
    result[OUT_SERVICE_ACTUAL] = sections[_COL_SERVICE].values
    result[OUT_UNIT_MGR_ACTUAL] = sections[_COL_UNIT_MGR].values
    result[OUT_SEC_MGR_ACTUAL] = sections[_COL_SEC_MGR].values
    result[OUT_BU3] = sections[_COL_BU3].values if _COL_BU3 in sections.columns else ""
    result[OUT_BU4] = sections[_COL_BU4].values if _COL_BU4 in sections.columns else ""
    if _COL_BU5 in sections.columns:
        result[OUT_BU5] = sections[_COL_BU5].values
    elif _COL_DOMAIN_NAME in sections.columns:
        result[OUT_BU5] = sections[_COL_DOMAIN_NAME].values
    else:
        result[OUT_BU5] = ""
    result[OUT_BU6] = sections[_COL_BU6].values if _COL_BU6 in sections.columns else ""
    result[OUT_BU7] = sections[_COL_BU7].values if _COL_BU7 in sections.columns else ""
    result[OUT_ENTITY_CODE] = sections[_COL_ENTITY_SHORT].apply(_str).values if _COL_ENTITY_SHORT in sections.columns else ""
    result[OUT_LOCALIZATION] = sections[_COL_LOCALIZATION].apply(_str).values if _COL_LOCALIZATION in sections.columns else ""
    result[OUT_BOOK_LOCALIZATION] = (
        sections[_COL_BOOK_LOCALIZATION].apply(_str).values if _COL_BOOK_LOCALIZATION in sections.columns else ""
    )
    result[OUT_ACCOUNTING_CLOSING] = (
        sections[_COL_ACCOUNTING_CLOSING].apply(_str).values if _COL_ACCOUNTING_CLOSING in sections.columns else ""
    )
    result[OUT_PUBLISHED_MADONNE] = (
        sections[_COL_PUBLISHED_MADONNE].apply(_bool).values if _COL_PUBLISHED_MADONNE in sections.columns else False
    )
    result[OUT_BU5_NAME] = sections[_COL_DOMAIN_NAME].apply(_str).values if _COL_DOMAIN_NAME in sections.columns else ""
    result[OUT_BU6_NAME] = sections[_COL_PERIMETER_NAME].apply(_str).values if _COL_PERIMETER_NAME in sections.columns else ""
    result[OUT_BU7_NAME] = sections[_COL_SUB_PERIMETER_NAME].apply(_str).values if _COL_SUB_PERIMETER_NAME in sections.columns else ""
    # BU2, BU3, BU4 name derivation
    _BU3_EXPANSIONS = {
        "Credit Portfolio & R": "Credit Portfolio & Resource Management",
        "Gestion des activite": "Gestion des activites en extinction",
        "Pole GFS": "",
    }
    _BU4_EXPANSIONS = {
        "Credit Portfolio & R": "Credit Portfolio & Resource Management",
        "Gestion des activite": "Gestion des activites en extinction",
        "GT Trade & Working C": "GT Trade & Working Capital Origination",
        "GT Transaction Banki": "GT Transaction Banking",
        "Real Assets Originat": "Real Assets Origination",
    }
    _BU2_FROM_BU3 = {
        "": "",
        "Credit Portfolio & Resource Management": "Pole BGC",
        "Gestion des activites en extinction": "Pole BGC",
        "Global Markets": "Pole BGC",
        "Global Trade": "Pole BGC",
        "M&A": "Pole BGC",
        "Metiers MySecondCompany": "MySecondCompany hors Smith h",
        "Pole BGC": "Pole BGC",
        "Real Assets": "Pole BGC",
        "Supports NCIB": "Supports NCIB",
        "Transverse BGC": "Pole BGC",
        "Transverse MySecondCompany": "Hors poles",
        "Wealth Management": "Pole AWM",
    }
    bu2_names = []
    bu3_names = []
    bu4_names = []
    for _, s_row in sections.iterrows():
        sec_code = _str(s_row.get(_COL_SECTION))
        if sec_code == "4PGA":
            bu3_n = "Supports NCIB"
            bu4_n = "DF NCIB"
        else:
            raw_bu3 = _str(s_row.get(_COL_BU3))
            raw_bu4 = _str(s_row.get(_COL_BU4))
            bu3_n = _BU3_EXPANSIONS.get(raw_bu3, raw_bu3)
            if raw_bu3 == "Pole GFS":
                bu4_n = ""
            else:
                bu4_n = _BU4_EXPANSIONS.get(raw_bu4, raw_bu4)
        bu2_n = _BU2_FROM_BU3.get(bu3_n, "")
        bu2_names.append(bu2_n)
        bu3_names.append(bu3_n)
        bu4_names.append(bu4_n)
    result[OUT_BU2_NAME] = bu2_names
    result[OUT_BU3_NAME] = bu3_names
    result[OUT_BU4_NAME] = bu4_names
    # Le nouveau List_of_perimeters fournit ces libellés : ils priment sur la dérivation ci-dessus.
    for out_col, name_col in ((OUT_BU2_NAME, _COL_BU2_NAME), (OUT_BU3_NAME, _COL_BU3_NAME), (OUT_BU4_NAME, _COL_BU4_NAME)):
        if name_col in sections.columns:
            result[out_col] = sections[name_col].apply(_str).values
    result[OUT_DESACTIVATED] = sections[_COL_DESACTIVATED].apply(_bool).values
    result[OUT_FINANCING] = sections[_COL_FINANCING].apply(_bool).values
    result[OUT_FINANCING_BIZ] = sections[_COL_FINANCING_BIZ].apply(_str).values
    result[OUT_REF_SOURCE] = sections[_COL_REF_SOURCE].apply(_str).values
    result[OUT_FOLLOWED_MADONNE] = (
        sections[_COL_FOLLOWED_MADONNE].apply(_bool).values if _COL_FOLLOWED_MADONNE in sections.columns else False
    )
    result[OUT_COMMENT] = sections[_COL_COMMENT].apply(_str).values
    result[OUT_OP_RESP] = sections[_COL_OP_RESP].apply(_str).values if _COL_OP_RESP in sections.columns else ""
    # ── 3. Dérivation du service attendu ──
    # Construire les lookups
    entity_exact, entity_prefix = _build_entity_lookup(setting_entity)
    # Types/sources non éligibles
    not_eligible_types: set[str] = set()
    not_eligible_sources: set[str] = set()
    for _, row in setting_type.iterrows():
        if _str(row.get(_STYPE_ELIGIBLE)).upper() in ("FALSE", "0"):
            st = _str(row.get(_STYPE_SECTION_TYPE)).upper()
            rs = _str(row.get(_STYPE_REF_SOURCE)).upper()
            if st:
                not_eligible_types.add(st)
            if rs:
                not_eligible_sources.add(rs)
    section_exact, label_contains, bu5_map, bu3_map, bu2_map = _build_bu_lookup(setting_bu)
    # Appliquer la dérivation
    service_expected = []
    service_comments = []
    service_levels = []
    for _, row in result.iterrows():
        svc, cmt, level = _derive_service_for_row(
            row,
            not_eligible_types,
            not_eligible_sources,
            entity_exact,
            entity_prefix,
            section_exact,
            label_contains,
            bu5_map,
            bu3_map,
            bu2_map,
        )
        service_expected.append(svc)
        service_comments.append(cmt)
        service_levels.append(level)
    result[OUT_SERVICE_EXPECTED] = service_expected
    result[OUT_SERVICE_COMMENT] = service_comments
    result[OUT_SERVICE_RULE_LEVEL] = service_levels
    # Contrôle service — tri-état : PENDING quand aucune règle n'a pu dériver un service attendu
    svc_statuses = []
    svc_oks = []
    svc_details = []
    for _, row in result.iterrows():
        actual = _str(row[OUT_SERVICE_ACTUAL]).upper()
        expected = row[OUT_SERVICE_EXPECTED]
        comment = row[OUT_SERVICE_COMMENT]
        if not expected and comment == "No rule matched":
            # Aucune règle de dérivation applicable → PENDING
            svc_statuses.append(STATUS_PENDING)
            svc_oks.append(pd.NA)  # nullable
            svc_details.append("No derivation rule matched for entity/BU")
        elif actual == expected.upper():
            svc_statuses.append(STATUS_OK)
            svc_oks.append(True)
            svc_details.append("")
        else:
            svc_statuses.append(STATUS_KO)
            svc_oks.append(False)
            svc_details.append(f"Inconsistency on service: actual={_str(row[OUT_SERVICE_ACTUAL])}, expected={expected} ({comment})")
    result[CTRL_SERVICE_STATUS] = svc_statuses
    result[CTRL_SERVICE_OK] = pd.array(svc_oks, dtype="boolean")
    result[CTRL_SERVICE_DETAIL] = svc_details
    # ── 4. Contrôle des managers ──
    rpg_lookup = _build_rpg_lookup(rpg_fdi)
    porto_mgr_map = _build_porto_manager_map(setting_porto)
    ctrl_unit_status_list = []
    ctrl_unit_ok_list = []
    ctrl_unit_detail_list = []
    ctrl_sec_status_list = []
    ctrl_sec_ok_list = []
    ctrl_sec_detail_list = []
    ctrl_hier_status_list = []
    ctrl_hier_ok_list = []
    ctrl_hier_detail_list = []
    # Control_Manager detailed columns (45-column tower parity)
    unit_mgr_lower_list = []
    sec_mgr_lower_list = []
    unit_mgr_status_list = []
    sec_mgr_status_list = []
    sec_mgr_code_pays_list = []
    sec_mgr_code_uo_list = []
    sec_mgr_mgr_name_list = []
    porto_mgr_name_list = []
    cm_check_unit_fdi_list = []
    cm_check_sec_fdi_list = []
    cm_check_hier_list = []
    cm_check_op_resp_list = []
    cm_check_global_list = []
    cm_problem_desc_list = []
    cm_check_non_fdi_unit_list = []
    cm_check_non_fdi_sec_list = []
    for _, row in result.iterrows():
        service = _str(row[OUT_SERVICE_ACTUAL]).upper()
        is_fdi = "CMF" in service  # CMFR, CMF, PnL-BS-PA CMFR, etc.
        is_hp = service == _HP
        unit_mgr = _str(row[OUT_UNIT_MGR_ACTUAL])
        sec_mgr = _str(row[OUT_SEC_MGR_ACTUAL])
        op_resp = _str(row[OUT_OP_RESP])
        u_lower = _normalize_name_lowerletter(unit_mgr)
        s_lower = _normalize_name_lowerletter(sec_mgr)
        unit_mgr_lower_list.append(u_lower)
        sec_mgr_lower_list.append(s_lower)
        if is_fdi:
            # FDI scope → managers doivent être dans RPG FDI
            u_status, u_detail, u_entry = _check_fdi_manager(unit_mgr, rpg_lookup, porto_mgr_map, "Unit Manager")
            s_status, s_detail, s_entry = _check_fdi_manager(sec_mgr, rpg_lookup, porto_mgr_map, "Section Manager")
            # Status and RPG info
            u_st_val = int(u_entry["statut"]) if u_entry and u_entry["statut"].isdigit() else None
            s_st_val = int(s_entry["statut"]) if s_entry and s_entry["statut"].isdigit() else None
            s_pays_val = s_entry["codepays2"] if s_entry and s_entry["codepays2"] else None
            s_uo_val = s_entry["code_uo"] if s_entry and s_entry["code_uo"] else None
            s_mgr_n_val = s_entry["manager_name"] if s_entry and s_entry["manager_name"] else (None if s_st_val is None else "Not found")
            porto_val = None
            if s_pays_val == "PT" and s_uo_val:
                porto_val = porto_mgr_map.get(s_uo_val.upper())
            unit_mgr_status_list.append(u_st_val)
            sec_mgr_status_list.append(s_st_val)
            sec_mgr_code_pays_list.append(s_pays_val)
            sec_mgr_code_uo_list.append(s_uo_val)
            sec_mgr_mgr_name_list.append(s_mgr_n_val)
            porto_mgr_name_list.append(porto_val)
            # Control_Manager FDI checks
            check_u_fdi = u_st_val == 1
            check_s_fdi = s_st_val == 1
            if s_pays_val == "PT":
                check_hier = bool(porto_val and porto_val == u_lower)
                check_op = op_resp == "Porto"
            else:
                check_hier = bool(s_mgr_n_val and s_mgr_n_val == u_lower)
                check_op = op_resp == "Paris"
            check_global = bool(check_s_fdi and check_u_fdi and check_hier and check_op)
            # Problem_Description according to TowerControl rules
            p_sec = (
                ""
                if check_s_fdi
                else (
                    "|Section Manager is out and must be replace|"
                    if s_st_val == 0
                    else (
                        "|Section Manager has to be set (normally already escalated according a different control)|"
                        if "<" in s_lower
                        else "|Section Manager isn't part of FDI|"
                    )
                )
            )
            p_unit = (
                ""
                if check_u_fdi
                else (
                    "|Unit Manager is out and must be replace|"
                    if u_st_val == 0
                    else (
                        "|Unit Manager has to be set (normally already escalated according a different control)|"
                        if "<" in u_lower
                        else "|Unit Manager isn't part of FDI|"
                    )
                )
            )
            p_hier = "" if check_hier else "|Unconsistency between Section manager and its Unit manager|"
            cm_prob_desc = p_sec + p_unit + p_hier
            cm_check_unit_fdi_list.append(check_u_fdi)
            cm_check_sec_fdi_list.append(check_s_fdi)
            cm_check_hier_list.append(check_hier)
            cm_check_op_resp_list.append(check_op)
            cm_check_global_list.append(check_global)
            cm_problem_desc_list.append(cm_prob_desc)
            cm_check_non_fdi_unit_list.append(None)
            cm_check_non_fdi_sec_list.append(None)
            # Cohérence hiérarchique standard
            h_status = STATUS_OK
            h_detail = ""
            if u_status == STATUS_OK and s_status == STATUS_OK and s_entry and u_entry:
                if s_entry["codepays2"].upper() == "PT" and s_entry["code_uo"]:
                    expected_mgr = porto_mgr_map.get(s_entry["code_uo"].upper(), "")
                else:
                    expected_mgr = s_entry["manager_name"]
                unit_key = _name_key(unit_mgr)
                if expected_mgr and unit_key and expected_mgr != unit_key:
                    h_status = STATUS_KO
                    h_detail = (
                        f"Inconsistency between Section manager and its Unit manager: "
                        f"section mgr's hierarchy={expected_mgr}, actual unit mgr={unit_key}"
                    )
            elif u_status == STATUS_PENDING or s_status == STATUS_PENDING:
                h_status = STATUS_PENDING
                h_detail = "Cannot verify hierarchy: manager reference pending"
        elif is_hp:
            # HP → aucun manager réel ne doit être présent
            unit_mgr_status_list.append(None)
            sec_mgr_status_list.append(None)
            sec_mgr_code_pays_list.append(None)
            sec_mgr_code_uo_list.append(None)
            sec_mgr_mgr_name_list.append(None)
            porto_mgr_name_list.append(None)
            cm_check_unit_fdi_list.append(None)
            cm_check_sec_fdi_list.append(None)
            cm_check_hier_list.append(None)
            cm_check_op_resp_list.append(True)
            cm_check_global_list.append(True)
            cm_problem_desc_list.append("")
            cm_check_non_fdi_unit_list.append("True")
            cm_check_non_fdi_sec_list.append("True")
            u_ok_val = _is_empty_or_placeholder(unit_mgr)
            u_status = STATUS_OK if u_ok_val else STATUS_KO
            u_detail = "" if u_ok_val else "Unit manager assigned on HP section"
            s_ok_val = _is_empty_or_placeholder(sec_mgr)
            s_status = STATUS_OK if s_ok_val else STATUS_KO
            s_detail = "" if s_ok_val else "Section manager assigned on HP section"
            h_status = STATUS_OK
            h_detail = ""
        else:
            # Non-FDI, non-HP
            unit_mgr_status_list.append(None)
            sec_mgr_status_list.append(None)
            sec_mgr_code_pays_list.append(None)
            sec_mgr_code_uo_list.append(None)
            sec_mgr_mgr_name_list.append(None)
            porto_mgr_name_list.append(None)
            cum_b = bool(unit_mgr and unit_mgr.replace(" ", "") != "" and "<" not in unit_mgr)
            csm_b = bool(sec_mgr and sec_mgr.replace(" ", "") != "" and "<" not in sec_mgr)
            cum_str = "True" if cum_b else "False"
            csm_str = "True" if csm_b else "False"
            check_op = op_resp == "Local"
            check_global = bool(check_op and cum_b and csm_b)
            p_u = "" if cum_b else "|Unit manager missing|"
            p_s = "" if csm_b else "|Section manager missing|"
            p_op = "" if check_op else "|Operationnal responsibility not equal local|"
            cm_prob_desc = p_u + p_s + p_op
            cm_check_unit_fdi_list.append(None)
            cm_check_sec_fdi_list.append(None)
            cm_check_hier_list.append(None)
            cm_check_op_resp_list.append(check_op)
            cm_check_global_list.append(check_global)
            cm_problem_desc_list.append(cm_prob_desc)
            cm_check_non_fdi_unit_list.append(cum_str)
            cm_check_non_fdi_sec_list.append(csm_str)
            u_ok_val = not _is_empty_or_placeholder(unit_mgr)
            u_status = STATUS_OK if u_ok_val else STATUS_KO
            u_detail = "" if u_ok_val else "Unit manager missing"
            s_ok_val = not _is_empty_or_placeholder(sec_mgr)
            s_status = STATUS_OK if s_ok_val else STATUS_KO
            s_detail = "" if s_ok_val else "Section manager missing"
            h_status = STATUS_OK
            h_detail = ""
        # Boolean columns: True=OK, False=KO, pd.NA=PENDING
        ctrl_unit_status_list.append(u_status)
        ctrl_unit_ok_list.append(True if u_status == STATUS_OK else (False if u_status == STATUS_KO else pd.NA))
        ctrl_unit_detail_list.append(u_detail)
        ctrl_sec_status_list.append(s_status)
        ctrl_sec_ok_list.append(True if s_status == STATUS_OK else (False if s_status == STATUS_KO else pd.NA))
        ctrl_sec_detail_list.append(s_detail)
        ctrl_hier_status_list.append(h_status)
        ctrl_hier_ok_list.append(True if h_status == STATUS_OK else (False if h_status == STATUS_KO else pd.NA))
        ctrl_hier_detail_list.append(h_detail)
    result[CTRL_UNIT_MGR_STATUS] = ctrl_unit_status_list
    result[CTRL_UNIT_MGR_OK] = pd.array(ctrl_unit_ok_list, dtype="boolean")
    result[CTRL_UNIT_MGR_DETAIL] = ctrl_unit_detail_list
    result[CTRL_SEC_MGR_STATUS] = ctrl_sec_status_list
    result[CTRL_SEC_MGR_OK] = pd.array(ctrl_sec_ok_list, dtype="boolean")
    result[CTRL_SEC_MGR_DETAIL] = ctrl_sec_detail_list
    result[CTRL_MGR_HIERARCHY_STATUS] = ctrl_hier_status_list
    result[CTRL_MGR_HIERARCHY_OK] = pd.array(ctrl_hier_ok_list, dtype="boolean")
    result[CTRL_MGR_HIERARCHY_DETAIL] = ctrl_hier_detail_list
    # Colonnes Control_Manager détaillées
    result[OUT_UNIT_MGR_LOWER] = unit_mgr_lower_list
    result[OUT_SEC_MGR_LOWER] = sec_mgr_lower_list
    result[OUT_UNIT_MGR_STATUS] = unit_mgr_status_list
    result[OUT_SEC_MGR_STATUS] = sec_mgr_status_list
    result[OUT_SEC_MGR_CODE_PAYS] = sec_mgr_code_pays_list
    result[OUT_SEC_MGR_CODE_UO] = sec_mgr_code_uo_list
    result[OUT_SEC_MGR_MGR_NAME] = sec_mgr_mgr_name_list
    result[OUT_PORTO_MGR_NAME] = porto_mgr_name_list
    result[CTRL_CM_UNIT_MGR_FDI_OK] = cm_check_unit_fdi_list
    result[CTRL_CM_SEC_MGR_FDI_OK] = cm_check_sec_fdi_list
    result[CTRL_CM_HIERARCHY_OK] = cm_check_hier_list
    result[CTRL_CM_OP_RESP_OK] = cm_check_op_resp_list
    result[CTRL_CM_GLOBAL_OK] = cm_check_global_list
    result[CTRL_CM_PROBLEM_DESC] = cm_problem_desc_list
    result[CTRL_CM_NON_FDI_UNIT_OK] = cm_check_non_fdi_unit_list
    result[CTRL_CM_NON_FDI_SEC_OK] = cm_check_non_fdi_sec_list
    # ── 4b. Colonnes UnitMgr_attendu / SecMgr_attendu (Ticket 2) ──
    unit_mgr_expected = []
    sec_mgr_expected = []
    for _, row in result.iterrows():
        service = _str(row[OUT_SERVICE_ACTUAL]).upper()
        is_fdi = "CMF" in service
        is_hp = service == _HP
        entity_prefix = _str(row[OUT_ENTITY])[:2].upper()
        if is_hp:
            unit_mgr_expected.append("<HORS PERIMETRE>")
            sec_mgr_expected.append("<HORS PERIMETRE>")
        elif is_fdi:
            # Déterminer le unit manager attendu selon la région
            if entity_prefix in ("PA",) or "PNL-BS-PA" in service or entity_prefix in ("NY",) or "PNL-BS-NY" in service:
                unit_mgr_expected.append("Ana Piedade")
            else:
                unit_mgr_expected.append("(FDI Paris list)")
            sec_mgr_expected.append("(membre FDI listing)")
        else:
            unit_mgr_expected.append("(à renseigner)")
            sec_mgr_expected.append("(à renseigner)")
    result[OUT_UNIT_MGR_EXPECTED] = unit_mgr_expected
    result[OUT_SEC_MGR_EXPECTED] = sec_mgr_expected
    # ── 4c. Contrôle liste nominative Paris (Ticket 3) ──
    ctrl_auth_status_list = []
    ctrl_auth_ok_list = []
    ctrl_auth_detail_list = []
    for _, row in result.iterrows():
        service = _str(row[OUT_SERVICE_ACTUAL]).upper()
        is_fdi = "CMF" in service
        unit_mgr = _str(row[OUT_UNIT_MGR_ACTUAL])
        entity_prefix = _str(row[OUT_ENTITY])[:2].upper()
        if not is_fdi or _is_empty_or_placeholder(unit_mgr):
            ctrl_auth_status_list.append(STATUS_OK)
            ctrl_auth_ok_list.append(True)
            ctrl_auth_detail_list.append("")
            continue
        key = _name_key(unit_mgr)
        is_apac_us = entity_prefix in ("PA",) or "PNL-BS-PA" in service or entity_prefix in ("NY",) or "PNL-BS-NY" in service
        if is_apac_us:
            # APAC/US → must be Ana Piedade
            if key in _AUTHORIZED_UNIT_MANAGER_APAC_US_LIST:
                ctrl_auth_status_list.append(STATUS_OK)
                ctrl_auth_ok_list.append(True)
                ctrl_auth_detail_list.append("")
            else:
                ctrl_auth_status_list.append(STATUS_KO)
                ctrl_auth_ok_list.append(False)
                ctrl_auth_detail_list.append(f"Unit Manager APAC/US must be Ana Piedade, got {unit_mgr}")
        else:
            # Paris → must be in authorized list
            if key in _AUTHORIZED_UNIT_MANAGERS_PARIS:
                ctrl_auth_status_list.append(STATUS_OK)
                ctrl_auth_ok_list.append(True)
                ctrl_auth_detail_list.append("")
            else:
                ctrl_auth_status_list.append(STATUS_KO)
                ctrl_auth_ok_list.append(False)
                ctrl_auth_detail_list.append(f"Unit Manager Paris not in authorized list: {unit_mgr}")
    result[CTRL_UNIT_MGR_AUTH_STATUS] = ctrl_auth_status_list
    result[CTRL_UNIT_MGR_AUTH_OK] = pd.array(ctrl_auth_ok_list, dtype="boolean")
    result[CTRL_UNIT_MGR_AUTH_DETAIL] = ctrl_auth_detail_list
    # ── 5. Contrôle Financing Tick ──
    ctrl_fin_status_list = []
    ctrl_fin_ok_list = []
    ctrl_fin_detail_list = []
    ctrl_fin_synthesis_ok_list = []
    ctrl_fin_service_ok_list = []
    ctrl_fin_bu3_ok_list = []
    financing_tick_expected_list = []
    for _, row in result.iterrows():
        service = _str(row[OUT_SERVICE_ACTUAL]).upper()
        is_financing = row[OUT_FINANCING]
        financing_biz = _str(row[OUT_FINANCING_BIZ]).strip()
        desactivated = row[OUT_DESACTIVATED]
        issues = []
        has_pending = False
        check_synthesis = None
        check_service = None
        check_bu3 = None
        expected_tick_val = None
        if not desactivated:
            # Check 1: Financing Synthesis
            # if([Financing] and ([Service]="CMF" or [Service]="CMFR"),([Financing business]<>"" and [Financing business]<>" "),if([Financing],
            if is_financing and (service == "CMF" or service == "CMFR"):
                check_synthesis = bool(financing_biz)
            elif is_financing:
                check_synthesis = True
            else:
                check_synthesis = not bool(financing_biz)
            if not check_synthesis:
                issues.append("Tick financing not coherent with financing synthesis (business empty)")
            # Check 2: Financing=true → service doit contenir CMF
            # if((not contains([Service],"CMF") and [Financing]=true()),false(),true())
            if is_financing and "CMF" not in service:
                check_service = False
                issues.append("Tick not coherent according the service assigned")
            else:
                check_service = True
            # Check 3: Financing tick vs BU3 setting
            # if(isempty([Financing Tick]),true(),[Financing Tick]=[Financing])
            bu3_val = _str(row[OUT_BU3]).upper()
            bu3_rule = None
            if bu3_val:
                for k, v in bu3_map.items():
                    if k == bu3_val or bu3_val.startswith(k):
                        bu3_rule = v
                        break
            if bu3_rule is not None:
                ft_raw = bu3_rule.get("financing_tick")
                ft_str = _str(ft_raw).strip().lower()
                if ft_str in ("true", "1", "1.0", "yes", "oui", "y"):
                    expected_tick_val = True
                elif ft_str in ("false", "0", "0.0", "no", "non", "n"):
                    expected_tick_val = False
                else:
                    expected_tick_val = None
                if expected_tick_val is not None:
                    if expected_tick_val is True and not is_financing:
                        check_bu3 = False
                        issues.append("Tick not coherent according the Business Unit 3 (expected True)")
                    elif expected_tick_val is False and is_financing:
                        check_bu3 = False
                        issues.append("Tick not coherent according the Business Unit 3 (expected False)")
                    else:
                        check_bu3 = True
                else:
                    check_bu3 = True
            elif bu3_val and bu3_rule is None:
                # BU3 present but no financing rule found → PENDING
                has_pending = True
                check_bu3 = pd.NA
            else:
                check_bu3 = True
        ctrl_fin_synthesis_ok_list.append(check_synthesis)
        ctrl_fin_service_ok_list.append(check_service)
        ctrl_fin_bu3_ok_list.append(check_bu3)
        financing_tick_expected_list.append(expected_tick_val)
        if issues:
            ctrl_fin_status_list.append(STATUS_KO)
            ctrl_fin_ok_list.append(False)
            ctrl_fin_detail_list.append("; ".join(issues))
        elif has_pending and not issues:
            ctrl_fin_status_list.append(STATUS_PENDING)
            ctrl_fin_ok_list.append(pd.NA)
            ctrl_fin_detail_list.append(f"No financing rule for BU3={_str(row[OUT_BU3])}")
        else:
            ctrl_fin_status_list.append(STATUS_OK)
            ctrl_fin_ok_list.append(True)
            ctrl_fin_detail_list.append("")
    result[CTRL_FINANCING_STATUS] = ctrl_fin_status_list
    result[CTRL_FINANCING_OK] = pd.array(ctrl_fin_ok_list, dtype="boolean")
    result[CTRL_FINANCING_DETAIL] = ctrl_fin_detail_list
    result[CTRL_FIN_SYNTHESIS_OK] = pd.array(ctrl_fin_synthesis_ok_list, dtype="boolean")
    result[CTRL_FIN_SERVICE_OK] = pd.array(ctrl_fin_service_ok_list, dtype="boolean")
    result[CTRL_FIN_BU3_OK] = pd.array(ctrl_fin_bu3_ok_list, dtype="boolean")
    result[OUT_FINANCING_TICK_EXPECTED] = pd.array(financing_tick_expected_list, dtype="boolean")
    # ── 6. Books coherency (reporter sur les sections) ──
    books_status = []
    books_ok = []
    books_detail = []
    for _, row in result.iterrows():
        code = _str(row[OUT_SECTION])
        if code in books_coherency:
            ok, detail = books_coherency[code]
            # Books coherency is always KO or OK (never PENDING) — errors are
            # explicit creation problems, not missing references.
            books_status.append(STATUS_KO if not ok else STATUS_OK)
            books_ok.append(ok)
            books_detail.append(detail)
        else:
            books_status.append(STATUS_OK)
            books_ok.append(True)
            books_detail.append("")
    result[CTRL_BOOKS_STATUS] = books_status
    result[CTRL_BOOKS_OK] = pd.array(books_ok, dtype="boolean")
    result[CTRL_BOOKS_DETAIL] = books_detail
    # ── 7. Statut global de la section ──
    section_statuses = []
    for _, row in result.iterrows():
        rule_statuses = [
            row[CTRL_SERVICE_STATUS],
            row[CTRL_UNIT_MGR_STATUS],
            row[CTRL_SEC_MGR_STATUS],
            row[CTRL_MGR_HIERARCHY_STATUS],
            row[CTRL_FINANCING_STATUS],
            row[CTRL_UNIT_MGR_AUTH_STATUS],
            row[CTRL_BOOKS_STATUS],
        ]
        section_statuses.append(compute_section_status(rule_statuses))
    result[SECTION_STATUS] = section_statuses
    # Enrichissement des 55 colonnes sous-contrôles et synthèse Control_Service
    cs_cols = _derive_control_service_columns(
        result,
        setting_entity,
        setting_bu,
        setting_type,
        accounting_entities,
    )
    cs_df_cols = {}
    for col_name, col_values in cs_cols.items():
        if col_name in (
            OUT_CS_ENTITY_FOLLOWED,
            OUT_CS_SECTION_TYPE_ELIGIBLE,
            OUT_CS_CHECK_SERVICE_ENTITY,
            OUT_CS_CHECK_COMMENT_ENTITY,
            OUT_CS_CHECK_SERVICE_SECTION_TYPE,
            OUT_CS_CHECK_COMMENT_SECTION_TYPE,
            OUT_CS_CHECK_SERVICE_DESACT,
            OUT_CS_CHECK_COMMENT_DESACT,
            OUT_CS_CHECK_SERVICE_SEC_DEF,
            OUT_CS_CHECK_COMMENT_SEC_DEF,
            OUT_CS_CHECK_SERVICE_SEC_LBL_DEF,
            OUT_CS_CHECK_COMMENT_SEC_LBL_DEF,
            OUT_CS_CHECK_SERVICE_BU5_DEF,
            OUT_CS_CHECK_COMMENT_BU5_DEF,
            OUT_CS_CHECK_SERVICE_BU3_DEF,
            OUT_CS_CHECK_COMMENT_BU3_DEF,
            OUT_CS_CHECK_SERVICE_BU2_DEF,
            OUT_CS_CHECK_COMMENT_BU2_DEF,
            OUT_CS_CHECK_SERVICE_GLOBAL,
            OUT_CS_CHECK_COMMENT_GLOBAL,
        ):
            cs_df_cols[col_name] = pd.array(col_values, dtype="boolean")
        else:
            cs_df_cols[col_name] = col_values
    result = pd.concat([result, pd.DataFrame(cs_df_cols, index=result.index)], axis=1)
    # ── Vérification finale ──
    if result.empty:
        raise ValueError(
            "section_setting.build_analysis a produit 0 ligne. Un résultat vide produirait un contrôle « tout ok » silencieux."
        )
    return result, {"artifacts": {BOOKS_ARTIFACT_NAME: books_subsection_detail}}
