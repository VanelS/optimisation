# `preprocess/` — nœud 2, la transformation

Applique la transformation **déclarée** — Python ou SQL, toujours par référence au registre
— et écrit un unique parquet.

## Ce que le moteur mesure, et pourquoi

`n_rows_in` par source, `n_rows_out`, et `n_rows_unmatched` par source en cas de jointure.

**`n_rows_unmatched` vaut `None` quand il n'est pas mesurable** après une jointure, et il
est alors *absent* des métriques plutôt que journalisé à zéro. Un zéro se lirait comme
« rien de perdu », ce qui est exactement l'inverse de « on ne sait pas ».

## Les colonnes réservées survivent à la transformation

Une transformation ne peut ni supprimer ni réécrire `_source_name`, `_source_sheet`,
`_source_row`. Sans ce contrat, la traçabilité jusqu'à la cellule du classeur disparaîtrait
entre le nœud 1 et le nœud 3 — et c'est précisément ce qui rend une anomalie vérifiable.
