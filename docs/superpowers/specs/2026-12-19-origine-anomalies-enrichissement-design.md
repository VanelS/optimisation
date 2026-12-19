# Origine des anomalies de l'enrichissement : conception

Date : 2026-12-19. Suite du lot 1 de la fusion (`2026-12-18-fusion-ecritures-manuelles-design.md`), sur la même
branche `feat/fusion-ecritures-manuelles`. C'est le point « origine de chaque anomalie » du lot 2.

## 1. Intention

Aujourd'hui un contrôle de l'enrichissement dit « PCI manquant, 142 KO » et s'arrête là. Le métier ne sait pas quoi
en faire : est-ce un fichier d'entrée à corriger, un référentiel à compléter, ou une erreur de notre traitement ?
Le PO le dit dans l'enregistrement : un KO demande une action au métier, donc il faut dire d'où il vient (« quel
fichier, quelle information manquante », ou « un calcul de l'application »).

Pour chaque contrôle en anomalie, l'application dit :

1. **le fichier d'entrée concerné** (celui déposé au lancement) ;
2. **l'opération** qui a produit le trou (quelle valeur a été cherchée, dans quelle colonne) ;
3. **ce qu'il y a à faire**, et qui le fait (le métier, ou l'équipe Hermès) ;
4. **combien d'écritures** par cause, et **quelles valeurs** sont en cause (les comptes absents, les sections
   inconnues…), pour corriger le fichier sans chercher.

## 2. Objectifs

- Chaque écriture en anomalie sur une colonne enrichie reçoit une cause et une seule.
- La carte d'arrêt d'un run fusionné montre, sous chaque contrôle bloquant, ses causes avec fichier, opération,
  action, nombre d'écritures et valeurs.
- Un fichier téléchargeable liste toutes les valeurs à corriger, par fichier.
- La même information est visible sur un run OD lancé seul.

Hors périmètre : la liste des contrôles de cohérence eux-mêmes (elle reste une proposition à valider par le PO),
le contrôle final, les fichiers d'audit, la cause affichée ligne par ligne dans le tableau (voir §9).

À éviter :

- une aide au diagnostic qui fait échouer un enrichissement valide ;
- un changement du format de `synthese_od.csv` (livrable du métier et entrée de la catégorisation) ;
- une cause affirmée sans preuve : ce qui n'est pas expliqué est dit « non expliqué », pas attribué au métier.

## 3. Ce que fait le traitement aujourd'hui (lu dans `od_data_generation.py`)

Chaque colonne enrichie vient d'une recherche d'une valeur de l'écriture dans un fichier de référence. Quand la
recherche ne donne rien, la colonne vaut `Missing`.

| Colonne contrôlée | Valeur cherchée (fichier des écritures) | Fichier de référence, colonne |
|---|---|---|
| `Entry_Type` | `Accounting_Application` | `mapping_app_passage`, `Accounting_Application` → `Entry_Type` |
| `Management_Application_Description` | `Management_Application` | `mapping_app_description` |
| `Department` (écritures manuelles) | `Operator_ID` | `mapping_user_department`, `ID_Letter` ou `ID_Number` → `Department` |
| `PCI_Classification`, `Is_PCI_Excluded`, `Account_Typology` | `PCI` | `accounts` (`Code`, `Accounts type`), complété par `mapping_pci_exception` |
| `Section_T_NT` | section déduite de `Activity` | `perimeters` (`Section`, `Service`), `excluded_sections`, `mapping_section_exception` |
| `BU3_BU5_ShortName` | section, puis BU de la section | `perimeters` (`Business unit 3`, `Bu 5 - domain`), puis `mapping_bu_agr` |

Trois règles du traitement produisent aussi `Missing` alors que la recherche a abouti : un compte `566` ou un compte
qui ne commence pas par un chiffre n'a pas de classification par défaut ; un compte dont le libellé contient « IFT »
et « En-cours/Emprunt », sans cause d'exception renseignée, a `Is_PCI_Excluded` à `Missing`.

Trois constats faits en lisant, que cette conception ne change pas :

- le département ne dépend pas des annuaires (`directory_windows`, `directory_people`) : ils ne donnent que le nom
  de l'opérateur. La proposition du lot 1 disait le contraire, elle est corrigée dans `prompt_ihm_lignes` ;
- une écriture dont la section est inconnue de `perimeters` n'est pas signalée par le contrôle BU (sa BU est vide,
  pas `Missing`) : seul le contrôle de section la voit ;
- la synthèse ne garde pas les sections « NT » : dans la synthèse, un écart de section est toujours un `Missing`.

### Ce que confirme la définition réelle (`od_data_generation` v002, photos du 2026-12-19)

