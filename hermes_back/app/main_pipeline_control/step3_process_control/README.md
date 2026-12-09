# `eval/` — le JUGE

Le code qui décide si une ligne est « ok », « ko » ou « pending ». **Modules purs** : ni
LLM, ni réseau, ni disque, ni horloge. C'est le nœud qui fait les I/O et lui passe des
DataFrames.

Ne pas confondre avec `tests/eval/`, qui porte le **jeu** d'évaluation. Ici c'est le
**code** du juge.

## `rules.py` — le DSL

Les règles sont **déclaratives** et s'appliquent dans l'ordre : la première qui mord fixe
le statut. Aucun code n'est exécuté depuis le JSON — c'est ce qui permet de valider un
contrôle sans le moindre bac à sable.

**Le piège que ce module ferme :** une comparaison sur une valeur absente rend *faux*, donc
la ligne passe « ok ». Une anomalie devient invisible — bien pire qu'une fausse alerte.
D'où la recommandation systématique d'une règle `is_null` en tête, que le dry-run de
l'atelier propose dès qu'il voit des trous.

## `dispositions.py` — le cycle de vie de l'anomalie

Une anomalie jugée en juillet ne doit pas ressortir « nouvelle » en août. Le rapprochement
se fait sur `(identity_key, rule_name)` :

- **`identity_key`** est l'identité **métier** — un hachage des colonnes déclarées. Stable
  d'une exécution à l'autre.
- **jamais `_source_row`**, qui est une *position*. Une filiale insérée en ligne 3 décale
  tout ce qui suit, et toutes les dispositions cesseraient de correspondre.
- **`rule_name` fait partie de la clé** : une filiale dont on a accepté l'écart de 12 % en
  juillet ne doit pas voir son revenu négatif d'août passer inaperçu.

Le chiffre que le contrôleur regarde est `n_new_ko` — les « ko » **sans** disposition
active.
