# Enchaînement OD → catégorisation — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** au lancement de l'enrichissement OD, demander la catégorisation à la suite ; si l'OD réussit, elle démarre
seule avec les octets exacts de `synthese_od.csv`.

**Architecture:** un service back `app/services/od_chain.py` valide la demande au lancement, la stocke dans
`transform_metrics.chain` du run OD, et la déclenche depuis un callback de fin de run du runner (parent, thread ou
processus) et au démarrage du serveur. Le fichier est copié sous `inputs/chained/<od_run_id>/` puis soumis par
`ExecutionRunner.submit` (capture + empreinte habituelles). Le front lit `transform_metrics.chain` / `chained_from`.

**Tech Stack:** FastAPI, SQLite (`repository`, `history_store`), pytest ; Angular 21 signals, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-18-enchainement-od-categorisation-design.md`

## Global Constraints

- Contrôles : source `od_data_generation`, cible `manual_entries_categorization` (`CATEGORIZATION_CONTROL_ID`).
- Lecture de la synthèse : `mode="csv"`, `separator=";"`, `encoding="utf-8-sig"`, octets identiques (même SHA-256).
- Catégorisation : `rules_source="inline"`, sans `mapping_categorization` ; même `control_date`, `occurrence_id`,
  auteur (`launched_by`, `author_id`) que l'OD.
- Aucune migration, aucun fichier protégé (`app/schemas/**`, `app/api/app.py`, `app/config.py`… cf. AGENTS.md).
- Champ `chain` facultatif : API rétro-compatible. Messages de commit en français, pied habituel.
- i18n fr/en : jeux de clés identiques.

## Review Focus

1. Callback de fin de run appelé deux fois (thread + processus, ou redémarrage) → une seule catégorisation
   (réservation `pending → launching` atomique). Test : Task 2.
2. Fichier Q-1 supprimé ou remplacé entre le lancement de l'OD et sa fin → `chain.status = refused` avec motif lisible,
   OD intact. Test : Task 2.
3. OD réussi mais `synthese_od.csv` absent (ancien format, sortie vide) → `refused`, pas d'exception. Test : Task 2.
4. Serveur redémarré pendant l'OD → l'OD passe en échec au balayage, la chaîne passe `skipped` ; OD terminé avec
   chaîne `pending` → reprise. Test : Task 3.
5. `chain` envoyé pour un autre contrôle que l'OD, ou avec `synthese_od` dans ses sources → 422, rien n'est lancé.
   Test : Task 1.

---

### Task 1: valider et stocker la demande au lancement (back)

**Files:**
- Create: `hermes_back/app/services/od_chain.py`
- Modify: `hermes_back/app/api/schemas.py` (`ChainRequest`, champ `ExecutionRequest.chain`)
- Modify: `hermes_back/app/api/controls.py` (`start_execution`)
- Modify: `hermes_back/app/core/repository.py` (`set_chain`)
- Test: `hermes_back/tests/unit/test_od_chain.py`

**Interfaces:**
- Produces:
  - `class ChainRequest(Body)`: `control_id: Literal["manual_entries_categorization"]`, `version: str | None = None`,
    `sources: dict[Identifier, str] = {}`, `source_options: dict[Identifier, SourceReadOptions] = {}`.
  - `od_chain.SOURCE_CONTROL = "od_data_generation"`, `SYNTHESIS_SOURCE = "synthese_od"`.
  - `od_chain.validate_request(controls_root: Path, inputs_root: Path, od_control_id: str, chain: ChainRequest) -> dict`
    → document stocké `{"status": "pending", "control_id", "version" (résolue), "sources", "source_options"}` ;
    lève `ChainRequestError(ValueError)` (→ 422).
  - `repository.set_chain(path, run_id, chain: dict) -> None` (fusion `json_patch` dans `transform_metrics.chain`).
  - `repository.reserve_chain(path, run_id) -> dict | None` : passe `pending → launching` dans une transaction
    `BEGIN IMMEDIATE`, rend le document, `None` si déjà réservé ou absent.

- [ ] **Step 1: tests qui échouent** — `test_chain_is_refused_for_another_control`,
  `test_chain_refuses_synthese_od_and_mapping_in_its_sources`, `test_chain_requires_the_other_required_sources`
  (version factice déclarant `synthese_od` requise, `synthese_od_q1` requise), `test_chain_is_checked_like_a_launch`
  (fichier absent / hors `inputs` → `ChainRequestError`), `test_a_valid_chain_is_stored_pending_with_the_resolved_version`,
  `test_reserve_chain_succeeds_once` (deux appels : document puis `None`).
- [ ] **Step 2:** `pytest tests/unit/test_od_chain.py -p no:cacheprovider -q` → FAIL (module absent).
- [ ] **Step 3:** implémenter. `validate_request` : refus si `od_control_id != SOURCE_CONTROL` ; refus si
  `SYNTHESIS_SOURCE` ou `MAPPING_SOURCE` dans `chain.sources` ; `prepare_execution_params(params, {**sources,
  SYNTHESIS_SOURCE: "placeholder.csv"}, rules_source="inline")` puis `check_sources`, `confine_sources`, existence des
  fichiers, `validate_inline_rules` (via prepare). `start_execution` : valider avant `submit`, `set_chain` juste après.
- [ ] **Step 4:** tests → PASS ; `ruff check --select E4,E7,E9,F,ASYNC`, `ruff format --check`, mypy sans nouvelle erreur.
- [ ] **Step 5:** commit `feat(od): demande de catégorisation à la suite au lancement de l'OD`.

### Task 2: lancer la catégorisation à la fin de l'OD (back)

**Files:**
- Modify: `hermes_back/app/services/od_chain.py`
- Modify: `hermes_back/app/main_pipeline_control/orchestrator/runner.py` (callback dans `submit`)
- Test: `hermes_back/tests/unit/test_od_chain.py`

**Interfaces:**
- Consumes: `reserve_chain`, `set_chain`, `SYNTHESIS_SOURCE` (Task 1).
- Produces: `od_chain.after_run(runner: ExecutionRunner, run_id: str, *, inputs_root: Path, untracked_dir: Path) -> None`
  — ne lève jamais (journalise). Effets :
  - OD `failed` : `chain.status = "skipped"` ;
  - OD `succeeded` : réserve ; copie `runs/od_data_generation/<run>/synthese_od.csv` vers
    `inputs/chained/<od_run_id>/synthese_od.csv` ; `runner.submit(...)` avec `prepared_params` (synthèse en
    `csv`/`;`/`utf-8-sig`), `rules_source="inline"`, auteur, `control_date`, `occurrence_id` de l'OD ;
    succès : `{"status": "launched", "run_id": X}` + `transform_metrics.chained_from = {"run_id": od, "sha256"}` sur X ;
    refus : `{"status": "refused", "error": <motif lisible, reformulate_sync>}` ;
  - événements `chain_launched` / `chain_refused` (run OD), `chained_from_od` (run X), `system=True`.
- `ExecutionRunner.submit` : `future.add_done_callback` → `od_chain.after_run` quand `params.control_id ==
  SOURCE_CONTROL` (import local, pas de cycle).

- [ ] **Step 1: tests qui échouent** — runner factice enregistrant les appels à `submit` :
  `test_a_failed_od_skips_the_chain`, `test_a_succeeded_od_launches_categorization_with_the_same_bytes` (SHA-256 du CSV
  de l'OD == SHA-256 du fichier soumis ; options `;` / `utf-8-sig` ; pas de mapping ; même `control_date`),
  `test_the_chain_runs_once_when_called_twice`, `test_a_missing_synthesis_refuses_the_chain`,
  `test_a_q1_file_removed_since_the_launch_refuses_the_chain_and_keeps_the_od`, `test_after_run_never_raises`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** implémenter `after_run` et le callback.
- [ ] **Step 4:** tests → PASS ; `pytest tests/unit -p no:cacheprovider -q` complet vert.
- [ ] **Step 5:** commit `feat(od): catégorisation lancée à la fin de l'OD avec sa synthèse`.

### Task 3: reprise au démarrage (back)

**Files:** Modify `runner.py` (`sweep_interrupted`), `od_chain.py` ; Test `test_od_chain.py`.

**Interfaces:** `od_chain.resume_pending(runner, *, inputs_root, untracked_dir) -> int` : pour chaque run OD terminé
dont `chain.status == "pending"`, appelle `after_run` ; rend le nombre traité. Appelé à la fin de `sweep_interrupted`.

- [ ] **Step 1:** `test_pending_chains_of_finished_ods_resume_at_startup`, `test_an_od_interrupted_by_a_restart_skips_its_chain`.
- [ ] **Step 2:** → FAIL. **Step 3:** implémenter. **Step 4:** → PASS, suite unitaire verte.
- [ ] **Step 5:** commit `feat(od): enchaînements en attente repris au démarrage` ; section « Enchaînement OD →
  catégorisation » (lot back) dans `prompt_ihm_lignes`, liste des fichiers mise à jour.

### Task 4: case et sources dans le tiroir de lancement (front)

**Files:**
- Modify: `hermes_front/src/app/features/controls/control-detail/launch-drawer/launch-drawer.{ts,html,scss,spec.ts}`
- Modify: `hermes_front/src/app/core/models.ts` (`ExecuteRequest.chain?`)
- Modify: `hermes_front/src/app/core/mock/mock-*.ts` (route de lancement : accepte et renvoie `chain`)
- Modify: `hermes_front/public/i18n/{fr,en}/controls.json` (`CONTROLS.LAUNCH.CHAIN.*`)

**Interfaces:**
- Produces: `chainSourceNames(categorization: ControlSummary): string[]` (pure, exportée de `source-matching.ts`) :
  sources déclarées sauf `synthese_od` et `mapping_categorization` ; `requestBody()` ajoute
  `chain: {control_id, version, sources, source_options}` quand la case est cochée.
- Textes : `CHAIN.TOGGLE` « Lancer la catégorisation à la suite », `CHAIN.VERSION` « Version {{v}} · règles de
  l'application », `CHAIN.HINT` « La synthèse OD de ce run sera utilisée telle quelle. ».

- [ ] **Step 1:** specs `chainSourceNames` (exclut synthèse et mapping) et corps de requête avec/sans case.
- [ ] **Step 2:** `npx ng test --watch=false` → FAIL. **Step 3:** implémenter (case visible seulement pour l'OD ;
  dépôts des sources de la chaîne avec les mêmes contrôles que les autres ; lancement bloqué tant qu'une source requise
  de la chaîne manque). **Step 4:** `ngc --noEmit` et `ng test` verts.
- [ ] **Step 5:** commit `feat(od): case « Lancer la catégorisation à la suite »`.

### Task 5: provenance sur les pages d'exécution (front)

**Files:** Modify `features/executions/execution-detail/execution-detail.{ts,html,scss}`, create
`execution-detail/chain-link.ts` (+ spec), mock exécutions, i18n `EXECUTIONS.DETAIL.CHAIN.*` (fr/en).

**Interfaces:** `chainLink(metrics: Json | null | undefined): {kind: 'launched' | 'refused' | 'skipped' | 'pending' |
'from_od', runId: string | null, error: string | null} | null` (pure).

- [ ] **Step 1:** spec `chainLink` pour chaque statut et pour `chained_from`.
- [ ] **Step 2:** → FAIL. **Step 3:** bandeau : « Catégorisation lancée à la suite : run X » (lien),
  « Catégorisation non lancée : motif », « Synthèse issue de l'enrichissement OD run Y » (lien).
  **Step 4:** `ngc`, `ng test` verts ; capture Playwright en démo.
- [ ] **Step 5:** commit `feat(od): lien entre l'OD et sa catégorisation sur les pages d'exécution` ; section front
  dans `prompt_ihm_lignes`.