- Les règles y portent des noms français, toutes au statut `ko` : `section_non_referencee` (`Section_T_NT`
  différent de `T`), `pci_manquant`, `type_entree_manquant`, `departement_manquant`, `bu_manquante`,
  `description_application_manquante`. `process_control` a `identity_columns: ["Key"]` et `default_status: "ok"`.
- `pci_manquant` teste trois colonnes à la fois : `PCI_Classification`, `Is_PCI_Excluded` et `Account_Typology`
  (`ne STANDARD`). Un seul nom de contrôle recouvre donc des causes très différentes : c'est le cas d'usage.
- Les référentiels sont des classeurs Excel (`mode: xlsx`, une feuille par source), les écritures un CSV. Une valeur
  « écrite autrement » entre les deux (zéros de tête, `.0`) est donc un cas réaliste.
- Chaque source a une `instruction` qui dit de quel export il s'agit (« Export français eMatch de la liste des
  comptes… ») : un texte utile à montrer plus tard à côté du nom de la source.

## 4. Approches considérées

**A. Diagnostic en fin de traitement OD (retenue).** Une fonction pure relit, pour les écritures en anomalie, les
tables que le traitement a déjà en mémoire (écritures, fichiers de référence, référentiels construits) et classe
chaque écriture. Résultat : un résumé dans les métriques du run et un fichier de détail. Le traitement lui-même
n'est pas modifié, sauf trois lignes d'appel à la fin. Coût : la cause n'est pas une colonne du tableau.

**B. Colonnes de cause posées pendant l'enrichissement.** Chaque recherche écrirait sa cause sur la ligne. Avantage :
la cause est filtrable dans le tableau. Écartée : huit colonnes de plus dans `synthese_od.csv`, et une dizaine de
modifications dans un traitement qui reproduit EasyMorph pas à pas et que tu reportes à la main.

**C. Diagnostic à la lecture, depuis les fichiers de contrôle.** Écartée : sans les fichiers de référence, on ne peut
pas distinguer « absent du fichier » de « présent mais vide ».

## 5. Conception

### 5.1 Les causes

Pour une écriture en anomalie sur une colonne, la première condition vraie donne la cause :

| Code | Ce que ça veut dire | Qui agit |
|---|---|---|
| `key_empty` | la valeur cherchée est vide dans le fichier des écritures | métier : fichier des écritures |
| `key_format` | la valeur existe dans le fichier de référence, mais écrite autrement (espace, casse, zéros de tête, `.0`) | équipe Hermès |
| `key_absent` | la valeur n'existe pas dans le fichier de référence | métier : compléter le fichier |
| `value_empty` | la valeur existe, mais la colonne attendue est vide sur sa ligne | métier : compléter le fichier |
| `processing_rule` | une règle du traitement donne `Missing` (compte 566, compte non numérique, IFT) | métier : renseigner l'exception dans `mapping_pci_exception` |
| `business_value` | la donnée est présente et n'est pas celle attendue (typologie de compte non standard) | métier : constat à vérifier |
| `unexplained` | rien de ce qui précède : le fichier contient la valeur, le résultat ne l'a pas | équipe Hermès |

Quatre yeux (`Validator_ID`) : `validator_empty` (validateur vide) et `same_operator` (validateur = opérateur),
tous deux dans le fichier des écritures.

Précisions par colonne :

- `PCI_Classification`, `Is_PCI_Excluded` : fichier de référence = `accounts` et `mapping_pci_exception` réunis. Un
  compte absent des deux est `key_absent` sur `accounts`.
- `Account_Typology` : compte connu seulement de `mapping_pci_exception` → `key_absent` sur `accounts` ; `Accounts
  type` vide → `value_empty` ; autre valeur que `STANDARD` → `business_value`, avec la typologie trouvée.
- `Section_T_NT` : la valeur cherchée est la section déduite de l'activité (l'activité entière si elle commence par
  « AA », sinon ses caractères 3 à 5). Activité vide → `key_empty` ; section absente de `perimeters` → `key_absent` ;
  section présente mais `Service` vide → `value_empty`.
- `BU3_BU5_ShortName` : BU de la section vide dans `perimeters` → `value_empty` sur `perimeters` ; BU absente de
  `mapping_bu_agr` → `key_absent` sur `mapping_bu_agr` ; libellé court vide → `value_empty` sur `mapping_bu_agr`.
- `Department` : seulement pour les écritures manuelles (les autres prennent leur application de gestion).

### 5.2 Back

Nouveau module `transform/od_anomaly_origins.py`, sans dépendance au reste : `diagnose(synthesis, sources)` rend le
résumé et la table de détail. Les causes se cherchent dans les fichiers déposés, tels que le traitement les a lus :
ce sont eux que le métier corrige.

Appel en fin de `od_data_generation.build` : le résumé va dans les métriques (`anomaly_origins`), la table de détail
dans les artefacts sous `control_anomaly_origins`. Le nœud d'action écrit déjà tout artefact `control_*` en CSV :
le fichier `anomaly_origins.csv` apparaît sans autre changement. Si le diagnostic lève une erreur, elle est
journalisée et le run continue sans origine.

