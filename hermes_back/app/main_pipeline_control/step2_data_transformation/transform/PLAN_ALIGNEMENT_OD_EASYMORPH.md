# Plan de correction — Alignement Python `od_data_generation.py` sur EasyMorph

> **Objectif** : Que le code Python produise exactement le même résultat que le fichier EasyMorph `EasyMorph_ManualEntries_Data_ALL.morph` sur les mêmes données d'entrée.
>
> **Fichier Python cible** : `od_data_generation.py`
>
> **Date** : 21/09/2026

---

## Synthèse

| Priorité | Correction | Effort | Risque régression |
|----------|------------|--------|-------------------|
| 1 | **D5** — Casse Is_PCI_Excluded | Trivial (1 ligne) | Faible |
| 2 | **M4** — Défaut "Missing" eMatch | Trivial (3 lignes) | Faible |
| 3 | **D6** — Macro_Category / Submacro_Category | Simple (5 lignes) | Faible |
| 4 | **D8** — Agrégation operator_validator | Moyen (15 lignes) | Moyen |
| 5 | **D2** — Perimeter FullJoin | Simple (1 ligne + vérif) | Moyen |
| 6 | **D1/D3** — PCI FullJoin + Lookups clé simple | Complexe (refactoring ~30 lignes) | Élevé |
| 7 | **M5** — Filtrage périmètres orphelins | À évaluer selon D2 | Faible |
| — | **D4** — Règle IFT | Annulé après analyse | — |
| — | **D7** — KEY_Categorization | Annulé (colonnes supprimées) | — |
| — | **M1, M2, M3** | Pas de correction nécessaire | — |

**Total** : 6 corrections effectives, dont 2 triviales, 2 simples, 1 moyenne, 1 complexe.

---

## Correction D5 — Casse du filtre Is_PCI_Excluded dans `_synthesis_mask`

**Priorité** : 1 (trivial, haut impact potentiel)

**Fichier** : `od_data_generation.py` ligne 501

**Problème** : EasyMorph compare `[Is_PCI_Excluded]<>"True"` (exactement la chaîne `"True"` avec T majuscule). Python fait `.str.lower().eq("true")` ce qui matche aussi `"TRUE"`, `"true"`, `"tRuE"`, etc.

**Référence EasyMorph** : Module 2, table `OD Final`, action 2 (filtre de synthèse), `.morph` ligne 916.

**Correction** :

Ligne 501, remplacer :
```python
& ~_text(df["Is_PCI_Excluded"]).str.lower().eq("true")
```
par :
```python
& ~_text(df["Is_PCI_Excluded"]).eq("True")
```

---

## Correction M4 — Défaut "Missing" pour eMatch corrections

**Priorité** : 2 (trivial)

**Fichier** : `od_data_generation.py` lignes 601-622

**Problème** : EasyMorph met `"Missing"` comme valeur par défaut pour les 3 lookups eMatch (actions 4-6 de `OD Final`). Python laisse `NaN` pour les non-matchés.

**Référence EasyMorph** : Module 2, table `OD Final`, actions 4-6 (LookupAction avec `DefaultValue="Missing"`), `.morph` lignes 928-936.

**Correction** :

Ajouter après le renommage eMatch (après la ligne 622, avant le contrôle de doublons ligne 624) :
```python
for col in ("Correction_Status_Label", "Correction_Category", "Correction_Type_Detail"):
    if col in synthesis.columns:
        synthesis[col] = synthesis[col].fillna(MISSING)
```

---

## Correction D6 — Colonnes Macro_Category et Submacro_Category absentes

**Priorité** : 3 (simple)

**Fichier** : `od_data_generation.py` — dans la fonction `build()`, après le merge eMatch

**Problème** : EasyMorph (action 9 de `OD Final`) calcule :
```
Macro_Category = if([Department]="FDI","Missing","")
Submacro_Category = if([Department]="FDI","Missing","")
```
Ces colonnes sont absentes du Python.

**Référence EasyMorph** : Module 2, table `OD Final`, action 9 (AddColumnsAction), `.morph` lignes 950-959.

**Correction** :

Ajouter après la correction M4 (et avant le contrôle de doublons ligne 624) :
```python
# Colonnes de catégorisation — iso EasyMorph OD Final action 9
is_fdi = _text(synthesis["Department"]).eq("FDI")
synthesis["Macro_Category"] = pd.Series("", index=synthesis.index)
synthesis.loc[is_fdi, "Macro_Category"] = MISSING
synthesis["Submacro_Category"] = pd.Series("", index=synthesis.index)
synthesis.loc[is_fdi, "Submacro_Category"] = MISSING
```

---

## Correction D8 — Control_Operator_Validator : agrégation manquante

**Priorité** : 4 (moyen)

**Fichier** : `od_data_generation.py` lignes 530-535

**Problème** : EasyMorph agrège les résultats par `(Management_Application, Accounting_Application, Validator_ID, Operator_ID, Entry_Type, Operator_Name, Is_OK)` et compte le nombre d'écritures (`Nb_Entries`), puis filtre `Is_OK = FALSE`. Python retourne les lignes brutes sans agrégation.

