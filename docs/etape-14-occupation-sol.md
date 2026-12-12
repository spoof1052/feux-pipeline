# Étape 14 : feux agricoles ou feux de végétation naturelle

## Le problème

FIRMS voit tous les feux. La BDIFF ne recense que les feux de forêt (forêts, landes, maquis, garrigues). Une bonne part des épisodes FIRMS sont des brûlages agricoles, qu'aucun feu déclaré ne peut expliquer. Jusqu'ici, le seul moyen de les écarter était un seuil de taille : un « grand feu » compte au moins 5 mailles-jours (étape 11).

## La source

[Corine Land Cover 2018](https://www.statistiques.developpement-durable.gouv.fr/corine-land-cover-0), métropole, publié par le SDES sous Licence Ouverte : 275 380 polygones en Lambert-93, 44 postes, unité minimale de 25 ha.

## La méthode

- `feux-occupation-sol` télécharge le zip (211 Mo, qui contient un 7z), rastérise les polygones à 100 m, puis lit 5 × 5 points dans chaque maille de 0,01°. Résultat : `raw.clc_mailles`, 746 604 mailles, en 46 secondes.
- Interroger les polygones point par point (index spatial shapely) prenait 6 minutes par million de points, car certains polygones ont plus de 200 000 sommets. La rastérisation (rasterio) règle le problème.
- Cinq milieux : forêt (311-313), lande (321-324 et 334 : pelouses, landes, maquis, garrigues, zones incendiées), agricole (2xx, prairies comprises), artificiel (1xx), autre (roches, eau, zones humides).
- `agg_episodes` gagne `part_vegetation_naturelle` (forêt + lande, en moyenne sur les mailles-jours), `part_agricole` et `type_feu` : « végétation naturelle » au-delà de 50 % (variable `vegetation_naturelle_min_part`), « agricole » si les cultures dépassent 50 %, sinon « mixte ou autre ».
- Données statiques : calculées une seule fois, puis gardées dans la base. Étape non bloquante.

## La mesure face à la BDIFF

Épisodes FIRMS de métropole, 2006-2025. Un épisode est « déclaré » si l'une de ses mailles-jours est à moins de 2 km de la commune d'un feu BDIFF, entre 1 jour avant et 3 jours après l'alerte (les règles de l'étape 10, vues côté épisode).

| Filtre | Épisodes gardés | Part déclarée à la BDIFF | Épisodes déclarés gardés | … liés à un feu ≥ 10 ha | … liés à un feu ≥ 100 ha |
|---|---:|---:|---:|---:|---:|
| Aucun | 42 471 | 9,0 % | 100 % | 100 % (1 301) | 100 % (251) |
| Taille ≥ 5 mailles-jours (actuel) | 1 346 | 28,8 % | 10,2 % | 24,6 % | 64,9 % |
| Végétation naturelle | 13 264 | 17,8 % | 62,1 % | 74,6 % | 86,9 % |
| Végétation naturelle et taille ≥ 2 | 5 348 | 23,2 % | 32,6 % | 55,6 % | 78,1 % |
| Végétation naturelle ou taille ≥ 5 | 13 575 | 17,9 % | 63,6 % | 78,0 % | 92,8 % |
| Agricole (écarté) | 24 921 | 4,5 % | 29,2 % | 20,1 % | 10,4 % |

Lecture :

- **59 % des épisodes sont agricoles**, et seuls 4,5 % d'entre eux correspondent à un feu déclaré, à peine plus que le hasard des appariements (2 à 4 %, étape 12).
- **Le seuil de taille est précis mais aveugle** : il garde 3 % des épisodes et rate les trois quarts de ceux liés à un feu déclaré de 10 ha ou plus.
- **L'occupation du sol double la part déclarée** (de 9 % à 17,8 %) tout en gardant 75 % des épisodes liés aux feux de 10 ha ou plus, trois fois plus que le seuil de taille. Combinée au seuil (« ou »), elle retrouve 93 % des épisodes liés à un feu de 100 ha ou plus.
- **Les saisons se séparent** : 65 % des épisodes en végétation naturelle tombent de janvier à avril (écobuage pastoral, surtout dans les Pyrénées), 55 % des épisodes agricoles de juillet à octobre (chaumes, résidus de récolte).
- Pourquoi seulement 17,8 % de déclarés en végétation naturelle : l'écobuage est un brûlage autorisé, rarement déclaré comme incendie. Hypothèse cohérente avec le pic de février-mars, pas encore mesurée département par département.

## Limites

- Un seul millésime (2018) pour 2006-2026 : coupes rases, reboisements et friches récentes sont mal classés.
- L'unité minimale de 25 ha mélange les petites parcelles : une maille de lisière est « mixte ».
- Outre-mer : pas de couche CLC dans ce fichier, `type_feu` reste vide.

## Suite

Le modèle de risque de l'étape 13b pourra ne retenir que les feux de végétation naturelle, plutôt que le seul seuil de taille.
