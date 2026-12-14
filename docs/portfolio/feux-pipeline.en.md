---
title: "Satellite-detected fires in France"
summary: "An automated, free data pipeline on 26 years of NASA fire detections: incremental ingestion, DuckDB and dbt, a blocking quality gate, Dagster, a daily GitHub Actions run, a comparison with fires declared to firefighters, weather and land cover, a large-fire risk model, alerts, open data, a chat over the data and a public dashboard."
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
- **A blocking quality gate**: 153 dbt data tests and 8 dbt unit tests. Tables are only exported after every check, and if a single one fails, yesterday's publication stays in place. A non-regression check also compares key figures with the previous day: a drop of more than 1 % in a stock blocks publication, because dbt tests cannot see a table that is consistent but truncated.
- **Orchestration** with Dagster, where every dbt model becomes an asset and every test an asset check. The same job runs every morning on GitHub Actions, and the database is kept between runs as a GitHub release asset.
- **A static dashboard** generated in Python (Jinja2, Plotly) and published on GitHub Pages. It includes a map of every detection at satellite-pixel precision and a "night" theme inspired by Nicolas Bouchaid's maps.
- **A backfill of the whole archive**, from November 2000 to today, in 5-day windows, with a request budget that respects the API quota and resumes where the previous run stopped. NASA's validated archive then replaces the near-real-time data for the same days, and MODIS and VIIRS stay two separate series.
- **Cross-checking with declared fires**: 52,811 forest fires declared to firefighters from 2006 to 2025 (BDIFF database), which only give the municipality. A declared fire counts as seen if a satellite detection falls in its municipality, or within 2 km of it, from the day before the alert to 3 days after, or if a burnt area mapped by EFFIS (Copernicus) touches it on the same dates. The distance is computed in spatial SQL, in Lambert-93.
- **A site you can explore**: large fires (5 cell-days or more) shown by default, filters by year and season, and a "fires near me" search by municipality, all from precomputed JSON files, with no server.
- **Weather for every department** since 2001 (Open-Meteo, ERA5 reanalysis): temperature, rain, wind, humidity, water balance. The backfill spends at most 4,500 calls per run and resumes where it stopped, and 30-day totals are computed over the calendar, not over rows, so they stay correct when a day is missing.
- **Fire type** from Corine Land Cover 2018: natural vegetation or farmland. Giant polygons (up to 214,568 vertices) made the spatial join too slow; I rasterised them at 100 m, bringing the computation from 6 min down to 46 s for 746,604 cells.
- **A large-fire risk model** per department and per day: gradient boosting (scikit-learn) on 16 features known on the day (weather, season, land cover, history), validated year by year with models trained on the past only, and retrained automatically when weather coverage changes.
- **Correcting the satellite effect** on what counts as a large fire: each period has a reference satellite (MODIS, Suomi NPP, NOAA-20) and its own threshold, calibrated to give as many large fires as MODIS over the shared years.
- **Serverless alerts**: a "current fires" page and an RSS feed of new large fires, generated with the site, excluding agricultural fires.
- **Open data**: five GeoParquet layers and the dbt documentation with its lineage, online, all produced behind the quality gate.
- **A chat over the data**: a Cloudflare Worker calls Workers AI (Gemma 4) with a data summary regenerated every day, and rate-limits by IP address. Free, with no key in the site.
- **Observability**: every step of every run is recorded and shown on a "pipeline health" page. A summary is shown on each run, and a GitHub issue opens on the first failure and closes once things are back to normal.
- **The site republished on every merge** to `main`, from the last validated publication, without calling the FIRMS API again.
- Every decision and problem is written down in a project journal.

## How I evaluated it

