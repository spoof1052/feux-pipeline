# Étape 11 : filtrer, chercher sa commune, montrer les grands feux

Après l'audit du site, trois demandes : pouvoir filtrer par année et par saison, chercher les feux autour d'une commune, et mettre en avant les grands feux plutôt que les dizaines de milliers de petits feux agricoles. En parallèle, l'appariement avec la BDIFF est assoupli pour retrouver des grands feux déclarés que les satellites avaient vus mais que le tri écartait.

## 1. Le principe : des données précalculées, lues par le navigateur

Le site reste statique : pas de serveur, pas de base interrogée en direct. Les filtres et la recherche marchent ainsi :

1. au moment de construire le site, Python précalcule de petits fichiers JSON dans `site/donnees/explorer/` ;
2. dans la page, un script lit ces fichiers et redessine les graphiques avec Plotly.

| Fichier | Contenu | Taille (base de production locale) |
|---|---|---|
| `mailles/<tuile>.json` | les mailles-jours en feu, découpées en tuiles de 1° × 1° : position, jour, nombre de détections, puissance, taille de l'épisode | 2,5 Mo en tout, une tuile pèse quelques dizaines de Ko |
| `mailles/index.json` | la liste des tuiles qui existent | quelques Ko |
| `communes.json` | code, nom, département et centre de chaque commune de métropole | 1,5 Mo |
| `bdiff/<dep>.json` | les feux déclarés d'un département : commune, date, surface, vu ou non | 1,9 Mo en tout |
| `episodes.json` | les 4 plus grands épisodes de chaque année et saison | 40 Ko |

Une recherche ne charge que la ou les tuiles qui touchent le cercle, et le fichier BDIFF d'un seul département.

Les filtres de l'accueil et de la page régions n'ont pas besoin de fichier à part : les totaux par année, saison et département tiennent dans un bloc JSON de la page.

### Pourquoi pas une base dans le navigateur ?

DuckDB-Wasm aurait permis du SQL dans la page. Mais il pèse plusieurs Mo, il faut l'autoriser dans la politique de sécurité (CSP) du site, et toutes les questions posées par le site sont connues à l'avance. Des fichiers précalculés suffisent.

## 2. Les grands feux par défaut

Un **grand feu** est un épisode d'au moins **5 mailles-jours** : au moins 5 mailles d'environ 1 km² en feu, sur un ou plusieurs jours. Sur 26 ans, cela fait 1 646 épisodes et 20 819 mailles-jours, sur 89 196 au total.

Le seuil est une constante (`SEUIL_GRAND_FEU` dans `tableau/exploration.py`). Il écarte les écobuages et les brûlages agricoles d'une seule maille, qui dominent les comptes sans être des incendies.

Chaque page garde un choix « Tous les feux ». La carte ajoute « Toutes les détections ». Quand une période ne compte aucun grand feu (en décembre, par exemple), la carte passe d'elle-même sur tous les feux et le dit.

## 3. Ce qui change sur le site

- **Accueil et Régions** : un filtre type de feux / année / saison. La carte des départements, le graphique et les tableaux suivent. La classification en quantiles est recalculée dans le navigateur, avec le même code qu'en Python.
- **Carte** : un filtre type de feux / période (30 derniers jours ou une année) / saison / département. Le choix de département zoome sur lui. Le tableau des plus grands épisodes suit la période.
- **Ma commune** (`recherche.html`, nouvelle page) :
  - un champ avec suggestions, insensible aux accents (« saint etienne » trouve « Saint-Étienne ») ;
  - un rayon de 2, 5, 10 ou 20 km et une saison ;
  - en résultat : le nombre de mailles-jours en feu dans le cercle, le nombre d'années touchées, le dernier feu, les feux déclarés à la BDIFF dans la commune, une carte, un graphique par année et les jours les plus actifs ;
  - l'adresse de la page garde la recherche (`#commune=33225&rayon=10`) : on peut la partager.
- Les filtres sont aussi gardés dans l'adresse de la page, sur toutes les pages.

## 4. Les centres des communes

La recherche part du centre de la commune. Le pipeline téléchargeait déjà le fichier des contours des communes (étape 10), mais n'en gardait que les communes citées par la BDIFF.

