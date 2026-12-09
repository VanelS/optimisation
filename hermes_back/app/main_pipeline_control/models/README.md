# `models/` — le schéma d'un contrôle

`control_params.py` valide un `control_params.json` entier. **Module pur** : Pydantic
uniquement, aucun effet de bord.

## Ce qui est validé ici l'est au BUILD

C'est-à-dire **avant qu'une seule ligne de donnée soit lue**. Découvrir une faute de frappe
après que trois nœuds ont tourné, c'est payer le travail pour rien et laisser des artefacts
orphelins.

`extra="forbid"` et `frozen=True` partout : une faute de frappe dans une clé de JSON doit
**échouer**, pas être ignorée en silence.

## Deux vérifications ne peuvent PAS s'y trouver

L'existence des colonnes visées par les règles et des `identity_columns` **après
transformation** exige la donnée. Elles sont faites au dry-run, et le nœud 3 échoue
bruyamment sinon. La spécification ne prétend donc pas que « toute erreur est levée au
build » : le dire faussement conduirait à croire qu'un contrôle validé ne peut plus
échouer.

## Deux détails qui ont coûté cher

**Le champ `version` n'existe pas dans le document.** Il vivait en double — dans le nom de
fichier `v003.json` **et** dans un champ interne — sans règle de cohérence, et c'était le
champ interne qui partait dans MLflow. Un agent recopiant l'exemple avec `"version": "v003"`
faisait écrire `v001.json` et **étiqueter tous les runs v003**. La version vient désormais
du **nom de fichier**, point.

**`value` porte un littéral, `other_column` un nom de colonne.** Les deux vivaient dans
`value` : Pydantic ne pouvait pas trancher, et un contrôle où une colonne s'appelle « 1000 »
devenait ambigu.
