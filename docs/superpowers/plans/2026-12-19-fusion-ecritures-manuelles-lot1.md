# Fusion « Écritures manuelles », lot 1 : un run en deux phases — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** un seul run `manual_entries_categorization` qui enrichit (pipeline OD), s'arrête au statut `halted` si
l'enrichissement a des KO de cohérence, sinon catégorise sur les octets exacts de `synthese_od.csv` ; un run arrêté
peut être repris.

**Architecture:** un module nouveau `orchestrator/fused_run.py` porte la logique (répartition des sources, phase 1,
porte, capture différée, vue de phase). `runner.submit` et `runner._run_body` l'appellent en quelques lignes ; la
phase 2 est le corps d'exécution actuel, inchangé. Les données de phase vivent dans `transform_metrics.fusion` et
`transform_metrics.enrichment`. La phase 1 écrit dans `runs/od_data_generation/<run_id>/`, la phase 2 dans
`runs/manual_entries_categorization/<run_id>/`.

**Tech Stack:** FastAPI, SQLite (`repository`), LangGraph (graphe 4 nœuds existant), pytest ; Angular 21 signals, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-18-fusion-ecritures-manuelles-design.md`

## Global Constraints

- Contrôle fusionné : `manual_entries_categorization`. Enrichissement : `od_data_generation` (le nom du fichier
  `synthese_od.csv` et son écriture y sont liés dans `nodes._write_od_outputs`).
- Source fournie par l'enrichissement : `synthese_od`, lue en `mode="csv"`, `separator=";"`, `encoding="utf-8-sig"`.
  Octets identiques entre le fichier de la phase 1 et l'entrée archivée (même SHA-256).
- Statut nouveau : `halted`. Règle par défaut partout : ni `succeeded` ni `failed`.
- Porte : arrêt si `status_counts["ko"] > 0` en phase 1. Les statuts `pending` ne bloquent pas.
- Aucune migration, aucun fichier protégé (`hermes_back/AGENTS.md`, règle 7). API rétro-compatible.
- Catégorisation seule (source `synthese_od` fournie au lancement) : comportement actuel inchangé.
- Tests d'abord, montrés en échec. Back : `pytest tests/unit -p no:cacheprovider -q`, `ruff --select E4,E7,E9,F,ASYNC`,
  mypy sans nouvelle erreur. Front : `./node_modules/.bin/ngc -p tsconfig.app.json --noEmit`, `npx ng test --watch=false`.
- i18n fr / en : jeux de clés identiques. Commits en français, pied habituel.

## Review Focus

1. Suppression d'un run fusionné : les deux répertoires de phase et les copies figées disparaissent. Test : Task 8.
2. Le champion de l'enrichissement ou du contrôle change entre l'arrêt et la reprise : la reprise utilise les
   versions figées au lancement. Test : Task 6.
3. Définition d'enrichissement absente ou invalide : refus 422 au lancement, pas un run en échec. Test : Task 1 et 7.
4. Relance d'un run fusionné (arrêté ou terminé) : un nouveau run fusionné, pas une catégorisation sur la synthèse
   archivée. Test : Task 8.
5. Run `halted` dans le planning et le tableau de bord : ni « fait » ni « en échec ». Test : Task 2.

---

### Task 1 : bloc `enrichment` et plan de lancement (back, pur)

**Files:**
- Modify: `hermes_back/app/main_pipeline_control/models/control_params.py`
- Create: `hermes_back/app/main_pipeline_control/orchestrator/fused_run.py`
- Test: `hermes_back/tests/unit/test_fused_run_plan.py`

**Interfaces — Produces:**
- `class EnrichmentRef(Base)`: `control_id: str`, `version: str | None = None` ; `ControlParams.enrichment: EnrichmentRef | None = None`.
- `fused_run.SYNTHESIS_SOURCE = "synthese_od"`, `SYNTHESIS_FILE = "synthese_od.csv"`,
  `SYNTHESIS_READ = {"mode": "csv", "separator": ";", "encoding": "utf-8-sig", "resolution": None, "cell_range": None}`,
  `PHASE_ENRICHMENT = "enrichment"`, `PHASE_CATEGORIZATION = "categorization"`.
- `class FusedRunError(ValueError)`.
- `is_fused(params: ControlParams, sources: Mapping[str, str]) -> bool` : bloc présent et `synthese_od` non fournie.
- `@dataclass(frozen=True) class FusedPlan`: `params`, `enrichment: ControlParams` (version résolue),
  `enrichment_path: Path`, `enrichment_sources: dict[str, str]`, `own_sources: dict[str, str]`.
- `plan(controls_root: Path, params: ControlParams, sources: dict[str, str], *, enrichment_version: str | None = None) -> FusedPlan`
  — version figée sinon champion ; noms de sources disjoints ; `check_sources` par phase (la phase 2 avec
  `synthese_od` en place) ; `validate_static` des deux ; lève `FusedRunError`.
- `launch_sources(controls_root: Path, params: ControlParams) -> dict[str, SourceParams]` : sources de
  l'enrichissement puis sources propres sans `synthese_od`, dans l'ordre des documents.

- [ ] **Step 1 : tests en échec** — définitions factices (enrichissement : `entries_od` requis ; contrôle :
  `synthese_od`, `synthese_od_q1` facultative, bloc `enrichment`) :
  `test_a_control_without_enrichment_is_not_fused`, `test_a_supplied_synthesis_is_a_plain_categorization`,
  `test_sources_are_split_between_the_two_phases` (`plan.enrichment_sources == {"entries_od": …}`,
  `plan.own_sources == {"synthese_od_q1": …}`), `test_the_champion_enrichment_version_is_pinned`,
  `test_a_missing_enrichment_definition_is_refused`, `test_a_missing_required_enrichment_source_is_refused`,
  `test_an_unknown_source_is_refused`, `test_overlapping_source_names_are_refused`,
  `test_launch_sources_merge_both_definitions_without_the_synthesis`.
- [ ] **Step 2 :** `pytest tests/unit/test_fused_run_plan.py -p no:cacheprovider -q` → FAIL (module absent).
- [ ] **Step 3 :** implémenter. **Step 4 :** PASS + ruff + mypy.
- [ ] **Step 5 :** commit `feat(fusion): bloc enrichment et plan de lancement fusionné`.

### Task 2 : statut `halted` (back)

**Files:**
- Modify: `hermes_back/app/core/repository.py`
- Test: `hermes_back/tests/unit/test_halted_status.py`

**Interfaces — Produces:**
- `STATUS_HALTED = "halted"` ; `TERMINAL_STATUSES = (succeeded, failed, halted)`.
- `set_run_metrics(path, run_id, patch: dict[str, Any]) -> None` : `json_patch` sur `transform_metrics`.
- `mark_halted(path, run_id, *, duration_s: float, node_durations: dict[str, float] | None = None) -> None` :
  `running → halted`, pose `ended_at` et `duration_s`.
- `reserve_continue(path, run_id) -> dict[str, Any] | None` : `halted → queued` dans une transaction
  `BEGIN IMMEDIATE`, efface `ended_at` ; rend la ligne, `None` si le run n'est pas `halted`.

- [ ] **Step 1 : tests en échec** — `test_a_running_run_can_be_halted`, `test_reserve_continue_succeeds_once`
  (ligne puis `None`), `test_the_startup_sweep_leaves_a_halted_run` (`sweep_interrupted` → 0),
  `test_a_halted_run_can_be_deleted_and_rerun_from` (`delete_execution` accepte ; la réservation d'une relance
  accepte un parent `halted`), `test_a_halted_run_is_neither_done_nor_failed_for_planning_and_dashboard`
  (`occurrence_service` : l'occurrence reste hors « done » / « failed » ; `dashboard.status` : ni réussite ni échec).
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter ; passer en revue chaque usage de `STATUS_*`, `"succeeded"`,
  `"failed"` dans `app/` (hors statuts de jobs et d'envois) et corriger ceux qui supposent deux états terminaux.
  Ne pas toucher `app/config_control.py` (protégé).
- [ ] **Step 4 :** PASS, suite unitaire verte. **Step 5 :** commit `feat(fusion): statut d'exécution halted`.

