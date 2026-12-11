# Feux : pipeline de données NASA FIRMS

[![CI](https://github.com/spoof1052/feux-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/spoof1052/feux-pipeline/actions/workflows/ci.yml)
[![Pipeline quotidien](https://github.com/spoof1052/feux-pipeline/actions/workflows/quotidien.yml/badge.svg)](https://github.com/spoof1052/feux-pipeline/actions/workflows/quotidien.yml)

🇫🇷 [Français](#français) · 🇬🇧 [English](#english) · **Tableau de bord / Dashboard : [spoof1052.github.io/feux-pipeline](https://spoof1052.github.io/feux-pipeline/)**

## Français

Un pipeline de données de bout en bout, automatisé et gratuit, sur les feux détectés par satellite en France. Chaque matin, il récupère les nouvelles détections de la NASA, les nettoie, les contrôle et publie un tableau de bord. Si un contrôle échoue, rien n'est publié et une alerte s'ouvre. Chaque décision et chaque problème sont notés dans [JOURNAL.md](JOURNAL.md), et chaque étape est expliquée dans [docs/](docs/).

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
%%{init: {"theme": "base", "flowchart": {"curve": "basis", "nodeSpacing": 28, "rankSpacing": 46, "padding": 14}, "themeVariables": {"fontFamily": "-apple-system, Segoe UI, Helvetica, Arial, sans-serif", "fontSize": "15px", "lineColor": "#ee6a1c", "clusterBkg": "#0b1020", "clusterBorder": "#232b45", "titleColor": "#9aa3b5", "edgeLabelBackground": "#161d33", "textColor": "#e8e6e3"}}}%%
flowchart LR
  subgraph CARD[" "]
    direction LR
    subgraph SRC["🌍  SOURCES OUVERTES"]
        direction TB
        FIRMS["🛰️ <b>NASA FIRMS</b><br/><small>VIIRS NOAA-20 / 21 · MODIS</small>"]
        DEP["🗺️ <b>data.gouv.fr</b><br/><small>contours des départements</small>"]
        IREP["🏭 <b>Registre IREP</b><br/><small>9 526 sites industriels</small>"]
    end

    subgraph RUN["⚙️  GITHUB ACTIONS · CHAQUE JOUR À 05:17 UTC · JOB DAGSTER"]
        direction LR
        ING["📥 <b>Ingestion</b><br/><small>incrémentale · reprise sur erreur</small>"]
        subgraph DUCK["🦆  DUCKDB"]
            direction LR
            RAW[("<b>raw</b><br/><small>tel que reçu</small>")]
            NET[("<b>nettoye</b><br/><small>typé · localisé</small>")]
            MET[("<b>metier</b><br/><small>feux · épisodes</small>")]
            OBS[("<b>observabilite</b><br/><small>runs · contrôles</small>")]
        end
        GATE{{"🛡️ <b>Porte de qualité</b><br/><small>99 contrôles dbt</small>"}}
    end

    REL[("💾 <b>Release GitHub</b><br/><small>base sauvegardée · 4,4 Mo</small>")]
    SITE["🌐 <b>Tableau de bord</b><br/><small>GitHub Pages · 6 pages</small>"]
    ALERT["🚨 <b>Issue d'alerte</b><br/><small>ouverte puis refermée seule</small>"]

  end

    FIRMS --> ING
    DEP --> ING
    IREP --> ING
    ING --> RAW
    RAW -- "dbt" --> NET
    NET -- "dbt" --> MET
    RAW -. "dbt" .-> OBS
    MET --> GATE
    OBS --> GATE
    GATE == "✅ tout est vert" ==> SITE
    GATE == "❌ contrôle bloquant" ==> ALERT
    REL <-. "restaurée · sauvegardée" .-> DUCK

    classDef source fill:#11182b,stroke:#18a9bb,stroke-width:1.5px,color:#e8e6e3
    classDef step fill:#1a1f33,stroke:#ee6a1c,stroke-width:1.5px,color:#e8e6e3
    classDef store fill:#21150f,stroke:#ffd08a,stroke-width:1.5px,color:#ffd08a
    classDef gate fill:#ee6a1c,stroke:#ffd08a,stroke-width:2px,color:#0b1020
    classDef ok fill:#0d2a2f,stroke:#18a9bb,stroke-width:2px,color:#e8e6e3
    classDef alert fill:#2a1020,stroke:#d9468a,stroke-width:2px,color:#e8e6e3
    class FIRMS,DEP,IREP source
    class ING step
    class RAW,NET,MET,OBS,REL store
    class GATE gate
    class SITE ok
    class ALERT alert
    style CARD fill:#070a15,stroke:#232b45
    style SRC fill:#0b1020,stroke:#232b45,color:#9aa3b5
    style RUN fill:#0b1020,stroke:#3a4466,color:#9aa3b5
    style DUCK fill:#120f14,stroke:#4a2316,color:#ffd08a

    linkStyle 0,1,2,3 stroke:#18a9bb,stroke-width:1.6px
    linkStyle 4,5,6,7,8 stroke:#ee6a1c,stroke-width:2px,color:#ffd08a
    linkStyle 9 stroke:#18a9bb,stroke-width:2.5px,color:#e8e6e3
    linkStyle 10 stroke:#d9468a,stroke-width:2.5px,color:#e8e6e3
    linkStyle 11 stroke:#8b76f2,stroke-width:1.5px,color:#c9bfff
```

| Couche | Rôle | Outils |
|---|---|---|
| Ingestion | Ne redemande que les jours manquants, redemande toujours la veille (données tardives), reprise sur erreur, chargement atomique | Python, httpx |
| Stockage | Une base en un seul fichier, sauvegardée chaque jour dans une release GitHub | DuckDB (+ extension spatiale) |
| Transformation | `raw` (tel que reçu) → `nettoye` (typé, rattaché à un département) → `metier` (feux qualifiés, agrégats, épisodes) | dbt |
| Qualité | 94 tests de données et 5 tests unitaires. Un échec bloquant empêche la publication, et le site de la veille reste en ligne | dbt, pytest |
| Orchestration | Un job Dagster : chaque modèle dbt est un asset, chaque test un contrôle. Il tourne en local ou sur GitHub Actions | Dagster, GitHub Actions |
| Restitution | Six pages statiques, aucun serveur ni cookie | Jinja2, Plotly, GitHub Pages |
| Observabilité | Chaque étape enregistrée, page « Santé du pipeline », rapport sur la page du run, issue d'alerte | DuckDB, dbt, `gh` |

Couleurs : bleu pour les sources, orange pour les transformations, crème pour le stockage, vert-bleu pour la publication, rose pour l'alerte.

Deux choix de fond :

- **Qualifier plutôt que supprimer.** Les détections douteuses restent dans les données, avec un motif : confiance faible, site industriel, source persistante. Seuls les agrégats les écartent.
- **Compter des mailles-jours plutôt que des détections.** On compte les mailles d'environ 1 km en feu chaque jour, indépendamment du nombre de satellites qui les ont vues.

### Comment lancer

Prérequis : [uv](https://docs.astral.sh/uv/) et une [clé FIRMS gratuite](https://firms.modaps.eosdis.nasa.gov/api/map_key/).

```bash
uv sync                      # installe Python 3.12 et les dépendances
cp .env.example .env         # puis renseigner FIRMS_MAP_KEY
uv run feux-ingest           # 1er lancement : 10 derniers jours ; ensuite : incrémental
uv run feux-ref              # contours des départements et sites industriels (une fois)
uv run feux-publish          # dbt build + contrôles, puis publication si tout est vert
uv run feux-site             # tableau de bord dans site/ (ouvrir site/index.html)
uv run feux-rapport          # résumé de la dernière exécution
uv run feux-historique --simulation   # historique : plan et durée, sans rien télécharger
uv run feux-historique       # charge l'archive FIRMS, aussi loin qu'elle remonte (~1 h 15 au moins)
```

Ou tout d'un coup, avec l'interface Dagster : `uv run dagster dev -m feux_pipeline.orchestration`, puis ouvrir http://127.0.0.1:3000.

Tests, lint et types : `uv run pytest`, `uv run ruff check .` et `uv run mypy` (ou, une fois pour toutes, `uv run pre-commit install` pour les lancer avant chaque commit). Documentation dbt : `uv run feux-transform docs generate`, puis `uv run feux-transform docs serve`.

Pour l'exécution quotidienne sur un fork : ajouter le secret `FIRMS_MAP_KEY` au dépôt, puis choisir « GitHub Actions » comme source de GitHub Pages. Pour charger l'historique en production : Actions, « Pipeline quotidien », « Run workflow », avec `max` (ou une date) dans le champ du rattrapage ([détails](docs/etape-9-historique.md)).

### Les résultats chiffrés

Ces chiffres sont mesurés sur les 10 premiers jours de données (du 1er au 10 décembre 2026), dans la base de production.

| Mesure | Valeur |
|---|---|
| Détections reçues dans l'emprise | 335 |
| Détections situées en France | 222 |
| Écartées comme sites industriels (registre IREP de 9 526 établissements) | 154, soit 69 % (143 autour de Fos et de l'étang de Berre, 11 dans la zone portuaire de Dunkerque) |
| Écartées pour confiance faible | 2 |
| Feux probables | 66, soit 49 mailles-jours en 32 épisodes, dans 18 départements |
| Classement des régions (mailles-jours) | Occitanie 30, Provence-Alpes-Côte d'Azur 7, Corse 5, Nouvelle-Aquitaine 3 |
| Effet de l'audit (règle industrielle à 2 jours au lieu de 3) | Dunkerque n'est plus le 1er « épisode de feu » ; les Hauts-de-France passent de 8 à 1 maille-jour ([rapport d'audit](docs/audit/audit.md)) |
| Effet du filtre industriel sur Provence-Alpes-Côte d'Azur | de 63 à 7 mailles-jours (zone de Fos-sur-Mer et de l'étang de Berre) |
| 1er lancement de l'ingestion, puis 2e (incrémental) | 8 requêtes, 335 lignes, 12,2 s, puis 3 requêtes, 39 lignes dont 0 nouvelle, 5,1 s |
| Durée du job quotidien sur GitHub Actions | 31 à 55 s, plus 12 à 18 s de mise en ligne |
| Base sauvegardée (compressée) | 4,4 Mo |
| Tests | 127 tests pytest, plus 94 tests de données et 5 tests unitaires dbt |
| Coût | 0 € : GitHub Actions, GitHub Pages et des données ouvertes |

Le premier lancement sur GitHub Actions a échoué : sur une machine neuve, dbt recevait un chemin relatif. La porte de qualité a joué son rôle et rien n'a été publié. Le correctif et sa cause sont détaillés dans le [journal](JOURNAL.md).

### Les limites

- **La saison des feux ne peut être comparée qu'une fois l'historique chargé** (`feux-historique`, [étape 9](docs/etape-9-historique.md)). Avant, la page le dit au lieu d'afficher une tendance fausse. Après, deux séries séparées (MODIS depuis 2001, VIIRS depuis 2012) : leur pente est une description, pas un test statistique.
- **La BDIFF (feux déclarés) n'est pas encore intégrée**, donc la question 3 reste ouverte.
- **Le registre IREP publié ne contient que l'année 2019.** Un site fermé depuis peut encore écarter des détections à tort.
- **Dix jours de décembre ne disent rien d'une année.** En hiver, ce sont surtout des brûlages agricoles.
- **Une détection n'est pas un incendie confirmé**, et un feu sous les nuages n'est pas vu.
- **GitHub désactive un workflow planifié après 60 jours sans activité** sur le dépôt, et un run qui n'a pas lieu ne peut pas alerter.

### Pour aller plus loin

[Ingestion](docs/etape-2-ingestion.md) · [Transformation](docs/etape-3-transformation.md) · [Qualité](docs/etape-4-qualite.md) · [Orchestration](docs/etape-5-orchestration.md) · [Tableau de bord](docs/etape-6-tableau-de-bord.md) · [Observabilité](docs/etape-7-observabilite.md) · [Architecture](docs/etape-8-architecture.md) · [Historique](docs/etape-9-historique.md) · [Journal](JOURNAL.md)

## English

An automated, free, end-to-end data pipeline on satellite-detected fires in France. Every morning it fetches NASA's new detections, cleans and checks them, and publishes a dashboard. If a check fails, nothing is published and an alert is opened. Every decision and problem is logged in [JOURNAL.md](JOURNAL.md) (in French), and each step is explained in [docs/](docs/).

### The problem

Three questions:

1. **Which French regions burn the most?**
2. **Is the fire season starting earlier** each year?
3. **What share of declared fires** do satellites actually detect?

The source is [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/): hotspots seen by VIIRS (NOAA-20 and NOAA-21 satellites, 375 m pixels) and MODIS (1 km), published a few hours after each pass. Two difficulties:

- **a hotspot is not a fire**: steelworks, refineries and flares are hot every day in the same place;
- **detection counts depend on how many satellites are flying**, which skews year-on-year comparisons.

### Architecture

The diagram above applies (labels in French). It shows the sources (blue), the daily GitHub Actions run as a Dagster job, DuckDB with its four schemas (cream), the dbt transformations (orange), the quality gate, then either the published dashboard (teal) or the alert issue (pink).

| Layer | Role | Tools |
|---|---|---|
| Ingestion | Only requests missing days, always re-requests the last day (late data), retries, atomic loads | Python, httpx |
| Storage | A single-file database, backed up daily as a GitHub release asset | DuckDB (+ spatial extension) |
| Transformation | `raw` (as received) → `nettoye` (typed, matched to a department) → `metier` (qualified fires, aggregates, episodes) | dbt |
| Quality | 94 data tests and 5 unit tests. A blocking failure stops publication, and yesterday's site stays online | dbt, pytest |
| Orchestration | One Dagster job: every dbt model is an asset, every test an asset check. It runs locally or on GitHub Actions | Dagster, GitHub Actions |
| Presentation | Six static pages, no server, no cookies | Jinja2, Plotly, GitHub Pages |
| Observability | Every step recorded, a "pipeline health" page, a run summary, an alert issue | DuckDB, dbt, `gh` |

Two design choices:

- **Flag, don't delete.** Doubtful detections stay in the data with a reason: low confidence, industrial site, persistent source. Only the aggregates exclude them.
- **Count cell-days, not detections.** Measures count ~1 km grid cells on fire each day, regardless of how many satellites saw them.

### How to run

Requirements: [uv](https://docs.astral.sh/uv/) and a [free FIRMS key](https://firms.modaps.eosdis.nasa.gov/api/map_key/).

```bash
uv sync                      # installs Python 3.12 and dependencies
cp .env.example .env         # then set FIRMS_MAP_KEY
uv run feux-ingest           # first run: last 10 days; afterwards: incremental
uv run feux-ref              # department boundaries and industrial sites (once)
uv run feux-publish          # dbt build + checks, then publish if everything is green
uv run feux-site             # dashboard in site/ (open site/index.html)
uv run feux-rapport          # summary of the last run
uv run feux-historique --simulation   # history: plan and duration, downloads nothing
uv run feux-historique       # loads the FIRMS archive as far back as it goes (1 h 15 at least)
```

Or run everything from the Dagster UI: `uv run dagster dev -m feux_pipeline.orchestration`, then open http://127.0.0.1:3000.

Tests, lint and types: `uv run pytest`, `uv run ruff check .` and `uv run mypy` (or run `uv run pre-commit install` once to check before every commit). dbt docs: `uv run feux-transform docs generate`, then `uv run feux-transform docs serve`.

To run it daily on a fork, add the `FIRMS_MAP_KEY` repository secret and set "GitHub Actions" as the GitHub Pages source. To load the history in production: Actions, "Pipeline quotidien", "Run workflow", with `max` (or a date) in the backfill field ([details, FR](docs/etape-9-historique.md)).

### Results

These figures are measured on the first 10 days of data (1–10 December 2026), in the production database.

| Measure | Value |
|---|---|
| Detections received in the bounding box | 335 |
| Detections located in France | 222 |
| Excluded as industrial sites (IREP register, 9,526 facilities) | 154, i.e. 69 % (143 around Fos / Étang de Berre, 11 in the Dunkirk port area) |
| Excluded for low confidence | 2 |
| Probable fires | 66, i.e. 49 cell-days in 32 episodes, in 18 departments |
| Region ranking (cell-days) | Occitanie 30, Provence-Alpes-Côte d'Azur 7, Corsica 5, Nouvelle-Aquitaine 3 |
| Effect of the audit (industrial rule at 2 days instead of 3) | Dunkirk is no longer the #1 "fire episode"; Hauts-de-France drops from 8 to 1 cell-day ([audit report, FR](docs/audit/audit.md)) |
| Effect of the industrial filter on Provence-Alpes-Côte d'Azur | from 63 to 7 cell-days (Fos-sur-Mer / Étang de Berre industrial area) |
| First ingestion run, then second (incremental) | 8 requests, 335 rows, 12.2 s, then 3 requests, 39 rows with 0 new, 5.1 s |
| Daily GitHub Actions job | 31 to 55 s, plus 12 to 18 s to deploy |
| Backed-up database (compressed) | 4.4 MB |
| Tests | 127 pytest tests, plus 94 dbt data tests and 5 dbt unit tests |
| Cost | €0: GitHub Actions, GitHub Pages and open data |

The first GitHub Actions run failed: on a fresh machine, dbt was given a relative path. The quality gate did its job and nothing was published. The fix and its cause are in the [journal](JOURNAL.md).

### Limits

- **The fire season can only be compared once the history is loaded** (`feux-historique`, [step 9, FR](docs/etape-9-historique.md)). Until then, the page says so instead of showing a fake trend. Afterwards, there are two separate series (MODIS since 2001, VIIRS since 2012). Their slope is a description, not a statistical test.
- **BDIFF (declared fires) is not integrated yet**, so question 3 is still open.
- **The published IREP register only covers 2019.** A site closed since then can still wrongly exclude detections.
- **Ten days of December say nothing about a year.** In winter, detections are mostly agricultural burning.
- **A detection is not a confirmed fire**, and a fire under clouds is not seen.
- **GitHub disables a scheduled workflow after 60 days without repository activity**, and a run that never happens cannot raise an alert.

### Further reading (French)

[Ingestion](docs/etape-2-ingestion.md) · [Transformation](docs/etape-3-transformation.md) · [Quality](docs/etape-4-qualite.md) · [Orchestration](docs/etape-5-orchestration.md) · [Dashboard](docs/etape-6-tableau-de-bord.md) · [Observability](docs/etape-7-observabilite.md) · [Architecture](docs/etape-8-architecture.md) · [History](docs/etape-9-historique.md) · [Journal](JOURNAL.md)

---

*Données / Data : NASA FIRMS. « We acknowledge the use of data and/or imagery from NASA's Fire Information for Resource Management System (FIRMS), part of NASA's Earth Science Data and Information System (ESDIS). » Contours des départements / Department boundaries : data.gouv.fr (ODbL). Sites industriels / Industrial sites : Registre français des émissions polluantes (IREP, Géorisques / INERIS, Licence Ouverte). Fonds de carte / Base maps : IGN Géoplateforme (Licence Ouverte).*