**Référence EasyMorph** : Module 2, table `Control_Operator_Validator`, actions 2-7, `.morph` lignes 557-598.

**Correction** :

Remplacer les lignes 530-535 par :

```python
ov_data = full_data if full_data is not None else df
operator = ov_data["Operator_ID"].fillna("").astype(str)
validator = ov_data["Validator_ID"].fillna("").astype(str)
pre_filter = operator.ne("") & operator.ne(" ") & operator.ne("batch")
is_ok = operator.ne(validator) & validator.ne(" ") & validator.ne("")

ov_filtered = ov_data.loc[pre_filter].copy()
ov_filtered["Is_OK"] = is_ok.loc[pre_filter]

# Agrégation iso EasyMorph actions 4-6
group_cols = [
    c
    for c in [
        "Management_Application",
        "Accounting_Application",
        "Validator_ID",
        "Operator_ID",
        "Entry_Type",
        "Operator_Name",
        "Is_OK",
    ]
    if c in ov_filtered.columns
]
if group_cols and "Key" in ov_filtered.columns:
    aggregated = ov_filtered.groupby(group_cols, dropna=False).agg(Nb_Entries=("Key", "count")).reset_index()
    controls["operator_validator"] = aggregated.loc[~aggregated["Is_OK"]].copy()
else:
    controls["operator_validator"] = ov_filtered.loc[~ov_filtered["Is_OK"]].copy()
```

**Note** : Vérifier que les consommateurs en aval du contrôle `operator_validator` s'attendent à des lignes agrégées ou brutes. Si d'autres parties du pipeline exploitent ce contrôle, adapter en conséquence.

---

## Correction D2 — Perimeter Section Exception : FullJoin → Left Join

**Priorité** : 5 (simple, risque moyen)

**Fichier** : `od_data_generation.py` ligne 264

**Problème** : EasyMorph fait un **FullJoin** avec `Mapping_Section_Exception` sur Section. Le Python fait un **left join**. Les exceptions de section sans correspondance de périmètre existant sont perdues en Python.

**Référence EasyMorph** : Module 1, groupe Perimeter, table `Perimeter_List_All_WithoutMajorDuplicates`, action 7 (MergeAction FullJoin), `.morph` lignes 409-425.

**Correction** :

Ligne 264, remplacer :
```python
result = result.merge(exceptions[["Section", *override_columns]], how="left", on="Section", suffixes=("", "_override"))
```
par :
```python
result = result.merge(exceptions[["Section", *override_columns]], how="outer", on="Section", suffixes=("", "_override"))
```

**Vérification post-correction** :
- S'assurer que la logique `ifempty(override, original)` des lignes 265-270 reste correcte avec les lignes orphelines (sections d'exception sans périmètre existant)
- Vérifier que le contrôle d'unicité ligne 289 (`_unique(result.loc[has_section], ["Section"], ...)`) gère correctement les nouvelles lignes

---

## Correction D1/D3 — PCI FullJoin + Lookups clé simple

**Priorité** : 6 (complexe, risque élevé)

**Fichier** : `od_data_generation.py` lignes 133-183

**Problème** : Le FullJoin EasyMorph (action 2 de `PCI List`) utilise la double clé `(Code=PCI, Accounts type=PCI_Typology)` et ramène **uniquement** `Exception_root_cause`. Les colonnes `Is_PCI_Excluded` et `PCI_Classification` sont ensuite ramenées par **deux Lookups séparés sur clé simple** `Code=PCI` (actions 3 et 4). En Python, tout est fait en un seul merge left sur double clé.

**Référence EasyMorph** :
- Action 2 (FullJoin) : `.morph` lignes 112-120
- Action 3 (Lookup Is_PCI_Excluded sur Code=PCI) : `.morph` lignes 121-123
- Action 4 (Lookup PCI_Classification sur Code=PCI) : `.morph` lignes 124-126

**Correction** :

Refactoriser la section lignes 153-177 de `_build_pci()`. Remplacer le bloc `if "PCI_Typology" in exceptions.columns:` par 3 étapes distinctes :

