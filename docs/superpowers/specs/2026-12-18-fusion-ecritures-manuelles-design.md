# Fusion des briques : un seul run « Écritures manuelles »

Design du 2026-12-18. Source : les specs orales du PO (synthèse et transcription dans `Specs_PO_fusion_briques.md`).
Approche validée par Vanel : un seul run en deux phases.

## 1. Intention

Aujourd'hui, le métier lance l'enrichissement OD, puis la catégorisation des écritures manuelles : deux contrôles,
deux runs, deux écrans. Le premier ne lui sert à rien seul : ses KO sont des constats du backend, sans action
possible. Le PO veut **une seule brique** : un run qui lit le fichier brut, l'enrichit, vérifie que l'enrichissement
est complet, puis catégorise, contrôle et restitue. Si l'enrichissement est incomplet, le run s'arrête là et dit
pourquoi, avant de dépenser une heure de règles et d'IA.

## 2. Objectifs

1. **Un contrôle, une exécution, une page.** Un seul identifiant de run, un seul historique, un seul audit.
2. **Les vraies étapes sont affichées**, et chacune restitue ce qu'elle a produit.
3. **Arrêt à l'enrichissement** quand ses contrôles de cohérence ont des KO : statut dédié, motif, compteurs par
   règle, tableau dans l'état atteint, sources téléchargeables. Ni règles ni IA ne tournent.
4. **Reprise du même run** après un arrêt (« Continuer quand même »), tracée dans l'historique.
5. **Mêmes résultats qu'aujourd'hui** pour la catégorisation : elle lit les octets exacts de `synthese_od.csv`, avec
   la même lecture (`;`, `utf-8-sig`, tout en texte), et son audit reste inchangé.

## 3. Hors périmètre de ce design (lots suivants)

- **Lot 2** : contenu des contrôles de cohérence (liste du PO), origine de chaque anomalie (donnée d'entrée ou
  calcul), fichiers d'audit de l'enrichissement, contrôle final avec étiquettes et compteurs au lieu de KO.
- **Lot 3** : mappings enregistrés dans la configuration du contrôle (lancement avec le seul fichier brut).
- **Lot 4** : sources en liste simple, nom du validateur.
- Projets séparés : IA à la demande sur une sélection, formats des nombres préservés, éditeur de règles.

## 4. À éviter

- Une façade : deux exécutions en base présentées comme une seule (refusée par le PO).
- Une catégorisation qui donnerait d'autres résultats qu'avec le dépôt manuel de la synthèse.
- Un run arrêté compté comme un échec dans les tableaux de bord, ou comme une réussite.
- Deux reprises du même run, ou une reprise sur une synthèse qui a changé depuis l'arrêt.

## 5. Contraintes

- Le back de `od_data_generation` et de `manual_entries_categorization` est reporté à la main dans le back de
  Vanel : le changement doit tenir dans un module nouveau et quelques points d'accroche courts.
- Aucune migration, aucun fichier protégé (`AGENTS.md`). `executions.status` n'a pas de contrainte en base ; les
  données de phase vont dans `transform_metrics` (JSON), comme `perimeters_workbook`.
- Contrats d'API rétro-compatibles : champs ajoutés facultatifs.
- La catégorisation exige un manifeste de capture (`execution_manifest`) avant de tourner : il archive ses entrées
  et porte l'audit. Il est aujourd'hui créé au lancement, quand la synthèse existe déjà.

## 6. Approches considérées

1. **Un run en deux phases, capture différée (retenue).** La phase 1 exécute le pipeline d'enrichissement existant ;
   la synthèse est archivée au passage de la porte ; la phase 2 exécute le pipeline de catégorisation existant, dans
   la même exécution. Les deux pipelines sont réutilisés tels quels ; le neuf est l'orchestration.
2. **Une transformation unique en mémoire.** Écartée : sans le passage par le CSV, les types changent et les règles
   peuvent répondre autrement ; l'audit identifie les lignes par leur position dans le fichier capturé ; un arrêt au
   milieu d'un nœud ne restitue rien.
3. **Deux exécutions derrière un seul écran.** Écartée : deux identifiants, deux audits, deux contrôles et deux
   calendriers. C'est la proposition que le PO a refusée.

## 7. Conception

### 7.1 Définition du contrôle

Le contrôle fusionné garde l'identifiant `manual_entries_categorization` : évaluations, audit, ML, classeur des
périmètres et assistant y sont déjà branchés. Son document gagne un bloc facultatif :

```json
"enrichment": { "control_id": "od_data_generation", "version": null }
```

