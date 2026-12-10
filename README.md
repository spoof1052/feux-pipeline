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
| 3 | DuckDB + dbt (brut / nettoyé / métier) | à venir |
| 4 | Tests de qualité bloquants | à venir |
| 5 | Orchestration locale + exécution quotidienne | à venir |
| 6 | Tableau de bord statique | à venir |
| 7 | Observabilité | à venir |
| 8 | Architecture, README complet, fiche portfolio | à venir |

**Lancer l'ingestion**

```bash
uv sync                      # installe Python 3.12 et les dépendances
cp .env.example .env         # puis renseigner FIRMS_MAP_KEY (clé gratuite)
uv run feux-ingest           # 1er lancement : 10 derniers jours ; ensuite : incrémental
uv run pytest && uv run ruff check .
```

Les données arrivent dans `data/feux.duckdb` (schéma `raw`), l'historique d'exécution dans `meta.ingestion_runs` et `meta.ingestion_windows`, les journaux dans `logs/ingest.log`.

## English

**The problem.** Which French regions burn the most, is the fire season starting earlier each year, and what share of declared fires do satellites actually detect?

**Data.** [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/) active fire detections (MODIS and VIIRS), published a few hours after each satellite pass. France first, then the whole world by widening the bounding box. Later: [BDIFF](https://bdiff.agriculture.gouv.fr/) (declared forest fires in France) for comparison.

**Run the ingestion**

```bash
uv sync
cp .env.example .env         # then set FIRMS_MAP_KEY (free key)
uv run feux-ingest           # first run: last 10 days; afterwards: incremental
uv run pytest && uv run ruff check .
```

Data lands in `data/feux.duckdb` (`raw` schema), run history in `meta.ingestion_runs` / `meta.ingestion_windows`, logs in `logs/ingest.log`.

*Data: NASA FIRMS. "We acknowledge the use of data and/or imagery from NASA's Fire Information for Resource Management System (FIRMS), part of NASA's Earth Science Data and Information System (ESDIS)."*
