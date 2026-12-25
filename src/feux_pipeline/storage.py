"""Couche brute dans DuckDB : détections, référentiel, état incrémental et historique."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb

from feux_pipeline.config import ConfigError, pays_courant

# Colonnes publiées par FIRMS (MODIS et VIIRS n'ont pas exactement les mêmes).
# La couche brute garde tout en texte : le typage se fera dans dbt (couche nettoyée).
FIRMS_COLUMNS = (
    "latitude",
    "longitude",
    "brightness",
    "bright_ti4",
    "scan",
    "track",
    "acq_date",
    "acq_time",
    "satellite",
    "instrument",
    "confidence",
    "version",
    "bright_t31",
    "bright_ti5",
    "frp",
    "daynight",
)
KEY_COLUMNS = ("latitude", "longitude", "acq_date", "acq_time", "satellite")

DDL = f"""
create schema if not exists raw;
create schema if not exists meta;

create table if not exists raw.firms_detections (
    source varchar not null,
    {", ".join(f"{c} varchar" + (" not null" if c in KEY_COLUMNS else "") for c in FIRMS_COLUMNS)},
    landing_file varchar,
    run_id varchar,
    ingested_at timestamp,
    primary key (source, {", ".join(KEY_COLUMNS)})
);

-- Référentiel : contours des départements (data.gouv.fr), rechargé en entier quand il change.
create table if not exists raw.ref_departements (
    code varchar primary key,
    nom varchar not null,
    code_region varchar,
    geometrie_geojson varchar not null,
    source_url varchar,
    loaded_at timestamp
);

-- Référentiel : sites industriels (IREP), coordonnées converties en WGS 84 au chargement.
create table if not exists raw.ref_sites_industriels (
    identifiant varchar primary key,
    nom varchar,
    activite varchar,
    latitude double not null,
    longitude double not null,
    epsg_source integer,
    source_url varchar,
    loaded_at timestamp
);

-- Feux de forêt déclarés (BDIFF), rechargés en entier depuis les exports de data/bdiff/.
create table if not exists raw.bdiff_incendies (
    annee integer not null,
    numero integer not null,
    code_departement varchar not null,
    code_insee varchar not null,
    nom_commune varchar,
    alerte_le timestamp not null,
    surface_m2 double,
    surface_foret_m2 double,
    precision_surfaces varchar,
    nature varchar,
    fichier_source varchar,
    loaded_at timestamp,
    primary key (annee, numero, code_departement)
);

-- Feux déclarés australiens (Geoscience Australia), vide pour la France.
create table if not exists raw.feux_declares_au (
    couche integer not null,
    objectid bigint not null,
    fire_id varchar,
    nom varchar,
    date_depart date,
    date_fin date,
    cause varchar,
    methode_releve varchar,
    surface_ha double,
    etat varchar not null,
    organisme varchar,
    ouest double,
    sud double,
    est double,
    nord double,
    geometrie_geojson varchar,
    loaded_at timestamp,
    primary key (couche, objectid)
);

-- Référentiel : contours des communes citées par la BDIFF (les autres ne servent à rien).
create table if not exists raw.ref_communes (
    code varchar primary key,
    nom varchar,
    code_departement varchar,
    geometrie_geojson varchar not null,
    source_url varchar,
    loaded_at timestamp
);

-- Centre de chaque commune de métropole : index de la recherche du site. Avec son contour
-- allégé (GeoJSON), dessiné par la carte des feux quand on zoome sur un département.
create table if not exists raw.ref_communes_centres (
    code varchar primary key,
    nom varchar not null,
    code_departement varchar not null,
    longitude double not null,
    latitude double not null,
    source_url varchar,
    loaded_at timestamp,
    contour_carte varchar
);
-- Bases créées avant l'ajout du contour : la colonne est ajoutée vide, ce qui déclenche un
-- nouveau téléchargement des communes (feux-bdiff).
alter table raw.ref_communes_centres add column if not exists contour_carte varchar;

-- Surfaces brûlées en France cartographiées par EFFIS (Copernicus), rechargées en entier.
create table if not exists raw.effis_surfaces_brulees (
    id varchar primary key,
    debut_le timestamp not null,
    fin_le timestamp,
    mise_a_jour_le timestamp,
    province varchar,
    commune varchar,
    surface_ha double,
    classe varchar,
    geometrie_geojson varchar not null,
    source_url varchar,
    loaded_at timestamp
);

-- Occupation du sol de chaque maille de 0,01° de métropole (Corine Land Cover 2018) : part
-- de la maille dans chaque grand type de milieu. Données statiques, chargées une fois.
create table if not exists raw.clc_mailles (
    maille_id varchar primary key,
    part_foret double not null,
    part_lande double not null,
    part_agricole double not null,
    part_artificiel double not null,
    part_autre double not null,
    source_url varchar,
    loaded_at timestamp
);

-- Météo quotidienne au centre de chaque département de métropole (Open-Meteo, réanalyse
-- ERA5). Jour en UTC. Une ligne rechargée remplace l'ancienne (les derniers jours sont
-- provisoires et redemandés à chaque exécution).
create table if not exists raw.meteo_jour (
    code_departement varchar not null,
    jour date not null,
    latitude double not null,
    longitude double not null,
    temperature_max_c double,
    precipitation_mm double,
    vent_max_kmh double,
    humidite_min_pct double,
    evapotranspiration_mm double,
    deficit_vapeur_max_kpa double,
    loaded_at timestamp,
    primary key (code_departement, jour)
);

