# Étape 3 : stockage et transformation avec DuckDB et dbt, expliqués pas à pas

Ce document raconte comment les données brutes de l'étape 2 deviennent des tables qui répondent aux questions du projet, et **pourquoi** chaque choix a été fait. Comme pour l'étape 2, il sert de support de cours pour relire le code.

Plan :

0. Le but de l'étape
1. Pourquoi dbt, et pourquoi dbt Core 1.x
2. Les trois couches : brute, nettoyée, métier
3. Organisation du projet `transform/`
4. La couche brute : déclarer, pas transformer
5. Nettoyer : typer et harmoniser MODIS et VIIRS
6. Localiser : de la latitude au département (SQL spatial)
7. Un point chaud n'est pas un feu : repérer les sources persistantes
8. La couche métier : signaler plutôt que supprimer
9. Mesurer sans se tromper : détections ou mailles ?
10. La saison des feux : une définition robuste
11. L'incrémental dans dbt
12. Tester : tests unitaires dbt, tests de données, test de bout en bout
13. Ce qu'il reste à régler

---

## 0. Le but de l'étape

À la fin de l'étape 2, on a une table `raw.firms_detections` : des milliers de lignes **en texte**, telles que la NASA les envoie, avec des colonnes différentes selon le capteur. On ne peut pas encore répondre à « quelle région brûle le plus », car :

- les nombres et les dates sont du texte ;
- MODIS et VIIRS ne codent pas la confiance de la même façon ;
- un point est une latitude et une longitude, pas une région ;
- l'emprise rectangulaire déborde sur l'Espagne, l'Italie, la Suisse, la mer ;
- certains points chauds sont des usines, pas des feux.

L'étape 3 construit, avec dbt, la chaîne qui règle ces problèmes, **documentée et testée**.

---

## 1. Pourquoi dbt, et pourquoi dbt Core 1.x

**dbt** (*data build tool*) ne fait qu'une chose : exécuter des `select` SQL dans le bon ordre et en faire des tables ou des vues. Ce qu'il apporte en plus du SQL :

| Apport | Concrètement |
|---|---|
| **Dépendances** | `{{ ref('stg_firms__detections') }}` au lieu d'un nom de table : dbt en déduit l'ordre d'exécution et le graphe de lignée. |
| **Documentation** | Chaque modèle et chaque colonne a une description dans un `.yml` ; `dbt docs generate` en fait un site navigable. |
| **Tests** | Tests de données (`unique`, `not_null`, `relationships`...) et tests unitaires sur la logique SQL. |
| **Matérialisations** | Vue, table ou **incrémental**, choisi par configuration sans réécrire la requête. |
| **Paramètres** | Les seuils métier sont des `vars`, modifiables sans toucher au SQL. |

**Pourquoi DuckDB et pas Postgres ?** Les données tiennent dans un fichier, il n'y a qu'un seul écrivain (le pipeline), et les requêtes sont analytiques (agrégats sur beaucoup de lignes). DuckDB est fait pour ça, sans serveur à administrer ni à exposer. Postgres se justifierait si plusieurs applications écrivaient en même temps ou s'il fallait servir des requêtes en ligne.

**Pourquoi dbt Core 1.11 et pas dbt v2 ?** En installant dbt, un message annonce que la v2 (moteur réécrit en Rust, sorti en septembre 2026) est la version par défaut des nouvelles installations. On reste sur la 1.x, pour trois raisons :

1. dbt Core 1.x + `dbt-duckdb` s'installent comme de simples paquets Python, verrouillés dans `uv.lock` comme le reste ;
2. la licence est Apache 2.0 sans ambiguïté (la v2 a deux distributions, dont une propriétaire) ;
3. la 1.x reste supportée, et le projet est écrit pour être compatible avec la v2 (`--select` plutôt que `--models`, pas de clés YAML inconnues). Une migration plus tard sera simple.

Et pourquoi la 1.11 plutôt que la 1.12 ? La 1.12 dépend d'un paquet, `dbt-core-experimental-parser`, publié uniquement en sources : à l'installation, il télécharge un binaire depuis GitHub. Sur Windows, ce téléchargement a échoué (erreur de certificat), et surtout il échappe au verrou `uv.lock`, qui ne peut pas vérifier l'empreinte d'un fichier récupéré en cours de construction. La 1.11 n'a pas cette dépendance (voir JOURNAL.md).

---

## 2. Les trois couches : brute, nettoyée, métier

