# Enchaînement enrichissement OD → catégorisation des écritures manuelles

Design validé par Vanel le 2026-12-18.

## Intention

Le métier lance l'enrichissement OD (`od_data_generation`), télécharge `synthese_od.csv` dans ses sorties, puis le
redépose tel quel comme source `synthese_od` de la catégorisation (`manual_entries_categorization`). Le but est de
supprimer ce va-et-vient : au lancement de l'OD, une case « Lancer la catégorisation à la suite » ; si l'OD réussit,
la catégorisation démarre seule avec ce fichier.

## Objectifs

- Aucune perte d'information : la catégorisation lit exactement les octets du `synthese_od.csv` écrit par l'OD, avec
  les options de lecture du dépôt manuel (`;`, `utf-8-sig`). Même empreinte SHA-256 des deux côtés.
- Deux exécutions distinctes, chacune avec ses sorties, son audit, ses évaluations, son historique.
- Provenance tracée dans les deux sens (run OD ↔ run de catégorisation), affichée sur les deux pages d'exécution.

## Non-objectifs

- Fusionner les deux briques en un seul contrôle.
- Relancer la catégorisation quand on relance un OD.
- Bouton « Lancer la catégorisation à partir de ce run OD » (lot 3 éventuel, hors de ce design).

## Anti-objectifs

- Une catégorisation lancée sur un Q-1 ou une version que personne n'a choisis.
- Deux catégorisations pour un même run OD.
- Un échec de l'enchaînement qui ferait échouer ou altérerait le run OD.

## Approches considérées

1. Choisir un run OD comme source au lancement de la catégorisation : garde la pause humaine, mais pas un seul clic.
2. **Retenue** : enchaînement automatique à la fin de l'OD, demandé au lancement de l'OD. Un clic, sans perte.
3. Fusion des deux briques : perd l'audit séparé et la relance seule de la catégorisation ; grosse refonte.

## Décisions

1. Les autres sources de la catégorisation (en pratique `synthese_od_q1`) sont déposées au lancement de l'OD, jamais
   reprises d'un ancien run. Le mapping n'est pas demandé : règles de l'application (`rules_source = inline`).
2. Version et règles de catégorisation figées au lancement de l'OD (version courante, sauf choix explicite).
3. Même auteur, même date de contrôle, même période que l'OD.
4. Relancer un OD ne relance pas la catégorisation.
5. Si l'enchaînement ne démarre pas, le repli est le processus manuel actuel.

## Contrat

`POST /api/controls/od_data_generation/executions` accepte un champ facultatif `chain` :

```json
{"chain": {"control_id": "manual_entries_categorization", "version": "v012",
           "sources": {"synthese_od_q1": "q1.xlsx"}, "source_options": {}}}
```

- Accepté seulement pour l'OD vers la catégorisation ; sinon 422.
- `sources` ne contient pas `synthese_od` (fournie par l'OD) ; la demande est validée avant le démarrage de l'OD
  (sources requises, confinement, existence, règles de l'application) : refus en 422, l'OD ne part pas.
- Champ facultatif : rétro-compatible.

## Fonctionnement

- La demande validée est stockée dans les métriques du run OD (`transform_metrics.chain`, statut `pending`).
- À la fin du run OD, côté serveur (thread et processus séparé) :
  - OD en échec : `chain.status = skipped`, rien n'est lancé ;
  - OD réussi : réservation atomique (`pending` → `launching`), puis `submit` de la catégorisation avec
    `synthese_od` = le `synthese_od.csv` du run OD, options de lecture `;` / `utf-8-sig`, autres sources de la
    demande ; la capture de la catégorisation archive le fichier avec son empreinte ;
  - succès : `chain.status = launched`, `chain.run_id` ; la catégorisation porte `chained_from` (run OD) ;
  - refus : `chain.status = refused`, `chain.error` (motif lisible), le run OD reste intact.
- Événements d'historique `chain_launched` / `chain_refused` sur le run OD, `chained_from_od` sur la catégorisation.
- Au démarrage du serveur, un enchaînement `pending` dont l'OD est terminé est repris (même réservation atomique).

## Front

- Tiroir de lancement de l'OD : case « Lancer la catégorisation à la suite », version et règles affichées, dépôt des
  sources de la catégorisation hors `synthese_od` et mapping, mêmes contrôles que le dépôt habituel.
- Page d'exécution OD : « Catégorisation lancée à la suite : run X » (lien) ou « non lancée : motif ».
- Page d'exécution de catégorisation : « Synthèse issue de l'enrichissement OD run Y » (lien).
- Démo et libellés fr / en.

## Laissé au développeur

Noms internes, emplacement exact du point de déclenchement, forme du stockage dans `transform_metrics`, découpage en
commits ; aucun fichier protégé ne doit être modifié (s'il le fallait, demander la validation d'abord).
