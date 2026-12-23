# Étape 16 : données ouvertes, documentation dbt et non-régression

## Ce qui est publié

| Adresse sur le site | Contenu |
|---|---|
| `donnees/index.html` | Catalogue : fichiers, lignes, taille, colonnes, licences, exemples de lecture |
| `donnees/geo/*.parquet` | Tables principales en GeoParquet : `fct_detections`, `fct_mailles_jours`, `agg_episodes` (points), `fct_incendies_declares` (version transformée par l'auteur du projet, feux croisés avec les détections, centre de la commune), `dim_departements` (contours) |
| `donnees/geo/catalogue.json` | Le même catalogue, lisible par une machine |
| `dbt/index.html` | Documentation dbt : modèles, colonnes, tests et schéma de lignée, en un seul fichier |

Commande : `uv run feux-donnees-ouvertes --publication data/publication --sortie site`, après `feux-site`. Le pipeline quotidien la lance juste avant la mise en ligne.

## Décisions

**GeoParquet sans l'extension spatiale.** DuckDB 2.0 a un type `GEOMETRY` dans son cœur : un point construit depuis le WKT, ou un contour lu depuis le GeoJSON, est écrit en WKB avec les métadonnées `geo` (version, encodage, type, emprise). Pas de dépendance nouvelle, et l'étape tourne aussi là où l'extension spatiale ne se télécharge pas.

**À partir de la publication, pas de la base.** Les fichiers n'existent que si la porte de qualité a laissé passer les données, comme le reste du site.

**Documentation dbt statique.** `dbt docs generate --static` produit un seul fichier HTML qui contient le manifeste et le catalogue : il s'ouvre sans serveur. Si sa génération échoue, le site est publié sans elle (avertissement dans le journal).

**Non-régression des chiffres clés.** Les tests dbt vérifient la cohérence d'une table, pas qu'elle a gardé toutes ses lignes. Avant chaque publication, `non_regression.py` mesure :
- les lignes de chaque table métier, les feux probables et les mailles-jours des grands feux (des stocks : l'historique ne se perd pas) ;
- la part de feux probables, la part des feux déclarés vus et la part de leur surface (des parts).

Comparés à la dernière publication (table `meta.chiffres_cles`, sauvegardée avec la base) :

| Variation | Effet |
|---|---|
| Stock en baisse de plus de 1 % | publication bloquée, issue d'alerte |
| Stock en hausse de plus de 25 % | alerte (normal pendant un rattrapage) |
| Part qui bouge de plus d'un point | alerte |

Le résultat est une étape `non_regression` de l'observabilité (rapport du run, page Santé) et les valeurs sont copiées dans le manifeste (`chiffres_cles`). Une baisse voulue (nouvelle règle de qualification) s'accepte une fois : lancement manuel du « Pipeline quotidien » avec la case « accepter_baisse », ou `FEUX_ACCEPTER_BAISSE=1` en local.

## Limites

- Le premier passage n'a pas de référence : il enregistre les chiffres sans rien comparer.
- La génération de la documentation dbt et le GeoParquet sur les vrais modèles ne sont vérifiés qu'en CI (extension spatiale indisponible dans mon bac à sable).

**BDIFF.** Source : [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (ministère de l'Agriculture et IGN), [fiche data.gouv.fr](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff). Licence Ouverte 2.0 selon data.gouv.fr, confirmation demandée à l'IGN. Les feux 2006-2025 ont été exportés le 11 décembre 2026. `fct_incendies_declares` et `agg_bdiff_detection` sont des versions transformées par l'auteur du projet ; les CSV `data/bdiff/` restent inchangés.