| Couche | Schéma DuckDB | Contenu | Écrite par |
|---|---|---|---|
| Brute | `raw`, `meta` | Les données telles que reçues, en texte. Historique d'ingestion. | Python |
| Nettoyée | `nettoye` | Données typées, harmonisées, localisées, qualifiées. **Aucune règle métier.** | dbt |
| Métier | `metier` | Tables qui répondent aux questions : faits, dimensions, agrégats. | dbt |
| Référentiel | `referentiel` | Petits fichiers versionnés (les 18 régions). | dbt (*seed*) |

Pourquoi séparer ? Parce que chaque couche a **une seule raison de changer** :

- la brute change si l'API change ;
- la nettoyée change si on découvre un nouveau format ou une erreur de typage ;
- la métier change si la question change (« les régions » devient « les communes »).

Et si une règle métier se révèle fausse, on la corrige et on relance : la donnée brute n'a jamais été altérée.

Les noms de modèles suivent la convention dbt, que tout data engineer reconnaît :

| Préfixe | Sens |
|---|---|
| `stg_` (*staging*) | Une source, nettoyée, une ligne par ligne brute. |
| `int_` (*intermediate*) | Étape de calcul réutilisable (localisation, sites persistants). |
| `fct_` (*fact*) | Des événements : ici, les détections. |
| `dim_` (*dimension*) | Ce qui décrit les événements : départements, régions. |
| `agg_` | Agrégats prêts pour le tableau de bord. |

---

## 3. Organisation du projet `transform/`

```
transform/
├── dbt_project.yml          # nom, couches, paramètres métier (vars)
├── profiles.yml             # connexion : le fichier DuckDB (lu dans DUCKDB_PATH), extension spatiale
├── macros/generate_schema_name.sql
├── seeds/regions.csv        # 18 régions (code Insee, nom)
└── models/
    ├── overview.md          # page d'accueil de la documentation
    ├── brut/_sources.yml    # déclaration de la couche brute
    ├── nettoye/             # stg_ et int_
    └── metier/              # dim_, fct_, agg_
```

Trois détails :

- **`profiles.yml` est versionné.** D'habitude il contient des mots de passe et reste hors du dépôt. Ici, il ne contient que `{{ env_var('DUCKDB_PATH', 'data/feux.duckdb') }}` : aucun secret.
- **`generate_schema_name`** : par défaut, dbt nommerait le schéma `main_metier`. La macro le remplace par `metier`, plus lisible.
- **`feux-transform`** (`src/feux_pipeline/transform.py`) : un raccourci qui lit le `.env` puis appelle dbt avec les bons dossiers. Sans lui, il faudrait taper `dbt build --project-dir transform --profiles-dir transform` et exporter `DUCKDB_PATH` à la main. Il coupe aussi l'envoi de statistiques d'usage à dbt Labs.

---

## 4. La couche brute : déclarer, pas transformer

`models/brut/_sources.yml` déclare les tables écrites par Python comme des **sources** : `raw.firms_detections`, `raw.ref_departements`, `meta.ingestion_runs`, `meta.ingestion_windows`. dbt ne les modifie jamais ; il les lit avec `{{ source('firms', 'firms_detections') }}`.

À quoi bon les déclarer ?

- elles apparaissent dans la documentation et dans le graphe de lignée (on voit d'où vient chaque colonne d'une table métier) ;
- on documente là les pièges du format FIRMS (confiance numérique pour MODIS, `l/n/h` pour VIIRS) ;
- à l'étape 4, on y ajoutera les contrôles de **fraîcheur** (« aucune donnée depuis 2 jours = alerte »).

**Le nouveau référentiel : les contours des départements.** Pour savoir dans quel département tombe un point, il faut leurs contours. Source retenue : le jeu « Contours administratifs » de data.gouv.fr (millésime 2026, simplifié à 100 m, licence ODbL). Il est chargé par un nouveau script, `feux-ref` (`src/feux_pipeline/reference.py`), sur le même modèle que l'ingestion :

- téléchargement avec quelques nouvelles tentatives en cas d'erreur réseau ou serveur, aucune en cas de 404 ;
- copie du fichier dans la zone de dépôt ;
- **validation** avant chargement : FeatureCollection, propriétés `code`/`nom`/`region` présentes, géométries polygonales, pas de doublon, au moins 96 départements ;
- remplacement complet de la table **en une transaction** : un fichier invalide laisse l'ancien référentiel intact ;
- pas de nouveau téléchargement si la table est déjà remplie (`--force` pour forcer). Les contours changent au plus une fois par an.