-- Codes demandés au dernier téléchargement des contours (trouvés ou non).
create table if not exists raw.ref_communes_demandees (code varchar primary key);

create table if not exists meta.ingestion_state (
    source varchar not null,
    bbox varchar not null,
    last_end_date date not null,
    updated_at timestamp not null,
    primary key (source, bbox)
);

create table if not exists meta.ingestion_runs (
    run_id varchar primary key,
    started_at timestamp not null,
    finished_at timestamp,
    status varchar,
    bbox varchar,
    sources varchar,
    windows_ok integer,
    windows_failed integer,
    http_requests integer,
    rows_fetched bigint,
    rows_inserted bigint,
    duration_s double,
    error varchar
);

-- Observabilité (étape 7) : une ligne par étape de chaque exécution du pipeline, quel que
-- soit son lanceur (Dagster, GitHub Actions, ligne de commande).
create table if not exists meta.pipeline_etapes (
    run_id varchar not null,
    etape varchar not null,
    debut timestamp not null,
    fin timestamp,
    statut varchar not null,
    details varchar,
    primary key (run_id, etape)
);

-- Résultat de chaque nœud dbt (modèle, test, test unitaire) à chaque exécution.
create table if not exists meta.resultats_dbt (
    run_id varchar not null,
    execute_le timestamp not null,
    unique_id varchar not null,
    type_noeud varchar,
    nom varchar,
    statut varchar,
    nb_echecs bigint,
    duree_s double,
    message varchar,
    primary key (run_id, unique_id)
);

create table if not exists meta.ingestion_windows (
    run_id varchar not null,
    source varchar not null,
    window_start date not null,
    window_end date not null,
    status varchar not null,
    rows_fetched bigint,
    rows_inserted bigint,
    duration_s double,
    error varchar
);
"""


def scalaire(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None) -> Any:
    """Première colonne de la première ligne d'une requête (ex. un `count(*)`)."""
    ligne = con.execute(sql, params or []).fetchone()
    if ligne is None:
        raise LookupError(f"Aucune ligne renvoyée par : {sql}")
    return ligne[0]


def _verifier_pays(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Refuse la base d'un autre pays, avant toute écriture. Marque une base neuve."""
    pays = pays_courant()
    tables = {
        f"{s}.{t}"
        for s, t in con.execute("select schema_name, table_name from duckdb_tables()").fetchall()
    }
    if "meta.pays" in tables:
        marque = scalaire(con, "select pays from meta.pays")
    else:
        # Une base remplie mais sans marque date d'avant l'Australie : elle est française.
        marque = "france" if tables else pays
    if marque != pays:
        raise ConfigError(f"La base {path} est celle du pays {marque}, FEUX_PAYS vaut {pays}.")
    if "meta.pays" not in tables:
        con.execute("create schema if not exists meta")
        con.execute("create table meta.pays as select ? as pays", [pays])


def connect(path: Path) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    try:
        _verifier_pays(con, path)
        con.execute(DDL)
    except Exception:
        con.close()
        raise
    return con


def get_last_end_date(con: duckdb.DuckDBPyConnection, source: str, bbox: str) -> date | None:
    row = con.execute(
        "select last_end_date from meta.ingestion_state where source = ? and bbox = ?",
        [source, bbox],
    ).fetchone()
    return row[0] if row else None


def count_csv_rows(text: str) -> int:
    reader = csv.reader(io.StringIO(text))
    next(reader, None)
    return sum(1 for row in reader if row)


def load_window(
    con: duckdb.DuckDBPyConnection,
    *,
    csv_path: Path,
    source: str,
    bbox: str,
    window_end: date,
    run_id: str,
    now: datetime,
) -> int:
    """Charge un fichier de dépôt et avance l'état, dans une seule transaction.

    Si quoi que ce soit échoue, rien n'est écrit et l'état ne bouge pas :
    la prochaine exécution reprendra exactement au même endroit.
    Renvoie le nombre de lignes réellement nouvelles (les doublons sont ignorés).
    """
    with csv_path.open(encoding="utf-8") as fh:
        header = [h.strip().lower() for h in next(csv.reader(fh), [])]
    cols = [c for c in FIRMS_COLUMNS if c in header]
    has_rows = count_csv_rows(csv_path.read_text(encoding="utf-8")) > 0

    con.execute("begin transaction")
    try:
        before = scalaire(con, "select count(*) from raw.firms_detections")
        if has_rows:
            select_cols = ", ".join(cols)
            con.execute(
                f"""
                insert into raw.firms_detections
                    (source, {select_cols}, landing_file, run_id, ingested_at)
                select ?, {select_cols}, ?, ?, ?
                from read_csv(?, header = true, all_varchar = true)
                on conflict do nothing
                """,
                [source, str(csv_path), run_id, now, str(csv_path)],
            )
        after = scalaire(con, "select count(*) from raw.firms_detections")
        con.execute(
            """
            insert into meta.ingestion_state (source, bbox, last_end_date, updated_at)
            values (?, ?, ?, ?)
            on conflict (source, bbox) do update set
                last_end_date = greatest(ingestion_state.last_end_date, excluded.last_end_date),
                updated_at = excluded.updated_at
            """,
            [source, bbox, window_end, now],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return int(after - before)
