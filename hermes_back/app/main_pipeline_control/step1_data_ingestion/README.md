# `load_data/` — nœud 1, la lecture

Lit chaque source déclarée, **pose l'identité technique**, et vérifie que le fichier n'a
pas changé de forme depuis la résolution.

## L'identité technique, posée ICI et nulle part ailleurs

Trois colonnes réservées ajoutées avant toute autre opération : `_source_name`,
`_source_sheet`, `_source_row`.

`_source_row` est le **numéro de ligne absolu dans la feuille Excel**, pas l'index pandas.
L'index pandas part de 0 sur la première ligne *lue*, donc il ne désigne rien pour
quelqu'un qui ouvre le classeur. `_source_row = 47` se retrouve à la cellule ; `index = 41`
demande de refaire le calcul d'offset de tête, et personne ne le refera correctement six
mois plus tard.

C'est aussi le seul endroit du pipeline où ce numéro est encore connu.

## Une plage figée est fausse dès le mois suivant

> Contrôle figé sur `B4:H128`. En août, deux filiales sont créées : la donnée va jusqu'en
> 130. Colonnes identiques, donc signature identique, donc **aucune alerte**. Les deux
> nouvelles filiales ne sont jamais lues, jamais contrôlées, et le rapport annonce
> sereinement « 124 lignes, 0 ko ».
>
> Cas symétrique et pire : deux filiales fermées. La ligne « TOTAL » remonte en 126, entre
> dans la plage, et son montant agrégé est contrôlé comme une filiale.

D'où une **ancre plus une règle de fin de bloc** au lieu d'une plage, et **trois
vérifications bloquantes** à chaque exécution : signature d'en-tête inchangée, la plage se
termine bien sur du vide, et le volume reste dans la tolérance.

Une tolérance et pas une égalité stricte : un contrôle mensuel voit son effectif bouger
légitimement, une égalité échouerait tous les mois et on apprendrait à ignorer l'alerte —
le pire résultat possible pour un garde-fou.

## L'agent de résolution — `resolution.py`

Le seul appel LLM du nœud 1, et il n'a lieu qu'en mode `each_run` (opt-in). Le défaut,
`frozen`, ne rappelle **jamais** le modèle : 0 € par exécution, résultat rejouable.

**L'agent PROPOSE, le code MESURE.** `header_signature` et `expected_row_count` sont
calculés en lisant réellement la plage proposée, jamais repris du modèle. Un garde-fou dont
la valeur de référence est hallucinée ne garde rien.

Les quatre obligations de coût (CLAUDE.md §13) sont dans le code : essai à un, sauvegarde
de la réponse **avant** parsing, reprise depuis le cache, plafond vérifié **avant** l'appel.
