# Rapport de reconstitution du back

- Fichiers attendus : 219
- Retrouvés à l'identique (même nb de lignes) : 137
- Retrouvés avec un écart de lignes : 2
- `__init__`/fichiers vides recréés : 7
- Manquants : 73

## Fichiers manquants

- `app/api/schemas.py` (1359 lignes)
- `app/api/session.py` (242 lignes)
- `app/api/sources.py` (56 lignes)
- `app/api/templates.py` (68 lignes)
- `app/api/workbooks.py` (151 lignes)
- `app/core/__init__.py` (1 lignes)
- `app/domain/scheduling/__init__.py` (13 lignes)
- `app/main_pipeline_control/graph/README.md` (40 lignes)
- `app/main_pipeline_control/models/README.md` (33 lignes)
- `app/main_pipeline_control/models/__init__.py` (25 lignes)
- `app/main_pipeline_control/step1_data_ingestion/prompts/resolve_range/v001/system.txt` (37 lignes)
- `app/main_pipeline_control/step1_data_ingestion/prompts/resolve_range/v001/user.txt` (10 lignes)
- `app/main_pipeline_control/step1_data_ingestion/column_aliases.py` (324 lignes)
- `app/main_pipeline_control/step1_data_ingestion/easymorph.py` (227 lignes)
- `app/main_pipeline_control/step1_data_ingestion/excel.py` (293 lignes)
- `app/main_pipeline_control/step1_data_ingestion/observation.py` (77 lignes)
- `app/main_pipeline_control/step1_data_ingestion/README.md` (47 lignes)
- `app/main_pipeline_control/step1_data_ingestion/__init__.py` (17 lignes)
- `app/main_pipeline_control/step2_data_transformation/transform/PLAN_ALIGNEMENT_OD_EASYMORPH.md` (290 lignes)
- `app/main_pipeline_control/step2_data_transformation/transform/README.md` (33 lignes)
- `app/main_pipeline_control/step2_data_transformation/transform/registry.py` (166 lignes)
- `app/main_pipeline_control/step2_data_transformation/transform/revenue.py` (56 lignes)
- `app/main_pipeline_control/step2_data_transformation/transform/rule_activity.py` (227 lignes)
- `app/prompts/categorize_arbitration/v001/system.txt` (43 lignes)
- `app/prompts/categorize_arbitration/v001/user.txt` (3 lignes)
- `app/prompts/categorize_arbitration/v002/system.txt` (139 lignes)
- `app/prompts/categorize_arbitration/v002/user.txt` (3 lignes)
- `app/prompts/categorize_arbitration/v003/system.txt` (138 lignes)
- `app/prompts/categorize_arbitration/v003/user.txt` (3 lignes)
- `app/prompts/categorize_submacro_completion/v001/system.txt` (123 lignes)
- `app/prompts/categorize_submacro_completion/v001/user.txt` (4 lignes)
- `app/prompts/categorize_submacro_completion/v002/system.txt` (123 lignes)
- `app/prompts/categorize_submacro_completion/v002/user.txt` (4 lignes)
- `app/prompts/error_reformulation/v001/system.txt` (13 lignes)
- `app/prompts/error_reformulation/v001/user.txt` (4 lignes)
- `app/prompts/mapping_assistance/system.txt` (14 lignes)
- `app/prompts/suggest_rules/v001/system.txt` (70 lignes)
- `app/services/ai/chat_source_resolver.py` (311 lignes)
- `app/services/ai/chat_tool_service.py` (424 lignes)
- `app/services/ai/mapping_assistance.py` (112 lignes)
- `app/services/ai/rule_suggestion_service.py` (78 lignes)
- `app/services/auth/session_service.py` (129 lignes)
- `app/services/auth/setup.py` (7 lignes)
- `app/services/auth/token_cipher.py` (46 lignes)
- `app/services/auth/__init__.py` (1 lignes)
- `app/services/legacy/mock_sources.py` (270 lignes)
- `app/services/readers/excel_reader.py` (165 lignes)
- `app/services/readers/pdf_reader.py` (34 lignes)
- `app/services/readers/sqlite_reader.py` (245 lignes)
- `app/services/readers/__init__.py` (3 lignes)
- `app/services/stores/assistant_operation_store.py` (353 lignes)
- `app/services/stores/assistant_turn_store.py` (243 lignes)
- `app/services/stores/chat_history_store.py` (387 lignes)
- `app/services/stores/database_store.py` (72 lignes)
- `app/services/stores/dataset_descriptors.py` (245 lignes)
- `app/services/stores/sql_query_store.py` (91 lignes)
- `app/services/stores/workbook_store.py` (78 lignes)
- `app/services/stores/__init__.py` (1 lignes)
- `app/services/audit_arrow.py` (295 lignes)
- `app/services/audit_chat_queries.py` (612 lignes)
- `app/services/audit_ingestion.py` (135 lignes)
- `app/services/audit_runtime.py` (301 lignes)
- `app/services/audit_settings.py` (221 lignes)
- `app/services/audit_store.py` (337 lignes)
- `app/services/draft_crypto_service.py` (72 lignes)
- `app/services/execution_manifest.py` (613 lignes)
- `app/services/history_store.py` (135 lignes)
- `app/services/mapping_correction.py` (171 lignes)
- `app/services/occurrence_service.py` (659 lignes)
- `app/services/rule_suggestion_service.py` (7 lignes)
- `app/services/sqlite_reader.py` (31 lignes)
- `app/services/sql_gen_service.py` (5 lignes)
- `app/services/__init__.py` (22 lignes)