### Task 3 : étapes préfixées (back)

**Files:**
- Modify: `hermes_back/app/core/progress.py`, `hermes_back/app/main_pipeline_control/orchestrator/fused_run.py`
- Test: `hermes_back/tests/unit/test_fused_run_steps.py`

**Interfaces — Produces:**
- `ProgressReporter.scope(prefix: str | None) -> None` (et `_NullReporter.scope`) : préfixe appliqué à toutes les
  clés d'étape de `plan`, `start`, `set_total`, `advance`, `finish`, `fail` (`"enrichment"` + `"data_ingestion"` →
  `"enrichment/data_ingestion"`). `None` : sans préfixe.
- `fused_run.STEPS: tuple[tuple[str, str], ...]` : les dix clés et libellés du design (§7.5).

- [ ] **Step 1 : tests en échec** — `test_scoped_steps_are_children_of_their_phase` (clé `enrichment/process_control`,
  `parent_key == "enrichment"`), `test_sub_steps_keep_their_hierarchy`
  (`categorization/data_transformation/pass1` → parent `categorization/data_transformation`),
  `test_without_scope_keys_are_unchanged`, `test_the_fused_plan_declares_the_ten_steps_in_order`.
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS. **Step 5 :** commit
  `feat(fusion): étapes de run préfixées par phase`.

