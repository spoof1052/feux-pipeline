# Étape 9 : remonter l'historique aussi loin que possible

Jusqu'ici, le pipeline ne connaissait que les jours écoulés depuis son premier lancement
(décembre 2026). Impossible de répondre à « la saison des feux commence-t-elle plus tôt ? »
avec dix jours d'hiver. Cette étape charge **toute l'archive FIRMS** disponible sur la France :
MODIS depuis novembre 2000, VIIRS depuis 2012.

## 1. Deux versions de chaque détection : NRT et archive SP

FIRMS publie chaque détection deux fois :

| Produit | Délai | Qualité | Période |
|---|---|---|---|
| **NRT** (quasi temps réel) | moins de 3 h | provisoire | seulement les mois que l'archive n'a pas encore rattrapés |
| **SP** (standard processing, archive) | plusieurs mois | retraitée, définitive | depuis le lancement du satellite |

Un historique se construit donc **en archive SP**, complétée en NRT pour les derniers mois.
Les dates exactes changent tous les mois : on les demande à l'API `data_availability` au moment
du lancement plutôt que de les écrire dans le code.

Satellites demandés (pas de mélange de résolutions dans une même série, voir §5) :

| Satellite | Instrument | Archive SP | NRT | Remarque |
|---|---|---|---|---|
| Terra / Aqua | MODIS, 1 km | depuis 2000-11 | après l'archive | Terra a cessé d'observer le 1er décembre 2026 |
| Suomi NPP | VIIRS, 375 m | 2012 à 2024 environ | jusqu'au 2 novembre 2026 | seul VIIRS avant 2018 |
| NOAA-20 | VIIRS, 375 m | depuis 2018 | après l'archive | |
| NOAA-21 | VIIRS, 375 m | aucune | depuis janvier 2024 environ | |