`feux-bdiff` calcule maintenant le centre de chaque commune de métropole et le range dans `raw.ref_communes_centres` :

- le centre est celui du plus grand polygone de la commune (une commune en plusieurs morceaux garde le centre de son morceau principal) ;
- c'est le centre de gravité du polygone, calculé avec la formule du lacet : pas besoin de l'extension spatiale.

Le modèle dbt `dim_communes` y ajoute le nom du département, avec des tests : code unique, département connu, latitude et longitude dans la métropole.

Le fichier n'est retéléchargé que si la table des centres est vide (au premier lancement après cette étape) ou si un export BDIFF cite une commune nouvelle.

## 5. L'appariement BDIFF : modification 1

À l'étape 10, un feu déclaré était « vu » si un **feu probable** tombait dans sa commune (ou à 2 km) entre la veille et 3 jours après l'alerte. Sur les 282 feux de 100 ha et plus, 232 étaient vus (82,3 %).

J'ai simulé plusieurs assouplissements sur la base de production, en mesurant à chaque fois le **taux de hasard** : la part des feux « vus » quand on décale toutes les dates d'un an.

| Variante | Feux de 100 ha et plus vus | Hasard |
|---|---|---|
| Règle de l'étape 10 | 232 (82,3 %) | 2,3 % |
| **+ détections écartées comme site industriel ou source persistante** | **240 (85,1 %)** | **4,3 %** |
| Fenêtre de 7 jours avant et après | 240 | 6,9 % |
| Rayon de 10 km | 240 | 9,4 % |
| Tout combiné | 256 | 30 % |

*Taux de hasard corrigés à l'étape 12 : la première version de ce tableau les sous-estimait (voir le [journal](../JOURNAL.md)). Le classement des variantes ne change pas.*

Seule la première variante gagne des feux sans trop augmenter le hasard. C'est celle qui est retenue : un grand feu qui brûle près d'une usine ou qui dure plusieurs jours au même endroit (et passe pour une « source persistante ») est maintenant retrouvé.

Les 8 feux gagnés dans la simulation : Rognac (août 2016, 2 663 ha), Bizanet (juillet 2016, 716 ha), Les Pennes-Mirabeau (juillet 2025, 616 ha), Argelès-sur-Mer (août 2023, 404 ha), Saccourvielle (mars 2019, 200 ha), Fontan (mars 2019, 180 ha), Anglet (juillet 2020, 165 ha) et Voreppe (août 2022, 105 ha).

Les détections de confiance faible restent écartées. Le modèle compte, pour chaque feu, les détections écartées qui ont servi (`nb_detections_ecartees`), pour qu'on voie quels feux ne sont vus que grâce à elles.

Les nouveaux taux viendront de la prochaine exécution en production. 26 grands feux n'ont aucune détection à moins de 10 km et 7 jours : aucune règle ne les retrouvera avec FIRMS seul. D'autres sources (surfaces brûlées EFFIS, puissance radiative Meteosat) sont prévues dans une étape suivante.

## 6. Ce que tu dois lancer

Rien en local. Après la fusion de la PR, relancer le workflow « Pipeline quotidien » (ou attendre le run du lendemain). Le premier run téléchargera une fois le fichier des communes pour remplir les centres.

Pour essayer la recherche en local, il faut un petit serveur, car le navigateur refuse de lire des fichiers JSON ouverts depuis le disque :

```
uv run feux-site
python -m http.server 8000 --directory site
```

Puis ouvrir http://localhost:8000/recherche.html.

## 7. Problèmes rencontrés

- **La CSP bloquait le formulaire.** Un `onsubmit` dans le HTML est un script en ligne, interdit par la politique de sécurité du site. Le comportement est passé dans les fichiers `.js`.
- **Les surfaces de département n'étaient pas sérialisables.** DuckDB les rend en `Decimal`, que `json` refuse. Elles sont converties en `float`.
- **La carte de recherche restait sur la France entière** quand on ouvrait un lien partagé. Elle avait été dessinée dans une section cachée, de taille nulle, et MapLibre ignorait ensuite le recadrage. La carte est maintenant reconstruite à chaque recherche, avec son centre et son zoom.
- **Débordement sur mobile.** Les libellés longs des listes déroulantes élargissaient la page de la carte (401 px pour un écran de 390). Les listes ont une largeur maximale.