### Task 4 : lancement fusionné, phase 1 et porte (back)

**Files:**
- Modify: `hermes_back/app/main_pipeline_control/orchestrator/runner.py`, `…/orchestrator/fused_run.py`
- Test: `hermes_back/tests/unit/test_fused_run_enrichment.py`

**Interfaces:**
- Consumes: Task 1 (`is_fused`, `plan`), Task 2 (`set_run_metrics`, `mark_halted`), Task 3 (`scope`, `STEPS`).
- Produces:
  - `fused_run.freeze_own_sources(plan: FusedPlan, confined: dict[str, str], run_dir: Path) -> dict[str, dict[str, str]]`
    → `{name: {"path", "original_reference", "sha256"}}`, copies sous `run_dir / "frozen_inputs" / name /`.
  - `transform_metrics.fusion = {"enrichment_control_id", "enrichment_version", "phase", "frozen_sources"}`
    (`phase` : `"enrichment"` puis `"categorization"`).
  - `fused_run.enrichment_result(final: ControlState, enrichment: ControlParams, run_dir: Path) -> dict[str, Any]`
    → `{control_id, control_version, status_counts, n_rows, rules, processed_path, source_shas, synthesis_sha256, duration_s}`,
    écrit dans `transform_metrics.enrichment`. Lève `FusedRunError` si `synthese_od.csv` manque.
  - `fused_run.blocked(result: dict[str, Any]) -> bool`.
  - `runner.submit` : pour un lancement fusionné, `plan` remplace `check_sources` / `validate_static`, aucune
    capture, `sources` de la ligne = toutes les sources confinées, `fusion` écrit avant l'envoi au pool.
  - `runner._run_body` : avant `_worker_manifest`, si `fusion.phase == "enrichment"` et pas de résultat
    d'enrichissement : phase 1 (graphe existant avec la définition d'enrichissement, même `run_id`, rapporteur
    `scope("enrichment")`, `mark_running`, plan `STEPS`), puis porte : `mark_halted` + événement d'historique
    `halted` et retour, ou poursuite (Task 5).

- [ ] **Step 1 : tests en échec** — `ExecutionRunner` réel en isolation `thread`, transformation de test enregistrée
  qui rend `(synthèse, {"artifacts": {"full_data": …, "synthese_od": …}})`, enrichissement nommé
  `od_data_generation` avec une règle `ko` : `test_a_fused_launch_creates_one_execution_without_manifest`,
  `test_own_sources_are_frozen_at_launch` (Q-1 remplacé après le lancement : la copie figée garde l'empreinte
  d'origine), `test_coherence_ko_halts_the_run` (`status == "halted"`, `enrichment.status_counts["ko"] > 0`,
  `runs/od_data_generation/<run>/synthese_od.csv` présent, aucune étape `categorization/*` démarrée, pas de
  manifeste), `test_an_enrichment_error_fails_the_run`, `test_pending_rules_do_not_halt`,
  `test_a_fused_run_interrupted_by_a_restart_is_failed` (ligne `running` en phase 1 : `sweep_interrupted` → `failed`).
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS, suite verte.
- [ ] **Step 5 :** commit `feat(fusion): phase d'enrichissement et arrêt sur KO de cohérence`.

