# Étape 12 : une seconde source, les surfaces brûlées EFFIS

À l'étape 11, 85,1 % des feux déclarés de 100 ha et plus étaient vus par FIRMS. Pour savoir si une autre source en retrouve davantage, j'ai regardé deux candidats : les surfaces brûlées d'EFFIS et la puissance radiative des satellites Meteosat (LSA SAF).

## 1. Le choix de la source

| | EFFIS (surfaces brûlées) | LSA SAF (Meteosat, FRP-Pixel) |
|---|---|---|
| Ce que c'est | contours des cicatrices de feu, tracés depuis MODIS (250 m), VIIRS et Sentinel-2 | points chauds vus depuis l'orbite géostationnaire, toutes les 15 minutes |
| Accès | un fichier, sans compte | compte obligatoire (un secret de plus dans la CI) |
| Volume | un zip de 260 Mo pour toute l'Europe | des centaines de milliers de fichiers HDF5 depuis 2004 |
| Résolution | 250 m ou mieux | 3 km (1 km pour MTG, en démonstration depuis 2025) |
| Licence | CC BY 4.0 | CC BY 4.0 |

**EFFIS est retenu.** LSA SAF n'est pas un outil léger, et un pixel de 3 km est trop grossier pour dire dans quelle commune brûle un feu.

## 2. Le fichier EFFIS

