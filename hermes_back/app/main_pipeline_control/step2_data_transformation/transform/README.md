# `transform/` — le REGISTRE

Le `control_params.json` ne porte qu'une **référence** : `revenue.reconcile@v002`. Jamais
du code, jamais une requête.

```
registry.py      les transformations Python, décorées et versionnées
sql_registry.py  les requêtes SQL
sql/<nom>/vNNN.sql + CHAMPION
```

## Pourquoi une référence et pas le code lui-même

Du Python ou du SQL qui voyage dans un JSON n'est **ni relu, ni committé, ni couvert par un
test**. Et l'exécuter met un `exec()` de code jamais relu au cœur d'un outil bancaire.

Le prix à payer est assumé : ajouter une transformation demande un commit et une revue.
C'est un **ralentissement volontaire**. L'agent créateur ne peut pas contourner la règle —
`write_atomically` refuse tout chemin sous `backend/src/`. Quand la requête n'existe pas,
l'agent la rédige, la valide, et rend un bloc prêt à committer que vous portez à un
développeur.

## Le moteur SQL est fermé par CONFIGURATION

DuckDB tourne avec `enable_external_access=false` puis `lock_configuration=true`. C'est une
**liste blanche par configuration**, pas une liste noire de mots-clés : une liste noire
oublie toujours un membre — `read_text`, `read_blob`, `glob`, `INSTALL`, ou le simple
`FROM '/chemin.parquet'`.

## `grain`

Une requête qui agrège le déclare : `-- grain: aggregated` en tête. Sans cette déclaration,
une agrégation casserait la traçabilité de ligne sans que rien ne le signale.