### Task 5 : capture différée et phase 2 (back)

**Files:** Modify `runner.py`, `fused_run.py` ; Test `tests/unit/test_fused_run_categorization.py`.

**Interfaces:**
- Consumes: Task 4 (`fusion`, `enrichment`, `frozen_sources`).
- Produces:
  - `fused_run.capture_categorization(db_path: Path, params: ControlParams, definition_path: Path, execution: dict[str, Any], *, untracked_dir: Path, control_date: str | None) -> tuple[ControlParams, dict[str, str]]`
    — vérifie l'empreinte de `synthese_od.csv` contre `enrichment.synthesis_sha256` et celles des copies figées ;
    appelle `capture_execution_inputs` avec la synthèse en `SYNTHESIS_READ` et `original_references` ; enregistre le
    manifeste (`set_execution_manifest`) ; passe `fusion.phase` à `"categorization"` ; rend les paramètres et
    sources capturés.
  - `runner._run_body` : après une phase 1 sans blocage (ou une reprise), capture différée, rapporteur
    `scope("categorization")`, puis le corps actuel sans autre changement.
  - Isolation `process` : la capacité d'audit est prise dans le parent au lancement d'un run fusionné quand l'audit
    de la catégorisation serait actif (même décision que la capture), et rendue par `_release_process_slot`.

- [ ] **Step 1 : tests en échec** — `test_a_clean_fused_run_goes_to_the_end` (`status == "succeeded"`, compteurs de
  la catégorisation sur la ligne, `enrichment` conservé), `test_the_archived_synthesis_has_the_bytes_of_phase_one`
  (`manifest["inputs"]["synthese_od"]["sha256"] == sha256_file(runs/od…/synthese_od.csv)`, `separator == ";"`,
  `encoding == "utf-8-sig"`), `test_the_frozen_q1_is_the_one_archived`,
  `test_a_synthesis_changed_before_capture_fails_the_run`, `test_steps_of_both_phases_are_done`,
  `test_a_plain_categorization_is_unchanged` (synthèse fournie : manifeste au lancement, aucune clé `fusion`),
  `test_process_isolation_takes_the_audit_slot_at_launch`,
  `test_one_worker_call_runs_both_phases` (`_run_in_subprocess` appelé directement : le run finit `succeeded`).
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS, suite verte.
- [ ] **Step 5 :** commit `feat(fusion): catégorisation dans le même run sur la synthèse archivée`.

### Task 6 : reprise d'un run arrêté (back)

**Files:** Modify `runner.py`, `fused_run.py`, `hermes_back/app/api/executions.py` ; Test `tests/unit/test_fused_run_continue.py`.

**Interfaces — Produces:**
- `ExecutionRunner.resume(run_id: str, *, author_id: str | None, launched_by: str | None) -> SubmittedExecution`
  — `reserve_continue` ; versions relues depuis la ligne (`control_version`, `fusion.enrichment_version`) ; écrit
  `fusion.accepted = {"by", "by_name", "at", "ko"}` ; événement d'historique `enrichment_gaps_accepted` ; envoi au
  pool. Lève `FusedRunError` si le run n'est pas `halted` ou si la synthèse a changé (le run reste `halted`).
- `POST /api/executions/{run_id}/continue` → 202 `ExecutionAccepted` ; 404 run inconnu ; 409 sinon.

- [ ] **Step 1 : tests en échec** — `test_a_halted_run_continues_to_the_end` (même `run_id`, `status == "succeeded"`,
  `fusion.accepted.ko > 0`, événement `enrichment_gaps_accepted`), `test_continue_works_once` (second appel : 409),
  `test_continue_is_refused_when_the_synthesis_changed` (409, statut toujours `halted`),
  `test_continue_uses_the_versions_pinned_at_launch` (nouveau champion des deux contrôles entre l'arrêt et la
  reprise), `test_continue_on_a_run_that_is_not_halted_is_refused`.
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS, suite verte.
- [ ] **Step 5 :** commit `feat(fusion): reprise d'un run arrêté à l'enrichissement`.

### Task 7 : API de lancement (back)

**Files:** Modify `hermes_back/app/api/controls.py` ; Test `tests/unit/test_fused_launch_api.py`.

