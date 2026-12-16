# Prompt d'intégration — évolutions du chatbot des écritures manuelles

Ce fichier est un prompt à donner tel quel à un agent Kilo Code (de préférence via `/safe-change`) pour intégrer la
branche `feat/chatbot-ecritures-evolutions` (pull request #7 du dépôt `VanelS/optimisation`) dans une base de code
`hermes_back` qui peut être plus récente que la copie GitHub.

---

## Prompt

Tu intègres dans ce dépôt `hermes_back` les évolutions du chatbot contextuel des écritures manuelles développées sur
la branche `feat/chatbot-ecritures-evolutions` du dépôt `https://github.com/VanelS/optimisation` (un seul commit,
`1813414`, parti de `develop` au commit `cb1e94a`). Ce dépôt local peut différer de cette copie : tu reportes
l'intention des changements, pas forcément le texte exact. Respecte `AGENTS.md` en entier ; en cas de conflit entre
ce prompt et `AGENTS.md`, `AGENTS.md` l'emporte et tu me le signales.

### 1. Ce que les changements apportent

Six nouveaux outils pour le chatbot contextuel (exécutions `manual_entries_categorization` et, pour certains,
`od_data_generation`), sur le protocole `<<<TOOL_CALL>>>` existant :

| Outil | Rôle |
| --- | --- |
| `lister_colonnes` | Toutes les colonnes consultables, groupées par origine, avec leur taux de remplissage |
| `trouver_colonne` | Retrouve la colonne que désigne un mot, même mal orthographié, avec ses valeurs fréquentes |
| `consulter_connaissances` | Taxonomie (macros, sous-macros), event codes (libellé, scénarios), acronymes |
| `historique_ecriture` | Source, étapes du pipeline, étape qui a fixé chaque dimension, actions CC&C et DATR, catégorie en vigueur |
| `proposer_categorie` | Classification macro / sous-macro à la demande par le service d'arbitrage du pipeline, avec rationnel ; au plus 30 écritures ; rien n'est enregistré |
| `expliquer_prediction_ml` | Valeurs SHAP calculées par LightGBM (`pred_contrib=True`), regroupées par colonne ; chemin de l'arbre pour le modèle à arbre |

Et aussi : `trouver_ecriture` renvoie toutes les colonnes consultables et le libellé de l'event code ; les noms de
colonnes approchés sont résolus (et signalés) dans tous les outils ; le chat des écritures peut enchaîner six appels
d'outils au lieu de quatre (section_setting reste à quatre).

### 2. Fichiers concernés

Nouveaux fichiers (à créer) :

- `app/services/ai/manual_entries_knowledge.py` : lecture de `categorization_knowledge.json`,
  `accounting_event_glossary.json` et `acronyms.json` (facultatif) dans `data/controls/manual_entries_categorization`,
  et recherche tolérante aux fautes. Pur, sauf `load_knowledge`.
- `app/domain/categorization_ml_explain.py` : décomposition additive d'une prédiction (LightGBM et arbre). Pur.
- `tests/unit/test_manual_entries_knowledge.py`, `tests/unit/test_categorization_ml_explain.py`,
  `tests/unit/test_categorization_evaluation_occurrence.py`.

Fichiers modifiés :

- `app/services/ai/manual_entries_chat_tools.py` : nouveaux outils, résolution des noms de colonnes
  (`resolve_column`, notes via `ContextVar`), répartition des appels (`_dispatch`), `TOOLS_DESCRIPTION` réécrite,
  nouveaux champs optionnels de `EntriesToolContext` : `knowledge`, `actions`, `categorize`, `explain_ml`.
- `app/services/ai/manual_entries_chat_source.py` : branchement de ces champs (cache de la base de connaissances,
  actions d'une écriture, classification, explication ML).
- `app/services/categorization_evaluations.py` : ajout de la fonction `find_occurrence` (lecture seule). Rien d'autre.
- `app/services/ai/chat_service.py` : paramètre `max_loops` de `_tool_loop`, constante `_MAX_ENTRY_TOOL_LOOPS = 6`.
- `tests/unit/test_manual_entries_chat_tools.py`, `tests/unit/test_manual_entries_chat_wiring.py` : tests ajoutés ;
  un test existant adapté (`test_a_column_given_with_the_wrong_case_...` : la casse fausse est désormais résolue).

Aucun fichier protégé n'est modifié et aucune dépendance n'est ajoutée (`rapidfuzz`, `lightgbm`, `duckdb`, `pyarrow`
sont déjà dans `requirements.txt`). Si l'intégration te semble exiger un fichier protégé ou une dépendance, arrête-toi
et demande-moi.

### 3. Méthode

1. État de départ : sur une branche de travail propre, lance `python scripts/validate.py --fast` et note le résultat
   (les échecs déjà présents ne sont pas les tiens). Ne lance jamais `git stash`, `reset --hard`, `git clean`, ni
   `--no-verify`.
2. Récupère le changement : `git fetch https://github.com/VanelS/optimisation feat/chatbot-ecritures-evolutions`, puis
   regarde `git show FETCH_HEAD --stat` et le diff de chaque fichier (`git show FETCH_HEAD -- hermes_back/<fichier>`).
   Les chemins du dépôt GitHub commencent par `hermes_back/`.
3. Pour chaque fichier modifié, compare la version locale à la version de `cb1e94a`
   (`git show cb1e94a:hermes_back/<fichier>` après le fetch de `develop`). Si le fichier local est identique, applique
   le diff tel quel (`git apply` ou cherry-pick). S'il diffère, lis le fichier local en entier, puis reporte chaque
   changement à la main en gardant les évolutions locales. Ne supprime ni ne renomme rien d'existant.
4. Avant d'écrire du code, vérifie que ces points d'appui existent localement avec la même forme. Si l'un diffère,
   adapte le NOUVEAU code à l'existant, jamais l'inverse, et note l'écart dans ton rapport :
   - `CategorizationArbitrationService(effective_rules=..., defer_knowledge=...)`, `.arbitrate_all(entries, mode=...)`,
     `.effective_ml_taxonomy()`, `ArbitrationResult` (`row_id`, `macro_category`, `submacro_category`, `confidence`,
     `rationale`, `technical_failure`), `OD_CONTEXT_COLUMNS`, et les constantes de chemin
     `_DEFAULT_KNOWLEDGE_PATH` / `_DEFAULT_EVENT_GLOSSARY_PATH` (le dossier de connaissance doit être le même) ;
   - `app/services/categorization_ml_bundle.py` : `load_bundle(path, taxonomy, expected_sha256, use_bundle_taxonomy=)`,
     `file_sha256(path)`, identifiant de modèle = 12 premiers caractères du SHA-256 du fichier ;
   - `app/domain/categorization_ml_lgbm.py` : `LgbmModel` (`transform`, `classes`, `booster`, `predict`) et
     `LgbmTransform` (`columns`, `categories`, `infrequent`, `vocabulary`, `features`, `width`, `apply`) ;
     `app/domain/categorization_ml.py` : `Model` (`macro_tree`, `sub_trees`, `predict`), `Transform`, `COMMENT` ;
     `app/domain/categorization_ml_data.py` : `FEATURES` ;
   - `app/services/categorization_evaluations.py` : `_operation`, `_population` (colonnes `source_name`,
     `source_sheet`, `source_record_ordinal`), `_public_row` ; `app/services/categorization_evaluation_source.py` :
     `select_mode`, `_header_rows` ; `app/config_control.py` : `COL_SOURCE_NAME`, `COL_SOURCE_SHEET`, `COL_SOURCE_ROW` ;
   - `app/core/categorization_workflow.py` : `list_events`, `get_state` (types d'événement `proposition_ccc`,
     `decision_datr`, `decision_ccc`, `decision_app`, `decision_return`) ;
   - réglages de `app/config.py` : `categorization_ml_mode`, `categorization_ml_bundle_path`,
     `categorization_ml_bundle_sha256`, `categorization_ml_use_bundle_taxonomy`, `categorization_ai_enabled` ;
   - colonnes écrites par `manual_entries_categorization.py` : `rule_macro`, `rule_sub_macro`, `q1_macro`,
     `q1_sub_macro`, `ai_solicited`, `ai_macro`, `ai_sub_macro`, `ai_outcome`, `macro_resolved_by`,
     `submacro_resolved_by`, `categorization_source`, `categorization_confidence_detail` (texte
     « Frozen ML model <id> » pour une décision ML), `categorization_review_required` ;
   - `ChatService._tool_loop` et `chat_with_entry_tools` dans `chat_service.py`.
5. Intègre et valide lot par lot, dans cet ordre, en lançant les tests du lot puis `python scripts/validate.py --fast`
   après chacun :
   1. colonnes (`resolve_column`, `lister_colonnes`, `trouver_colonne`, bloc complet de `trouver_ecriture`) ;
   2. base de connaissances (`manual_entries_knowledge.py`, `consulter_connaissances`, `_knowledge` dans la source) ;
   3. histoire d'une écriture (`find_occurrence`, `_entry_actions`, `historique_ecriture`) ;
   4. classification à la demande (`_categorize`, `proposer_categorie`) ;
   5. explication ML (`categorization_ml_explain.py`, `_explain_ml`, `expliquer_prediction_ml`) ;
   6. description des outils et budget de six appels (`TOOLS_DESCRIPTION`, `chat_service.py`).
6. Les tests arrivent avec le code : ne les affaiblis pas pour les faire passer. Si un test échoue parce que le code
   local diffère (nom de colonne, signature), corrige le nouveau code et explique pourquoi dans ton rapport.
7. À la fin : `python scripts/validate.py --full`. Le cliquet ruff et mypy ne doit pas monter ; n'utilise jamais
   `--write-baseline`, `--update-known-failures` ni `--add-noqa`.

### 4. Règles à préserver

- L'identité des opérateurs (`Operator_ID`, `Operator_Name`, `Validator_ID`, colonnes de la liste
  `_SENSITIVE_NORMALIZED`) n'est jamais exposée au modèle, même via un nom de colonne approché, une évaluation ou un
  événement. Les noms des personnes qui ont agi (CC&C, DATR) ne sont donnés qu'aux profils `scope.all`.
- `proposer_categorie` n'écrit rien : ni évaluation, ni workflow, ni fichier. Plafond : `_MAX_PROPOSALS = 30`.
- `expliquer_prediction_ml` refuse quand le modèle déployé n'est pas celui de l'exécution, ou quand une écriture
  classée par le ML n'a pas d'identifiant de modèle : jamais d'explication avec un autre modèle.
- `manual_entries_chat_tools.py` reste pur : aucun accès disque, base ou réseau ; tout passe par les fournisseurs de
  `EntriesToolContext`, construits dans `manual_entries_chat_source.py`.
- Les appels bloquants (disque, LLM, LightGBM) restent dans le chemin synchrone existant du chat ; n'ajoute aucun appel
  bloquant dans une `async def`.
- Aucun message d'outil ne recopie le texte d'une exception (chemins, données) ; les journaux ne contiennent pas de
  données d'écriture.

### 5. Configuration (à signaler, pas à modifier sans moi)

- Couper l'arbitrage IA global du pipeline : variable d'environnement correspondant à `categorization_ai_enabled=false`.
  La classification à la demande du chat reste disponible.
- Acronymes : fichier facultatif `data/controls/manual_entries_categorization/acronyms.json`, au format
  `{"source": {"file": "..."}, "acronyms": {"SIGLE": "définition"}}`, ou une clé `acronyms` dans
  `categorization_knowledge.json`.
- Explication ML : nécessite `categorization_ml_mode` différent de `off` et `categorization_ml_bundle_path` renseigné.

### 6. Rapport attendu

À la fin, donne-moi :

1. la liste des fichiers créés et modifiés, et pour chaque fichier modifié si le diff s'est appliqué tel quel ou a été
   reporté à la main ;
2. chaque écart entre ce dépôt et la copie GitHub, et comment tu l'as traité ;
3. le résultat de `validate.py --fast` au départ et de `validate.py --full` à la fin ;
4. ce que tu n'as pas pu vérifier.

Ne fais ni commit ni push sans mon accord. Messages de commit en français (`feat(chatbot): ...`).

### 7. Recette manuelle suggérée (après intégration, sur un vrai run)

Dans le chat contextuel d'une exécution `manual_entries_categorization` :

- « Quelles colonnes contiennent le mot section ? » puis « Compte les écritures par entite » (faute volontaire) ;
- « Que veut dire l'event code RPRISA ? », « Que signifie DATR ? » ;
- « D'où vient la catégorie de l'écriture <document>|<ligne> ? Qui l'a modifiée ? » ;
- « Propose une catégorie pour <clé 1> et <clé 2> » : vérifier qu'aucune évaluation n'est créée ;
- « Pourquoi le modèle ML a-t-il classé <clé> ainsi ? » sur une écriture de source ML ;
- « Quelle part du montant est catégorisée, et par quelle source ? », « Compare avec le trimestre précédent ».
