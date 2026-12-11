# Feux : pipeline de données NASA FIRMS

🇫🇷 [Français](#français) · 🇬🇧 [English](#english)

> Projet en construction, étape par étape. Décisions dans [JOURNAL.md](JOURNAL.md), explications détaillées dans [docs/](docs/).

## Français

**Le problème.** Quelles régions françaises brûlent le plus, la saison des feux commence-t-elle plus tôt d'année en année, et quelle part des feux déclarés les satellites détectent-ils vraiment ?

**Les données.** Détections de points chauds [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/) (capteurs MODIS et VIIRS), publiées quelques heures après le passage du satellite. La France d'abord, le monde ensuite en élargissant l'emprise. Plus tard : la [BDIFF](https://bdiff.agriculture.gouv.fr/) (feux de forêt déclarés en France) pour comparer.

**Avancement**

| Étape | Contenu | État |
|---|---|---|
| 1 | Choix de la source | ✅ |
| 2 | Ingestion incrémentale, reprise sur erreur, journaux | ✅ |
| 3 | DuckDB + dbt (brut / nettoyé / métier) | ✅ |
| 4 | Tests de qualité bloquants | ✅ |
| 5 | Orchestration locale + exécution quotidienne | ✅ |
| 6 | Tableau de bord statique | ✅ |
| 7 | Observabilité | à venir |
| 8 | Architecture, README complet, fiche portfolio | à venir |

**Lancer le pipeline**

```bash
uv sync                      # installe Python 3.12 et les dépendances
cp .env.example .env         # puis renseigner FIRMS_MAP_KEY (clé gratuite)
uv run feux-ingest           # 1er lancement : 10 derniers jours ; ensuite : incrémental
uv run feux-ref              # contours des départements et sites industriels (une fois)
uv run feux-transform        # dbt build : modèles + tests
uv run feux-publish          # contrôles de qualité, puis publication si tout est au vert
uv run feux-site             # tableau de bord statique dans site/ (ouvrir site/index.html)
uv run feux-rapport          # résumé de la dernière exécution (étapes, durées, contrôles)
uv run pytest
uv run ruff check .
```

Les données brutes arrivent dans `data/feux.duckdb` (schémas `raw` et `meta`), les journaux dans `logs/ingest.log`. dbt construit ensuite les schémas `nettoye` et `metier`.

**Transformation (dbt)**

```mermaid
flowchart LR
    A[raw.firms_detections] --> B[stg_firms__detections]
    R[raw.ref_departements] --> C[stg_ref__departements]
    B --> D[int_detections_localisees]
    C --> D
    D --> E[int_sites_persistants]
    D --> F[fct_detections]
    E --> F
    C --> G[dim_departements]
    S[seed regions] --> G
    S --> H[dim_regions]
    F --> I[agg_feux_jour_departement]
    F --> J[agg_saison_region_annee]
    M[meta.ingestion_windows] --> J
```

- **Nettoyée** : typage, harmonisation MODIS / VIIRS, rattachement de chaque point à son département (SQL spatial), repérage des sources de chaleur persistantes (usines, torchères).
- **Métier** : `fct_detections` (chaque détection en France, avec `est_feu_probable` et le motif d'exclusion), dimensions départements / régions, agrégats par jour et département, saison des feux par région et par année.
- Documentation navigable : `uv run feux-transform docs generate` puis `uv run feux-transform docs serve`.
- Détails et justifications : [docs/etape-3-transformation.md](docs/etape-3-transformation.md).

**Orchestration**

Tout le pipeline est un job Dagster (`src/feux_pipeline/orchestration.py`) : ingestion, référentiel, chaque modèle dbt comme asset et chaque test comme contrôle, puis publication. En local :

```bash
uv run dagster dev -m feux_pipeline.orchestration    # interface sur http://127.0.0.1:3000
```

Chaque matin, GitHub Actions lance le même job (`.github/workflows/quotidien.yml`). La base DuckDB est conservée d'un jour à l'autre dans la release `donnees` du dépôt. Détails : [docs/etape-5-orchestration.md](docs/etape-5-orchestration.md).

**Qualité**

`feux-publish` vérifie la fraîcheur de l'ingestion, lance `dbt build` (une cinquantaine de contrôles : valeurs manquantes, doublons, bornes physiques, cohérence entre couches, capteur muet), et n'exporte les tables métier en Parquet dans `data/publication/` que si aucun contrôle bloquant n'échoue. Sinon, la publication précédente reste en place et la commande renvoie un code d'erreur. Détails : [docs/etape-4-qualite.md](docs/etape-4-qualite.md).

**Tableau de bord** : [spoof1052.github.io/feux-pipeline](https://spoof1052.github.io/feux-pipeline/)

Un site statique généré en Python (`feux-site` : gabarits Jinja2, graphiques Plotly) à partir de la seule publication, donc de données qui ont passé tous les contrôles. Six pages : vue d'ensemble (carte des départements, série quotidienne), « Carte des feux » (chaque détection des 30 derniers jours avec l'empreinte de son pixel satellite, sur un plan IGN « de nuit » ou les photos aériennes, les feux regroupés en épisodes, les quatre plus grands colorés et nommés sur la carte), « Quelles régions brûlent le plus ? » (en volume et rapporté à la surface), « La saison commence-t-elle plus tôt ? » (feux mois par mois et par région, puis début de la saison estivale, qui dit honnêtement quand l'historique ne suffit pas encore), « Santé du pipeline » et « Méthode et limites ». Direction artistique « nuit » inspirée des cartes de communautés de Nicolas Bouchaid : fond bleu nuit, feux en points lumineux, grands noms sur les plus gros épisodes. Il est régénéré et mis en ligne sur GitHub Pages après chaque exécution quotidienne réussie. Si un contrôle échoue, le site de la veille reste en ligne. Aucun cookie, aucun traceur ; seuls les fonds de la carte des feux viennent de l'IGN (Géoplateforme). Les tables publiées sont téléchargeables en Parquet. Détails : [docs/etape-6-tableau-de-bord.md](docs/etape-6-tableau-de-bord.md).

**Observabilité**

Chaque étape de chaque exécution (ingestion, référentiels, `dbt build`, fraîcheur, publication) s'enregistre dans la base : début, fin, statut (succès, avertissement, bloquée par un contrôle, échec), détails. Le résultat de chaque contrôle dbt est gardé lui aussi. Des modèles dbt (schéma `observabilite`) en tirent l'historique des exécutions, les détections reçues par capteur et par jour, et l'historique de chaque contrôle. Ils sont publiés et affichés sur la page « Santé du pipeline ». `uv run feux-rapport` résume la dernière exécution en Markdown : GitHub Actions l'affiche sur la page du run. En cas d'échec, une issue « alerte-pipeline » est ouverte automatiquement (GitHub prévient par e-mail), puis fermée dès que le pipeline repasse. Aucun service tiers. Détails : [docs/etape-7-observabilite.md](docs/etape-7-observabilite.md).

## English

**The problem.** Which French regions burn the most, is the fire season starting earlier each year, and what share of declared fires do satellites actually detect?

**Data.** [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/) active fire detections (MODIS and VIIRS), published a few hours after each satellite pass. France first, then the whole world by widening the bounding box. Later: [BDIFF](https://bdiff.agriculture.gouv.fr/) (declared forest fires in France) for comparison.

**Run the pipeline**

```bash
uv sync
cp .env.example .env         # then set FIRMS_MAP_KEY (free key)
uv run feux-ingest           # first run: last 10 days; afterwards: incremental
uv run feux-ref              # department boundaries and industrial sites (once)
uv run feux-transform        # dbt build: models + tests
uv run feux-publish          # quality gate, then publish if everything is green
uv run feux-site             # static dashboard in site/ (open site/index.html)
uv run feux-rapport          # summary of the last run (steps, durations, checks)
uv run pytest
uv run ruff check .
```

Raw data lands in `data/feux.duckdb` (`raw` and `meta` schemas), logs in `logs/ingest.log`. dbt then builds the `nettoye` (cleaned) and `metier` (business) schemas: typed and harmonised MODIS / VIIRS detections, each point matched to its department with DuckDB spatial SQL, persistent heat sources (factories, flares) flagged rather than deleted, and daily / seasonal aggregates. Hotspot counts depend on how many satellites are flying, so year-on-year comparisons use the number of ~1 km² grid cells on fire per day instead. Browse the docs with `uv run feux-transform docs generate` then `uv run feux-transform docs serve`.

**Orchestration.** The whole pipeline is a Dagster job (every dbt model is an asset, every dbt test an asset check). Run `uv run dagster dev -m feux_pipeline.orchestration` locally; GitHub Actions runs the same job every morning (`.github/workflows/quotidien.yml`) and keeps the DuckDB file between runs as an asset of the `donnees` release.

**Quality gate.** `feux-publish` checks ingestion freshness, runs `dbt build` (missing values, duplicates, physical bounds, cross-layer consistency, silent-sensor detection), and only then exports the business tables to Parquet in `data/publication/`, swapping the folder in one go. Any blocking failure leaves the previous publication untouched and exits non-zero; warnings are counted in the published `manifest.json`.

**Dashboard**: [spoof1052.github.io/feux-pipeline](https://spoof1052.github.io/feux-pipeline/). It is a static site generated in Python (`feux-site`, with Jinja2 templates and Plotly charts) from the published Parquet tables only. It is rebuilt and deployed to GitHub Pages after every successful daily run; if a quality check fails, yesterday's site stays online. Pages: overview map and daily series, a fire map (every detection of the last 30 days drawn as its satellite pixel footprint on a "night" IGN map or aerial imagery, with fires grouped into episodes and the four largest coloured and named on the map), "Which regions burn the most?" (total and per area), "Is the season starting earlier?" (month-by-region heatmap, then the start of the summer season, stating plainly when there is not enough history yet), a pipeline health page, and method & limits. Night-mode art direction inspired by Nicolas Bouchaid's community maps: dark background, glowing fire points, large names on the biggest episodes. No cookies, no trackers; only the fire map's base tiles come from IGN (the French mapping agency).

**Observability.** Every step of every run (ingestion, reference data, `dbt build`, freshness, publication) records its start, end, status (success, warning, blocked by a check, failure) and details in the database, and every dbt check result is kept. dbt models in an `observabilite` schema turn this into run history, detections per sensor per day, and per-check history; they are published and shown on the "pipeline health" page. `uv run feux-rapport` prints a Markdown summary of the last run, which GitHub Actions shows on the run page. On failure, an `alerte-pipeline` issue is opened automatically (GitHub emails the owner) and closed as soon as a run succeeds again. No third-party service.

*Data: NASA FIRMS. Department boundaries: data.gouv.fr "Contours administratifs" (ODbL). Industrial sites: French Pollutant Release Register (IREP, Géorisques / INERIS, Licence Ouverte). Base maps: IGN Géoplateforme (Licence Ouverte).*

*Data: NASA FIRMS. "We acknowledge the use of data and/or imagery from NASA's Fire Information for Resource Management System (FIRMS), part of NASA's Earth Science Data and Information System (ESDIS)."*