**Interfaces — Produces:**
- Résumé du contrôle (`GET /api/controls`, `GET /api/controls/{id}`) : `source_names`, `optional_source_names`,
  `source_modes`, `source_sheets` rendent `fused_run.launch_sources` pour un contrôle avec `enrichment`.
- `validate-source`, `preview-source`, `resolve-ranges` : pour une source déclarée par l'enrichissement, même
  traitement que si la route était appelée sur le contrôle d'enrichissement (version figée champion).
- `dry-run` : porte sur l'enrichissement, avec ses seules sources.
- `start_execution` : `FusedRunError` → 422 avec le motif.
- Enregistrement d'une version portant `enrichment` (`_save`) : la définition d'enrichissement doit être lisible et
  les noms de sources disjoints, 422 sinon.

- [ ] **Step 1 : tests en échec** — `test_the_summary_lists_the_merged_sources`,
  `test_saving_a_version_with_overlapping_source_names_is_refused`,
  `test_an_enrichment_source_is_validated_with_its_own_definition`,
  `test_a_fused_launch_with_an_invalid_enrichment_definition_is_a_422_and_creates_no_run`,
  `test_a_fused_launch_with_a_missing_source_is_a_422`.
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS. **Step 5 :** commit
  `feat(fusion): lancement fusionné depuis l'API des contrôles`.

### Task 8 : lecture d'un run par phase (back)

**Files:** Modify `hermes_back/app/api/executions.py`, `hermes_back/app/api/reruns.py`, `fused_run.py` ;
Test `tests/unit/test_fused_run_reading.py`.

**Interfaces — Produces:**
- `fused_run.phase_view(found: dict[str, Any], phase: str | None) -> dict[str, Any]` : pour un run fusionné et la
  phase `enrichment`, la ligne avec `control_id`, `control_version`, `status_counts`, `processed_path`, règles et
  compteurs de l'enrichissement. Phase par défaut : `categorization` si `fusion.phase == "categorization"`, sinon
  `enrichment`. Run non fusionné : ligne inchangée ; `phase` inconnue ou sans objet → 404.
- `_run_context(ctx, run_id, scope, phase=None)` applique la vue ; paramètre de requête `phase` sur
  `rows-explorer`, `rows-explorer/values`, `rows-explorer/export`, `rules-summary`, `artifacts`, `artifacts/{name}`.
  `rows-explorer/judge` en phase `enrichment` → 409.
- `/sources` : les fichiers fournis par l'utilisateur (sources d'enrichissement vérifiées contre
  `enrichment.source_shas`, sources propres servies depuis leur copie) ; la synthèse n'y figure pas.
- Suppression : `runs/od_data_generation/<run_id>/` est supprimé avec le run.
- Relance (`rerun-context`, `rerun`) d'un run fusionné : les sources proposées sont celles du lancement ; le
  nouveau run est fusionné.