## Fichiers avec écart

| Fichier | Attendu | Trouvé | Source |
|---|---|---|---|
| `main_pipeline_control/step4_action/postprocess/diagrams.py` | 97 | 94 | code_extrait2.zip:code/step4_action/postprocess/diagrams.py |
| `services/ai/audit_chat_service.py` | 659 | 661 | audit_chat_service.py |

## Morceaux téléchargés non utilisés

- INVENTAIRE_app.txt (219 lignes)
- config.py (575 lignes)
- config_control.py (74 lignes)
- config_pricing.py (78 lignes)
- hermes_back_api.zip:app/api/logs.py (147 lignes)
- hermes_back_api3.zip:app/api/logs.py (147 lignes)
- hermes_back_api_extrait.zip:app/api/reruns.py (631 lignes)
- hermes_back_api_extrait.zip:app/api/inputs.py (746 lignes)
- hermes_back_api_extrait4.zip:app/api/reruns.py (631 lignes)
- hermes_back_api_extrait4.zip:app/api/inputs.py (746 lignes)
- hermes_back_api_extrait5.zip:app/api/reruns.py (631 lignes)
- hermes_back_api_extrait5.zip:app/api/inputs.py (746 lignes)
- hermes_back_code_extrait6.zip:app/api/assistant_EXTRAIT_lignes_287-298.py (14 lignes)
- hermes_back_core.zip:app/core/database.py (250 lignes)
- hermes_core.zip:hermes_code/app/core/control_store.py (236 lignes)
- hermes_core_extrait.zip:scope.py (148 lignes)
- hermes_core_extrait.zip:utils_io.py (167 lignes)
- main.py (259 lignes)
- requirements-dev.txt (23 lignes)
- requirements.txt (70 lignes)
- scope.py (148 lignes)
- utils_io.py (167 lignes)

## Détail

