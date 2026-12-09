# `write_data/` — nœud 4, l'envoi vers l'aval

**L'envoi est SIMULÉ en v1, et c'est assumé.** Aucune base cible n'existe. L'interface est
écrite pour que le jour où la connexion existe, on ajoute `PostgresResultSink` sans toucher
au nœud 4.

`FakeResultSink` écrit le payload dans `untracked/fake_db/` et rend un accusé **marqué
`simulated: true`**.

## Le marquage est ce qui empêche de croire à un vrai envoi

L'accusé porte `simulated`, il est stocké en base, et l'UI affiche explicitement « envoi
simulé ». Un badge vert « envoyé » sur un envoi qui n'a jamais eu lieu est un **mensonge
d'interface** — et c'est le genre de mensonge qu'on découvre le jour où quelqu'un cherche
la donnée en aval.

## Un échec d'envoi ne fait pas échouer l'exécution

L'exécution reste `succeeded`, `send_status = "failed"` est porté séparément et affiché en
rouge. L'Excel et le rapport sont valides ; les rejeter parce qu'un système aval est
indisponible ferait perdre le travail déjà fait.
