# `postprocess/` — les livrables

Ce que le contrôle rend : le classeur Excel (toujours), le rapport PDF ou DOCX (à la
demande), et la documentation du produit.

| Fichier | Rôle |
|---|---|
| `excel_report.py` | les trois feuilles : Donnees, Synthese, Regles |
| `render.py` | le moteur de rendu — **sandboxé** |
| `templates.py` | le magasin de templates et l'upload **durci** |
| `report_context.py` | le contexte exposé aux templates — module PUR |
| `report.py` | assemble template + contexte + moteur |
| `diagrams.py` | les diagrammes Mermaid, générés depuis le code |
| `docs_builder.py` | les deux PDF de documentation |

## Le rendu est sandboxé, et ce n'est pas une précaution secondaire

**Jinja2 est un interpréteur.** Rendre un `.html` uploadé par n'importe qui avec un
`Environment` par défaut réintroduit exactement l'`exec()` qu'on avait écarté pour les
transformations :

```jinja
{{ cycler.__init__.__globals__.os.popen('cat ../../.env').read() }}
```

Extension valide, 2 Ko, aucun placeholder détecté, jamais rendu en essai à blanc. Au
premier run réel : exécution de code sous l'identité du backend, qui a accès en écriture à
`data/controls/`, à la base, aux classeurs sources et à la clé API. **Trois barrières
cumulées**, parce qu'aucune ne suffit seule :

1. `SandboxedEnvironment` au rendu, pour les deux moteurs — `docxtpl` **ne sandboxe pas de
   lui-même** : sans `jinja_env` explicite, un `.docx` est aussi exécutable qu'un `.html` ;
2. analyse de l'**AST Jinja** à l'upload, qui refuse tout attribut `__`, le filtre `attr`,
   et tout appelable — une **liste blanche de forme**, pas une liste noire de noms ;
3. WeasyPrint avec un `url_fetcher` qui refuse tout ce qui n'est pas `data:` — sans lui, un
   `<img src="http://interne/…">` fait du backend un proxy SSRF et `file:///etc/passwd` lit
   le disque.

Un test de non-régression vérifie non seulement que chaque barrière fonctionne, mais
qu'elle est **câblée** : retirer `jinja_env=` ou `url_fetcher=` doit faire rougir la suite.

## La troncature est annoncée

Le contexte expose `rows_ko` tronqué à `REPORT_MAX_ROWS` **et** le booléen
`rows_ko_truncated`. Une troncature silencieuse serait pire que le document de 400 pages :
le lecteur croirait voir toutes les anomalies.
