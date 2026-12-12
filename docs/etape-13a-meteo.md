# Étape 13a : la météo de chaque département

Le but de l'étape 13 est de prévoir le risque de grand feu à partir de la météo. Cette première moitié charge la météo et mesure son lien avec les départs de grands feux. Le modèle de prévision viendra à l'étape 13b, une fois l'historique météo complet.

## 1. La source : Open-Meteo

[Open-Meteo](https://open-meteo.com/en/docs/historical-weather-api) sert gratuitement, sans clé, la réanalyse ERA5 de Copernicus : une reconstitution de la météo passée, jour par jour, sur une grille d'environ 25 km, depuis 1940. Les données sont sous licence CC BY 4.0. L'usage gratuit est réservé aux projets non commerciaux, ce qui est le cas ici.

Six variables par jour, au centre de chaque département de métropole :

| Variable | Pourquoi |
|---|---|
| Température maximale | la chaleur dessèche la végétation |
| Pluie | une pluie récente mouille le combustible |
| Vent maximal | le vent propage le feu |
| Humidité minimale | un air sec favorise l'allumage |
| Évapotranspiration (FAO) | ce que le sol et les plantes perdent en eau |
| Déficit de pression de vapeur | la « soif » de l'air, très lié au risque de feu |

## 2. Le quota, et comment on le respecte

Le quota gratuit est de 600 appels par minute, 5 000 par heure et 10 000 par jour. Un « appel » couvre deux semaines et dix variables pour un point. J'ai mesuré le coût réel avec l'en-tête `X-RateLimit-Cost` : 26 ans pour un point coûtent 408 appels, soit environ 39 000 pour les 96 départements.

`feux-meteo` fait donc le rattrapage par morceaux :

- chaque exécution dépense au plus 4 500 appels, sous le quota horaire ;
- pour chaque département, elle ne demande que les jours qui suivent le dernier jour chargé : une exécution interrompue reprend où elle s'est arrêtée ;
- les mises à jour des départements déjà complets passent avant le rattrapage. La météo récente est donc toujours à jour ;
- les 10 derniers jours sont toujours redemandés, car la réanalyse est provisoire pendant quelques jours ;
- si Open-Meteo refuse pour quota (HTTP 429), l'exécution s'arrête sans erreur : la suite viendra au prochain run.

Le rattrapage complet prend 8 à 9 exécutions quotidiennes. On peut aussi relancer le workflow une fois par heure.

**Ce que j'ai appris en le testant :** le quota est compté par adresse IP. Depuis mon bac à sable, Open-Meteo a refusé au bout d'environ 3 300 appels dans l'heure, sous les 5 000 annoncés : d'autres utilisateurs partagent sans doute la même adresse. Les runners GitHub aussi partagent des adresses. C'est pourquoi un refus pour quota n'est pas une erreur.

## 3. Les modèles dbt

- `stg_meteo__jour` : la couche nettoyée, avec des tests de bornes (température, pluie) et de clé étrangère vers les départements.
- `fct_meteo_departement_jour` : un département-jour par ligne, avec :
  - la météo du jour ;
  - des cumuls glissants, calculés sur les jours du calendrier et pas sur les lignes (un jour manquant ne décale rien) : pluie des 7 et 30 derniers jours, évapotranspiration sur 30 jours, bilan hydrique (pluie moins évapotranspiration) ;
  - le nombre de jours depuis la dernière pluie d'au moins 1 mm ;
  - les mailles-jours en feu ce jour-là, et le départ éventuel d'un grand feu (premier jour d'un épisode d'au moins 5 mailles-jours, attribué au département principal de l'épisode).
- `agg_meteo_grands_feux` : les départs de grands feux pour 1 000 départements-jours, selon le nombre de jours sans pluie, en saison (juin à octobre) et hors saison.

Un test unitaire dbt vérifie les cumuls (avec un jour manquant), la remise à zéro des jours sans pluie et la règle du départ de grand feu.

## 4. Premier aperçu, sur 13 départements

Le quota ne permettait pas de charger toute la France depuis mon bac à sable. J'ai chargé 2012 à 2026 pour 13 des 20 départements qui comptent le plus de grands feux (le quota a coupé la suite) : 70 930 départements-jours et 418 départs de grands feux.

| Jours sans pluie | Départs pour 1 000 jours, juin à octobre | Reste de l'année |
|---|---|---|
| pluie le jour même | 1,3 | 0,2 |
| 1 à 3 jours | 4,7 | 3,1 |
| 4 à 7 jours | 10,6 | 8,2 |
| 8 à 14 jours | 16,0 | 12,8 |
| 15 à 30 jours | 17,1 | 27,0 |
| plus de 30 jours | 18,7 | 22,4 |

Le bilan hydrique sur 30 jours sépare encore mieux. En saison, le cinquième des jours les plus secs (moins de −133 mm) compte 15,4 départs pour 1 000 jours, contre 0,7 pour le cinquième des plus humides, soit 23 fois plus.

C'est encourageant pour le modèle de l'étape 13b, mais ce n'est qu'une corrélation : les jours secs sont aussi les jours d'été, quand il y a le plus de végétation sèche et de monde dehors. Le modèle devra montrer qu'il fait mieux qu'une simple moyenne par mois et par département.

Ces chiffres seront remplacés par ceux de la production, sur les 96 départements, quand le rattrapage sera fini.

## 5. Ce qui change sur le site

La page « Saison » gagne une section « Les grands feux démarrent quand il n'a pas plu » : le graphique ci-dessus, le tableau en saison et hors saison, et ses limites. Les deux tables (`fct_meteo_departement_jour` et `agg_meteo_grands_feux`) sont publiées en Parquet avec les autres.

## 6. Ce que tu dois lancer

Après la fusion, relancer « Pipeline quotidien ». Chaque run charge environ 11 départements d'historique. Pour finir plus vite, le relancer une fois par heure : le rattrapage complet demande environ 9 runs.

Mise à jour : « Pipeline quotidien » tourne aussi deux fois par nuit (01:31 et 03:07 à Paris en hiver, juste après la remise à zéro du quota journalier). Ces deux exécutions ne font rien dès que `feux-meteo --reste` compte zéro département à rattraper : plus besoin de relancer à la main.

## 7. Limites

- **Un seul point par département**, son centre. C'est grossier pour un grand département de montagne (Pyrénées-Atlantiques, Corse), où la météo de la vallée et celle des crêtes diffèrent.
- **ERA5 lisse les orages** : sur une grille de 25 km, une averse locale est diluée.
- **Une corrélation n'est pas une cause** : voir la section 4.