- `version: null` : la version champion de l'enrichissement au lancement ; la version retenue est figée dans le run.
- Avec ce bloc, la source `synthese_od` est **fournie par l'enrichissement** : elle n'est plus demandée au
  lancement. Les noms de sources des deux définitions doivent être disjoints (vérifié à l'enregistrement).
- La définition d'enrichissement reste celle du contrôle `od_data_generation` (sources, traitement, règles). Ses
  règles au statut `ko` **sont les contrôles de cohérence** : elles se règlent dans son onglet Règles, sans code.
- Sans ce bloc, ou si `synthese_od` est fournie au lancement, le run est une catégorisation seule, comme aujourd'hui.

### 7.2 Lancement

`POST /api/controls/manual_entries_categorization/executions`, contrat inchangé. `sources` contient les sources de
l'enrichissement et les autres sources de la catégorisation (`synthese_od_q1`).

- Le résumé du contrôle (`source_names`, `optional_source_names`, `source_modes`, `source_sheets`) rend la liste
  fusionnée : le tiroir de lancement actuel fonctionne sans changement.
- `validate-source` et `preview-source` lisent le paramétrage de la source dans la définition qui la déclare.
- L'exécution à blanc porte sur l'enrichissement.
- Validation avant tout effet, 422 sinon : sources requises des deux phases, confinement, existence, définitions
  valides (`validate_static` des deux), règles de l'application présentes.
- Les sources propres à la catégorisation (Q-1) sont **figées au lancement** : copiées dans le répertoire du run,
  avec leur nom d'origine et leur empreinte. Un fichier remplacé pendant l'enrichissement n'a pas d'effet. Ces
  copies ne vont pas sous `execution_captures` : la réconciliation du démarrage y supprime tout dossier qu'aucun
  manifeste ne référence, et un run arrêté n'a pas encore de manifeste.
- La ligne d'exécution est créée sans manifeste ; `transform_metrics.fusion` note
  `{enrichment_control_id, enrichment_version, phase: "enrichment"}`.

### 7.3 Déroulé d'un run

Dans le worker (un seul processus ou thread par run) :

1. **Phase 1, enrichissement.** Le graphe existant (lecture, traitement `od_data_generation.build`, juge, sorties
   CSV) tourne avec la définition d'enrichissement et le **même `run_id`**. Ses fichiers vont dans
   `runs/od_data_generation/<run_id>/`, comme pour un run OD.
2. **Porte.** Le résultat de la phase 1 est écrit dans `transform_metrics.enrichment` :
   `{control_id, control_version, status_counts, n_rows, rules (instantané), processed_path, synthesis_sha256,
   duration_s}`. Si `status_counts.ko > 0` et qu'aucune reprise n'a été demandée, le run passe au statut
   **`halted`** et s'arrête.
3. **Capture différée.** `capture_execution_inputs` archive `synthese_od.csv` (octets identiques, empreinte
   vérifiée contre `synthesis_sha256`) et les sources figées au lancement, sous leur nom d'origine
   (`original_references`) ; le manifeste est enregistré par `set_execution_manifest`, qui accepte un premier
   enregistrement. La source `synthese_od` est lue en `csv`, `;`, `utf-8-sig`.
4. **Phase 2, catégorisation.** Le corps d'exécution actuel reprend sans changement : audit, règles, Q-1, ML, IA,
   juge, classeur des périmètres. La ligne d'exécution porte alors les compteurs de la catégorisation ; ceux de
   l'enrichissement restent dans `transform_metrics.enrichment`.

Une erreur du traitement d'enrichissement (sources manquantes, clés dupliquées, synthèse vide) reste un **échec**,
avec le rapport d'échec existant.

### 7.4 Statut `halted` et reprise

- Cinquième statut d'exécution : `halted` (« Arrêtée »). Ni réussite, ni échec, ni en cours. La fin et la durée
  sont posées à l'arrêt, puis remplacées à la fin du run s'il est repris.
- Terminal pour la relance, la suppression et le balayage au démarrage (un run arrêté n'est pas « interrompu »).
  Non terminal pour l'occurrence du planning, qui reste « en cours ».
- Chaque usage des statuts dans le back et le front est passé en revue (une trentaine de fichiers les citent) ; la
  règle par défaut est « `halted` n'est ni `succeeded` ni `failed` ».
- **`POST /api/executions/{run_id}/continue`** → 202. Conditions : statut `halted`, synthèse présente avec
  l'empreinte enregistrée. Transition atomique `halted → queued` (une seule reprise possible). Événement
  d'historique `enrichment_gaps_accepted` avec l'auteur et les compteurs de KO. Le run repart à l'étape 3, avec la
  version du contrôle et la version d'enrichissement figées au lancement. 409 sinon.
- « Relancer avec d'autres sources » est la relance existante : un nouveau run fusionné.

### 7.5 Étapes affichées

Le suivi par étapes existe (`execution_steps`, hiérarchie par `/`). Un run fusionné planifie :

| Clé | Libellé provisoire |
|---|---|
| `enrichment` | Enrichissement |
| `enrichment/data_ingestion` | Lecture des sources |
| `enrichment/data_transformation` | Enrichissement des écritures |
| `enrichment/process_control` | Contrôles de cohérence |
| `enrichment/action` | Fichiers d'enrichissement |
| `categorization` | Catégorisation |
| `categorization/data_ingestion` | Lecture de la synthèse |
| `categorization/data_transformation` | Règles, Q-1, ML, IA (sous-étapes existantes : passe 1, passe 2…) |
| `categorization/process_control` | Contrôle |
| `categorization/action` | Restitution |

Chaque phase reçoit un rapporteur de progression préfixé : les nœuds gardent leurs clés actuelles. Les libellés
définitifs sont à arrêter avec le PO.

### 7.6 Lecture des résultats

Les routes de lecture d'un run acceptent `phase=enrichment` : explorateur de lignes, synthèse des règles, liste et
téléchargement des artefacts. Par défaut : la catégorisation si le run l'a atteinte, sinon l'enrichissement. Une
fonction unique rend la « vue de phase » d'un run : la ligne d'exécution avec l'identifiant de contrôle, le fichier
jugé, les règles et le répertoire de la phase. Les lignes d'enrichissement ne se jugent pas (lecture seule). Le
détail du run (`GET /api/executions/{run_id}`) expose les blocs `fusion` et `enrichment`.

**Les deux tableaux n'ont pas les mêmes lignes.** La catégorisation ne garde que les lignes du département FDI qui
ont une clé ; la synthèse contient aussi les autres départements. Avec un seul tableau, celui de la catégorisation,
les lignes hors FDI ne sont visibles que dans la vue d'enrichissement et dans le fichier de synthèse.

### 7.7 Écran

- **Page d'exécution** :
  - pipeline en deux groupes d'étapes, à la place des quatre nœuds fixes ;
  - statut « Arrêtée » ; carte d'arrêt : motif, compteurs par règle de cohérence, « Relancer avec d'autres
    sources », « Continuer quand même » (confirmation) ;
  - **un seul tableau** : celui de la catégorisation ; pour un run arrêté, le même tableau montre les lignes
    enrichies ;
  - run terminé après une reprise : rappel des KO de cohérence acceptés, avec l'auteur.
- **Liste des exécutions** : statut et filtre « Arrêtée ».
- **Tiroir de lancement** : inchangé, il reçoit la liste de sources fusionnée.
- Démo et libellés fr / en.

```
Enrichissement   Lecture ✓   Enrichissement ✓   Cohérence ✗
Catégorisation   Lecture –   Règles –   Contrôle –   Restitution –

Arrêtée à l'enrichissement
  pci_missing ............ 150 lignes
  operator_missing .......  12 lignes
[Relancer avec d'autres sources]   [Continuer quand même]
```

### 7.8 Où vit le code

- Nouveau module `app/main_pipeline_control/orchestrator/fused_run.py` : répartition des sources par phase,
  phase 1, porte, capture différée, reprise, vue de phase.
- Points d'accroche : `runner.submit` et `runner._run_body` (appel du module), `repository` (statut `halted`,
  transition de reprise), `control_params` (bloc `enrichment`), `api/controls` (résumé fusionné, routage des
  sources), `api/executions` (route `continue`, paramètre `phase`).
- Front : page d'exécution, liste, modèles, démo.

## 8. Tests attendus

- Un run fusionné sans KO de cohérence va au bout ; la synthèse archivée a l'empreinte du fichier de la phase 1.
- Des KO de cohérence arrêtent le run : statut `halted`, aucune étape de catégorisation démarrée, aucun manifeste.
- `continue` : une seule reprise ; refus si la synthèse a changé ; le run finit `succeeded` avec les KO acceptés
  tracés.
- Une source Q-1 remplacée pendant la phase 1 n'est pas lue.
- Redémarrage du serveur : un run `halted` n'est pas balayé ; un run interrompu en phase 1 ou 2 passe en échec.
- Catégorisation seule (synthèse fournie) : comportement actuel inchangé.
- Isolation par processus : les deux phases tournent dans le même processus enfant.

## 9. Décisions prises par défaut (à valider)

1. L'identifiant du contrôle fusionné est `manual_entries_categorization`.
2. L'enrichissement est référencé, pas recopié : le contrôle `od_data_generation` reste dans le catalogue comme
   paramétrage de l'enrichissement.
3. La porte s'arrête dès qu'une règle `ko` de l'enrichissement touche une ligne ; les règles `pending` ne bloquent
   pas.
4. « Continuer quand même » est ouvert à qui peut lancer le contrôle.
5. La catégorisation seule reste possible côté back (synthèse fournie), sans entrée dédiée dans l'écran.

## 10. Questions pour le PO

1. Après un arrêt, veut-il bien les deux actions (relancer, continuer quand même) ? Qui peut continuer ?
2. Le contrôle d'enrichissement doit-il disparaître du catalogue pour le métier ?
3. Libellés des étapes.
4. Liste exacte des contrôles de cohérence (lot 2), et leur périmètre : toute la synthèse, ou seulement les lignes
   FDI que la catégorisation traite ? Tant que cette liste n'est pas en place, les règles actuelles de l'OD
   arrêteraient presque tous les runs : le lot 1 est livré avec un premier jeu de règles à valider avec lui.
5. Le tableau unique ne montre que les lignes FDI (voir 7.6). Est-ce bien ce qu'il attend ?

## 11. Laissé au développeur

Noms internes, forme exacte de `transform_metrics.fusion` et `enrichment`, découpage en commits, rattachement du
suivi MLflow de la phase 1, détail de l'acquisition de la capacité d'audit en isolation par processus (aujourd'hui
prise au lancement à partir du manifeste).
