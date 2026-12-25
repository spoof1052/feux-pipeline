---
title: "Satellite-detected fires in France"
summary: "An automated, free data pipeline on 26 years of NASA fire detections: incremental ingestion, DuckDB and dbt, a blocking quality gate, Dagster, a daily GitHub Actions run, a comparison with fires declared to firefighters, a large-fire risk model, alerts, open data and a public dashboard."
period: "December 2026"
context: "Personal project"
stack: ["Python", "DuckDB", "dbt", "Dagster", "scikit-learn", "GitHub Actions", "GitHub Pages", "Cloudflare Workers AI", "GeoParquet", "Plotly", "pytest", "ruff", "mypy"]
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
- **A blocking quality gate**: 160 dbt data tests and 12 dbt unit tests (as of 23 December 2026). Tables are only exported after every check, and if a blocking check fails, yesterday's publication stays in place. A non-regression check also compares key figures with the last publication: a drop of more than 1 % in a stock blocks everything, because dbt tests cannot see a table that is consistent but truncated.
- **Orchestration** with Dagster, where every dbt model becomes an asset and every test an asset check. The same job runs every day on GitHub Actions. The database is kept between runs in a GitHub release, as two copies written in turn: an interrupted upload cannot lose it.
- **A static dashboard** of 10 pages, generated in Python (Jinja2, Plotly) and published on GitHub Pages. Its fire map, drawn without tiles or any external service, goes from the whole of France down to a municipality and to ~1 km grid cells. On every merge to `main`, the site is rebuilt from the last validated publication.
- **A backfill of the whole archive**, from November 2000 to today, in 5-day windows, with a request budget that respects the API quota and resumes where the previous run stopped. NASA's validated archive then replaces the near-real-time data for the same days, and MODIS and VIIRS stay two separate series.
- **Cross-checking with declared fires**: 52,811 forest fires declared to firefighters from 2006 to 2025 (BDIFF database), which only give the municipality. A declared fire counts as seen if a satellite detection falls in its municipality, or within 2 km of it, from the day before the alert to 3 days after, or if a burnt area mapped by EFFIS (Copernicus) touches it on the same dates. The distance is computed in spatial SQL, in Lambert-93.
  Source: [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (French Ministry of Agriculture and IGN), [data.gouv.fr record](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff). Licence Ouverte 2.0 according to data.gouv.fr, confirmation requested from IGN; fires from 2006 to 2025, exported on 11 December 2026. The joined tables are a version transformed by this project's author.
- **A site you can explore**: large fires (5 cell-days or more) shown by default, filters by year and season, and a "fires near me" search by municipality, all from precomputed JSON files, with no server.
- **Weather for every department** since November 2000 (Open-Meteo, ERA5 reanalysis): temperature, rain, wind, humidity, water balance. Totals are computed over the calendar, not over rows, so they stay correct when a day is missing.
- **Fire type** from Corine Land Cover 2018: natural vegetation, pastoral burning, agricultural. Giant polygons (up to 214,568 vertices) made the spatial join too slow; I rasterised them at 100 m, and the 746,604 cells are computed in 46 s.
- **A large-fire risk model** per department and per day, up to 15 days ahead: gradient boosting (scikit-learn) on 16 features (weather, season, land cover, history), retrained every November.
- **Serverless alerts**: a "Fires in progress" page and an RSS feed, generated with the site, excluding agricultural fires.
- **Open data**: five GeoParquet layers and the dbt documentation with its lineage, produced behind the quality gate.
- **A chat over the data**: a Cloudflare Worker queries Workers AI (Gemma 4) with a summary regenerated every day, and rate-limits by IP address. Free, with no key in the site.
- **Observability**: every step of every run is recorded and shown on a "pipeline health" page. A summary is shown on each run, and a GitHub issue opens on the first failure and closes once things are back to normal.
- Every decision and problem is written down in a project journal.

## How I evaluated it

- **274 pytest tests** (mocked API, retries, quota, idempotence, quality gate, site generation, model), **172 dbt checks** and 13 chat tests, plus ruff and mypy (as of 23 December 2026). CI runs them on every change, including the spatial tests and the full Dagster job.
- **Incremental loading checked on real data**: the first run makes 8 requests and loads 335 detections in 12.2 s. The second makes 3 requests, receives 39 rows and inserts none: there are no duplicates.
- **The industrial filter checked by hand**: over the first ten days, the 143 excluded detections out of 222 all fall around four facilities in the Fos-sur-Mer / Étang de Berre area. I checked each facility by name (lime, chemicals, oil refining).
- **In production**: the backfill loaded 3,343 windows with no failure, i.e. 794,772 rows, in 1 h 22 min including 40 min of quota pauses. On 23 December 2026, after two slow dbt models were sped up, a full run took 4 min 24 s (a single measurement), and its compressed backup weighed 200 MB. It costs €0.
- **The matching with declared fires stress-tested**: at 0 or 5 km instead of 2, the share of fires of 10 ha or more that are seen goes from 55.5 % to 50.4 % or 58.0 %. With dates shifted by one year, 2.9 % of fires of 10 ha or more would be "seen" by chance. I also tried a radius that grows with the fire's area: it only recovers 4 large fires out of 282, so I did not keep it.
- **Every loosening of the matching simulated before being coded**, on the 282 fires of 100 ha or more, measuring chance matches: a ±7-day window or a 10 km radius gained 8 fires but tripled or quadrupled chance matches. Counting detections excluded as industrial gains the same 8 fires with less chance (from 2.3 to 4.3 %); EFFIS adds 4 more with no extra chance. Production gave exactly the simulated figures.
- **The industrial filter tested against a real wildfire**: during the Gironde fires of July 2022, it excludes about 490 of 5,670 detections (9 %). A stricter rule only recovered about a hundred, so I kept it and documented the limit.
- **The quality gate tested by a real incident**: the first GitHub Actions run failed (dbt was given a relative path on a fresh machine). Nothing was published.
- **The risk model compared with a simple baseline**, the department's start rate for that month. Each year from 2016 to 2026 is predicted by a model that only saw earlier years. For the model trained on 20 December 2026: average precision of 0.0185 against 0.0042, AUC of 0.965 against 0.848, and 80 % of starts within the riskiest 5 % of department-days, against 53 %. The test only covers 70 starts.
- **The model ranks days well, but its high probabilities are too high.** In the "High" and "Very high" levels, they were about twice too high. Corrected by how earlier years turned out, they are still about 1.3 times too high (32 starts expected, 25 observed over 2016–2026), and the site says so.
- **The satellite effect measured before being corrected**: with a single threshold, there were 20.1 large fires a year in 2001–2011 and 89.6 in 2012–2025, mostly because VIIRS sees more cells. With one reference satellite and threshold per period: 20.1 and 20.4.
- **Two audits scored out of 100**: 66, then 97 after fixes on 11 December 2026, then 72 on 23 December, with a wider grid and on a much larger project. The second found that factories became "fires" again every 1 January. The fix avoids 868 of the 939 false cell-days of early January, from 2020 to 2026.

## What it changed

- **The region ranking flipped.** As of 23 December 2026, 60 % of detections in France since November 2000 (248,767 of 412,681) fall on industrial sites. Without the site filters, Provence-Alpes-Côte d'Azur (43,356 cell-days) and Hauts-de-France (35,814) would come first. With them, Nouvelle-Aquitaine (23,788) and Occitanie (19,378) move ahead, and Hauts-de-France drops to 2,916. (Regional figures from the site: a cell straddling two departments counts in each.)
- **An audit found a steelworks at the top of the "fires".** The map's first episode was the Dunkirk blast-furnace area, seen hot on only 2 days, under the industrial rule's 3-day threshold. I lowered it to 2 days after checking on the database that nothing else was excluded: 11 more detections excluded, Hauts-de-France drops from 8 to 1 cell-day.
- **147,180 probable fires** remain as of 23 December 2026, i.e. 88,959 cell-days and 51,971 episodes, in all 96 departments. The largest are Gironde in July 2026 (1,064 cell-days over 11 days), Pyrénées-Atlantiques in February 2026 (743) and February 2019 (603), and Gironde in July 2022 (542).
- **The summer season does not start clearly earlier.** Seen by MODIS, and without agricultural or pastoral burning, it usually starts around 1 July in 2001–2013 and around 30 June in 2014–2026. With burning included, some regional slopes tell another story (−17.5 days per decade in Centre-Val de Loire); the site leaves it out. This is a description, not a statistical test.
- **Satellites see the large fires, not the small ones.** Of 50,946 declared fires in mainland France, only 10.7 % are seen, but they account for 74.3 % of the burned area. 86.5 % of fires of 100 ha or more are seen (82.3 % with the first rule), against 6.0 % of fires under 1 ha. VIIRS, from 2012, raises the share of fires of 10 ha or more that are seen from 40 % to 64 %.
- **Large fires follow drought.** From June to October, there are 0.07 large-fire starts per 1,000 department-days on a rainy day, against 2.4 after 15 to 30 days without rain, and 9.1 beyond 30 days, but on nine starts only (as of 23 December 2026). It is a correlation: dry days are also summer days.
- **Most fires seen are agricultural**: 59 % of the episodes from 2006 to 2025. Alerts leave them out. About 110 a year remain over 2016–2025, 57 of them pastoral burning, labelled as such.
- The pipeline runs on its own every day, and the public site states when it was last updated.

## What I took away

- **Test from a fresh machine.** My environment kept a generated file that hid a relative-path bug. Only the first run on a clean runner revealed it.
- **A source can stop without an error.** FIRMS stopped processing the Suomi NPP satellite, but the API simply returned zero rows. Hence the "silent sensor" check, which flags a sensor that is queried but returns no detection.
- **Don't take an API's documentation at its word.** It advertised 10-day windows, the API only accepts 5, and the quota shows up as an HTTP 400, not a 429. Stopping after 10 consecutive failures and a dry run before the real one saved me from burning the quota for nothing.
- **Raw data lies by default.** Over 26 years, 60 % of the hotspots in France were factories. Cross-referencing a public register helped more than any threshold tuning.
- **Measure chance before concluding.** Matching by municipality and date always finds something. Shifting the dates by one year gives the coincidence rate, and that is what makes the result credible. Redoing this calculation for a new source, I found my own mistake: I was underestimating chance (4.3 %, not 3.4 %, for the chosen rule). I fixed it everywhere and logged it in the journal.
- **A second source doesn't necessarily add much.** EFFIS only finds 4 more large fires, because it starts from the same MODIS images as FIRMS. I measured it before integrating it, and a small but measured gain is still a result.
- **No measure is fully independent of the instrument.** Counting cell-days avoids counting a fire several times when several satellites see it, but VIIRS still sees fires that MODIS misses. So I only compare years within a single instrument.
- **A model must beat a baseline, not zero.** Dry days are also summer days: without comparing with an average per month and per department, a good score would have proved nothing.
- **A network glitch must not look like a first run.** A download incident showed me that a network error could have restarted the pipeline from an empty database, then overwritten the history. Only an explicit "404" now means "first run".
- **A free tier can vanish.** The API planned for the chat no longer had a free tier on the first try: I switched providers.
- **Say what you don't know.** Before the history, the page said "no answer possible yet" rather than show a trend computed on ten days. Now it shows a single instrument, MODIS, and says so.