[EFFIS](https://forest-fire.emergency.copernicus.eu/applications/data-and-services) (European Forest Fire Information System) est le service feux de forêt de Copernicus. Sa couche « Burnt Areas » est publiée en shapefile : `effis_layer.zip`, mis à jour deux fois par jour.

- 109 662 contours pour l'Europe, dont 6 817 en France.
- En France, la couche commence en 2016 (28 contours cette année-là, 1 088 en 2022, 1 777 en 2026).
- EFFIS vise les feux d'environ 30 ha et plus. Mais depuis l'ajout de Sentinel-2 il trace aussi des surfaces plus petites : la médiane française est de 14 ha.
- Chaque contour a une date de début (première image où la cicatrice apparaît) et une date de fin (dernière image qui l'agrandit). Ces dates encadrent le feu. Elles ne donnent pas l'heure de l'alerte.
- EFFIS ne distingue pas un incendie d'un brûlage dirigé : 3 176 des 6 817 contours sont dans les Pyrénées-Atlantiques, terre d'écobuage.

## 3. La simulation, avant d'écrire le code

Avant d'intégrer EFFIS, j'ai mesuré ce qu'il apporte, sur la base de production et les 282 feux déclarés de 100 ha et plus. Un feu est « vu par EFFIS » si un contour est à moins de 2 km de sa commune et si sa période [début, fin] croise la fenêtre de l'alerte (la veille à trois jours après), comme pour FIRMS.

| | Tous (2006-2025) | Depuis 2016 |
|---|---|---|
| Feux de 100 ha et plus | 282 | 181 |
| Vus par FIRMS (règle de l'étape 11) | 240 (85,1 %) | 163 (90,1 %) |
| Vus par EFFIS | 143 | 143 |
| Vus par l'un ou l'autre | **244 (86,5 %)** | **167 (92,3 %)** |
| Taux de hasard (dates décalées d'un an) | 4,3 % → 4,3 % | 5,2 % → 5,2 % |

Les 4 feux gagnés : Urrugne et Ascain (20 février 2021, 450 et 350 ha), Saint-Pons-de-Mauchiens (août 2017, 197 ha) et Cournonsec (juillet 2025, 136 ha).

**Le gain est modeste, et c'est un résultat en soi.** EFFIS part en bonne partie des mêmes images MODIS que FIRMS : un feu que FIRMS n'a pas vu passe souvent aussi sous le radar d'EFFIS. Le gain se fait sur les feux courts, dont la cicatrice reste visible après coup.

Le feu de Landiras (août 2022) reste manqué. EFFIS a bien tracé sa surface (7 566 ha, du 9 au 11 août), mais à Belin-Béliet, à plus de 2 km de la commune de Landiras. La BDIFF date l'alerte au 12 août, quand le feu brûlait déjà loin de son point de départ.

### Confirmé en production

Après le premier run avec EFFIS (12 décembre 2026, 6 820 contours chargés), la base de production donne exactement les chiffres simulés : 244 feux de 100 ha et plus vus sur 282 (dont 4 par EFFIS seul), 167 sur 181 depuis 2016. Sur tous les feux localisés, 989 sont touchés par un contour EFFIS, et 27 ne sont vus que grâce à lui.

## 4. Correction des taux de hasard de l'étape 11

En refaisant le calcul pour EFFIS, j'ai trouvé une erreur dans le taux de hasard de l'étape 11. Pour chaque feu, je décalais les dates d'un an en avant et d'un an en arrière, puis je comptais le feu une fois s'il était « vu » dans l'un des deux cas, avant de diviser par deux. Un feu vu par hasard dans les deux cas ne comptait qu'une fois au lieu de deux : le taux était sous-estimé.

| Variante | Avant | Corrigé |
|---|---|---|
| Règle de l'étape 10 | 2,0 % | 2,3 % |
| + détections industrielles et persistantes (règle actuelle) | 3,4 % | 4,3 % |
| Fenêtre de ±7 jours | 5,9 % | 6,9 % |
| Rayon de 10 km | 7,6 % | 9,4 % |
| Tout combiné | 22 % | 30 % |

Le classement des variantes ne change pas : la règle retenue reste celle qui gagne des feux avec le moins de hasard.

## 5. Ce qui change dans le pipeline

```
uv run feux-effis            # télécharge et charge les surfaces brûlées françaises
uv run feux-effis --force    # même si les exports BDIFF n'ont pas changé
```

- **`feux-effis`** (nouveau module `effis.py`) :
  - le zip est téléchargé sur disque par morceaux, pas en mémoire ;
  - il est lu avec `pyshp`, une petite bibliothèque Python sans dépendance ;
  - seuls les contours français sont gardés, avec des coordonnées arrondies à 5 décimales (environ 1 m), soit 21 Mo de GeoJSON au lieu de 260 Mo ;
  - le chargement remplace toute la table `raw.effis_surfaces_brulees` en une transaction ;
  - il n'a lieu que quand les exports BDIFF changent (une fois par an) : EFFIS ne sert qu'aux feux déclarés ;
  - moins de 1 000 contours français signalent un fichier suspect : l'ancien est gardé.
- **Dagster** : un asset `surfaces_brulees_effis`, non bloquant comme la BDIFF. Sans EFFIS, l'appariement se fait avec FIRMS seul.
- **dbt** :
  - `stg_effis__surfaces_brulees` passe les contours en Lambert-93, avec leur rectangle englobant pour un préfiltre rapide ;
  - `fct_incendies_declares` gagne `est_vu_firms`, `est_vu_effis`, `effis_disponible` et `surface_effis_max_ha`. `est_vu` devient « vu par FIRMS ou par EFFIS » ;
  - `agg_bdiff_detection` gagne `nb_vus_firms`, `nb_vus_effis` et `nb_vus_effis_seul`.
- **Site** : la page « Feux déclarés » montre l'apport d'EFFIS sur les feux de 100 ha et plus depuis 2016, et dit pour chacun des 15 plus grands feux s'il a été vu par FIRMS, EFFIS ou les deux.

## 6. Ce que tu dois lancer

Rien en local. Après la fusion, relancer « Pipeline quotidien ». Le premier run télécharge le fichier EFFIS (environ 260 Mo), les suivants seulement si les exports BDIFF ont changé.

## 7. Problèmes rencontrés

- **Le lien de téléchargement redirige vers un autre domaine** (`data.effis.emergency.copernicus.eu`). Le client suit la redirection. Dans mon bac à sable, il a fallu autoriser les deux domaines.
- **pyshp coupe le nom du fichier au premier point.** Le shapefile s'appelle `modis.ba.poly.shp` : pyshp cherchait `modis.ba.shp`. Les trois fichiers (.shp, .shx, .dbf) sont ouverts par le code et passés à pyshp.
- **mypy refuse pyshp**, qui ne publie pas d'annotations de types. L'import est marqué `type: ignore[import-untyped]`.
