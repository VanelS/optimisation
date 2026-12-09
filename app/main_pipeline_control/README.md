# `main_pipeline_control/` — le pipeline de contrôle en 4 étapes

Ce dossier contient l'implémentation complète du workflow LangGraph qui exécute
un contrôle de données financières de bout en bout.

```
models/                       le schéma Pydantic d'un contrôle (pur — aucun I/O)
graph/                        le graphe LangGraph : 4 nœuds, 3 arêtes
orchestrator/                 l'exécution asynchrone (ThreadPoolExecutor)
step1_data_ingestion/         nœud 1 — lecture des sources Excel
step2_data_transformation/    nœud 2 — transformation (moteur Python ou SQL)
step3_process_control/        nœud 3 — le juge : application des règles métier
step4_action/                 nœud 4 — livrables et envoi
  postprocess/                  Excel, rapports PDF/DOCX, documentation
  write_data/                   envoi vers l'aval (simulé en v1)
```

## Le pipeline est déterministe

Un contrôle en mode `frozen` ne fait **aucun appel LLM** à l'exécution : les plages Excel
sont figées dans la définition. La résolution par LLM (`mode: each_run`) est un opt-in
explicite, et elle coûte de l'argent — c'est pourquoi le budget est vérifié avant l'appel,
jamais après.

## L'état circule par des chemins, pas des DataFrames

`graph/state.py` ne transporte pas de DataFrames. Chaque nœud écrit un fichier
intermédiaire (parquet) et pose son chemin dans l'état. Un DataFrame en mémoire
rend le graphe non sérialisable et dissout la preuve d'audit.

## Les modules purs ne font aucun I/O

`models/`, `step3_process_control/rules.py`, `step3_process_control/dispositions.py`,
`step2_data_transformation/transform/registry.py`, et
`step4_action/postprocess/report_context.py` sont purs : aucun LLM, aucun réseau,
aucun disque, aucune horloge. `tests/test_repo_hygiene.py` le vérifie mécaniquement.
