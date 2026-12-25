# Feux : pipeline de données NASA FIRMS

[![CI](https://github.com/spoof1052/feux-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/spoof1052/feux-pipeline/actions/workflows/ci.yml)
[![Pipeline quotidien](https://github.com/spoof1052/feux-pipeline/actions/workflows/quotidien.yml/badge.svg)](https://github.com/spoof1052/feux-pipeline/actions/workflows/quotidien.yml)

🇫🇷 [Français](#français) · 🇬🇧 [English](#english) · **Tableau de bord / Dashboard : [spoof1052.github.io/feux-pipeline](https://spoof1052.github.io/feux-pipeline/)**

## Français

Un pipeline de données de bout en bout, automatisé et gratuit, sur les feux détectés par satellite en France. Chaque jour, il récupère les nouvelles détections de la NASA, les nettoie, les contrôle et publie un tableau de bord. Si un contrôle échoue, rien n'est publié et une alerte s'ouvre. Chaque décision et chaque problème sont notés dans [JOURNAL.md](JOURNAL.md), et chaque étape est expliquée dans [docs/](docs/).

### Le problème

Trois questions :

1. **Quelles régions françaises brûlent le plus ?**
2. **La saison des feux commence-t-elle plus tôt** d'année en année ?
3. **Quelle part des feux déclarés** les satellites détectent-ils vraiment ?

La source est [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/) : des points chauds vus par les capteurs VIIRS (satellites NOAA-20 et NOAA-21, pixel de 375 m) et MODIS (1 km), publiés quelques heures après le passage du satellite. Deux difficultés :

- **un point chaud n'est pas un feu** : aciéries, raffineries et torchères chauffent tous les jours au même endroit ;
- **le nombre de détections dépend du nombre de satellites** en orbite, ce qui fausse les comparaisons d'une année à l'autre.

### L'architecture

```mermaid
flowchart LR
    subgraph SRC["Sources ouvertes"]
        FIRMS["<b>NASA FIRMS</b><br/>VIIRS NOAA-20, NOAA-21 · MODIS"]
        METEO["<b>Open-Meteo</b><br/>météo ERA5 et prévisions, par département"]
        BDIFF["<b>BDIFF</b><br/>52 811 feux déclarés, 2006-2025"]
        EFFIS["<b>EFFIS</b><br/>surfaces brûlées, Copernicus"]
        CLC["<b>Corine Land Cover 2018</b><br/>occupation du sol, SDES"]
        IREP["<b>Registre IREP</b><br/>9 526 sites industriels"]
        GEO["<b>data.gouv.fr</b><br/>contours des départements et des communes"]
    end

    subgraph RUN["GitHub Actions · une fois par jour · job Dagster"]
        ING["<b>Ingestion</b><br/>incrémentale, reprise sur erreur"]
        subgraph DUCK["DuckDB"]
            RAW[("<b>raw · meta</b><br/>tel que reçu, suivi des exécutions")]
            NET[("<b>nettoye</b><br/>typé, localisé")]
            MET[("<b>metier</b><br/>feux qualifiés, épisodes, agrégats")]
            OBS[("<b>observabilite</b><br/>exécutions, contrôles")]
            PRED[("<b>prediction</b><br/>risque par département")]
        end
        ML["<b>Modèle de risque</b><br/>scikit-learn"]
        GATE{{"<b>Porte de qualité</b><br/>contrôles dbt, fraîcheur, non-régression"}}
        PUB["<b>Publication</b><br/>tables en Parquet"]
    end

    REL[("<b>Release GitHub</b><br/>deux copies de la base, à tour de rôle")]
    SITE["<b>GitHub Pages</b><br/>10 pages, flux RSS, GeoParquet, doc dbt"]
    CHAT["<b>Chat</b><br/>Cloudflare Worker · Workers AI"]
    ALERT["<b>Issue d'alerte</b><br/>ouverte puis refermée seule"]

    SRC --> ING --> RAW
    RAW -- dbt --> NET -- dbt --> MET
    RAW -- dbt --> OBS
    MET --> ML --> PRED
    MET --> GATE
    OBS --> GATE
    GATE == "tout est vert" ==> PUB
    GATE == "échec bloquant" ==> ALERT
    PRED -. "non bloquant" .-> PUB
    PUB --> SITE
    SITE -- "résumé des données" --> CHAT
    REL <-. "restaurée, puis sauvegardée" .-> DUCK

    classDef source fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e
    classDef etape fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef stock fill:#fef9c3,stroke:#ca8a04,color:#713f12
    classDef sortie fill:#ccfbf1,stroke:#0d9488,color:#134e4a
    classDef alerte fill:#fce7f3,stroke:#db2777,color:#831843
    class FIRMS,METEO,BDIFF,EFFIS,CLC,IREP,GEO source
    class ING,ML,GATE etape
    class RAW,NET,MET,OBS,PRED,REL stock
    class PUB,SITE,CHAT sortie
    class ALERT alerte
```

| Couche | Rôle | Outils |
|---|---|---|
| Ingestion | Ne redemande que les jours manquants, redemande toujours la veille (données tardives), reprise sur erreur, chargement atomique | Python, httpx |
| Stockage | Une base en un seul fichier, sauvegardée chaque jour dans une release GitHub (deux copies, à tour de rôle) | DuckDB (+ extension spatiale) |
| Transformation | `raw` (tel que reçu) → `nettoye` (typé, rattaché à un département) → `metier` (feux qualifiés, agrégats, épisodes) | dbt |
| Qualité | Tests de données et tests unitaires à chaque exécution. Un échec bloquant empêche la publication, et le site de la veille reste en ligne | dbt, pytest |
| Orchestration | Un job Dagster : chaque modèle dbt est un asset, chaque test un contrôle. Il tourne en local ou sur GitHub Actions | Dagster, GitHub Actions |
| Restitution | Pages statiques dont « Feux en cours » et « Prédiction » (risque de grand feu par département, jusqu'à 15 jours), un flux RSS des nouveaux grands feux, des filtres et recherche par commune dans le navigateur (données précalculées en JSON), aucun serveur ni cookie | Jinja2, Plotly, GitHub Pages |
| Observabilité | Chaque étape enregistrée, page « Santé du pipeline », rapport sur la page du run, issue d'alerte | DuckDB, dbt, `gh` |

Couleurs : bleu pour les sources, orange pour les traitements, jaune pour le stockage, vert-bleu pour la publication, rose pour l'alerte. Un seul workflow, `site.yml`, assemble et met en ligne le site des deux pays : après chaque publication quotidienne et à chaque fusion sur `main`, à partir des dernières tables publiées, sans rappeler FIRMS.

Deux choix de fond :

- **Qualifier plutôt que supprimer.** Les détections douteuses restent dans les données, avec un motif : confiance faible, site industriel, source persistante. Seuls les agrégats les écartent.
- **Compter des mailles-jours plutôt que des détections.** On compte les mailles d'environ 1 km en feu chaque jour : une maille vue par trois satellites ne compte qu'une fois. La mesure reste sensible aux satellites (VIIRS, depuis 2012, voit des feux plus petits), donc on ne compare des années qu'avec un seul instrument.

### Comment lancer

Prérequis : [uv](https://docs.astral.sh/uv/) et une [clé FIRMS gratuite](https://firms.modaps.eosdis.nasa.gov/api/map_key/).

```bash
uv sync                      # installe Python 3.12 et les dépendances
cp .env.example .env         # puis renseigner FIRMS_MAP_KEY
uv run feux-ingest           # 1er lancement : 10 derniers jours ; ensuite : incrémental
uv run feux-ref              # contours des départements et sites industriels (une fois)
uv run feux-bdiff            # feux déclarés (exports BDIFF de data/bdiff/) et contours de leurs communes
uv run feux-effis            # surfaces brûlées EFFIS en France (fichier de 260 Mo, rechargé quand les exports BDIFF changent)
uv run feux-occupation-sol   # occupation du sol de chaque maille (Corine Land Cover 2018, calculée une fois)
uv run feux-meteo            # météo quotidienne par département (rattrapage par morceaux, quota Open-Meteo)
uv run feux-publish          # dbt build + contrôles, puis publication si tout est vert
uv run feux-site             # tableau de bord dans site/
uv run feux-donnees-ouvertes # GeoParquet (site/donnees/geo) et documentation dbt (site/dbt)
uv run feux-prediction       # modèle de risque de grands feux (meta.modele_risque), réentraîné chaque 1er novembre, --force pour forcer
uv run feux-prediction --bilan 2026   # bilan de saison : départs observés contre risque prévu, par mois et département
python -m http.server 8000 --directory site   # puis ouvrir http://localhost:8000 (les filtres lisent des fichiers JSON)
uv run feux-rapport          # résumé de la dernière exécution
uv run feux-historique --simulation   # historique : plan et durée, sans rien télécharger
uv run feux-historique       # charge l'archive FIRMS, aussi loin qu'elle remonte (~1 h 15 au moins)
```

Ou tout d'un coup, avec l'interface Dagster : `uv run dagster dev -m feux_pipeline.orchestration`, puis ouvrir http://127.0.0.1:3000.

Tests, lint et types : `uv run pytest`, `uv run ruff check .` et `uv run mypy` (ou, une fois pour toutes, `uv run pre-commit install` pour les lancer avant chaque commit). Documentation dbt : en ligne sur [spoof1052.github.io/feux-pipeline/dbt](https://spoof1052.github.io/feux-pipeline/dbt/) (avec le schéma de lignée), ou en local avec `uv run feux-transform docs generate`, puis `uv run feux-transform docs serve`. Données ouvertes en GeoParquet : [catalogue](https://spoof1052.github.io/feux-pipeline/donnees/).

Pour l'exécution quotidienne sur un fork : ajouter le secret `FIRMS_MAP_KEY` au dépôt, puis choisir « GitHub Actions » comme source de GitHub Pages. Pour charger l'historique en production : Actions, « Pipeline quotidien », « Run workflow », avec `max` (ou une date) dans le champ du rattrapage ([détails](docs/etape-9-historique.md)).

### L'Australie

Depuis décembre 2026, le menu « Pays » ouvre une [version australienne](https://spoof1052.github.io/feux-pipeline/australie/) : mêmes pages, avec des données et des règles à elle. `FEUX_PAYS=australie` choisit le pays ; chaque pays a sa base (`data/australie/feux.duckdb`), sa release et son workflow (`australie.yml`, 9 h 17 UTC). Une panne d'un pays ne bloque pas l'autre.

| | France | Australie |
|---|---|---|
| Satellites | VIIRS et MODIS, depuis 2000 | NOAA-20 seul, depuis avril 2018 ; Himawari-9 pour le suivi horaire |
| Découpage | Régions, départements, communes | États, 57 régions NRM, localités |
| Feux déclarés | BDIFF | Geoscience Australia, 2020-2025 |
| Sites industriels | IREP | National Pollutant Inventory |
| Prédiction | Jusqu'à 15 jours | Jusqu'à 3 jours |

```bash
export FEUX_PAYS=australie   # PowerShell : $env:FEUX_PAYS = "australie"
uv run feux-ref && uv run feux-ingest && uv run feux-declares-au && uv run feux-himawari
uv run feux-publish          # écrit data/australie/publication
```

Choix, mesures et limites : [cahier des charges](docs/cahier-des-charges-australie.md).

### Les résultats chiffrés

Ces chiffres viennent de la base de production du 23 décembre 2026, sur toute l'archive FIRMS depuis le 1er novembre 2000. Les totaux bougent un peu chaque jour ; le [site](https://spoof1052.github.io/feux-pipeline/) donne ceux du jour. Le total national compte des mailles distinctes, ici comme sur le site. Dans les chiffres par région de ce tableau, une maille à cheval sur deux départements compte dans chacun : leur somme (89 084) dépasse donc un peu le total national (88 959).

| Mesure | Valeur |
|---|---|
| Détections reçues dans l'emprise | 829 642 (MODIS depuis novembre 2000, VIIRS depuis janvier 2012) |
| Détections situées en France | 412 681 |
| Écartées comme sites industriels (registre IREP de 9 526 établissements) | 248 767, soit 60 % (en tête : une usine de chaux, 92 487 détections, puis une usine de ferromanganèse, 42 336) |
| Écartées comme sources de chaleur persistantes, puis pour confiance faible | 10 172, puis 6 562 |
| Feux probables | 147 180, soit 88 959 mailles-jours et 51 971 épisodes, dans les 96 départements |
| Classement des régions (mailles-jours) | Nouvelle-Aquitaine 23 788, Occitanie 19 378, Provence-Alpes-Côte d'Azur 8 910, Auvergne-Rhône-Alpes 6 642 |
| Effet des filtres de sites sur le classement | sans eux, Provence-Alpes-Côte d'Azur (43 356) et les Hauts-de-France (35 814) arriveraient en tête ; ils tombent à 8 910 et 2 916 |
| Grands feux (épisodes d'au moins 5 mailles-jours, affichés par défaut) | 1 645 épisodes, 20 811 mailles-jours, dans 83 départements |
| Plus grands épisodes | Gironde, juillet 2026 (1 064 mailles-jours en 11 jours) ; Pyrénées-Atlantiques, février 2026 (743) et février 2019 (603) ; Gironde, juillet 2022 (542) |
| Début de la saison estivale (MODIS 2001-2026, France métropolitaine, sans écobuages ni brûlages) | vers le 1er juillet en 2001-2013, vers le 30 juin en 2014-2026 (médianes) : pas nettement plus tôt. Avec les brûlages, certaines pentes régionales racontent autre chose : −17,5 jours par décennie en Centre-Val de Loire |
| Feux déclarés vus par satellite (BDIFF 2006-2025, métropole, 50 946 feux localisés) | 10,7 % des feux, mais 74,3 % de la surface brûlée : 6,0 % des feux de moins de 1 ha, 17,7 % de 1 à 10 ha, 53,1 % de 10 à 100 ha, 86,5 % des feux de 100 ha et plus. Règle de l'étape 10 (feux probables FIRMS seuls) : 82,3 % des feux de 100 ha et plus |
| Ce qui a fait passer les feux de 100 ha et plus vus de 82,3 % à 86,5 % (282 feux) | les détections écartées comme industrielles ou persistantes : 240 vus au lieu de 232, hasard de 2,3 à 4,3 % ; puis les surfaces brûlées EFFIS (Copernicus) : 244 vus, sans hausse du hasard. Depuis 2016, où EFFIS couvre la France : 92,3 %. Le gain d'EFFIS est faible car il part des mêmes images MODIS |
| Effet de VIIRS sur les feux de 10 ha et plus | 40,2 % vus avant 2012 (MODIS seul), 63,7 % depuis |
| Robustesse de l'appariement (feux de 10 ha et plus, règle de l'étape 10) | 55,5 % à 2 km ; 50,4 % à 0 km, 58,0 % à 5 km. Avec les dates décalées d'un an, 2,9 % des feux de 10 ha et plus seraient « vus » par hasard (1,8 % de tous les feux) ; 3,9 % avec la règle actuelle |
| Rattrapage de l'historique (GitHub Actions) | 3 343 fenêtres de 5 jours, 0 échec, 794 772 lignes nouvelles, 1 h 22 dont 40 min de pauses imposées par le quota de l'API |
| Coût | 0 € : GitHub Actions, GitHub Pages et des données ouvertes |

Le rattrapage a réussi au troisième essai. L'API refusait les fenêtres de 10 jours que sa documentation annonce, puis elle a coupé le deuxième run au quota. Les deux échecs et leurs correctifs sont dans le [journal](JOURNAL.md).

### Les limites

- **Le début de saison est une description, pas un test statistique.** Il varie beaucoup d'une année à l'autre. Il est mesuré avec MODIS seul, pour comparer des années homogènes, mais MODIS voit mal les feux rapides.
- **Le filtre industriel écarte aussi un peu de vrais feux.** Pendant les incendies de Gironde du 12 au 25 juillet 2022, environ 490 détections sur 5 670 (9 %) tombent près d'un site IREP vu chaud plusieurs jours. J'ai essayé une règle plus stricte : elle n'en récupère qu'une centaine, donc je l'ai gardée telle quelle.
- **Le registre IREP publié ne contient que l'année 2019.** Il sert pour toute l'archive : un site fermé avant 2019 n'est pas connu, et un site ouvert depuis peut écarter des détections antérieures.
- **La BDIFF ne donne que la commune d'un feu déclaré**, pas sa position. Un feu satellite voisin sans rapport peut être pris pour lui, surtout dans les grandes communes en été. La table croisée avec les détections est une version transformée par l'auteur du projet, et non la donnée d'origine. Elle ne recense que les feux de forêt, pas les feux agricoles, et ses exports sont mis à jour à la main une fois par an ([étape 10](docs/etape-10-bdiff.md)). Sur les 31 feux de plus de 1 000 ha, 2 ne sont pas appariés : le feu de Landiras d'août 2022 (repris le 9 août, mais déclaré le 12, quand il brûlait à 4 km de la commune ; EFFIS trace bien sa surface, mais à Belin-Béliet) et celui de Vendémian en 2009. Celui de Rognac en 2016 est retrouvé depuis l'étape 11.
- **La recherche par commune part du centre de la commune**, pas de ses limites : dans une grande commune, un rayon de 2 km n'en couvre qu'une partie.
- **Le type de feu (végétation naturelle, agricole) vient de Corine Land Cover 2018** : unité minimale de 25 ha, millésime unique. Une parcelle agricole au milieu d'un bois, ou une coupe rase depuis 2018, est mal classée. Sur 2006-2025, 59 % des épisodes FIRMS sont agricoles et seuls 4,5 % d'entre eux correspondent à un feu de la BDIFF, contre 17,8 % des épisodes en végétation naturelle ([étape 14](docs/etape-14-occupation-sol.md)).

- **EFFIS ne couvre la France que depuis 2016**, ne vise que les feux d'environ 30 ha et plus, et ne distingue pas un incendie d'un brûlage dirigé. Ses dates encadrent le feu sans donner l'heure de départ.
- **La météo est prise en un seul point par département**, son centre, sur la grille de 25 km d'ERA5 : grossier en montagne. Son historique se charge par morceaux (quota gratuit d'Open-Meteo) ; le lien entre sécheresse et grands feux est une corrélation. Le modèle de la page Prédiction classe bien les jours, mais ses probabilités les plus hautes restent environ 1,3 fois trop fortes, même corrigées sur les années passées.
- **Une détection n'est pas un incendie confirmé**, et un feu sous les nuages n'est pas vu.
- **GitHub désactive un workflow planifié après 60 jours sans activité** sur le dépôt, et si les deux pays s'arrêtent ensemble, personne n'alerte : un run qui n'a pas lieu ne le peut pas (sinon, chaque pays surveille l'autre).

### Pour aller plus loin

[Ingestion](docs/etape-2-ingestion.md) · [Transformation](docs/etape-3-transformation.md) · [Qualité](docs/etape-4-qualite.md) · [Orchestration](docs/etape-5-orchestration.md) · [Tableau de bord](docs/etape-6-tableau-de-bord.md) · [Observabilité](docs/etape-7-observabilite.md) · [Architecture](docs/etape-8-architecture.md) · [Historique](docs/etape-9-historique.md) · [Feux déclarés](docs/etape-10-bdiff.md) · [Filtres et recherche](docs/etape-11-filtres-recherche.md) · [EFFIS](docs/etape-12-effis.md) · [Météo](docs/etape-13a-meteo.md) · [Feux agricoles](docs/etape-14-occupation-sol.md) · [Alertes](docs/etape-15-alertes.md) · [Journal](JOURNAL.md)

## English

An automated, free, end-to-end data pipeline on satellite-detected fires in France. Every day it fetches NASA's new detections, cleans and checks them, and publishes a dashboard. If a check fails, nothing is published and an alert is opened. Every decision and problem is logged in [JOURNAL.md](JOURNAL.md) (in French), and each step is explained in [docs/](docs/).

### The problem

Three questions:

1. **Which French regions burn the most?**
2. **Is the fire season starting earlier** each year?
3. **What share of declared fires** do satellites actually detect?

The source is [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/): hotspots seen by VIIRS (NOAA-20 and NOAA-21 satellites, 375 m pixels) and MODIS (1 km), published a few hours after each pass. Two difficulties:

- **a hotspot is not a fire**: steelworks, refineries and flares are hot every day in the same place;
- **detection counts depend on how many satellites are flying**, which skews year-on-year comparisons.

### Architecture

```mermaid
flowchart LR
    subgraph SRC["Open data sources"]
        FIRMS["<b>NASA FIRMS</b><br/>VIIRS NOAA-20, NOAA-21 · MODIS"]
        METEO["<b>Open-Meteo</b><br/>ERA5 weather and forecasts, per department"]
        BDIFF["<b>BDIFF</b><br/>52,811 declared fires, 2006–2025"]
        EFFIS["<b>EFFIS</b><br/>burnt areas, Copernicus"]
        CLC["<b>Corine Land Cover 2018</b><br/>land cover, SDES"]
        IREP["<b>IREP register</b><br/>9,526 industrial sites"]
        GEO["<b>data.gouv.fr</b><br/>department and municipality boundaries"]
    end

    subgraph RUN["GitHub Actions · once a day · Dagster job"]
        ING["<b>Ingestion</b><br/>incremental, retries on error"]
        subgraph DUCK["DuckDB"]
            RAW[("<b>raw · meta</b><br/>as received, run tracking")]
            NET[("<b>nettoye</b><br/>typed, located")]
            MET[("<b>metier</b><br/>qualified fires, episodes, aggregates")]
            OBS[("<b>observabilite</b><br/>runs, checks")]
            PRED[("<b>prediction</b><br/>risk per department")]
        end
        ML["<b>Risk model</b><br/>scikit-learn"]
        GATE{{"<b>Quality gate</b><br/>dbt checks, freshness, non-regression"}}
        PUB["<b>Publication</b><br/>Parquet tables"]
    end

    REL[("<b>GitHub release</b><br/>two alternating copies of the database")]
    SITE["<b>GitHub Pages</b><br/>10 pages, RSS feed, GeoParquet, dbt docs"]
    CHAT["<b>Chat</b><br/>Cloudflare Worker · Workers AI"]
    ALERT["<b>Alert issue</b><br/>opened, then closed automatically"]

    SRC --> ING --> RAW
    RAW -- dbt --> NET -- dbt --> MET
    RAW -- dbt --> OBS
    MET --> ML --> PRED
    MET --> GATE
    OBS --> GATE
    GATE == "all green" ==> PUB
    GATE == "blocking failure" ==> ALERT
    PRED -. "non-blocking" .-> PUB
    PUB --> SITE
    SITE -- "data summary" --> CHAT
    REL <-. "restored, then saved" .-> DUCK

    classDef source fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e
    classDef etape fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef stock fill:#fef9c3,stroke:#ca8a04,color:#713f12
    classDef sortie fill:#ccfbf1,stroke:#0d9488,color:#134e4a
    classDef alerte fill:#fce7f3,stroke:#db2777,color:#831843
    class FIRMS,METEO,BDIFF,EFFIS,CLC,IREP,GEO source
    class ING,ML,GATE etape
    class RAW,NET,MET,OBS,PRED,REL stock
    class PUB,SITE,CHAT sortie
    class ALERT alerte
```

Colours: blue for sources, orange for processing, yellow for storage, teal for publication, pink for the alert. The database schemas keep their French names: `nettoye` (cleaned), `metier` (business), `observabilite` (observability). A single workflow, `site.yml`, builds and deploys both countries' site after each daily publication and on every merge to `main`, from the last published tables, without calling FIRMS again.

| Layer | Role | Tools |
|---|---|---|
| Ingestion | Only requests missing days, always re-requests the last day (late data), retries, atomic loads | Python, httpx |
| Storage | A single-file database, backed up daily as a GitHub release asset (two alternating copies) | DuckDB (+ spatial extension) |
| Transformation | `raw` (as received) → `nettoye` (typed, matched to a department) → `metier` (qualified fires, aggregates, episodes) | dbt |
| Quality | Data tests and unit tests on every run. A blocking failure stops publication, and yesterday's site stays online | dbt, pytest |
| Orchestration | One Dagster job: every dbt model is an asset, every test an asset check. It runs locally or on GitHub Actions | Dagster, GitHub Actions |
| Presentation | Static pages including "Fires in progress" and "Prediction" (large-fire risk per department, up to 15 days ahead), an RSS feed of new large fires, filters and a municipality search running in the browser (precomputed JSON), no server, no cookies | Jinja2, Plotly, GitHub Pages |
| Observability | Every step recorded, a "pipeline health" page, a run summary, an alert issue | DuckDB, dbt, `gh` |

Two design choices:

- **Flag, don't delete.** Doubtful detections stay in the data with a reason: low confidence, industrial site, persistent source. Only the aggregates exclude them.
- **Count cell-days, not detections.** Measures count ~1 km grid cells on fire each day: a cell seen by three satellites counts once. The measure still depends on the satellites (VIIRS, since 2012, sees smaller fires), so years are only compared within a single instrument.

### How to run

Requirements: [uv](https://docs.astral.sh/uv/) and a [free FIRMS key](https://firms.modaps.eosdis.nasa.gov/api/map_key/).

```bash
uv sync                      # installs Python 3.12 and dependencies
cp .env.example .env         # then set FIRMS_MAP_KEY
uv run feux-ingest           # first run: last 10 days; afterwards: incremental
uv run feux-ref              # department boundaries and industrial sites (once)
uv run feux-bdiff            # declared fires (BDIFF exports in data/bdiff/) and their municipalities
uv run feux-effis            # EFFIS burnt areas in France (260 MB file, reloaded when the BDIFF exports change)
uv run feux-occupation-sol   # land cover of each grid cell (Corine Land Cover 2018, computed once)
uv run feux-meteo            # daily weather per department (backfilled in chunks, Open-Meteo quota)
uv run feux-publish          # dbt build + checks, then publish if everything is green
uv run feux-site             # dashboard in site/
uv run feux-donnees-ouvertes # GeoParquet (site/donnees/geo) and dbt docs (site/dbt)
uv run feux-prediction       # large-fire risk model (meta.modele_risque), retrained every November 1st, --force to force
uv run feux-prediction --bilan 2026   # season review: observed starts vs predicted risk, by month and département
python -m http.server 8000 --directory site   # then open http://localhost:8000 (filters read JSON files)
uv run feux-rapport          # summary of the last run
uv run feux-historique --simulation   # history: plan and duration, downloads nothing
uv run feux-historique       # loads the FIRMS archive as far back as it goes (1 h 15 at least)
```

Or run everything from the Dagster UI: `uv run dagster dev -m feux_pipeline.orchestration`, then open http://127.0.0.1:3000.

Tests, lint and types: `uv run pytest`, `uv run ruff check .` and `uv run mypy` (or run `uv run pre-commit install` once to check before every commit). dbt docs: `uv run feux-transform docs generate`, then `uv run feux-transform docs serve`.

To run it daily on a fork, add the `FIRMS_MAP_KEY` repository secret and set "GitHub Actions" as the GitHub Pages source. To load the history in production: Actions, "Pipeline quotidien", "Run workflow", with `max` (or a date) in the backfill field ([details, FR](docs/etape-9-historique.md)).

### Australia

Since December 2026, the "Pays" menu opens an [Australian version](https://spoof1052.github.io/feux-pipeline/australie/) (in French): same pages, own data and rules. `FEUX_PAYS=australie` selects the country; each one has its own database, release and workflow (`australie.yml`, 09:17 UTC), so a failure in one never blocks the other. It uses NOAA-20 only (since April 2018, so years stay comparable), Himawari-9 for hourly tracking, 57 NRM regions, and Geoscience Australia's declared fires. Predictions stop at 3 days. Details: [specification](docs/cahier-des-charges-australie.md) (French).

### Results

These figures come from the production database of 23 December 2026, over the whole FIRMS archive since 1 November 2000. Totals move a little every day; the [site](https://spoof1052.github.io/feux-pipeline/) shows the current ones. The national total counts distinct cells, here and on the site. In this table's regional figures, a cell straddling two departments counts in each, so their sum (89,084) is slightly above the national total (88,959).

| Measure | Value |
|---|---|
| Detections received in the bounding box | 829,642 (MODIS since November 2000, VIIRS since January 2012) |
| Detections located in France | 412,681 |
| Excluded as industrial sites (IREP register, 9,526 facilities) | 248,767, i.e. 60 % (top: a lime plant, 92,487 detections, then a ferromanganese plant, 42,336) |
| Excluded as persistent heat sources, then for low confidence | 10,172, then 6,562 |
| Probable fires | 147,180, i.e. 88,959 cell-days and 51,971 episodes, in all 96 departments |
| Region ranking (cell-days) | Nouvelle-Aquitaine 23,788, Occitanie 19,378, Provence-Alpes-Côte d'Azur 8,910, Auvergne-Rhône-Alpes 6,642 |
| Effect of the site filters on the ranking | without them, Provence-Alpes-Côte d'Azur (43,356) and Hauts-de-France (35,814) would come first; they drop to 8,910 and 2,916 |
| Large fires (episodes of at least 5 cell-days, shown by default) | 1,645 episodes, 20,811 cell-days, in 83 departments |
| Largest episodes | Gironde, July 2026 (1,064 cell-days over 11 days); Pyrénées-Atlantiques, February 2026 (743) and February 2019 (603); Gironde, July 2022 (542) |
| Summer season start (MODIS 2001–2026, mainland France, without pastoral or agricultural burning) | around 1 July in 2001–2013, around 30 June in 2014–2026 (medians): not clearly earlier. With burning included, some regional slopes tell another story: −17.5 days per decade in Centre-Val de Loire |
| Declared fires seen by satellite (BDIFF 2006–2025, mainland, 50,946 located fires) | 10.7 % of fires, but 74.3 % of the burned area: 6.0 % of fires under 1 ha, 17.7 % at 1–10 ha, 53.1 % at 10–100 ha, 86.5 % of fires of 100 ha or more. Step 10 rule (FIRMS probable fires only): 82.3 % of fires of 100 ha or more |
| What took fires of 100 ha or more from 82.3 % to 86.5 % seen (282 fires) | detections excluded as industrial or persistent: 240 seen instead of 232, chance matches from 2.3 to 4.3 %; then EFFIS burnt areas (Copernicus): 244 seen, with no increase in chance matches. Since 2016, when EFFIS covers France: 92.3 %. EFFIS adds little because it starts from the same MODIS images |
| Effect of VIIRS on fires of 10 ha or more | 40.2 % seen before 2012 (MODIS only), 63.7 % since |
| Robustness of the matching (fires of 10 ha or more, step 10 rule) | 55.5 % at 2 km; 50.4 % at 0 km, 58.0 % at 5 km. With dates shifted by one year, 2.9 % of fires of 10 ha or more would be "seen" by chance (1.8 % of all fires); 3.9 % with the current rule |
| History backfill (GitHub Actions) | 3,343 five-day windows, 0 failures, 794,772 new rows, 1 h 22 min including 40 min of pauses forced by the API quota |
| Cost | €0: GitHub Actions, GitHub Pages and open data |

The backfill succeeded on the third attempt. The API refused the 10-day windows its documentation advertises, then cut the second run off at the quota. Both failures and their fixes are in the [journal](JOURNAL.md).

### Limits

- **The season start is a description, not a statistical test.** It varies a lot from year to year. It is measured with MODIS alone, to compare like with like, but MODIS misses many fast-moving fires.
- **The industrial filter also removes some real fires.** During the Gironde fires of 12–25 July 2022, about 490 of 5,670 detections (9 %) fall near an IREP site seen hot on several days. I tried a stricter rule: it only recovers about a hundred, so I kept the rule as it is.
- **The published IREP register only covers 2019.** It is used for the whole archive: a site closed before 2019 is unknown, and a site opened since can exclude earlier detections.
- **BDIFF only gives the municipality of a declared fire**, not its position. An unrelated nearby satellite fire can be matched to it, especially in large municipalities in summer. The BDIFF table joined with satellite detections is a version transformed by this project's author, not the original data. It only covers forest fires, not agricultural fires, and its exports are updated by hand once a year ([step 10, FR](docs/etape-10-bdiff.md)). Of the 31 fires over 1,000 ha, 2 are not matched: the Landiras fire of August 2022 (restarted on 9 August but declared on the 12th, when it was burning 4 km from the municipality; EFFIS does map its burnt area, but in Belin-Béliet) and Vendémian in 2009. Rognac in 2016 has been matched since step 11.
- **The municipality search starts from the municipality's centre**, not its boundary: in a large municipality, a 2 km radius only covers part of it.
- **Fire type (natural vegetation, agricultural) comes from Corine Land Cover 2018**: 25 ha minimum mapping unit, a single vintage. A field inside a wood, or a clear-cut since 2018, is misclassified. Over 2006-2025, 59 % of FIRMS episodes are agricultural and only 4.5 % of them match a BDIFF fire, against 17.8 % of natural vegetation episodes ([step 14, FR](docs/etape-14-occupation-sol.md)).

- **EFFIS only covers France since 2016**, targets fires of about 30 ha or more, and does not tell a wildfire from a prescribed burn. Its dates bracket the fire without giving the start time.
- **Weather is taken at a single point per department**, its centre, on ERA5's 25 km grid: coarse in mountains. Its history is loaded in chunks (Open-Meteo free quota); the link between drought and large fires is a correlation. The model behind the Prediction page ranks days well, but its highest probabilities are still about 1.3 times too high, even after correction on past years.
- **A detection is not a confirmed fire**, and a fire under clouds is not seen.
- **GitHub disables a scheduled workflow after 60 days without repository activity**, and if both countries stop together nobody is alerted: a run that never happens cannot do it (otherwise, each country watches the other).

### Further reading (French)

[Ingestion](docs/etape-2-ingestion.md) · [Transformation](docs/etape-3-transformation.md) · [Quality](docs/etape-4-qualite.md) · [Orchestration](docs/etape-5-orchestration.md) · [Dashboard](docs/etape-6-tableau-de-bord.md) · [Observability](docs/etape-7-observabilite.md) · [Architecture](docs/etape-8-architecture.md) · [History](docs/etape-9-historique.md) · [Declared fires](docs/etape-10-bdiff.md) · [Filters and search](docs/etape-11-filtres-recherche.md) · [EFFIS](docs/etape-12-effis.md) · [Weather](docs/etape-13a-meteo.md) · [Agricultural fires](docs/etape-14-occupation-sol.md) · [Alerts](docs/etape-15-alertes.md) · [Journal](JOURNAL.md)

---

*Données / Data : NASA FIRMS. « We acknowledge the use of data and/or imagery from NASA's Fire Information for Resource Management System (FIRMS), part of NASA's Earth Science Data and Information System (ESDIS). » Contours des départements et des communes / Department and municipality boundaries : data.gouv.fr (ODbL). Feux de forêt déclarés / Declared forest fires : [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (ministère de l'Agriculture et IGN), [fiche data.gouv.fr](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff), Licence Ouverte 2.0 selon data.gouv.fr, confirmation demandée à l'IGN / according to data.gouv.fr, confirmation requested from IGN ; feux de 2006 à 2025, exportés le 11 décembre 2026 / fires from 2006 to 2025, exported on 11 December 2026. La table croisée est une version transformée par l'auteur du projet / the joined table is a version transformed by this project's author. Surfaces brûlées / Burnt areas : EFFIS, Copernicus (© European Union, 1995-2026, CC BY 4.0). Météo / Weather : Open-Meteo (Zippenfenig, 2023), réanalyse ERA5 / ERA5 reanalysis, Copernicus Climate Change Service (CC BY 4.0). Occupation du sol / Land cover : Corine Land Cover 2018, SDES (Licence Ouverte). Sites industriels / Industrial sites : Registre français des émissions polluantes (IREP, Géorisques / INERIS, Licence Ouverte). Contours des régions : union des départements / Region boundaries: union of departments. Fond de la carte « Ma commune » / Base map of the municipality search : IGN Géoplateforme (Licence Ouverte). Tracés de la carte des feux / Fire map rendering : d3-geo (ISC).*