Résumé, borné pour rester léger dans la ligne du run (dix valeurs par cause au plus, le reste est dans le fichier) :

```json
"anomaly_origins": {
  "version": 1,
  "columns": {
    "PCI_Classification": {
      "n_rows": 142,
      "origins": [
        {"code": "key_absent", "source": "accounts", "source_column": "Code", "key_column": "PCI",
         "n_rows": 120, "n_values": 3, "values": [{"value": "60512000", "n_rows": 100}]},
        {"code": "processing_rule", "rule": "pci_566", "source": "mapping_pci_exception",
         "source_column": "PCI_Classification", "key_column": "PCI", "n_rows": 22, "n_values": 1, "values": []}
      ]
    }
  }
}
```

Fichier `anomaly_origins.csv` : une ligne par colonne contrôlée, cause et valeur, avec le fichier, la colonne et le
nombre d'écritures. C'est la liste de ce qu'il faut corriger, triable par fichier.

Pour rattacher une cause à un contrôle : `GET /executions/{id}/rules-summary` gagne un champ facultatif `columns`,
les colonnes que la règle teste (lues dans la définition exécutée, comme `expected_value`). Le front affiche, sous
une règle, les origines de ses colonnes. Aucun nom de règle n'est écrit en dur : la vraie définition OD peut nommer
ses règles comme elle veut.

Pour un run fusionné, les métriques de l'enrichissement sont déjà gardées et rendues par l'API
(`transform_metrics.enrichment.transform_metrics`) : rien à ajouter côté fusion.

### 5.3 Écran

Sous chaque contrôle listé dans la carte d'arrêt (et dans la carte « Règles » d'un run OD seul), ses causes, la
plus grosse d'abord. Pour chacune :

```
120 écritures · 3 comptes absents de « accounts » (Comptes_2026-12.xlsx)
Recherche du compte de l'écriture (PCI) dans la colonne Code.
À faire : ajouter ces comptes au fichier, puis relancer.
60512000 (100)   70611000 (15)   60650000 (5)
```

- le nom du fichier réellement déposé pour ce run est affiché à côté du nom de la source ;
- chaque cause dit qui agit : « À corriger dans vos fichiers », « Constat à vérifier » (typologie non standard,
  quatre yeux : la donnée est là) ou « Pour l'équipe Hermès » (`key_format`, `unexplained`) ;
- sur un run arrêté, toutes les règles bloquantes en KO sont listées (plus seulement les cinq premières), et les
  deux boutons de la carte d'arrêt passent au-dessus de cette liste, devenue longue ;
- au-delà de dix valeurs : « et N autres », avec le lien vers `anomaly_origins.csv` ;
- un lien « Télécharger la liste des valeurs à corriger » dans la carte d'arrêt.

Les textes (opération, action) sont dans les fichiers de traduction du front, par code de cause : le PO peut les
faire évoluer sans toucher au back.

### 5.4 Limite assumée

Une écriture en KO sur plusieurs contrôles n'est comptée que dans le premier par le moteur de règles, alors que les
origines comptent toutes les écritures en anomalie sur la colonne. Les deux nombres peuvent donc différer de
quelques unités. L'écran écrit « écritures concernées » pour les origines.

## 6. Tests attendus

- Back : une cause par cas et par colonne, sur de petites tables ; résumé borné ; un jeu OD complet passe par `build`
  et rend métriques et artefact ; un diagnostic en erreur ne fait pas échouer `build` ; `columns` dans
  `rules-summary`.
- Front : rattachement règle → colonnes → origines, ordre, textes fr et en, affichage sous une règle, lien de
  téléchargement ; démo regardée en capture.

## 7. Décisions prises par défaut (à valider)

1. Le diagnostic est calculé en fin de traitement OD, pas ligne à ligne.
2. `synthese_od.csv` ne change pas ; un nouveau fichier `anomaly_origins.csv`.
3. Les textes d'action sont rédigés par moi en première version, à relire par le PO.
4. « Écrite autrement » et « non expliqué » sont attribués à l'équipe Hermès, pas au métier.
5. La typologie de compte non standard est présentée comme un constat métier, pas comme un trou de données.

## 8. Ce que tu auras à reporter dans ton back

- un nouveau fichier à copier : `transform/od_anomaly_origins.py` ;
- trois lignes à la fin de `build` dans `od_data_generation.py` ;
- le champ `columns` dans `RuleSummary` (`app/api/schemas.py`) et sa valeur dans `rules_summary`
  (`app/api/executions.py`).

## 9. Suite possible

La cause sur chaque ligne (une colonne « Origine » dans les fichiers de contrôle `pci.csv`, `section.csv`… et dans
le tableau), si le métier veut filtrer les écritures par cause.