```python
if "PCI_Typology" in exceptions.columns and "Account_Typology" in pci.columns:
    # Étape 1 : FullJoin (outer) sur double clé — ramène SEULEMENT Exception_root_cause
    _unique(exceptions, ["PCI", "PCI_Typology"], "mapping_pci_exception")
    root_cause_cols = [c for c in ["Exception_root_cause"] if c in exceptions.columns]
    if root_cause_cols:
        selected = exceptions[["PCI", "PCI_Typology", *root_cause_cols]].copy()
        pci = pci.merge(
            selected,
            how="outer",
            left_on=["PCI", "Account_Typology"],
            right_on=["PCI", "PCI_Typology"],
        )
        pci = pci.drop(columns="PCI_Typology", errors="ignore")

    # Étape 2 : Lookup Is_PCI_Excluded sur clé simple PCI (premier match)
    if "Is_PCI_Excluded" in exceptions.columns:
        exc_lookup = exceptions.drop_duplicates(subset=["PCI"])[["PCI", "Is_PCI_Excluded"]]
        pci = pci.merge(exc_lookup, how="left", on="PCI", suffixes=("", "_exc"))
        if "Is_PCI_Excluded_exc" in pci.columns:
            pci["Is_PCI_Excluded"] = pci["Is_PCI_Excluded_exc"]
            pci = pci.drop(columns="Is_PCI_Excluded_exc")

    # Étape 3 : Lookup PCI_Classification sur clé simple PCI (premier match)
    if "PCI_Classification" in exceptions.columns:
        exc_lookup = exceptions.drop_duplicates(subset=["PCI"])[["PCI", "PCI_Classification"]]
        pci = pci.merge(exc_lookup, how="left", on="PCI", suffixes=("", "_exc"))
        if "PCI_Classification_exc" in pci.columns:
            pci["PCI_Classification"] = pci["PCI_Classification_exc"]
            pci = pci.drop(columns="PCI_Classification_exc")
else:
    # Branche existante clé simple — inchangée
    _unique(exceptions, ["PCI"], "mapping_pci_exception")
    pci = pci.merge(exceptions[["PCI", *exception_columns]], how="outer", on="PCI")
```

**Note** : Le `how="left"` de la branche `else` (ligne 166) doit aussi passer en `how="outer"` pour reproduire le FullJoin EasyMorph.

**Vérification post-correction** :
- Exécuter sur un jeu de données réel et comparer le nombre de lignes du PCI List
- Vérifier qu'aucune ligne PCI n'est perdue ou dupliquée
- Comparer les valeurs `Is_PCI_Excluded` et `PCI_Classification` avec la sortie EasyMorph

---

## Correction M5 — Filtrage périmètres orphelins

**Priorité** : 7 (à évaluer)

**Fichier** : `od_data_generation.py` ligne 427

**Problème** : Python filtre `perimeters_for_lookup = perimeters.loc[_text(perimeters["Section"]).ne("")]` avant les lookups entity et section. EasyMorph ne fait pas ce filtrage explicite.

**Référence EasyMorph** : Module 2, table `Synthèse_OD.csv`, actions 19-22 (Lookups sur Perimeter_List_All_WithoutMajorDuplicates), `.morph` lignes 1296-1329.

**Recommandation** : **Pas de correction nécessaire.** Le lookup EasyMorph ignore naturellement les lignes sans Section valide (pas de match). Le filtrage Python produit le même résultat tout en étant explicite. Cependant, si la correction D2 introduit davantage de lignes orphelines, vérifier que le filtrage reste cohérent.

---

## Corrections annulées

### D4 — Règle IFT Is_PCI_Excluded

**Annulée après analyse.** L'expression EasyMorph force inconditionnellement `"Missing"` dans le cas IFT+En-cours/Emprunt (sans `ifempty`). Le Python fait la même chose (ligne 489 écrase à `MISSING`). Le `_coalesce` de la ligne 479 qui s'exécute avant ne change pas le résultat car la ligne 489 écrase ensuite. Les deux implémentations sont équivalentes.

### D7 — KEY_Categorization_1/2

**Annulée.** Ces colonnes sont calculées puis immédiatement supprimées dans EasyMorph (actions 3 puis 8 de `OD Final`). Elles n'apparaissent pas dans la sortie finale. Inutile de les reproduire en Python.

---

## Corrections jugées non nécessaires

### M1 — PCI : colonnes non filtrées
EasyMorph ne garde que 8 colonnes source avant de construire le PCI List, Python garde toutes les colonnes. Les colonnes supplémentaires ne perturbent pas les lookups en aval et ne changent pas le résultat final.

### M2 — Normalisation accents (NFD vs 28 replace)
Python utilise `str.normalize("NFD")` qui est un surensemble des 28 remplacements manuels EasyMorph. Le résultat est identique pour les données réelles (noms français). La seule divergence possible serait sur des caractères exotiques absents d'un annuaire AD français.

### M3 — Validations strictes Python
Les validations `_unique` et `_required` ajoutées en Python sont une amélioration volontaire. Elles n'impactent pas le résultat quand les données sont propres et détectent des problèmes qu'EasyMorph ignorerait silencieusement.

---

## Stratégie de validation

Après chaque correction :

1. **Test unitaire** : Préparer un jeu de données minimal couvrant le cas corrigé
2. **Test de non-régression** : Exécuter sur les données de production et comparer avec la sortie EasyMorph existante
3. **Comparaison** :
   - Nombre de lignes `full_data` et `synthese_od`
   - Valeurs des colonnes clés (Is_PCI_Excluded, PCI_Classification, Section_T_NT, Department, Operator_Name)
   - Nombre de lignes par contrôle (section, pci, entry_type, department, bu, app_description, operator_validator)
   - Diff colonne par colonne sur un échantillon représentatif
