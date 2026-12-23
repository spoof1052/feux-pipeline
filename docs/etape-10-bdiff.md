# Étape 10 : les satellites voient-ils les feux déclarés ?

La question 3 du projet demande quelle part des feux déclarés les satellites détectent. Pour y répondre, il faut une liste de feux « vrais », indépendante des satellites. C'est la Base de données sur les incendies de forêts en France (BDIFF).

## 1. La source : la BDIFF

La BDIFF ([BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr)) recense depuis 2006 chaque feu de forêt déclaré aux pompiers. Elle est tenue par le ministère de l'Agriculture et l'IGN. Chaque fiche donne :

- la commune (code Insee) ;
- la date et l'heure de la première alerte reçue par le CODIS, en heure locale ;
- la surface parcourue, au total et par type de végétation ;
- la précision de la surface (estimée ou mesurée) et l'origine du feu quand elle est connue.

Trois points comptent pour la suite :

- **pas de coordonnées** : on sait dans quelle commune le feu a eu lieu, pas où dans la commune ;
- **seulement les feux de forêt** (et, en zone méditerranéenne, de maquis et garrigue) : les feux agricoles, nombreux dans les détections satellites, n'y sont pas ;
- **pas d'API** : les exports CSV se font à la main sur le site, et sont limités à 30 000 lignes.

## 2. Récupérer les données

L'export de 2006 à 2025 compte 52 811 feux. Il a fallu quatre exports pour rester sous la limite de 30 000 lignes : 2006-2011, 2012-2017, 2018-2024 et 2025.

La fiche data.gouv.fr annonce la Licence Ouverte 2.0, alors que les mentions légales du site parlent de droits de reproduction réservés et d'aucune modification : ces mentions se contredisent et une confirmation est demandée à l'IGN. Les feux de 2006 à 2025 ont été exportés le 11 décembre 2026. Les CSV sont versés tels quels dans `data/bdiff/` ; la table croisée avec les détections satellite est une version transformée par l'auteur du projet. Le dépôt ne contient aucune donnée personnelle : la BDIFF est à la maille de la commune.

Un scraper n'a pas été écrit : la base n'est validée qu'une fois par an, donc un export manuel par an suffit, et il passe par la voie officielle du site.

### Le format

Un export commence par des lignes d'information (nombre de feux, critères de sélection). Leur nombre varie : 2 pour l'export de 2025, 3 pour les exports qui contiennent d'anciennes fiches (« Certaines données sont associées à l'ancienne version du formulaire »). Le chargement cherche donc la ligne d'en-tête, qui commence par « Année », au lieu de supposer sa position.

Le séparateur est le point-virgule, l'encodage UTF-8, et les fins de ligne mélangent CRLF et LF. DuckDB refuse de deviner ce format, alors la lecture se fait avec le module `csv` de Python.

## 3. La commande `feux-bdiff`

```
uv run feux-bdiff
```

1. Elle lit tous les `*.csv` de `data/bdiff/`. Un feu présent dans deux exports n'est gardé qu'une fois. La clé est (année, numéro, département).
2. Elle remplace tout `raw.bdiff_incendies` en une transaction : les exports sont la seule vérité.
3. Elle télécharge les contours des communes (même source et millésime que les départements) et ne garde que les 9 675 communes citées. Les 35 000 autres ne servent à rien.

Les contours ne sont retéléchargés que si un export cite une commune jamais demandée. Les codes Insee disparus depuis 2006 (communes fusionnées en communes nouvelles) ne seront jamais trouvés. Sans cette règle, ils provoqueraient un téléchargement de plusieurs dizaines de Mo chaque matin.

Si moins de 90 % des communes citées sont trouvées, le fichier est suspect et le chargement s'arrête. Dans Dagster, l'étape est non bloquante : sans BDIFF, seule la page de la question 3 reste vide.

## 4. L'appariement : `fct_incendies_declares`

Un feu déclaré est « vu » si au moins un **feu probable** satellite :

- tombe dans sa commune, ou à moins de **2 km** de sa limite ;
- entre **la veille** de l'alerte et **3 jours après**.

Les trois paramètres sont des variables dbt (`bdiff_distance_km`, `bdiff_jours_avant`, `bdiff_jours_apres`).

- **2 km** : c'est la taille d'un pixel MODIS, et un feu déclaré près de la limite communale peut être vu de l'autre côté.
- **La veille** : l'alerte est en heure locale et les détections en date UTC. Un feu signalé juste après minuit peut avoir été vu « la veille » en UTC.
- **3 jours après** : un feu déclaré tôt peut mettre du temps à grandir assez pour être vu.

La distance est calculée en Lambert-93 (EPSG:2154), en mètres. Un préfiltre en degrés sur le rectangle englobant de la commune évite de calculer la distance pour toutes les paires.

