# Origine des anomalies de l'enrichissement — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pour chaque contrôle de l'enrichissement en anomalie, dire le fichier d'entrée concerné, l'opération qui a produit le trou, l'action attendue, le nombre d'écritures et les valeurs en cause.

**Architecture:** Un module pur (`od_anomaly_origins.py`) classe, en fin de traitement OD, chaque écriture en anomalie sur une colonne enrichie, à partir des tables que le traitement a déjà en mémoire. Il rend un résumé borné (métriques du run) et une table de détail (artefact `control_anomaly_origins`, écrit en `anomaly_origins.csv` par le nœud d'action existant). `rules-summary` gagne `columns` : le front rattache les origines à une règle par ses colonnes et les affiche sous la règle, avec des textes tenus dans les traductions.

**Tech Stack:** Python 3.12, pandas, pytest ; Angular 21 (standalone, signals, OnPush), ngx-translate, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-19-origine-anomalies-enrichissement-design.md`

## Global Constraints

- Branche `feat/fusion-ecritures-manuelles`. Commits locaux, rien de poussé sans demande.
- `synthese_od.csv` ne change pas : aucune colonne ajoutée à la synthèse ni à `full_data`.
- Le diagnostic ne fait jamais échouer `build` : toute erreur est journalisée, le run continue sans origine.
- Résumé borné : `MAX_VALUES = 10` valeurs par cause ; le reste est dans le fichier.
- Le back n'écrit pas de phrases : des codes et des faits. Seule exception, le libellé court `Origin_Label` du CSV.
- Aucun nom de règle en dur, ni au back ni au front : le lien règle → origines passe par les colonnes testées.
- Back (`hermes_back/AGENTS.md`) : lire un fichier en entier avant de le modifier, changement minimal, test d'abord et vu en échec, contrats d'API rétro-compatibles, aucune dépendance, aucun fichier protégé (`app/schemas/**`, `app/config*.py`, `app/api/app.py`…), rien de renommé ni supprimé. `ruff check --select E4,E7,E9,F,ASYNC`, `ruff format --check` sur les fichiers créés, `mypy app` au niveau de la base (155 erreurs dans 35 fichiers).
- Front : i18n fr et en avec les mêmes clés, « vous », apostrophes typographiques ’ ; `hermes_front/DESIGN.md` (couleurs d'état pour l'état seulement, pas de carte dans une carte, pas de liseré latéral, statut écrit en texte) ; lire `reference/craft-floor.md` de la compétence impeccable avant toute modification d'écran.
- Commits en français, terminés par les deux lignes `Co-Authored-By` et `Claude-Session` du dépôt.
- Commandes : `PY=/home/claude/front_back_1/hermes_back/.venv/bin/python` ; back `$PY -m pytest tests/unit -p no:cacheprovider -q` (depuis `hermes_back`) ; front `./node_modules/.bin/ngc -p tsconfig.app.json --noEmit` et `npx ng test --watch=false` (depuis `hermes_front`).

## Review Focus

1. Fichiers réels incomplets : pas de `PCI_Description`, pas de `Sub-section`, `mapping_pci_exception` sans `PCI_Classification`, annuaires absents. Le diagnostic saute ce qu'il ne peut pas lire, sans erreur. Test : Task 2.
2. Clés de référence vides, `NaN` ou en double : jamais comptées comme « trouvées », pas d'exception. Test : Task 1.
3. Volume : 100 000 écritures en anomalie. Aucune boucle Python par ligne, métriques toujours bornées. Test : Task 1 (borne) ; relecture du code pour les boucles.
4. Run ancien sans `anomaly_origins`, règle dont les colonnes n'ont pas d'origine : l'écran n'affiche rien de plus, sans erreur. Test : Task 4.
5. Run fusionné terminé : les origines de l'enrichissement ne s'affichent pas sous les règles de la catégorisation. Test : Task 4.

---

### Task 1: Moteur de classement et restitution

**Files:**
- Create: `hermes_back/app/main_pipeline_control/step2_data_transformation/transform/od_anomaly_origins.py`
- Test: `hermes_back/tests/unit/test_od_anomaly_origins.py`

**Interfaces:**
- Produces:
  - constantes `MAX_VALUES = 10`, `VERSION = 1`, codes `KEY_EMPTY = "key_empty"`, `KEY_FORMAT = "key_format"`, `KEY_ABSENT = "key_absent"`, `VALUE_EMPTY = "value_empty"`, `PROCESSING_RULE = "processing_rule"`, `BUSINESS_VALUE = "business_value"`, `UNEXPLAINED = "unexplained"`, `VALIDATOR_EMPTY = "validator_empty"`, `SAME_OPERATOR = "same_operator"` ;
  - `DETAIL_COLUMNS = ["Controlled_Column", "Origin", "Origin_Label", "Rule", "Source", "Source_Column", "Key_Column", "Value", "Found_Value", "Nb_Entries"]` ;
  - `lookup_origins(keys: pd.Series, reference: pd.DataFrame, *, key_column: str, value_column: str | None, source: str, entries_column: str, exact: Callable[[pd.Series], pd.Series] | None = None) -> pd.DataFrame` : une ligne par écriture de `keys` (même index), colonnes `code`, `rule`, `source`, `source_column`, `key_column`, `value`, `found`. `exact` normalise les deux côtés comme le fait la recherche du traitement (défaut : valeur brute) ;
  - `summarize(found: Mapping[str, pd.DataFrame]) -> dict[str, Any]` et `detail(found: Mapping[str, pd.DataFrame]) -> pd.DataFrame` (clé : colonne contrôlée).

- [ ] **Step 1 : tests en échec** — `test_od_anomaly_origins.py`, sur de petites tables construites dans le test :
  - `test_an_empty_key_comes_from_the_entries_file` : clé `""` ou `NaN` → `key_empty`, `source == "entries_od"`, `source_column == entries_column`.
  - `test_a_key_missing_from_the_reference_is_absent` : `"999"` absent → `key_absent`, `source` et `source_column` de la référence, `value == "999"`.
  - `test_a_key_written_differently_is_a_format_gap` : paramétré sur `" 601000"`, `"sap"` contre `"SAP"`, `"601000.0"`, `"00601"` contre `"601"` → `key_format`.
  - `test_a_found_key_with_an_empty_value_is_value_empty` : `value_column` vide (`""`, `NaN`) → `value_empty`, `source_column == value_column`.
  - `test_a_found_key_with_a_value_is_unexplained` → `unexplained`.
  - `test_empty_or_duplicated_reference_keys_are_never_a_match` : référence avec `""`, `NaN` et un doublon ; la clé vide reste `key_empty`, le doublon ne lève rien.
  - `test_the_exact_match_follows_the_lookup_of_the_transform` : `exact=lambda s: s.fillna("").astype(str).str.strip().str.lower()` → `"JOPE"` trouve `"jope"` (donc `value_empty` ou `unexplained`, pas `key_format`).
  - `test_the_summary_counts_rows_and_values_biggest_first` : 3 causes ; `n_rows` par colonne, origines triées par `n_rows` décroissant, valeurs triées par `n_rows` décroissant puis valeur ; entiers Python (`json.dumps` passe).
  - `test_the_summary_keeps_ten_values_per_origin` : 25 valeurs distinctes → `len(values) == 10`, `n_values == 25`.
  - `test_the_detail_lists_every_value` : 25 lignes, colonnes `DETAIL_COLUMNS`, `Origin_Label` en français non vide, `Nb_Entries` entier.
  - `test_no_anomaly_gives_an_empty_summary_and_detail` : `summarize({}) == {"version": 1, "columns": {}}`, `detail({})` vide avec `DETAIL_COLUMNS`.
- [ ] **Step 2 :** `$PY -m pytest tests/unit/test_od_anomaly_origins.py -p no:cacheprovider -q` — Expected : échec à l'import (`No module named ...od_anomaly_origins`).
- [ ] **Step 3 : écrire le module.** Ordre de décision de `lookup_origins` : clé vide → `key_empty` ; clé non trouvée à l'identique, mais trouvée après `_loose` (texte, espaces retirés, casse repliée, `.0` final retiré, zéros de tête retirés si tout est chiffres) → `key_format` ; non trouvée → `key_absent` ; trouvée et `value_column` vide → `value_empty` ; sinon `unexplained`. Opérations vectorisées (`isin`, `map`), aucune boucle par ligne. `Origin_Label` : table de neuf libellés français courts dans le module (« valeur vide dans le fichier des écritures », « valeur absente du fichier de référence », « valeur écrite autrement », « colonne vide dans le fichier de référence », « règle du traitement », « valeur présente à vérifier », « origine non expliquée », « validateur vide », « validateur identique à l'opérateur »).
- [ ] **Step 4 :** même commande — Expected : tous verts. `ruff check --select E4,E7,E9,F,ASYNC` et `ruff format --check` sur les deux fichiers : propres.
- [ ] **Step 5 : commit** `feat(od): moteur d'origine des anomalies de l'enrichissement`.

### Task 2: Les colonnes contrôlées du traitement OD

**Files:**
- Modify: `hermes_back/app/main_pipeline_control/step2_data_transformation/transform/od_anomaly_origins.py`
- Create: `hermes_back/tests/unit/od_origins_support.py` (jeu OD complet sans anomalie, d'après `_sources()` de `test_od_synthesis_entities.py`)
- Test: `hermes_back/tests/unit/test_od_anomaly_origins_columns.py`

**Interfaces:**
- Consumes: Task 1 ; `od_data_generation.build(sources)` qui rend `(synthesis, stats)` avec `stats["artifacts"]["pci_list_with_exception"]` et `["perimeter_list_all"]`.
- Produces: `diagnose(synthesis: pd.DataFrame, sources: Mapping[str, pd.DataFrame], pci: pd.DataFrame, perimeters: pd.DataFrame) -> tuple[dict[str, Any], pd.DataFrame]` (résumé, détail) ; sous-codes de règle `"pci_566"`, `"pci_not_numeric"`, `"ift_outstanding"` ; `od_origins_support.sources(**frames) -> dict[str, pd.DataFrame]` et `od_origins_support.origins(sources) -> dict` (passe par `build` puis `diagnose`, rend `summary["columns"]`).

Colonnes, anomalie retenue et ordre de décision (spec §5.1) :

| Colonne | Écritures examinées | Référence et particularités |
|---|---|---|
| `Entry_Type` | `== Missing` | `mapping_app_passage`, clé `Accounting_Application`, valeur `Entry_Type` |
| `Management_Application_Description` | `== Missing` | `mapping_app_description`, clé `Management_Application` |
| `Department` | `== Missing` et `Entry_Type == "Manu."` | `mapping_user_department`, clés `ID_Letter` puis `ID_Number` (celles présentes), comparaison en minuscules sans espaces, valeur `Department` |
| `PCI_Classification` | `== Missing` | clé `PCI` ; trouvée = présente dans `accounts.Code` ou `mapping_pci_exception.PCI` ; absente → `key_absent` sur `accounts`/`Code` ; trouvée : préfixe `566` → règle `pci_566`, premier caractère non numérique → `pci_not_numeric`, source `mapping_pci_exception`, `source_column` `PCI_Classification` ; sinon `unexplained` |
| `Is_PCI_Excluded` | `== Missing` | comme ci-dessus ; trouvée : `Exception_root_cause` vide et `PCI_Description` contenant « IFT » et « En-cours/Emprunt » → règle `ift_outstanding` (`source_column` `Exception_root_cause`) ; préfixe `566` → `pci_566` (`source_column` `Is_PCI_Excluded`) |
| `Account_Typology` | `!= STANDARD` | absent de `accounts.Code` → `key_absent` sur `accounts` (même si connu de `mapping_pci_exception`) ; `Accounts type` vide → `value_empty` ; autre valeur → `business_value`, `found` = la typologie |
| `Section_T_NT` | `== Missing` | clé = colonne `Section` de la synthèse ; `Activity` vide → `key_empty` (`source_column` `Activity`) ; référence `perimeters` brut, clé `Section`, valeur `Service` |
| `BU3_BU5_ShortName` | `== Missing` | BU de la section vide (colonne `BU3_BU5` de la synthèse) → `value_empty` sur `perimeters`, `source_column` `Business unit 3` (ou `Bu 5 - domain` si `BU3 == "Global Markets"`), `key_column` `Section`, valeur = la section ; sinon référence `mapping_bu_agr`, clé `BU3_BU5_FullName`, valeur `BU3_BU5_ShortName`, `key_column` `BU3_BU5` |
| `Validator_ID` | opérateur non vide et différent de `batch`, et validateur vide ou égal à l'opérateur (comme `_controls`) | `validator_empty` ou `same_operator`, source `entries_od`, valeur = l'opérateur |

Une colonne absente de la synthèse, ou une source ou colonne de référence absente, fait sauter la colonne contrôlée (pas d'entrée dans le résumé).

- [ ] **Step 1 : support et tests en échec.** Un test par ligne ci-dessous, chacun part du jeu sans anomalie et change une seule chose, puis vérifie code, source, `source_column`, valeur et `n_rows` :
  - `test_a_clean_run_has_no_origin` : `origins(sources()) == {}`.
  - `Entry_Type` : application comptable vide ; absente du mapping ; `Entry_Type` vide dans le mapping.
  - `Management_Application_Description` : application absente du mapping.
  - `Department` : opérateur absent ; département vide ; une écriture non manuelle n'est jamais examinée.
  - `PCI_Classification` : compte absent des deux fichiers ; compte `566000` → `pci_566` ; compte `A12345` → `pci_not_numeric` ; `PCI` écrit `" 601000"` → `key_format`.
  - `Is_PCI_Excluded` : libellé « IFT … En-cours/Emprunt » → `ift_outstanding`.
  - `Account_Typology` : `Accounts type` `"TECHNIQUE"` sur un compte de résultat → `business_value` avec `found == "TECHNIQUE"` ; `Accounts type` vide → `value_empty`.
  - `Section_T_NT` : activité `"XXZ99"` → `key_absent` sur `perimeters`, valeur `"Z99"` ; `Service` vide → `value_empty` ; activité vide → `key_empty`.
  - `BU3_BU5_ShortName` : BU absente de `mapping_bu_agr` → `key_absent`, valeur = la BU ; `Bu 5 - domain` vide sous « Global Markets » → `value_empty` sur `perimeters`.
  - `Validator_ID` : validateur vide ; validateur égal à l'opérateur.
  - `test_missing_optional_columns_skip_the_column_without_error` (Review Focus 1) : sans `PCI_Description`, sans `Sub-section`, `mapping_pci_exception` réduit à `PCI`, sans annuaires → `diagnose` rend un résumé, sans exception.
  - `test_the_detail_file_lists_what_to_fix_by_source` : deux anomalies sur deux sources → deux lignes, `Source` et `Value` attendus.
- [ ] **Step 2 :** `$PY -m pytest tests/unit/test_od_anomaly_origins_columns.py -p no:cacheprovider -q` — Expected : échec (`diagnose` absent).
- [ ] **Step 3 : écrire `diagnose`** : une fonction privée par colonne contrôlée, appelée dans l'ordre du tableau ; chacune rend la table de Task 1 ou `None`.
- [ ] **Step 4 :** même commande, puis `tests/unit/test_od_anomaly_origins.py` — Expected : verts. Ruff propre.
- [ ] **Step 5 : commit** `feat(od): origine des anomalies par colonne enrichie`.

### Task 3: Branchement dans le traitement et colonnes des règles

**Files:**
- Modify: `hermes_back/app/main_pipeline_control/step2_data_transformation/transform/od_data_generation.py` (fin de `build`)
- Modify: `hermes_back/app/api/schemas.py` (`RuleSummary`), `hermes_back/app/api/executions.py` (`rules_summary`)
- Test: `hermes_back/tests/unit/test_od_anomaly_origins_build.py`, `hermes_back/tests/unit/test_fused_run_reading.py`

**Interfaces:**
- Consumes: `od_anomaly_origins.diagnose`.
- Produces: `build` rend `metrics["anomaly_origins"]` (toujours présent quand le diagnostic a tourné, `{"version": 1, "columns": {}}` sans anomalie) et `metrics["artifacts"]["control_anomaly_origins"]` (seulement s'il y a au moins une ligne) ; `RuleSummary.columns: list[str] = []`, colonnes testées par la règle (`column` de `any_of`, `all_of`, `none_of`, sans doublon, dans l'ordre).

- [ ] **Step 1 : tests en échec.**
  - `test_build_reports_the_origins_of_its_anomalies` : jeu avec un compte absent → `stats["anomaly_origins"]["columns"]["PCI_Classification"]["origins"][0]["code"] == "key_absent"` ; `stats["artifacts"]["control_anomaly_origins"]` a une ligne.
  - `test_build_leaves_the_synthesis_and_the_counts_unchanged` : colonnes de la synthèse et `stats["control_counts"]` identiques avec et sans le diagnostic (diagnostic neutralisé par `monkeypatch`).
  - `test_a_clean_build_writes_no_origin_file` : jeu sans anomalie → `"control_anomaly_origins" not in stats["artifacts"]`, résumé vide.
  - `test_a_failing_diagnosis_does_not_fail_the_build` : `monkeypatch` de `od_anomaly_origins.diagnose` qui lève `RuntimeError` → `build` rend la synthèse, pas de clé `anomaly_origins`.
  - `test_the_origins_are_json_serializable` : `json.dumps(stats["anomaly_origins"])` passe.
  - dans `test_fused_run_reading.py`, `test_the_rules_summary_gives_the_columns_each_rule_tests` : sur le run arrêté, `{r.rule_name: r.columns}` vaut `{"pci_missing": ["PCI_Classification"], "(sans règle)": []}`.
- [ ] **Step 2 :** `$PY -m pytest tests/unit/test_od_anomaly_origins_build.py tests/unit/test_fused_run_reading.py -p no:cacheprovider -q` — Expected : les six nouveaux tests échouent (`KeyError: 'anomaly_origins'`, attribut `columns` absent).
- [ ] **Step 3 : brancher.** Dans `build`, après `_controls` : appel protégé (`try` / `except Exception`, journal `logger.warning`), ajout à `artifacts` et aux métriques rendues. Dans `rules_summary` : `columns` lu dans `rule_defs`, comme `expected_value`.
- [ ] **Step 4 :** suite complète du back — Expected : tout vert (616 + nouveaux tests). Ruff propre, `mypy app` à 155 erreurs dans 35 fichiers.
- [ ] **Step 5 : commit** `feat(od): le run dit l'origine de ses anomalies, les règles leurs colonnes`.

### Task 4: Front — lecture des origines et textes

**Files:**
- Create: `hermes_front/src/app/features/executions/execution-detail/anomaly-origins.ts`, `anomaly-origins.spec.ts`
- Modify: `hermes_front/src/app/core/models.ts` (`RuleSummary.columns?: string[]`), `hermes_front/public/i18n/fr/executions.json`, `hermes_front/public/i18n/en/executions.json`

**Interfaces:**
- Consumes: `transform_metrics.anomaly_origins` (run OD seul) ou `transform_metrics.enrichment.transform_metrics.anomaly_origins` (run fusionné) ; `fusedRun(exec)` de `fused-run.ts` ; `exec.sources` (nom de source → fichier déposé).
- Produces:
  - `interface OriginValue { value: string; rows: number; found: string | null }` ;
  - `interface AnomalyOrigin { column: string; code: string; rule: string | null; source: string; file: string | null; sourceColumn: string | null; keyColumn: string | null; rows: number; valueCount: number; values: OriginValue[]; more: number; owner: 'business' | 'team' }` ;
  - `hasOrigins(exec): boolean` ;
  - `ruleOrigins(exec, columns: string[] | null | undefined): AnomalyOrigin[]` (origines des colonnes de la règle, plus grosse d'abord) ;
  - `originText(origin): { title: string; operation: string; action: string; params: Record<string, string | number> }` : clés `EXECUTIONS.ORIGINS.<CODE>.TITLE|OPERATION|ACTION`, ou `EXECUTIONS.ORIGINS.PROCESSING_RULE.<RULE>.…` pour une règle du traitement, repli sur `EXECUTIONS.ORIGINS.UNEXPLAINED.…` pour un code inconnu.

- [ ] **Step 1 : tests en échec** (`anomaly-origins.spec.ts`) :
  - lit les origines d'un run OD seul ; lit celles d'un run fusionné arrêté dans les métriques de son enrichissement ;
  - un run fusionné qui a atteint la catégorisation ne rend aucune origine (Review Focus 5) ;
  - un run sans `anomaly_origins`, des `columns` absentes ou sans origine → `[]`, `hasOrigins` faux (Review Focus 4) ;
  - une règle sur deux colonnes réunit leurs origines, triées par `rows` décroissant ;
  - `file` est le nom du fichier déposé pour la source (dernier segment du chemin), `null` si la source n'est pas dans `exec.sources` ;
  - `more == valueCount - values.length` ;
  - `owner` : `team` pour `key_format` et `unexplained`, `business` sinon ;
  - `originText` : clés par code, clé de règle pour `processing_rule`, repli pour un code inconnu ;
  - parité : chaque clé `EXECUTIONS.ORIGINS.*` existe en fr et en en (lecture des deux JSON dans le test).
- [ ] **Step 2 :** `npx ng test --watch=false --include "src/app/features/executions/execution-detail/anomaly-origins.spec.ts"` — Expected : échec de compilation (module absent).
- [ ] **Step 3 : écrire `anomaly-origins.ts` et les textes.** Bloc `EXECUTIONS.ORIGINS` en fr et en : `HEADING`, `ROWS` (« {{count}} écritures concernées »), `MORE` (« et {{count}} autres »), `DOWNLOAD` (« Télécharger la liste des valeurs à corriger »), `OWNER.BUSINESS` (« À corriger dans vos fichiers »), `OWNER.TEAM` (« Rien à corriger dans vos fichiers : à signaler à l’équipe Hermès »), puis `TITLE`, `OPERATION`, `ACTION` pour `KEY_EMPTY`, `KEY_FORMAT`, `KEY_ABSENT`, `VALUE_EMPTY`, `BUSINESS_VALUE`, `UNEXPLAINED`, `VALIDATOR_EMPTY`, `SAME_OPERATOR`, et `PROCESSING_RULE.PCI_566`, `PROCESSING_RULE.PCI_NOT_NUMERIC`, `PROCESSING_RULE.IFT_OUTSTANDING`. Paramètres disponibles : `source`, `file`, `sourceColumn`, `keyColumn`. Les phrases disent le fichier, la recherche faite, et l'action ; pluriels gérés comme le reste du fichier.
- [ ] **Step 4 :** même commande — Expected : verts ; `ngc` exit 0.
- [ ] **Step 5 : commit** `feat(front): origines des anomalies, lecture et textes`.

### Task 5: Front — affichage sous chaque contrôle

**Files:**
- Create: `hermes_front/src/app/features/executions/execution-detail/anomaly-origins.component.ts`, `anomaly-origins.component.spec.ts`
- Modify: `hermes_front/src/app/features/executions/execution-detail/execution-detail.{ts,html,scss}`

**Interfaces:**
- Consumes: Task 4 ; dans `execution-detail` : `artifactHref(runId, name, phase)`, le gabarit `#topRulesList`, les listes de fichiers `artifacts()` et `enrichmentArtifacts()`.
- Produces: `hermes-anomaly-origins`, entrées `origins: AnomalyOrigin[]` et `moreHref: string | null` ; dans la page, les origines sous chaque règle de `topRulesList`, et le lien de téléchargement de `anomaly_origins.csv` dans la carte d'arrêt et la carte « Règles » quand le fichier est listé.

- [ ] **Step 1 : lire `reference/craft-floor.md` (compétence impeccable) et `hermes_front/DESIGN.md`.**
- [ ] **Step 2 : tests en échec** (`anomaly-origins.component.spec.ts`, TestBed) : une origine affiche son titre, son opération, son action, le nombre d'écritures et ses valeurs avec leur compte ; une origine `team` affiche le texte « rien à corriger dans vos fichiers » ; `more > 0` affiche « et N autres » avec le lien `moreHref` ; le nom du fichier déposé apparaît à côté de la source ; liste vide → rien n'est rendu.
- [ ] **Step 3 :** commande ciblée — Expected : échec (composant absent).
- [ ] **Step 4 : composant et branchement.** Liste sémantique (`ul`/`li`), une origine = titre, phrase d'opération, phrase d'action, valeurs en puces `mono` ; pas de carte imbriquée, pas de couleur d'état hors état. Dans `execution-detail` : `ruleOrigins(e, r.columns)` sous chaque règle de `topRulesList` ; lien de téléchargement quand `anomaly_origins.csv` figure dans les fichiers de la phase.
- [ ] **Step 5 :** `ngc` puis `npx ng test --watch=false` — Expected : exit 0, tout vert.
- [ ] **Step 6 : commit** `feat(front): origine des anomalies sous chaque contrôle`.

### Task 6: Démo, captures, report

**Files:**
- Modify: `hermes_front/src/app/core/mock/{fixtures,mock-executions}.ts`, `prompt_ihm_lignes`

- [ ] **Step 1 : démo.** Les règles OD de démonstration prennent les noms et les conditions de la définition réelle v002 (`section_non_referencee`, `pci_manquant` sur ses trois colonnes, `type_entree_manquant`, `departement_manquant`, `bu_manquante`, `description_application_manquante`) ; un test qui s'appuie sur les anciens noms est adapté. `rules-summary` du mock rend `columns` ; les runs fusionnés de démo et un run OD portent `anomaly_origins` (au moins : un compte absent de `accounts`, une section sans service, un compte 566, une valeur écrite autrement) ; `anomaly_origins.csv` dans les fichiers de l'enrichissement.
- [ ] **Step 2 :** `ngc`, `ng test` verts ; captures Playwright en démo (carte d'arrêt avec origines, run OD seul), regardées une à une ; corriger ce qui se lit mal ; arrêter `ng serve`.
- [ ] **Step 3 : `prompt_ihm_lignes`** : section « Origine des anomalies de l'enrichissement » (fichier à copier, trois lignes à reporter dans `build`, `RuleSummary.columns`, fichiers front à prendre de la branche, clés i18n, démo) et liste des fichiers.
- [ ] **Step 4 : commit** `feat(fusion): démo et report de l'origine des anomalies`.