Pourquoi ne pas versionner ce fichier dans le dépôt, comme les régions ? Il pèse plusieurs mégaoctets et sa licence (ODbL) impose des conditions de partage : mieux vaut le télécharger à la source. Les 18 régions, elles, sont un petit tableau stable, idéal pour un *seed*.

---

## 5. Nettoyer : typer et harmoniser MODIS et VIIRS

`stg_firms__detections.sql` prend chaque ligne brute et la rend exploitable. Aucune ligne n'est supprimée.

| Problème | Solution | Pourquoi |
|---|---|---|
| Tout est du texte | `try_cast(latitude as double)` | `try_cast` renvoie NULL au lieu de planter sur une valeur illisible. Une seule ligne corrompue ne doit pas bloquer tout le pipeline ; les tests de l'étape 4 la signaleront. |
| `acq_time` vaut parfois `42` pour 00:42 | `lpad(trim(acq_time), 4, '0')` puis `try_strptime(..., '%Y-%m-%d %H%M')` | Format documenté par FIRMS : HHMM sans zéros garantis. |
| Le code satellite varie selon le produit | Plateforme déduite du **produit demandé** (`VIIRS_NOAA20_NRT` donne NOAA-20) | On contrôle cette colonne nous-mêmes à l'ingestion ; la colonne `satellite`, elle, change de codage d'un produit à l'autre. |
| Confiance : pourcentage (MODIS) ou `l/n/h` (VIIRS) | Trois classes communes : `faible`, `nominale`, `haute`. MODIS : 0-29, 30-79, 80-100 | Seuils du guide utilisateur FIRMS. On garde aussi la valeur brute (`confiance_brute`). |
| Température : canal I-4 (VIIRS) ou 21/22 (MODIS) | `coalesce(bright_ti4, brightness)` | Même grandeur physique, colonne différente. |
| Identifiant | `md5` de la clé brute | Stable d'une exécution à l'autre : indispensable pour l'incrémental et pour relier des tables. |

Les noms de colonnes dérivées sont en français (`date_acquisition`, `classe_confiance`, `est_de_jour`), les termes techniques reconnus restent tels quels (`latitude`, `frp_mw`). Les booléens commencent par `est_` : on lit `where est_feu_probable` comme une phrase.

---

## 6. Localiser : de la latitude au département (SQL spatial)

C'est le cœur de l'étape. On veut, pour chaque point, le département qui le contient : une **jointure spatiale** « point dans polygone ».

DuckDB le fait avec son extension `spatial`, déclarée dans `profiles.yml` (`extensions: [spatial]`) : dbt l'installe et la charge à chaque connexion.

```sql
from detections as d
left join departements as dep
    on ST_Contains(dep.geometrie, ST_Point(d.longitude, d.latitude))
```

Trois pièges :

1. **L'ordre des coordonnées.** En GeoJSON, un point s'écrit `[longitude, latitude]` : x est la longitude. `ST_Point(latitude, longitude)` placerait la France dans l'océan Indien, sans aucune erreur.
2. **Un point sur une frontière** peut toucher deux départements et dupliquer la détection. On n'en garde qu'un avec `qualify row_number() over (partition by detection_id ...) = 1`.
3. **`left join`, pas `join`.** Les points hors de France (Espagne, mer) sont gardés avec `est_en_france = faux`. Ils sortent de la couche métier, mais restent disponibles : à l'échelle du monde, ils deviendront utiles.

**Calculer une surface.** Pour comparer des régions de tailles différentes, il faut leur surface. Les coordonnées sont en degrés, et un degré de longitude ne mesure pas la même distance à Lille qu'à Ajaccio. On reprojette donc en **Lambert-93** (EPSG:2154, la projection légale en métropole, en mètres) avant `ST_Area`. Hors de la métropole, cette projection n'est pas valable : la surface reste NULL (l'outre-mer est hors de l'emprise de toute façon).

**Un piège découvert au premier lancement réel.** Le fichier de data.gouv.fr contient 109 entités, pas 101 : il inclut les 8 collectivités d'outre-mer (Nouvelle-Calédonie, Polynésie, Saint-Pierre-et-Miquelon...), qui ne sont pas des départements et n'appartiennent à aucune région. Le test `relationships` (chaque département doit avoir une région connue) a échoué sur ces 8 lignes, et dbt a **sauté** les modèles qui en dépendaient au lieu de publier des dimensions fausses. C'est exactement le rôle d'un test. Correction : `stg_ref__departements` ne garde que les codes à 2 caractères (métropole, dont 2A et 2B) et les 5 départements d'outre-mer.

