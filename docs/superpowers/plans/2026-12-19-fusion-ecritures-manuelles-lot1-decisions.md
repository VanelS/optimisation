# Fusion « Écritures manuelles », lot 1 : décisions prises pendant l'exécution

Plan : `2026-12-19-fusion-ecritures-manuelles-lot1.md`. Conception : `../specs/2026-12-18-fusion-ecritures-manuelles-design.md`.

Ce fichier garde la trace de ce que le plan ne tranchait pas et que j'ai décidé en l'exécutant, puis de la relecture
indépendante de toute la branche. Chaque décision dit ce qu'elle coûte si elle est fausse.

## Décisions par tâche

### Tâche 1

- fused_run ne réutilise pas runner.check_sources (import circulaire : le runner importera fused_run) — mêmes contrôles réécrits dans plan() — coût si faux : deux endroits à tenir alignés.

### Tâche 2

- le test du plan `test_a_halted_run_is_neither_done_nor_failed_for_planning_and_dashboard` est découpé en trois (tableau de bord, planning, occurrence) et `test_a_halted_run_can_be_deleted_and_rerun_from` en deux — un comportement par test — coût si faux : aucun, mêmes assertions.
- `app/schemas/assistant_api.py` (protégé) garde `run_status` sans `halted` — le lancement par l'assistant passe par sa propre réservation et reste une catégorisation simple (synthese_od fournie), donc aucun run lancé par l'assistant ne peut s'arrêter — coût si faux : 500 sur le résumé d'exécution de l'assistant pour un run arrêté.
- `mark_halted` laisse `pending` les étapes non commencées (pas `_close_steps`, qui les passerait à `skipped`) — la reprise doit pouvoir les démarrer — coût si faux : étapes de catégorisation affichées « en attente » sur un run arrêté jamais repris.

### Tâche 4

