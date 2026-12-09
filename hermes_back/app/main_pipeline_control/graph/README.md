# `graph/` — le workflow LangGraph

Quatre nœuds, trois arêtes, **aucun routage conditionnel**. Un graphe sans branchement se
lit d'un coup d'œil et se déboguée en suivant les fichiers produits.

```
data_ingestion → data_transformation → process_control → action
```

## La signature des nœuds est NORMATIVE

```python
def node_xxx(state: ControlState, config: RunnableConfig) -> dict[str, Any]
```

LangGraph n'injecte la configuration que dans un paramètre **littéralement nommé `config`**
et annoté avec l'**objet** `RunnableConfig`. Un `cfg`, un `runnable_config`, ou une
annotation en **chaîne** — ce que produit `from __future__ import annotations` — fait
sauter l'injection **sans aucune erreur** : le nœud tourne alors sur ses valeurs par
défaut et le contrôle part sur les mauvais paramètres.

C'est pour ça que :

- `from __future__ import annotations` est **interdit dans ce paquet**, et un test AST le
  vérifie ;
- un nœud qui ne reçoit pas ses paramètres lève `MissingParametersError` au lieu de
  tourner à vide.

## L'état ne transporte que des CHEMINS

`ControlState` ne porte aucun DataFrame. Trois raisons : le graphe reste sérialisable, la
mémoire ne grossit pas avec le volume, et surtout **le fichier intermédiaire *est* la
preuve d'audit**.

## Ce qui se passe quand un nœud échoue

Une exception dans un nœud LangGraph **détruit sa mise à jour d'état** : le `return` n'a
jamais lieu. Écrire l'erreur dans `state["errors"]` depuis le nœud n'arriverait donc nulle
part. Le nom du nœud voyage dans l'exception elle-même (`NodeFailureError`), jusqu'à
l'orchestrateur qui l'écrit dans la colonne `error` — puis jusqu'à l'écran.