- [ ] **Step 1 : tests en échec** — `test_the_detail_exposes_fusion_and_enrichment` (`GET /api/executions/{run_id}` :
  `transform_metrics.fusion.phase`, `transform_metrics.enrichment.status_counts`, `is_terminal` vrai pour `halted`),
  `test_a_halted_run_reads_its_enrichment_rows_and_rules_by_default`,
  `test_a_finished_run_reads_categorization_by_default_and_enrichment_on_request`,
  `test_enrichment_rows_cannot_be_judged`, `test_sources_list_the_files_the_user_provided`,
  `test_deleting_a_fused_run_removes_both_phase_directories`, `test_rerunning_a_fused_run_starts_a_fused_run`.
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** PASS, suite verte.
- [ ] **Step 5 :** commit `feat(fusion): lecture d'un run par phase` ; section « Fusion, lot 1 (back) » dans
  `prompt_ihm_lignes` (fichiers, points d'accroche, à reporter dans MON back).

### Task 9 : statut « Arrêtée » et logique pure (front)

**Files:**
- Create: `hermes_front/src/app/features/executions/execution-detail/fused-run.ts` (+ `.spec.ts`)
- Modify: `hermes_front/src/app/core/models.ts`, `…/shared/status-badge.component.ts`,
  `…/features/executions/executions-list/executions-list.ts` (+ `.html`), `public/i18n/{fr,en}/*.json`

**Interfaces — Produces:**
- `ExecutionStatus` inclut `'halted'` ; libellé `STATUS.halted` : « Arrêtée » / « Halted ».
- `fusedRun(exec: ExecutionDetail | null | undefined): FusedRunView | null` avec
  `FusedRunView = {phase: 'enrichment' | 'categorization'; halted: boolean; koByStatus: Record<string, number>; accepted: {byName: string | null; at: string | null; ko: number} | null}`.
- `groupSteps(steps: StepProgress[]): {key: string; label: string; status: string; children: StepView[]}[]` : un
  groupe par étape racine, enfants dans l'ordre ; statut du groupe : `failed` > `running` > `done` > `pending`.
- Liste des exécutions : filtre et pastille « Arrêtée » ; `halted` est terminal pour l'actualisation.

- [ ] **Step 1 : specs en échec** — `fusedRun` (run non fusionné → `null` ; arrêté ; repris avec `accepted`),
  `groupSteps` (deux groupes, sous-étapes de `categorization/data_transformation` rattachées, statuts de groupe),
  liste (un run `halted` n'est plus rafraîchi).
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** `ngc` et `ng test` verts.
- [ ] **Step 5 :** commit `feat(fusion): statut « Arrêtée » et lecture d'un run fusionné`.

### Task 10 : page d'exécution (front)

**Files:** Modify `…/execution-detail/execution-detail.{ts,html,scss}` ; Create `…/execution-detail/fused-run-api.ts`
(+ spec) et `…/execution-detail/halt-card.ts`.

**Interfaces:**
- Consumes: Task 9 (`fusedRun`, `groupSteps`) ; back Task 6 (`POST …/continue`) et Task 8 (`phase`).
- Produces: `FusedRunApi.continue(runId: string): Observable<ExecutionAccepted>` ; `continueError(e): string`
  (message du 409 sinon clé i18n).

Comportement :
- pipeline en deux groupes (`groupSteps`) à la place de `hermes-node-timeline` quand `fusedRun()` n'est pas `null`,
  visible aussi une fois le run terminé ;
- run `halted` : carte d'arrêt (titre, compteurs par règle depuis `rules-summary`, « Relancer avec d'autres
  sources » = relance existante, « Continuer quand même » avec confirmation), puis synthèse des règles, tableau des
  lignes en lecture seule, sources et artefacts de la phase d'enrichissement ;
- run repris : rappel « N KO de cohérence acceptés par … le … ».

- [ ] **Step 1 : specs en échec** — `continueError` ; carte d'arrêt (boutons désactivés pendant l'appel).
- [ ] **Step 2 :** FAIL. **Step 3 :** implémenter. **Step 4 :** `ngc`, `ng test` verts.
- [ ] **Step 5 :** commit `feat(fusion): page d'un run fusionné, arrêt et reprise`.

### Task 11 : démo, libellés, report (front et config)

**Files:** Modify `hermes_front/src/app/core/mock/{fixtures,mock-controls,mock-executions}.ts`,
`public/i18n/{fr,en}/executions.json`, `prompt_ihm_lignes`.

- [ ] **Step 1 :** démo : contrôle `manual_entries_categorization` au résumé fusionné ; un run arrêté (étapes des
  deux groupes, règles de cohérence en KO) ; route `continue` qui le termine ; un run fusionné terminé.
- [ ] **Step 2 :** `ngc`, `ng test` verts ; captures Playwright en démo de la page arrêtée, de la reprise et du
  tiroir de lancement, regardées une à une.
- [ ] **Step 3 :** `prompt_ihm_lignes` : section « Fusion, lot 1 (front) », liste des fichiers, et proposition du
  premier jeu de règles de cohérence (bloc `process_control.rules` de l'enrichissement) et du bloc `enrichment` à
  ajouter au contrôle, à valider avec le PO.
- [ ] **Step 4 :** commit `feat(fusion): démo et libellés du run fusionné`.

## Prérequis hors plan

La définition `od_data_generation` n'est pas dans le dépôt et a disparu du poste de Vanel. Le run fusionné en a
besoin : elle doit être retrouvée ou reconstituée avant un essai réel. Les tests du plan utilisent des définitions
factices.