- `enrichment_result` reçoit `duration_s` en mot-clé (le plan ne disait pas d'où venait la durée) et garde aussi `transform_metrics` de l'enrichissement (compteurs OD, perdus sinon à la fin du worker) — coût si faux : bloc `enrichment` un peu plus gros.
- le bloc `fusion` porte en plus `launch` = {run_params, definition_path, deviations} : la capture différée (T5) et la reprise (T6) rejouent le lancement à l'identique sans dépendre du champion — `public_metrics` le retire de l'API — coût si faux : métriques plus lourdes en base.
- `create_execution` gagne `run_metrics` (optionnel) pour écrire `fusion` dans la transaction de création, au lieu d'un `set_run_metrics` après coup — coût si faux : aucun, paramètre facultatif.
- gardes ajoutées hors plan : seul `manual_entries_categorization` peut être fusionné (`plan`), fichiers sources présents avant toute copie (`check_files`), copies figées retirées si la réservation n'aboutit pas — coût si faux : refus 422 de configurations que le lot 1 ne sait de toute façon pas exécuter.
- le branchement de `public_metrics` dans `api/executions._public_execution` est fait en Task 6 (première tâche qui modifie ce fichier, après lecture complète) — d'ici là le détail d'un run fusionné expose les chemins figés, sur cette branche non poussée — coût si faux : aucun si la branche n'est pas livrée avant T6.
- les chemins de la phase 1 (ingéré, transformé, jugé) ne sont pas écrits sur la ligne d'exécution, qui portera ceux de la catégorisation ; le fichier jugé de l'enrichissement est dans `enrichment.processed_path` — coût si faux : un écran qui lit `processed_path` de la ligne ne voit rien pour un run arrêté (traité par la vue de phase, T8).

### Tâche 5

- `_run_body` n'utilise pas la valeur rendue par `capture_categorization` : il relit le manifeste enregistré (`_worker_manifest` + `load_captured_execution`), comme pour toute catégorisation — un seul chemin de chargement — coût si faux : une vérification d'empreintes de plus par run.
- en isolation `thread`, la capacité d'audit d'un run fusionné est prise au début de la phase 2 (code existant), donc après l'enrichissement ; en `process` elle est prise au lancement — coût si faux : en mode débogueur seulement, un run peut échouer sur la capacité d'audit après son enrichissement.
- `test_process_isolation_takes_the_audit_slot_at_launch` remplace `_submit_to_processes` et `load_audit_settings` (aucun processus réel, audit activé sans variables d'environnement) : seul le comptage côté serveur est exercé — coût si faux : la restitution de la capacité à la fin du processus n'est couverte que par le test existant de `test_run_isolation`.

### Tâche 6

- la reprise relit les paramètres préparés au lancement (`fusion.launch.run_params`) plutôt que la version du contrôle dans le magasin : options de lancement (lecture des sources, choix des règles) rejouées à l'identique — coût si faux : aucun, c'est un sur-ensemble de « versions figées ».
- une reprise réservée qui ne peut pas être envoyée au pool (ou dont la trace échoue) met le run en échec (`mark_submission_failed`, 503) au lieu de le laisser en file — coût si faux : un run arrêté perdu sur une panne du pool ; il se relance par « Relancer ».
- `duration_s` et `node_durations` d'un run repris comptent l'enrichissement fait avant l'arrêt (pas l'attente entre l'arrêt et la reprise) — coût si faux : durée affichée différente de fin − début pour un run repris.
- en isolation `process`, une capacité d'audit épuisée à la reprise est un refus 409 (le run reste `halted`), pas un échec du run — coût si faux : l'utilisateur doit recliquer plus tard.

### Tâche 7

- `/resolve` n'est pas routé vers l'enrichissement — la route crée une nouvelle version du contrôle appelé (il faudrait en créer une d'un autre contrôle) et aucun écran ne l'appelle — coût si faux : 422 « sources inconnues » sur un appel direct de l'API pour une source d'enrichissement.
- ajout hors plan : les options de lecture (`source_options`, séparateur ou encodage choisis à l'aperçu) d'une source d'enrichissement sont transmises à la phase 1 (`runner.submit(enrichment_read_options=…)`, `fusion.launch.enrichment_read_options`) — sans cela un lancement fusionné avec un séparateur choisi à l'aperçu répondait 422 — coût si faux : aucun.
- les événements `source_validated` et `dry_run` d'un lancement fusionné sont tracés sur le contrôle lancé, pas sur l'enrichissement (qui peut être masqué du catalogue) — coût si faux : journal de l'enrichissement sans ces traces.
- la vérification à l'enregistrement est dans `_save` (création, nouvelle version, planning, description, import de règles) ; les routes qui réenregistrent le champion tel quel (activation de règles, tables) n'y repassent pas, le lancement revalide de toute façon — coût si faux : une version invalide enregistrée par ces routes, refusée au lancement.

### Tâche 8

- la vue de phase s'applique par défaut dans `_run_context` : toute route qui passe par lui voit, pour un run arrêté, l'enrichissement (identifiant `od_data_generation`, son répertoire) ; les routes propres à la catégorisation répondent alors 409 comme pour tout autre contrôle — coût si faux : une route de catégorisation appelée sur un run arrêté répond « pas une catégorisation » au lieu de « pas encore ».
- `/sources` lit la ligne brute (`_execution`), pas la vue de phase : la liste des fichiers fournis est la même quelle que soit la phase — coût si faux : aucun.
- la relance d'un run fusionné passe par la préparation générale (fichiers du dépôt des entrées, empreintes des deux phases), pas par le rejeu de capture de la catégorisation : `replay_available` est faux et `rules_source` est accepté — coût si faux : l'écran de relance propre à la catégorisation (choix des règles) peut afficher moins d'options pour un run fusionné ; à vérifier côté front (T10).
- la relance fige la version d'enrichissement du run d'origine (`runner.submit(enrichment_version=…)`), comme elle fige déjà la version du contrôle ; l'exécution à blanc de la relance, elle, lit le champion de l'enrichissement — coût si faux : une relance validée à blanc sur une version d'enrichissement plus récente que celle qu'elle exécute.
- les deux tests existants qui remplacent `_run_context` (`test_rows_explorer`, `test_rule_description`) reçoivent le paramètre `phase` dans leur remplaçant : signature interne changée, aucune assertion modifiée — coût si faux : aucun.

### Tâche 9

- la clé de libellé est `STATUS.HALTED` (les clés de statut existantes sont en majuscules), pas `STATUS.halted` — coût si faux : aucun.
- `FusedRunView` porte en plus `rows` (lignes jugées par l'enrichissement) et `fusedRun` accepte aussi une ligne de la liste, pour afficher le nombre de KO de cohérence dans l'historique — coût si faux : aucun.
- statut d'un groupe d'étapes = celui de son étape racine ; sans étape racine : failed si un enfant l'est, sinon running, sinon done si tous le sont, sinon pending — coût si faux : libellé de groupe « en attente » entre deux étapes.

### Tâche 10

- pour un run arrêté, la carte d'arrêt porte les KO par contrôle de cohérence (liste cliquable vers les lignes) ; la carte « Règles » séparée n'est pas affichée en plus — coût si faux : pas de tableau complet des règles (OK compris) pour un run arrêté.
- « Relancer avec d'autres sources » est l'action principale de la carte d'arrêt et le bouton « Relancer » de l'en-tête est retiré pour un run arrêté (une seule action principale par vue) ; « Continuer quand même » se confirme dans la carte, sans fenêtre modale — coût si faux : habitude du bouton d'en-tête à retrouver dans la carte.
- le pipeline d'un run fusionné réutilise `hermes-node-timeline` (nouvelle entrée `items`) : une ligne par phase, le détail des étapes seulement pour la phase en cours ou en échec — coût si faux : compteurs des sous-étapes invisibles une fois la phase terminée (comme aujourd'hui pour un run réussi).
- les dix libellés d'étapes d'un run fusionné sont traduits côté front (`EXECUTIONS.FUSED.STEP.*`, fr et en) ; les sous-étapes gardent le libellé du back — coût si faux : libellés provisoires à changer à deux endroits (back et i18n) quand le PO les arrête.
- ajouts hors plan : entrée `readOnly` du tableau des lignes (`rows-explorer`, `rows-grid`), fichiers d'enrichissement sous ceux de la catégorisation, statut d'étape `skipped` traduit (« Non exécutée ») — coût si faux : aucun.

### Tâche 11

- la démo n'a pas de tests (aucun fichier de mock n'en a dans le projet) ; elle est vérifiée par captures Playwright (liste, page arrêtée, confirmation, reprise en cours, reprise terminée, lignes en lecture seule, relance, tiroir, lancement qui s'arrête) — coût si faux : une régression de la démo ne serait vue qu'à l'œil.
- en démo, un lancement fusionné s'arrête toujours à l'enrichissement (162 KO) et la relance d'un run fusionné va au bout — pour montrer les deux chemins ; coût si faux : démo seulement, aucun effet sur le produit.
- le tiroir de lancement n'est pas modifié (il lit les sources fusionnées rendues par le back) et ne dit pas que l'enrichissement tourne d'abord — le plan n'en demandait pas ; coût si faux : l'utilisateur découvre les deux phases sur la page d'exécution, une ligne d'explication à ajouter.
- le jeu de règles de cohérence proposé coupe les sept contrôles OD en bloquants (recherche sans résultat, « Missing ») et constats (`pending`) ; `department_missing`, `section_not_treated`, typologie non standard et quatre yeux proposés non bloquants — proposition écrite dans prompt_ihm_lignes, à valider par le PO, rien dans le code ; coût si faux : des runs s'arrêtent trop ou pas assez, corrigé par une nouvelle version de la définition.

## Relecture finale

Un relecteur indépendant (contexte neuf) a relu toute la branche : aucun défaut critique, sept points importants,
treize mineurs. Les points importants sont corrigés, chacun avec un test vu en échec puis en succès.

### Corrigé

- I1 (relance d'un run fusionné lancé avec des options de lecture : 422) — test_a_rerun_reads_its_sources_as_its_origin_did RED→GREEN, suite 616/616
- I2 (reprise : json_patch retirait les clés nulles des paramètres de lancement) — `fusion.launch` stocké en texte JSON, test_a_resumed_run_replays_the_explicit_nulls_of_its_launch RED→GREEN, suite 616/616
- I3 (capacité d'audit perdue sur deux reprises simultanées, ou reprise avant la fin du processus de lancement) — verrou de reprise, capacité héritée, test_two_concurrent_continues_take_a_single_audit_slot et test_a_continue_sent_before_the_launch_process_ended_keeps_one_audit_slot RED→GREEN, suite 616/616
- I4 (un échec après la réservation mettait le run arrêté en échec) — reprise annulée (`release_continue`), acceptation écrite avec la réservation, définition du lancement vérifiée avant, test_a_continue_that_cannot_reach_the_pool_leaves_the_run_halted et test_continue_is_refused_when_the_launch_definition_is_gone RED→GREEN, suite 616/616
- I5 (carte d'arrêt : règles `pending` listées comme KO) — `blockingRules` / `haltRules`, 2 tests « coherence checks of a halted run » RED→GREEN, suite front 303/303
- I6 (`GET /api/controls` rendait `fusion.launch` et des chemins dans `last_execution`) — test_the_summary_hides_the_launch_data_and_paths_of_the_last_run RED→GREEN, suite 616/616
- M3, reclassé Important (Review Focus 3 : configuration invalide = 422, pas un run en échec après un enrichissement complet) — test_a_fused_control_must_declare_the_synthesis_source et test_only_the_od_generation_can_enrich RED→GREEN, suite 616/616
- I7 en partie — périmètre et contrôle désactivé sur `continue` : test_the_continue_route_refuses_a_run_out_of_scope_or_of_a_disabled_control (vert d'emblée, vérifié en retirant chaque garde : échec, puis rétabli) ; les autres manques sont couverts par les tests des corrections ci-dessus.
- M11 (prompt_ihm_lignes : `fusion.launch`, `enrichment.processed_path`, 503 de `continue`, résumé des contrôles) — texte corrigé avec le code.

### Décisions sur ce qui n'est pas corrigé

- la décision T6 « une reprise réservée qui ne peut pas partir met le run en échec » est renversée : le run redevient `halted` (503), l'enrichissement n'est pas perdu — coût si faux : si l'annulation elle-même échoue (base indisponible), le run reste `queued` jusqu'au balayage du prochain démarrage.
- I7, pas de test avec un vrai processus de calcul pour un run fusionné : le cycle de la capacité d'audit est testé avec des futures câblées comme `_submit_to_processes` — coût si faux : un écart entre ce câblage de test et le vrai ne serait pas vu.
- la relance garde la version d'enrichissement du run d'origine (décision T8 maintenue, le relecteur la juge risquée) : « même contrôle, même version » vaut pour les deux phases — coût si faux : après un assouplissement des contrôles de cohérence, « Relancer » s'arrête encore sur les anciennes règles, il faut lancer depuis la fiche du contrôle ; question pour le PO.
- conversion `.xlsb` → CSV dont le séparateur dépend de l'identifiant du contrôle (`app/api/inputs.py`, non modifié ; facteur aggravant de I1 non confirmé par le relecteur) : laissé tel quel, le lancement et maintenant la relance rejouent le séparateur détecté à l'aperçu — coût si faux : une source d'enrichissement `.xlsb` déposée par le tiroir fusionné dépend de cette détection ; à vérifier au premier essai réel.
- rattachement MLflow de la phase 1 (deux runs MLflow, dernier identifiant gardé) — laissé au développeur par la spec §11 : tient — coût si faux : la trace MLflow de l'enrichissement d'un run fusionné n'est pas liée depuis la ligne.
- le répertoire de capture d'un run fusionné terminé puis supprimé reste jusqu'au prochain démarrage — comportement existant des captures de catégorisation : tient — coût si faux : espace disque jusqu'au redémarrage.
- l'assistant ne lance pas de run fusionné (schéma protégé, il fournit `synthese_od`) — limite documentée : tient — coût si faux : aucun run fusionné depuis l'assistant.
- un accusé d'envoi produit par la phase d'enrichissement n'est pas enregistré — l'OD n'envoie rien : tient — coût si faux : un envoi configuré sur l'enrichissement ne serait pas journalisé.
- mémoire de deux phases dans un seul processus de calcul — la spec a choisi un seul run, un seul processus : tient — coût si faux : pic mémoire plus haut qu'en deux runs.
- contenu et libellés des contrôles de cohérence, texte du tiroir de lancement — lots 2 à 4 : tient.
- la relance d'un run fusionné a besoin des fichiers du lancement encore présents dans le dépôt des entrées — comme la relance OD existante : tient — coût si faux : relance bloquée après purge des entrées, il faut redéposer.
- `rules-summary` compte tout « non OK » comme KO hors de la carte d'arrêt, et parcourt le parquet ligne à ligne — antérieur à ce lot : tient ; la carte d'arrêt est corrigée (I5).
- lignes d'exécution brutes déjà rendues par `GET /api/controls` avant ce lot (manifestes, chemins de capture) — antérieur : tient ; seul l'ajout de ce lot est nettoyé (I6) — coût si faux : chemins serveur visibles d'un utilisateur connecté, comme avant.
- les outils du chat qui cherchent les données OD par une exécution `od_data_generation` ne voient pas l'enrichissement d'un run fusionné — hors lot : tient — coût si faux : l'assistant ne retrouve pas les données OD d'un run fusionné ; à traiter quand la brique OD sera masquée.
- un ancien front resterait à interroger un run `halted` — front et back sont livrés ensemble : tient.

## Points mineurs reportés

Non corrigés, à reprendre si tu le décides.

- en lecture seule (run arrêté), la colonne « Jugement » du tableau reste affichée, toujours vide.
- démo — la relance (mock) marque `excluded_sections` et `ematch_correction_details` facultatives alors que le tiroir de lancement les dit obligatoires (incohérence du mock antérieure à ce lot).
- M1 — `POST /executions/{id}/rows/{key}/disposition` n'est pas refusé sur un run arrêté (l'écran ne le propose pas).
- M2 — `run.log` d'un run fusionné arrêté ou en échec pendant l'enrichissement n'est pas proposé à l'écran (il est sur le disque, `runs/manual_entries_categorization/<run_id>/`).
- M4 — après une reprise refusée, la page ne se recharge pas d'elle-même (carte d'arrêt périmée si quelqu'un d'autre a repris).
- M5 — relance d'un run fusionné lancé par l'API avec `rules_source="mapping"` : refusée (l'écran lance toujours en mode règles de l'application).
- M6 — événements d'historique répartis sur deux contrôles (export de lignes d'enrichissement sous `od_data_generation`).
- M7 — l'exécution à blanc d'une relance lit le champion de l'enrichissement, le run exécute la version figée.
- M8 — `fusion.launch` duplique la définition dans chaque ligne de run fusionné ; à retirer une fois le manifeste enregistré.
- M9 — `current_node` sans préfixe de phase (liste admin des runs en cours, nœud d'un échec).
- M10 — `frozen_inputs` apparaît comme une entrée dans les fichiers d'un run fusionné terminé.
- M12 — `discard_frozen` sur une réservation échouée supprimerait les copies d'un run existant si un appelant passait son identifiant (aucun ne le fait).
- M13 — en isolation `process`, un run fusionné garde une capacité d'audit pendant tout l'enrichissement.
- page d'audit d'un run arrêté : frise à quatre nœuds, durées de l'enrichissement ignorées.
- onglet Résultats du contrôle : pour une dernière exécution arrêtée, le message est « aucune exécution réussie » (le lien vers le run est là).
## Écarts de procédure

- `git stash list` (lecture seule, mais dans la liste des commandes interdites à l'agent) a été lancé par erreur pendant
  la tâche 8, accolé à une autre commande, puis une fois par le relecteur. Aucun effet : rien n'a été mis de côté ni
  restauré, l'arbre de travail et l'historique sont intacts.
- Rien n'est poussé : la branche `feat/fusion-ecritures-manuelles` est locale tant que tu ne demandes pas de pousser.
