---
title: "Satellite-detected fires in France"
summary: "An automated, free data pipeline on NASA fire detections: incremental ingestion, DuckDB and dbt, a blocking quality gate, Dagster, a daily GitHub Actions run and a public dashboard."
period: "December 2026"
context: "Personal project"
stack: ["Python", "DuckDB", "dbt", "Dagster", "GitHub Actions", "GitHub Pages", "Plotly", "pytest", "ruff"]
repo: "https://github.com/spoof1052/feux-pipeline"
kind: data
order: 1
---

## The problem

I wanted to answer three questions with open data:

- which French regions burn the most;
- whether the fire season is starting earlier;
- what share of declared fires satellites actually detect.

NASA publishes the hotspots its satellites see every day (FIRMS), but two traps make the raw data misleading:

- a hotspot is not necessarily a fire: a steelworks is hot every day in the same place;
- the number of detections depends on how many satellites are in orbit.

So the challenge was twofold: build a chain that runs on its own every day, with no server and no cost, and that **never** publishes wrong data.

## What I did

- **Incremental ingestion** in Python from the FIRMS API. It only requests missing days, plus the last day again for late data. Transient errors are retried, each window is loaded atomically, and duplicates are ignored thanks to a primary key.
- **Storage and transformation** with DuckDB and dbt, in three layers (raw, cleaned, business). Each detection is matched to its department with spatial SQL. Doubtful detections are **flagged rather than deleted**: low confidence, persistent heat source, or industrial site found by cross-referencing the public IREP register (9,526 facilities).
- **A robust measure**: cell-days, i.e. ~1 km grid cells on fire each day, instead of detection counts. Neighbouring cells in space and time are grouped into **fire episodes** with a recursive SQL query.
- **A blocking quality gate**: 94 dbt data tests and 5 dbt unit tests. Tables are only exported after every check, and if a single one fails, yesterday's publication stays in place.
- **Orchestration** with Dagster, where every dbt model becomes an asset and every test an asset check. The same job runs every morning on GitHub Actions, and the database is kept between runs as a GitHub release asset.
- **A static dashboard** generated in Python (Jinja2, Plotly) and published on GitHub Pages. It includes a map of every detection at satellite-pixel precision and a "night" theme inspired by Nicolas Bouchaid's maps.
- **Observability**: every step of every run is recorded and shown on a "pipeline health" page. A summary is shown on each run, and a GitHub issue opens on the first failure and closes once things are back to normal.
- Every decision and problem is written down in a project journal.

## How I evaluated it

- **127 pytest tests** (mocked API, retries, idempotence, quality gate, site generation) and **99 dbt checks**. CI runs them on every change, including the spatial tests and the full Dagster job.
- **Incremental loading checked on real data**: the first run makes 8 requests and loads 335 detections in 12.2 s. The second makes 3 requests, receives 39 rows and inserts none: there are no duplicates.
- **The industrial filter checked by hand**: the 143 excluded detections out of 222 all fall around four facilities in the Fos-sur-Mer / Étang de Berre area. I checked each facility by name (lime, chemicals, oil refining).
- **In production**: the daily job takes 31 to 55 s, plus 12 to 18 s to deploy, and the compressed database weighs 4.4 MB. It costs €0.
- **The quality gate tested by a real incident**: the first GitHub Actions run failed (dbt was given a relative path on a fresh machine). Nothing was published.

## What it changed

- **The region ranking flipped.** Without the industrial filter, Provence-Alpes-Côte d'Azur came first with 63 cell-days, almost all from the Fos industrial area. Once the 143 industrial detections are excluded (64 % of detections in France), it drops to 7, behind Occitanie (30).
- **An audit found a steelworks at the top of the "fires".** The map's first episode was the Dunkirk blast-furnace area, seen hot on only 2 days, under the industrial rule's 3-day threshold. I lowered it to 2 days after checking on the database that nothing else was excluded: 11 more detections excluded, Hauts-de-France drops from 8 to 1 cell-day.
- Over the first ten days of December 2026, **66 probable fires** remain, i.e. 49 cell-days in 32 episodes, across 18 departments.
- The pipeline runs on its own every morning. The public site states when it was last updated, and what it cannot tell yet: a season trend needs several summers of data.

## What I took away

- **Test from a fresh machine.** My environment kept a generated file that hid a relative-path bug. Only the first run on a clean runner revealed it.
- **A source can stop without an error.** FIRMS stopped processing the Suomi NPP satellite, but the API simply returned zero rows. Hence the "silent sensor" check, which compares each sensor with the others.
- **Raw data lies by default.** Nearly two thirds of the hotspots in France over the period were factories. Cross-referencing a public register helped more than any threshold tuning.
- **Measure what doesn't depend on the instrument.** Counting cell-days rather than detections keeps comparisons valid when the satellite fleet changes.
- **Say what you don't know.** A page that says "no answer possible yet" beats a trend computed on ten days.