- **245 pytest tests** (mocked API, retries, quota, idempotence, quality gate, site generation, model) and **161 dbt checks**, plus ruff and mypy. CI runs them on every change, including the spatial tests and the full Dagster job.
- **Incremental loading checked on real data**: the first run makes 8 requests and loads 335 detections in 12.2 s. The second makes 3 requests, receives 39 rows and inserts none: there are no duplicates.
- **The industrial filter checked by hand**: over the first ten days, the 143 excluded detections out of 222 all fall around four facilities in the Fos-sur-Mer / Étang de Berre area. I checked each facility by name (lime, chemicals, oil refining).
- **In production**: the backfill loaded 3,343 windows with no failure, i.e. 794,772 rows, in 1 h 22 min including 40 min of quota pauses. The full pipeline then runs in under 2 minutes over the 26 years, and the compressed database weighs 135 MB. It costs €0.
- **The matching with declared fires stress-tested**: at 0 or 5 km instead of 2, the share of fires of 10 ha or more that are seen goes from 55.5 % to 50.4 % or 58.0 %. With dates shifted by one year, 2.9 % of fires of 10 ha or more would be "seen" by chance. I also tried a radius that grows with the fire's area: it only recovers 4 large fires out of 282, so I did not keep it.
- **Every loosening of the matching simulated before being coded**, on the 282 fires of 100 ha or more, measuring chance matches: a ±7-day window or a 10 km radius gained 8 fires but tripled or quadrupled chance matches. Counting detections excluded as industrial gains the same 8 fires with less chance (from 2.3 to 4.3 %); EFFIS adds 4 more with no extra chance. Production gave exactly the simulated figures.
- **The industrial filter tested against a real wildfire**: during the Gironde fires of July 2022, it excludes about 490 of 5,670 detections (9 %). A stricter rule only recovered about a hundred, so I kept it and documented the limit.
- **The quality gate tested by a real incident**: the first GitHub Actions run failed (dbt was given a relative path on a fresh machine). Nothing was published.
- **The risk model compared with a simple baseline** (the department's start rate for that month), not with zero: over 2016-2026, its average precision is 6.4 times the baseline's (0.024 vs 0.0038), its AUC 0.892 vs 0.740, and the riskiest 5 % of department-days contain 59 % of large-fire starts (40 % for the baseline).
- **The satellite effect measured before being corrected**: with a single threshold, there were 20.1 large fires a year in 2001-2011 and 89.6 in 2012-2025, only because VIIRS sees more cells. With one threshold per satellite: 20.1 and 20.4.
- **An audit scored out of 100** (security, code, site accuracy), raised from 66 to 97 after fixes: API key masked in every published error, least-privilege workflows, actions pinned by hash, a content security policy checked in a real browser, mypy in CI.

## What it changed

- **The region ranking flipped.** Over 26 years, 60 % of detections in France (248,204) fall on industrial sites. Without the filters, Provence-Alpes-Côte d'Azur (43,286 cell-days) and Hauts-de-France (35,789) came first. With them, Nouvelle-Aquitaine (23,815) and Occitanie (19,419) move ahead, and Hauts-de-France drops to 2,924.
- **An audit found a steelworks at the top of the "fires".** The map's first episode was the Dunkirk blast-furnace area, seen hot on only 2 days, under the industrial rule's 3-day threshold. I lowered it to 2 days after checking on the database that nothing else was excluded: 11 more detections excluded, Hauts-de-France drops from 8 to 1 cell-day.
- **147,454 probable fires** remain, i.e. 89,196 cell-days in 52,153 episodes, in all 96 departments. The largest are Gironde in July 2026 (1,064 cell-days over 11 days) and July 2022 (542), and Pyrénées-Atlantiques in February 2026 (744).
- **The season starts earlier in the agricultural north, not in the south.** The season-start slope is −17.5 days per decade with MODIS and −20.2 with VIIRS in Centre-Val de Loire, and −17.2 and −15.6 in Hauts-de-France. It is almost flat in Provence-Alpes-Côte d'Azur (−0.7 and −5.0) and Nouvelle-Aquitaine (+1.1 and +1.8). Both satellites agree in sign in 11 of 13 regions. This is a description, not a statistical test.
- **Satellites see the large fires, not the small ones.** Of 50,946 declared fires in mainland France, only 10.7 % are seen, but they account for 74.3 % of the burned area. 86.5 % of fires of 100 ha or more are seen (82.3 % with the first rule), against 6.0 % of fires under 1 ha. VIIRS, from 2012, raises the share of fires of 10 ha or more that are seen from 40 % to 64 %.
- **Drought announces large fires.** In season, a large fire starts 1.3 times per 1,000 days on a rainy day, against 18.7 after more than 30 days without rain. It is a correlation, hence a model judged against a seasonal baseline.
- **Most fires seen are agricultural.** 59 % of detected episodes fall on farmland, and only 4.5 % of them match a declared fire, against 17.8 % in natural vegetation. Alerts leave them out: 189 a year over 2016-2025.
- The pipeline runs on its own every morning, and the public site states when it was last updated.

## What I took away

- **Test from a fresh machine.** My environment kept a generated file that hid a relative-path bug. Only the first run on a clean runner revealed it.
- **A source can stop without an error.** FIRMS stopped processing the Suomi NPP satellite, but the API simply returned zero rows. Hence the "silent sensor" check, which compares each sensor with the others.
- **Don't take an API's documentation at its word.** It advertised 10-day windows, the API only accepts 5, and the quota shows up as an HTTP 400, not a 429. Stopping after 10 consecutive failures and a dry run before the real one saved me from burning the quota for nothing.
- **Raw data lies by default.** Over 26 years, 60 % of the hotspots in France were factories. Cross-referencing a public register helped more than any threshold tuning.
- **Measure chance before concluding.** Matching by municipality and date always finds something. Shifting the dates by one year gives the coincidence rate, and that is what makes the result credible. Redoing this calculation for a new source, I found my own mistake: I was underestimating chance (4.3 %, not 3.4 %, for the chosen rule). I fixed it everywhere and logged it in the journal.
- **A second source doesn't necessarily add much.** EFFIS only finds 4 more large fires, because it starts from the same MODIS images as FIRMS. I measured it before integrating it, and a small but measured gain is still a result.
- **Measure what doesn't depend on the instrument.** Counting cell-days rather than detections keeps comparisons valid when the satellite fleet changes.
- **A model must beat a baseline, not zero.** Dry days are also summer days: without comparing with a monthly average per department, a good score would have proved nothing.
- **Fix the instrument before the target.** The first model partly learned the arrival of new satellites. Recalibrating what counts as a large fire made the target rarer and the gain over the baseline clearer (×6.4 instead of ×3.9).
- **A network glitch must not look like a first run.** A download incident showed me that a network error could have restarted the pipeline from an empty database, then overwritten the history. Only an explicit "404" now means "first run".
- **A free tier can vanish.** The free API planned for the chat no longer existed on the first try. Testing the provider before coding the integration saved me from building it for nothing.
- **Say what you don't know.** Before the history, the page said "no answer possible yet" rather than show a trend computed on ten days. Now it shows two separate series and says so.
