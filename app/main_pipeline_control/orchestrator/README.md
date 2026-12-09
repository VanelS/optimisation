# `orchestrator/` - l'exécution asynchrone

Un `ThreadPoolExecutor` plutôt que Celery + Redis : pas de broker à déployer, pas de
sérialisation des tâches, un seul processus à lancer.

## La limite est assumée, et elle est gérée

Le pool vit **dans le processus** : un redémarrage du backend perd les exécutions en cours.
Un **balayage au démarrage** les repasse en `failed` avec `error = "interrompu par un
redémarrage"`, plutôt que de les laisser mentir en `running` - on attendrait un résultat
qui n'arrivera jamais.

## `propagate_context` n'est pas optionnel

Le contexte OpenTelemetry qui rattache les traces à leur run MLflow est stocké **par
thread**. Sans propagation explicite à la soumission, les traces d'un contrôle exécuté dans
un worker partent hors de leur run : le run a l'air tracé et ne l'est pas.

## L'ordre insérer-puis-soumettre n'est pas négociable

Soumettre avant d'insérer laisse une fenêtre pendant laquelle le worker écrit `running` sur
une ligne qui n'existe pas encore : l'`UPDATE` ne touche rien et l'exécution reste invisible
jusqu'à sa fin.