**La grille.** On attribue aussi à chaque point une **maille** de 0,01° (environ 1,1 km × 0,75 km en France) : `floor(latitude / 0.01) || '_' || floor(longitude / 0.01)`. Elle sert aux deux sections suivantes.

---

## 7. Un point chaud n'est pas un feu : repérer les sources persistantes

FIRMS détecte **de la chaleur**, pas des feux de forêt. Hauts-fourneaux de Dunkerque, raffineries de Fos-sur-Mer, torchères, centrales : tous apparaissent, toute l'année, au même endroit. Les produits archivés de la NASA ont une colonne `type` qui les signale, mais **pas les données quasi temps réel** que l'on utilise.

Idée : un vrai feu ne brûle pas le même kilomètre carré à plusieurs reprises pendant des semaines ; une usine, si. `int_sites_persistants` calcule, pour chaque maille déjà vue chaude, le nombre de jours distincts de détection et l'**étendue** (jours entre la première et la dernière). Règle :

> une maille vue chaude **au moins 4 jours distincts**, répartis sur **au moins 30 jours**, est une source persistante.

Pourquoi deux seuils ? Avec le premier seul, un grand incendie qui brûle 5 jours d'affilée dans la même maille (Landiras en 2022 a duré des semaines) serait pris pour une usine. Avec l'étendue, il faut que la chaleur revienne sur plus d'un mois. Les deux valeurs sont des `vars` dans `dbt_project.yml`, réglables sans toucher au SQL.

Pourquoi recalculer toute la table à chaque fois ? Parce qu'une nouvelle journée peut faire basculer une maille : la 4e détection d'une usine change le verdict de ses 3 premières, déjà chargées. La table reste petite (une ligne par maille).

**Limite assumée :** il faut de l'historique. Avec les 10 premiers jours de données, aucune maille ne peut atteindre 30 jours d'étendue : la règle ne filtre rien au début. Elle devient efficace après un mois de collecte quotidienne.

---

## 8. La couche métier : signaler plutôt que supprimer

`fct_detections` contient **toutes** les détections situées en France, avec trois colonnes de qualification :

| Colonne | Sens |
|---|---|
| `est_confiance_faible` | Confiance faible : souvent un reflet ou un bord de nuage. |
| `est_site_persistant` | La maille est une source de chaleur persistante. |
| `est_feu_probable` | Ni l'un ni l'autre. |
| `motif_exclusion` | En clair : pourquoi ce n'est pas un feu probable (NULL sinon). |

Pourquoi ne pas supprimer les lignes douteuses ? Parce que :

- on peut **vérifier** le filtrage (combien de détections exclues, pour quel motif, où) ;
- une autre analyse (par exemple la future cartographie exploratoire) peut choisir d'autres règles sans réingérer ;
- si la règle change, il suffit de relancer dbt.

Ce sont les agrégats qui filtrent (`where est_feu_probable`). Les dimensions `dim_departements` et `dim_regions` ajoutent noms, régions et surfaces ; `dim_departements` exporte aussi le contour en GeoJSON pour tracer des cartes sans l'extension spatiale.

---

## 9. Mesurer sans se tromper : détections ou mailles ?

Piège classique avec des données satellites : **le nombre de détections dépend du nombre de satellites**. Aujourd'hui, deux VIIRS (NOAA-20 et NOAA-21) survolent la France ; avant 2023, c'était S-NPP et NOAA-20 ; avant 2018, S-NPP seul. Compter les détections ferait croire que les feux augmentent chaque fois qu'un satellite est lancé.

`agg_feux_jour_departement` propose donc deux mesures :

| Mesure | Ce qu'elle compte | Quand l'utiliser |
|---|---|---|
| `nb_detections` | Chaque pixel chaud, chaque satellite | Intuitif, pour une période où la constellation ne change pas. |
| `nb_mailles_feu` | Les mailles (~1 km²) touchées dans la journée, **tous satellites confondus** | Pour comparer des années. Une zone vue par deux satellites ne compte qu'une fois. |

Le test de bout en bout le vérifie : un feu vu par NOAA-20 et NOAA-21 le même jour dans la même maille donne 2 détections mais 1 maille.

---

## 10. La saison des feux : une définition robuste

« La saison commence-t-elle plus tôt ? » suppose de définir le début de saison. Le premier feu de l'année est une mauvaise mesure : un seul brûlage agricole en janvier le déplace de plusieurs mois.