| Fichier | Attendu | Trouvé | Statut | Source |
|---|---|---|---|---|
| `api/ai_sql.py` | 973 | 973 | OK | ai_sql.py |
| `api/app.py` | 360 | 360 | OK | app.py |
| `api/assistant.py` | 298 | 298 | OK | assistant.py |
| `api/auth.py` | 285 | 285 | OK | auth.py |
| `api/closing.py` | 68 | 68 | OK | closing.py |
| `api/controls.py` | 1968 | 1968 | OK | controls.py |
| `api/dashboard.py` | 416 | 416 | OK | code_extrait4.zip:dashboard.py |
| `api/databases.py` | 145 | 145 | OK | code_extrait4.zip:databases.py |
| `api/datasets.py` | 87 | 87 | OK | code_extrait4.zip:datasets.py |
| `api/deps.py` | 58 | 58 | OK | code_extrait4.zip:deps.py |
| `api/dispositions.py` | 197 | 197 | OK | code_extrait4.zip:dispositions.py |
| `api/evidence.py` | 290 | 290 | OK | code_extrait4.zip:evidence.py |
| `api/executions.py` | 1980 | 1980 | OK | executions.py |
| `api/inputs.py` | 748 | 748 | OK | hermes_back_api3.zip:app/api/inputs.py |
| `api/logs.py` | 147 | 147 | OK | hermes_back_api_extrait5.zip:app/api/logs.py |
| `api/mapping_assistance.py` | 292 | 292 | OK | hermes_back_api_extrait5.zip:app/api/mapping_assistance.py |
| `api/occurrences.py` | 100 | 100 | OK | hermes_back_api_extrait5.zip:app/api/occurrences.py |
| `api/reruns.py` | 628 | 628 | OK | hermes_back_api3.zip:app/api/reruns.py |
| `api/schedules.py` | 46 | 46 | OK | hermes_back_api_extrait5.zip:app/api/schedules.py |
| `api/schemas.py` | 1359 | - | MANQUANT | - |
| `api/session.py` | 242 | - | MANQUANT | - |
| `api/sources.py` | 56 | - | MANQUANT | - |
| `api/templates.py` | 68 | - | MANQUANT | - |
| `api/workbooks.py` | 151 | - | MANQUANT | - |
| `api/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `core/migrations/auth_sessions.py` | 3 | 3 | OK | hermes_back_extrait7.zip:app/core/migrations/auth_sessions.py |
| `core/migrations/runner.py` | 714 | 714 | OK | hermes_back_extrait7.zip:app/core/migrations/runner.py |
| `core/migrations/__init__.py` | 0 | 0 | OK | hermes_back_extrait7.zip:app/core/migrations/__init__.py |
| `core/budget.py` | 141 | 141 | OK | hermes_back_extrait7.zip:app/core/budget.py |
| `core/control_store.py` | 237 | 237 | OK | hermes_back_core.zip:app/core/control_store.py |
| `core/cost_tracking.py` | 77 | 77 | OK | hermes_back_core.zip:app/core/cost_tracking.py |
| `core/database.py` | 250 | 250 | OK | hermes_core.zip:hermes_code/app/core/database.py |
| `core/errors.py` | 29 | 29 | OK | hermes_back_core.zip:app/core/errors.py |
| `core/error_reformulator.py` | 87 | 87 | OK | hermes_back_core.zip:app/core/error_reformulator.py |
| `core/langchain_MyCompany.py` | 680 | 680 | OK | hermes_back_core.zip:app/core/langchain_MyCompany.py |
| `core/llm.py` | 20 | 20 | OK | hermes_back_core.zip:app/core/llm.py |
| `core/llm_cache.py` | 113 | 113 | OK | hermes_back_core.zip:app/core/llm_cache.py |
| `core/mem_debug.py` | 90 | 90 | OK | hermes_back_core.zip:app/core/mem_debug.py |
| `core/planning_progress.py` | 132 | 132 | OK | hermes_core.zip:hermes_code/app/core/planning_progress.py |
| `core/planning_service.py` | 161 | 161 | OK | hermes_core.zip:hermes_code/app/core/planning_service.py |
| `core/prompts.py` | 73 | 73 | OK | hermes_back_core.zip:app/core/prompts.py |
| `core/repository.py` | 974 | 974 | OK | hermes_core_extrait.zip:repository.py |
| `core/scope.py` | 148 | 148 | OK | hermes_core.zip:hermes_code/app/core/scope.py |
| `core/tracking.py` | 695 | 695 | OK | hermes_core_extrait.zip:tracking.py |
| `core/utils_hash.py` | 95 | 95 | OK | hermes_core_extrait.zip:utils_hash.py |
| `core/utils_io.py` | 167 | 167 | OK | hermes_core.zip:hermes_code/app/core/utils_io.py |
| `core/__init__.py` | 1 | - | MANQUANT | - |
| `dashboard/status.py` | 73 | 73 | OK | code_extrait_video.zip:app/dashboard/status.py |
| `domain/scheduling/periods.py` | 332 | 332 | OK | code_extrait_video.zip:app/domain/scheduling/periods.py |
| `domain/scheduling/schedules.py` | 94 | 94 | OK | code_extrait_video.zip:app/domain/scheduling/schedules.py |
| `domain/scheduling/__init__.py` | 13 | - | MANQUANT | - |
| `domain/audit_contracts.py` | 237 | 237 | OK | code_extrait_video.zip:app/domain/audit_contracts.py |
| `domain/audit_identity.py` | 213 | 213 | OK | code_extrait_video.zip:app/domain/audit_identity.py |
| `domain/audit_queries.py` | 54 | 54 | OK | code_extrait_video.zip:app/domain/audit_queries.py |
| `infrastructure/activity_decorator.py` | 173 | 173 | OK | code_extrait_video.zip:app/infrastructure/activity_decorator.py |
| `infrastructure/activity_logger.py` | 472 | 472 | OK | code_extrait_video.zip:app/infrastructure/activity_logger.py |
| `infrastructure/rule_engine.py` | 26 | 26 | OK | code_extrait_video.zip:app/infrastructure/rule_engine.py |
| `infrastructure/sun_exporter.py` | 129 | 129 | OK | code_extrait_video.zip:app/infrastructure/sun_exporter.py |
| `infrastructure/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `jobs/daily_occurrences.py` | 25 | 25 | OK | code_extrait_video.zip:app/jobs/daily_occurrences.py |
| `main_pipeline_control/graph/builder.py` | 195 | 195 | OK | hermes_code_extrait2.zip:graph/builder.py |
| `main_pipeline_control/graph/execute.py` | 381 | 381 | OK | hermes_code_extrait2.zip:graph/execute.py |
| `main_pipeline_control/graph/nodes.py` | 855 | 855 | OK | hermes_code_extrait2.zip:graph/nodes.py |
| `main_pipeline_control/graph/README.md` | 40 | - | MANQUANT | - |
| `main_pipeline_control/graph/state.py` | 47 | 47 | OK | hermes_code_extrait2.zip:graph/state.py |
| `main_pipeline_control/graph/__init__.py` | 6 | 6 | OK | hermes_code_extrait2.zip:graph/__init__.py |
| `main_pipeline_control/models/control_params.py` | 461 | 461 | OK | hermes_code_extrait2.zip:models/control_params.py |
| `main_pipeline_control/models/README.md` | 33 | - | MANQUANT | - |
| `main_pipeline_control/models/__init__.py` | 25 | - | MANQUANT | - |
| `main_pipeline_control/orchestrator/README.md` | 23 | 23 | OK | hermes_code_extrait2.zip:orchestrator/README.md |
| `main_pipeline_control/orchestrator/runner.py` | 860 | 860 | OK | runner.py |
| `main_pipeline_control/orchestrator/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `main_pipeline_control/step1_data_ingestion/prompts/resolve_range/v001/system.txt` | 37 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/prompts/resolve_range/v001/user.txt` | 10 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/column_aliases.py` | 324 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/easymorph.py` | 227 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/excel.py` | 293 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/observation.py` | 77 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/README.md` | 47 | - | MANQUANT | - |
| `main_pipeline_control/step1_data_ingestion/resolution.py` | 364 | 364 | OK | code_extrait3.zip:app/main_pipeline_control/step1_data_ingestion/resolution.py |
| `main_pipeline_control/step1_data_ingestion/sources.py` | 352 | 352 | OK | code_extrait3.zip:app/main_pipeline_control/step1_data_ingestion/sources.py |
| `main_pipeline_control/step1_data_ingestion/workbook_tools.py` | 146 | 146 | OK | code_extrait3.zip:app/main_pipeline_control/step1_data_ingestion/workbook_tools.py |
| `main_pipeline_control/step1_data_ingestion/__init__.py` | 17 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/categorization_mapping_compiler.py` | 351 | 351 | OK | code_extrait3.zip:app/main_pipeline_control/step2_data_transformation/transform/categorization_mapping_compiler.py |
| `main_pipeline_control/step2_data_transformation/transform/categorization_summary.py` | 266 | 266 | OK | code_extrait3.zip:app/main_pipeline_control/step2_data_transformation/transform/categorization_summary.py |
| `main_pipeline_control/step2_data_transformation/transform/easymorph_expression.py` | 512 | 512 | OK | code_extrait3.zip:app/main_pipeline_control/step2_data_transformation/transform/easymorph_expression.py |
| `main_pipeline_control/step2_data_transformation/transform/manual_entries_categorization.py` | 2543 | 2543 | OK | manual_entries_categorization.py |
| `main_pipeline_control/step2_data_transformation/transform/od_data_generation.py` | 810 | 810 | OK | od_data_generation.py |
| `main_pipeline_control/step2_data_transformation/transform/PLAN_ALIGNEMENT_OD_EASYMORPH.md` | 290 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/README.md` | 33 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/registry.py` | 166 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/revenue.py` | 56 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/rule_activity.py` | 227 | - | MANQUANT | - |
| `main_pipeline_control/step2_data_transformation/transform/section_setting.py` | 2285 | 2285 | OK | section_setting.py |
| `main_pipeline_control/step2_data_transformation/transform/sql_registry.py` | 112 | 112 | OK | code_extrait2.zip:code/step2_data_transformation/transform/sql_registry.py |
| `main_pipeline_control/step2_data_transformation/transform/__init__.py` | 14 | 14 | OK | code_extrait3.zip:app/main_pipeline_control/step2_data_transformation/transform/__init__.py |
| `main_pipeline_control/step2_data_transformation/engine.py` | 157 | 157 | OK | code_extrait2.zip:code/step2_data_transformation/engine.py |
| `main_pipeline_control/step2_data_transformation/README.md` | 18 | 18 | OK | code_extrait2.zip:code/step2_data_transformation/README.md |
| `main_pipeline_control/step2_data_transformation/__init__.py` | 5 | 5 | OK | code_extrait2.zip:code/step2_data_transformation/__init__.py |
| `main_pipeline_control/step3_process_control/dispositions.py` | 97 | 97 | OK | code_extrait2.zip:code/step3_process_control/dispositions.py |
| `main_pipeline_control/step3_process_control/README.md` | 34 | 34 | OK | code_extrait2.zip:code/step3_process_control/README.md |
| `main_pipeline_control/step3_process_control/rules.py` | 236 | 236 | OK | code_extrait2.zip:code/step3_process_control/rules.py |
| `main_pipeline_control/step3_process_control/__init__.py` | 11 | 11 | OK | code_extrait2.zip:code/step3_process_control/__init__.py |
| `main_pipeline_control/step4_action/postprocess/diagrams.py` | 97 | 94 | ÉCART | code_extrait2.zip:code/step4_action/postprocess/diagrams.py |
| `main_pipeline_control/step4_action/postprocess/docs_builder.py` | 52 | 52 | OK | code_extrait2.zip:code/step4_action/postprocess/docs_builder.py |
| `main_pipeline_control/step4_action/postprocess/excel_report.py` | 288 | 288 | OK | code_extrait2.zip:code/step4_action/postprocess/excel_report.py |
| `main_pipeline_control/step4_action/postprocess/perimeter_outputs.py` | 324 | 324 | OK | code_extrait2.zip:code/step4_action/postprocess/perimeter_outputs.py |
| `main_pipeline_control/step4_action/postprocess/README.md` | 46 | 46 | OK | code_extrait2.zip:code/step4_action/postprocess/README.md |
| `main_pipeline_control/step4_action/postprocess/render.py` | 231 | 231 | OK | code_extrait2.zip:code/step4_action/postprocess/render.py |
| `main_pipeline_control/step4_action/postprocess/report.py` | 81 | 81 | OK | code_extrait.zip:code/report.py |
| `main_pipeline_control/step4_action/postprocess/report_context.py` | 131 | 131 | OK | code_extrait2.zip:code/step4_action/postprocess/report_context.py |
| `main_pipeline_control/step4_action/postprocess/rows_view.py` | 159 | 159 | OK | code_extrait.zip:code/rows_view.py |
| `main_pipeline_control/step4_action/postprocess/section_setting_excel.py` | 1420 | 1420 | OK | code_extrait.zip:code/section_setting_excel.py |
| `main_pipeline_control/step4_action/postprocess/templates.py` | 259 | 259 | OK | code_extrait.zip:code/templates.py |
| `main_pipeline_control/step4_action/postprocess/__init__.py` | 8 | 8 | OK | code_extrait2.zip:code/step4_action/postprocess/__init__.py |
| `main_pipeline_control/step4_action/write_data/README.md` | 21 | 21 | OK | code_extrait.zip:code/write_data/README.md |
| `main_pipeline_control/step4_action/write_data/sinks.py` | 103 | 103 | OK | code_extrait.zip:code/write_data/sinks.py |
| `main_pipeline_control/step4_action/write_data/__init__.py` | 5 | 5 | OK | code_extrait.zip:code/write_data/__init__.py |
| `main_pipeline_control/multisheet.py` | 29 | 29 | OK | code_extrait.zip:code/multisheet.py |
| `main_pipeline_control/README.md` | 36 | 36 | OK | README_main_pipeline_control.md |
| `models/auth_session.py` | 29 | 29 | OK | hermes_back_code_extrait6.zip:app/models/auth_session.py |
| `models/chat_conversation.py` | 173 | 173 | OK | hermes_back_code_extrait6.zip:app/models/chat_conversation.py |
| `models/database.py` | 21 | 21 | OK | hermes_back_code_extrait6.zip:app/models/database.py |
| `models/dataset_descriptor.py` | 31 | 31 | OK | hermes_back_code_extrait6.zip:app/models/dataset_descriptor.py |
| `models/encrypted_draft.py` | 25 | 25 | OK | hermes_back_code_extrait6.zip:app/models/encrypted_draft.py |
| `models/generated_sql.py` | 46 | 46 | OK | hermes_back_code_extrait6.zip:app/models/generated_sql.py |
| `models/requests.py` | 16 | 16 | OK | hermes_back_code_extrait6.zip:app/models/requests.py |
| `models/responses.py` | 66 | 66 | OK | hermes_back_code_extrait6.zip:app/models/responses.py |
| `models/workbook.py` | 21 | 21 | OK | hermes_back_code_extrait6.zip:app/models/workbook.py |
| `models/__init__.py` | 16 | 16 | OK | hermes_back_code_extrait6.zip:app/models/__init__.py |
| `prompts/categorize_arbitration/v001/system.txt` | 43 | - | MANQUANT | - |
| `prompts/categorize_arbitration/v001/user.txt` | 3 | - | MANQUANT | - |
| `prompts/categorize_arbitration/v002/system.txt` | 139 | - | MANQUANT | - |
| `prompts/categorize_arbitration/v002/user.txt` | 3 | - | MANQUANT | - |
| `prompts/categorize_arbitration/v003/system.txt` | 138 | - | MANQUANT | - |
| `prompts/categorize_arbitration/v003/user.txt` | 3 | - | MANQUANT | - |
| `prompts/categorize_submacro_completion/v001/system.txt` | 123 | - | MANQUANT | - |
| `prompts/categorize_submacro_completion/v001/user.txt` | 4 | - | MANQUANT | - |
| `prompts/categorize_submacro_completion/v002/system.txt` | 123 | - | MANQUANT | - |
| `prompts/categorize_submacro_completion/v002/user.txt` | 4 | - | MANQUANT | - |
| `prompts/error_reformulation/v001/system.txt` | 13 | - | MANQUANT | - |
| `prompts/error_reformulation/v001/user.txt` | 4 | - | MANQUANT | - |
| `prompts/mapping_assistance/system.txt` | 14 | - | MANQUANT | - |
| `prompts/suggest_rules/v001/system.txt` | 70 | - | MANQUANT | - |
| `schemas/ai.py` | 343 | 343 | OK | hermes_back_code_extrait6.zip:app/schemas/ai.py |
| `schemas/assistant.py` | 74 | 74 | OK | hermes_back_code_extrait6.zip:app/schemas/assistant.py |
| `schemas/assistant_api.py` | 257 | 257 | OK | hermes_back_code_extrait6.zip:app/schemas/assistant_api.py |
| `schemas/dashboard.py` | 131 | 131 | OK | hermes_back_code_extrait6.zip:app/schemas/dashboard.py |
| `schemas/datasets.py` | 77 | 77 | OK | hermes_back_code_extrait6.zip:app/schemas/datasets.py |
| `schemas/session.py` | 23 | 23 | OK | hermes_back_code_extrait6.zip:app/schemas/session.py |
| `schemas/sources.py` | 54 | 54 | OK | hermes_back_code_extrait6.zip:app/schemas/sources.py |
| `schemas/workbooks.py` | 62 | 62 | OK | hermes_back_code_extrait6.zip:app/schemas/workbooks.py |
| `schemas/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `services/ai/assistant_chat.py` | 184 | 184 | OK | hermes_ai_services.zip:app/services/ai/assistant_chat.py |
| `services/ai/assistant_native_adapter.py` | 386 | 386 | OK | hermes_ai_services.zip:app/services/ai/assistant_native_adapter.py |
| `services/ai/assistant_oauth_cache.py` | 150 | 150 | OK | hermes_ai_services.zip:app/services/ai/assistant_oauth_cache.py |
| `services/ai/assistant_provider.py` | 165 | 165 | OK | hermes_ai_services.zip:app/services/ai/assistant_provider.py |
| `services/ai/assistant_service.py` | 882 | 882 | OK | hermes_ai_services.zip:app/services/ai/assistant_service.py |
| `services/ai/assistant_settings.py` | 62 | 62 | OK | hermes_ai_services.zip:app/services/ai/assistant_settings.py |
| `services/ai/assistant_tools.py` | 110 | 110 | OK | hermes_ai_services.zip:app/services/ai/assistant_tools.py |
| `services/ai/assistant_usage.py` | 76 | 76 | OK | hermes_ai_services.zip:app/services/ai/assistant_usage.py |
| `services/ai/audit_chat_service.py` | 659 | 661 | ÉCART | audit_chat_service.py |
| `services/ai/categorization_arbitration_service.py` | 902 | 902 | OK | categorization_arbitration_service.py |
| `services/ai/chat_artifact_service.py` | 478 | 478 | OK | chat_artifact_service.py |
| `services/ai/chat_service.py` | 349 | 349 | OK | hermes_back_extrait5.zip:app/services/ai/chat_service.py |
| `services/ai/chat_source_resolver.py` | 311 | - | MANQUANT | - |
| `services/ai/chat_tool_service.py` | 424 | - | MANQUANT | - |
| `services/ai/mapping_assistance.py` | 112 | - | MANQUANT | - |
| `services/ai/rule_suggestion_service.py` | 78 | - | MANQUANT | - |
| `services/ai/sql_gen_service.py` | 233 | 233 | OK | hermes_back_extrait5.zip:app/services/ai/sql_gen_service.py |
| `services/ai/__init__.py` | 1 | 1 | OK | hermes_ai_services.zip:app/services/ai/__init__.py |
| `services/auth/auth_service.py` | 123 | 123 | OK | hermes_back_extrait5.zip:app/services/auth/auth_service.py |
| `services/auth/errors.py` | 5 | 5 | OK | hermes_back_extrait5.zip:app/services/auth/errors.py |
| `services/auth/oauth_client.py` | 87 | 87 | OK | hermes_back_extrait5.zip:app/services/auth/oauth_client.py |
| `services/auth/owner_identity.py` | 43 | 43 | OK | hermes_back_extrait5.zip:app/services/auth/owner_identity.py |
| `services/auth/security.py` | 184 | 184 | OK | hermes_back_extrait5.zip:app/services/auth/security.py |
| `services/auth/session_service.py` | 129 | - | MANQUANT | - |
| `services/auth/setup.py` | 7 | - | MANQUANT | - |
| `services/auth/token_cipher.py` | 46 | - | MANQUANT | - |
| `services/auth/__init__.py` | 1 | - | MANQUANT | - |
| `services/legacy/mock_sources.py` | 270 | - | MANQUANT | - |
| `services/legacy/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `services/readers/excel_reader.py` | 165 | - | MANQUANT | - |
| `services/readers/pdf_reader.py` | 34 | - | MANQUANT | - |
| `services/readers/sqlite_reader.py` | 245 | - | MANQUANT | - |
| `services/readers/__init__.py` | 3 | - | MANQUANT | - |
| `services/stores/assistant_operation_store.py` | 353 | - | MANQUANT | - |
| `services/stores/assistant_turn_store.py` | 243 | - | MANQUANT | - |
| `services/stores/chat_history_store.py` | 387 | - | MANQUANT | - |
| `services/stores/database_store.py` | 72 | - | MANQUANT | - |
| `services/stores/dataset_descriptors.py` | 245 | - | MANQUANT | - |
| `services/stores/sql_query_store.py` | 91 | - | MANQUANT | - |
| `services/stores/workbook_store.py` | 78 | - | MANQUANT | - |
| `services/stores/__init__.py` | 1 | - | MANQUANT | - |
| `services/audit_arrow.py` | 295 | - | MANQUANT | - |
| `services/audit_chat_queries.py` | 612 | - | MANQUANT | - |
| `services/audit_ingestion.py` | 135 | - | MANQUANT | - |
| `services/audit_publication.py` | 1181 | 1181 | OK | audit_publication.py |
| `services/audit_queries.py` | 642 | 642 | OK | audit_queries.py |
| `services/audit_reconciliation.py` | 231 | 231 | OK | audit_reconciliation.py |
| `services/audit_runtime.py` | 301 | - | MANQUANT | - |
| `services/audit_settings.py` | 221 | - | MANQUANT | - |
| `services/audit_store.py` | 337 | - | MANQUANT | - |
| `services/draft_crypto_service.py` | 72 | - | MANQUANT | - |
| `services/execution_manifest.py` | 613 | - | MANQUANT | - |
| `services/history_store.py` | 135 | - | MANQUANT | - |
| `services/mapping_correction.py` | 171 | - | MANQUANT | - |
| `services/occurrence_service.py` | 659 | - | MANQUANT | - |
| `services/rule_suggestion_service.py` | 7 | - | MANQUANT | - |
| `services/sqlite_reader.py` | 31 | - | MANQUANT | - |
| `services/sql_gen_service.py` | 5 | - | MANQUANT | - |
| `services/__init__.py` | 22 | - | MANQUANT | - |
| `utils/miscellaneous.py` | 12 | 12 | OK | code_extrait_video.zip:app/utils/miscellaneous.py |
| `utils/__init__.py` | 0 | 0 | VIDE (créé) | - |
| `config.py` | 575 | 575 | OK | hermes_back_extrait7.zip:app/config.py |
| `config_control.py` | 74 | 74 | OK | hermes_back_extrait7.zip:app/config_control.py |
| `config_pricing.py` | 78 | 78 | OK | hermes_back_extrait7.zip:app/config_pricing.py |
| `main.py` | 259 | 259 | OK | hermes_back_extrait7.zip:app/main.py |
| `__init__.py` | 0 | 0 | VIDE (créé) | - |