Seuls les feux probables comptent. Une détection près d'un site industriel est écartée en amont, et un feu déclaré à côté d'une usine peut donc être manqué.

## 5. Ce qu'on mesure

`agg_bdiff_detection` donne, par année et par classe de surface (moins de 1 ha, 1 à 10, 10 à 100, 100 ha et plus) :

- le nombre de feux et le nombre de feux vus ;
- les feux vus par MODIS, et ceux vus par VIIRS, rapportés aux feux de la période VIIRS (depuis le 20 janvier 2012) ;
- la surface brûlée totale, et celle des feux vus.

La page « Feux déclarés » du tableau de bord montre le taux par classe de surface, année par année, et les 15 plus grands feux, avec le délai de leur première détection.

## 6. Les contrôles

- `stg_bdiff__incendies` : identifiant unique, date d'alerte entre 2006 et aujourd'hui, surface positive, classe de surface connue.
- `assert_incendies_declares_conserves` : l'appariement ne perd ni ne duplique aucun feu.
- `commune_trouvee` vraie pour au moins 90 % des feux. Ce contrôle alerte sans bloquer : un feu sans commune connue est compté à part, il ne fausse pas le taux.
- Le test de bout en bout place cinq feux déclarés autour d'un feu satellite fictif : un dans la commune, un à 1,4 km de sa limite, un dans une commune lointaine, un six semaines trop tôt et un dans une commune disparue. Seuls les deux premiers doivent être vus.

## 7. Les limites

- **Faux positifs** : dans une grande commune en été, un feu agricole voisin sans rapport peut être pris pour le feu déclaré.
- **Faux négatifs** : un petit feu vite éteint entre deux passages, un feu sous les nuages, ou un feu près d'un site industriel ne sont pas vus.
- **Un pixel n'est pas un feu** : VIIRS voit un pixel de 14 ha environ, MODIS de 100 ha. Un feu de moins de 1 ha n'est vu que s'il est très chaud.
- **Mise à jour annuelle** : la BDIFF de l'année en cours n'est pas encore validée. Ajouter un export chaque année, après la campagne.

## 8. Les résultats

Premier run en production : 52 811 feux chargés, contour trouvé pour 9 478 des 9 675 communes citées (98 %).

1 378 feux sont outre-mer, hors de la zone interrogée chez FIRMS. Ils ne peuvent pas être vus et ne comptent pas dans les taux (colonne `est_metropole`). Il reste 50 946 feux de métropole localisés.

| Surface brûlée | Feux | Vus | Taux | MODIS | VIIRS (depuis 2012) |
|---|---|---|---|---|---|
| moins de 1 ha | 38 043 | 1 663 | 4,4 % | 1,6 % | 5,0 % |
| 1 à 10 ha | 10 717 | 1 752 | 16,3 % | 6,9 % | 19,1 % |
| 10 à 100 ha | 1 904 | 982 | 51,6 % | 32,8 % | 53,5 % |
| 100 ha et plus | 282 | 232 | 82,3 % | 72,0 % | 82,9 % |
| **Tous** | **50 946** | **4 629** | **9,1 %** | | |

Les feux vus représentent 71 % de la surface brûlée déclarée. Pour les feux de 10 ha et plus, la part vue passe de 40,0 % avant 2012 (MODIS seul) à 61,2 % depuis (VIIRS).

## 9. Le résultat est-il robuste ?

Ces mesures ont été faites hors de dbt, avec shapely et une projection approchée. Avec les mêmes paramètres, elles retrouvent les chiffres de production à 1 % près.

| Variante (feux de 10 ha et plus) | Part vue |
|---|---|
| 0 km (dans la commune seulement) | 50,4 % |
| **2 km (retenu)** | **55,5 %** |
| 5 km | 58,0 % |
| fenêtre 0 / +1 jour | 52,9 % |
| fenêtre −2 / +7 jours | 56,8 % |
| dates décalées d'un an, en avant ou en arrière (hasard) | 2,7 à 3,2 % |

Avec les dates décalées d'un an, en avant ou en arrière, 1,7 à 1,9 % de tous les feux seraient « vus » : c'est le taux de coïncidences. Le 9,1 % mesuré est bien au-dessus.

Un rayon qui grandit avec la surface du feu (2 km plus le rayon du disque de même surface) a été essayé. Il ne récupère que 4 feux de 100 ha et plus sur 282, et n'a pas été gardé.

Sur les 31 feux de plus de 1 000 ha, 3 ne sont pas vus :

- **Landiras, août 2022** : la BDIFF date l'alerte du 12, mais le feu a repris le 9. Le 12, il brûlait à 4 km de la commune.
- **Rognac, 2016** : les détections proches sont écartées comme industrielles (étang de Berre), et les autres sont à plus de 3 km, là où le feu s'est propagé.
- **Vendémian, 2009**.