`agg_saison_region_annee` utilise des **quantiles du cumul** : pour chaque région et chaque année, on cumule jour après jour les mailles en feu ; le début de saison est le jour où l'on atteint **10 %** du total annuel, la fin le jour des **90 %**. Un feu isolé ne pèse presque rien dans ce calcul.

```sql
sum(nb_mailles_feu) over (
    partition by code_region, annee order by date_acquisition
    rows between unbounded preceding and current row
) as cumul_mailles
```

Deux précautions :

- **VIIRS seul**, pour ne pas mélanger des résolutions différentes (375 m contre 1 km pour MODIS) ;
- **couverture** : une année n'est comparable que si on a des données toute l'année. On le calcule à partir de `meta.ingestion_windows` (les journées couvertes par une fenêtre d'ingestion réussie). `est_annee_complete` dit si les dates de saison sont comparables. C'est l'historique d'ingestion de l'étape 2 qui sert directement à l'analyse.

---

## 11. L'incrémental dans dbt

La jointure spatiale est l'opération la plus coûteuse, et le sera encore plus quand on passera au monde entier. `int_detections_localisees` est donc **incrémental** :

```sql
{{ config(materialized='incremental', unique_key='detection_id') }}
...
{% if is_incremental() %}
    and ingere_le > (select max(ingere_le) from {{ this }})
{% endif %}
```

Au premier lancement, tout est traité ; ensuite, seules les lignes arrivées depuis la dernière exécution. `unique_key` garantit qu'une ligne retraitée remplace l'ancienne au lieu de se dupliquer. Ça marche parce que la couche brute ne modifie jamais une ligne existante (`on conflict do nothing` à l'étape 2) : toute nouveauté a un `ingested_at` plus récent.

Quand faut-il tout recalculer ? Si le référentiel des départements change : `uv run feux-transform build --full-refresh`.

Les autres modèles restent des vues ou des tables recalculées en entier : à l'échelle de la France, ils prennent une fraction de seconde, et un modèle complet est plus simple à raisonner qu'un incrémental.

---

## 12. Tester : trois niveaux

| Niveau | Où | Ce qu'il vérifie |
|---|---|---|
| **Tests unitaires dbt** | `unit_tests:` dans les `.yml` | La logique SQL sur des lignes inventées : harmonisation MODIS / VIIRS, règle des sites persistants (usine, grand feu, champ brûlé deux fois), calcul du début et de la fin de saison. |
| **Tests de données dbt** | `data_tests:` dans les `.yml` | Les données réelles : identifiants uniques et non nuls, classes de confiance attendues, chaque détection rattachée à un département connu, chaque département à une région connue. |
| **Test de bout en bout (pytest)** | `tests/test_dbt_models.py` | Une base DuckDB fabriquée avec deux départements fictifs (des rectangles) et des détections choisies ; `dbt build` complet ; vérification des tables métier, puis du chargement incrémental (une nouvelle détection, une seule ligne traitée, relance sans effet). |

Les tests unitaires dbt (disponibles depuis dbt 1.8) sont le bon outil pour une règle métier : on écrit les cas limites en YAML, sans base de données remplie. Le test de bout en bout, lui, prouve que tout s'enchaîne, extension spatiale comprise.

Ce test a besoin de l'extension spatiale, téléchargée au premier usage. Sans réseau il est ignoré, **sauf en CI** où la variable `FEUX_EXIGER_DBT=1` l'oblige à tourner : on ne veut pas d'une CI verte parce qu'un test a été sauté.

Le contrôle complet (fraîcheur, bornes, doublons, et le blocage de la publication en cas d'échec) est l'objet de l'étape 4.

---

## 13. Ce qu'il reste à régler

- **Brûlages agricoles** : ce ne sont pas des feux de forêt, mais ils ne sont ni persistants ni de faible confiance. Il faudra croiser avec l'occupation du sol (Corine Land Cover, par exemple) ou avec la BDIFF.
- **Historique** : l'API NRT ne remonte que sur une période limitée. Pour comparer des saisons sur plusieurs années, il faudra charger les archives (produits « SP »), ce qui posera aussi la question de la persistance des données entre deux exécutions GitHub Actions (étape 5).
- **BDIFF** : la comparaison « part des feux déclarés détectés » viendra avec son chargement annuel ; le modèle `fct_detections`, avec son département et sa maille, est prêt pour cette jointure.
- **Monde** : la jointure spatiale sur des millions de points devra être préfiltrée par emprise. L'incrémental limite déjà le travail aux nouvelles lignes.