Sources : [API area de FIRMS](https://firms.modaps.eosdis.nasa.gov/api/area/) (produits SP et NRT,
1 à 10 jours par requête selon la doc, 5 en réalité : voir §8), [page MAP_KEY](https://firms.modaps.eosdis.nasa.gov/api/map_key/)
(5 000 transactions par 10 minutes, « une requête de plusieurs jours peut compter pour
plusieurs »), [forum Earthdata](https://forum.earthdata.nasa.gov/viewtopic.php?p=19356)
(l'archive a toujours au moins 3 mois de retard), [Earthdata](https://earthdata.nasa.gov/data/alerts-outages/new-terra-observations-cease-december-1-2026)
(fin des observations de Terra).

## 2. La commande `feux-historique`

```text
feux-historique --simulation             # plan, nombre de requêtes et durée, sans rien télécharger
feux-historique                          # le plus loin possible
feux-historique --depuis 2023-12-11      # à partir d'une date
feux-historique --plateformes MODIS      # un seul satellite
```

Pour chaque satellite : l'archive SP sur toute sa période, puis le NRT **après** la dernière
date de l'archive (`planifier`). Ensuite, des fenêtres de 5 jours, le maximum que l'API accepte.

**Le quota.** On ne sait pas exactement comment FIRMS compte une requête de 5 jours. Par
prudence, on la compte comme 5 transactions, et on s'impose 2 000 par tranche glissante de
10 minutes (`Quota`) au lieu de 5 000 : la mesure (§9) montre qu'un jour coûte plus d'une
transaction. Au-delà, le programme attend. Et si FIRMS refuse quand même (« Exceeding allowed
transaction limit »), la requête est réessayée après 10 minutes, jusqu'à 4 fois.

**La reprise.** Avant chaque requête, on regarde dans `meta.ingestion_windows` si cette période
a déjà été chargée avec succès pour ce produit. Si oui, on passe. Un rattrapage interrompu
(coupure réseau, délai dépassé) se relance donc tel quel, sans rien redemander.

**Un échec n'arrête pas tout.** À l'inverse de l'ingestion quotidienne, où un trou ferait
avancer l'état par-dessus une fenêtre manquée, ici chaque fenêtre est indépendante : une
fenêtre en échec est notée, le rattrapage continue, et la relance la redemandera.

**Le marquage.** L'identifiant d'exécution contient `-historique-`. Les contrôles qui portent
sur « la dernière ingestion » (fraîcheur, capteur muet, capteurs actifs de la page Santé) ne
regardent que l'ingestion quotidienne : un rattrapage lancé à côté ne doit ni masquer une
ingestion quotidienne arrêtée, ni faire passer l'archive SP pour un capteur muet.

Simulation réelle du 11 décembre 2026 (fenêtres de 10 jours) : 1 920 requêtes et 19 172
transactions. Avec des fenêtres de 5 jours : environ **3 840 requêtes**, pour le même nombre de
transactions, soit **au moins 1 h 20** à cause du quota, plutôt 1 h 30 à 2 h.

## 3. Une seule version de chaque détection : `int_detections_retenues`

Les versions NRT et SP d'une même détection ne sont pas identiques au pixel près (étalonnage et
géolocalisation retraités). On ne peut donc pas les apparier ligne à ligne. La règle, par
satellite et par jour :

> si l'archive SP de ce satellite a été chargée pour ce jour, on garde l'archive et on écarte
> tout le NRT de ce satellite ce jour-là ; sinon on garde le NRT.

« Chargée pour ce jour » se lit dans les fenêtres d'ingestion réussies, pas dans les
détections : un jour d'archive **sans aucun feu** doit aussi remplacer le NRT.

C'est une **vue** : la règle s'applique à chaque lecture, même quand l'archive arrive après le
NRT. La couche localisée (`int_detections_localisees`, incrémentale) garde les deux versions :
rien n'est perdu, et le choix peut changer sans recharger quoi que ce soit.

Testé de deux façons : un test unitaire dbt (`test_archive_remplace_le_nrt`, avec un jour
d'archive sans feu et un satellite sans archive) et un test de bout en bout
(`test_archive_sp_remplace_le_nrt`, l'archive arrive après coup).

## 4. Les sites persistants, année par année

La règle statistique disait : une maille chaude au moins 4 jours, étalés sur 30 jours ou plus,
est une source fixe (usine, torchère). Sur dix jours, c'est juste. Sur 25 ans, c'est faux :
une parcelle écobuée chaque fin d'hiver aurait 25 jours chauds étalés sur 25 ans, et **toutes**
ses détections seraient écartées. Même chose pour la règle du registre IREP, qui compte aussi
des élevages : une prairie brûlée chaque année à côté finirait « site industriel ».

Les deux règles comptent maintenant les jours **par année civile** (`int_sites_persistants`
a une ligne par maille et par année). Une vraie usine chauffe toute l'année : elle dépasse les
seuils chaque année. Le test unitaire a un nouveau cas, une parcelle écobuée quatre ans de
suite, qui reste un feu.

Limite : en janvier, une usine qui n'a pas encore 30 jours de recul dans l'année n'est
reconnue que par le registre IREP.

Mise à jour (2026-12-23) : la règle du registre avait le même défaut, en plus court. Chaque
1er janvier, il fallait attendre deux jours de chauffe pour reconnaître une usine déjà connue.
Une maille reconnue par le registre une année le reste donc l'année suivante, sans propagation
au-delà.

## 5. Comparer des années : deux séries, chacune homogène

Additionner MODIS et VIIRS sur 25 ans ferait croire à une hausse brutale en 2012 : c'est
l'arrivée de VIIRS, qui voit des feux plus petits (pixels de 375 m au lieu de 1 km). Le début
de saison (`agg_saison_region_annee`) est donc calculé **par instrument** :

- **MODIS** : la série la plus longue (2001 à 2026) ;
- **VIIRS** : plus fine, et c'est elle qui continue après la fin de Terra.

Si les deux séries vont dans le même sens, le constat ne tient pas à l'instrument. La page
Saison les trace ensemble, et donne pour chaque région une **pente en jours par décennie**
(droite des moindres carrés) à partir de 10 saisons. C'est une description, pas un test
statistique : d'une année à l'autre, le début de saison varie beaucoup plus que la pente.

La couverture est aussi comptée par instrument : une saison MODIS n'est « complète » que si
des produits MODIS ont été collectés tous les jours de juin à octobre.

## 6. Ce qui devait tenir à l'échelle

| Point | Avant | Maintenant |
|---|---|---|
| Épisodes de feu | requête récursive qui suit tous les chemins : coût en carré de la taille d'un épisode | propagation d'étiquettes avec `using key` (DuckDB 1.3+) : on ne fait repartir que les étiquettes qui viennent de changer. 227 000 mailles-jours synthétiques, dont 40 épisodes de ~1 800 : **2 s**. Mêmes épisodes que l'ancienne version sur la base de production (49 mailles-jours, identiques une à une) |
| Rattachement aux départements | test « point dans polygone » de chaque point contre les 101 contours | rectangle englobant d'abord (comparaisons simples), polygone ensuite |
| Accueil | une barre par jour | au-delà de 400 jours : une ligne par mois et par instrument |
| Page Saison | chronologie mois par mois | profil saisonnier (moyenne par mois de l'année, sur les mois entièrement collectés) + les 24 derniers mois |
| Durée maximale du job | 30 min | 5 h 30 quand on lance un rattrapage, 30 min sinon |

## 7. Lancer le rattrapage

Sur GitHub (recommandé : la base de production est dans la release, et la clé est déjà un
secret du dépôt) : onglet **Actions**, workflow **Pipeline quotidien**, **Run workflow**, et
dans le champ « Rattrapage de l'historique » : `max`. Le job restaure la base, lance
`feux-historique`, puis le pipeline habituel (dbt, contrôles, publication, site), et sauvegarde
la base. S'il est interrompu, relancer avec la même valeur reprend où il s'est arrêté.

En local, pour essayer d'abord sur une petite période, dans une base à part (la
publication resterait bloquée : cette base n'a pas d'ingestion quotidienne récente, et c'est
voulu ; `feux-transform build` suffit pour voir le résultat) :

```powershell
$env:DUCKDB_PATH = "data/essai-historique.duckdb"
uv run feux-historique --simulation
uv run feux-historique --depuis 2022-07-01 --jusqu-a 2022-08-31
uv run feux-ref
uv run feux-transform build
uv run python -c 'import duckdb; c = duckdb.connect("data/essai-historique.duckdb", read_only=True); print(c.sql("select instrument, count(*) as detections, count(*) filter (where est_feu_probable) as feux_probables from metier.fct_detections group by 1"))'
```

## 8. Premier lancement : 1 917 fenêtres refusées

Le premier rattrapage (11 décembre 2026, 2 h 37) a échoué : 1 917 fenêtres sur 1 919 ont été
refusées en 44 minutes. Toutes avec la même réponse : `HTTP 400 : Invalid day range.
Expects [1..5].` La documentation de l'API annonce 1 à 10 jours par requête, mais l'API n'en
accepte plus que 5. Les deux fenêtres acceptées étaient les dernières de leur période, plus
courtes (514 détections chargées, gardées).

Deux corrections :

- `MAX_DAY_RANGE` passe à 5 (l'ingestion quotidienne utilisait déjà des fenêtres de 5 jours,
  d'où son bon fonctionnement) ;
- le rattrapage s'arrête après 10 fenêtres refusées d'affilée (`MAX_ECHECS_CONSECUTIFS`) :
  le client réessaie déjà les erreurs passagères, donc dix refus de suite signalent un problème
  systématique. Il aurait coûté 10 requêtes au lieu de 44 minutes.

Rien n'est à nettoyer : les fenêtres refusées sont notées en échec, et la relance les redemande.

## 9. Deuxième lancement : le quota

Le deuxième rattrapage (11 décembre, 12 h) a chargé **489 fenêtres et 33 543 détections en
6 minutes**, puis FIRMS a répondu `HTTP 400 : Exceeding allowed transaction limit.` Dix refus
d'affilée : le rattrapage s'est arrêté comme prévu (§8), au lieu d'insister.

Ce que ça apprend :

- 489 fenêtres de 5 jours, c'est environ 2 450 jours demandés : FIRMS compte donc **plus d'une
  transaction par jour**, sans que sa documentation dise combien. Le budget passe de 4 000 à
  2 000 jours par 10 minutes. Durée minimale du rattrapage : environ 1 h 30 ;
- le quota dépassé arrive en **HTTP 400**, pas en 429 : le client le prenait pour une erreur
  définitive. Il le reconnaît maintenant au texte de la réponse, et attend 10 minutes (la durée
  de la fenêtre du quota) avant de réessayer.

Les 489 fenêtres chargées sont gardées : la relance repart de là.


## 10. Troisième lancement : réussi

Le run 48783613704 a chargé 3 343 fenêtres sans échec, soit 794 772 lignes nouvelles, et sauté les 495 fenêtres déjà chargées par le run précédent. Il a duré 1 h 22, dont environ 40 minutes de pauses imposées par le quota. Le pipeline complet a ensuite tourné en 76 s sur toute l'archive.

| Produit | Lignes |
|---|---|
| MODIS archive (SP) | 122 734 |
| MODIS temps réel (NRT) | 79 |
| VIIRS Suomi NPP archive / temps réel | 392 343 / 4 210 |
| VIIRS NOAA-20 archive / temps réel | 232 168 / 5 680 |
| VIIRS NOAA-21 temps réel | 71 963 |
| **Total** | **829 177** |

Les résultats chiffrés (régions, épisodes, pentes de début de saison) sont dans le [README](../README.md#les-résultats-chiffrés).
