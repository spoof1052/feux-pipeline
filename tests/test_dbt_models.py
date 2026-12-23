"""Test de bout en bout des modèles dbt sur une base DuckDB fabriquée pour l'occasion.

On place quelques détections choisies dans deux départements fictifs (des rectangles),
on lance `dbt build` (modèles, tests de données et tests unitaires dbt), puis on vérifie
les tables métier. Un second lancement vérifie le chargement incrémental.

Il faut l'extension spatiale de DuckDB, téléchargée au premier usage. Sans réseau, le test
est ignoré, sauf si FEUX_EXIGER_DBT=1 (c'est le cas en CI : là, il doit tourner).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from feux_pipeline import (
    bdiff,
    donnees_ouvertes,
    effis,
    industriels,
    meteo,
    occupation_sol,
    publish,
    reference,
    storage,
    transform,
)
from feux_pipeline.config import load_settings

from .geo import collection, feature, rectangle

ROOT = Path(__file__).resolve().parents[1]


def _spatial_available() -> bool:
    try:
        duckdb.connect().execute("install spatial; load spatial")
    except duckdb.Error:
        return False
    return True


pytestmark = pytest.mark.skipif(
    os.environ.get("FEUX_EXIGER_DBT") != "1" and not _spatial_available(),
    reason="extension spatiale de DuckDB indisponible (pas de réseau ?)",
)

# Deux départements fictifs : « 13 » (région 93) et « 33 » (région 75), plus une
# collectivité d'outre-mer (comme dans le vrai fichier) qui doit être écartée.
DEPARTEMENTS = collection(
    [
        feature("13", "Bouches-du-Rhône", "93", rectangle(4.0, 43.0, 6.0, 44.0)),
        feature("33", "Gironde", "75", rectangle(-1.5, 44.0, 0.0, 45.5)),
        feature("988", "Nouvelle-Calédonie", "988", rectangle(164.0, -22.5, 167.0, -20.0)),
    ]
)


def det(source, lat, lon, day, time="1300", sat="N20", conf="n"):
    return (source, str(lat), str(lon), day, time, sat, conf)


VIIRS20, VIIRS21, MODIS = "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT"

DETECTIONS = [
    # Feu en Gironde vu par deux satellites dans la même maille le même jour.
    det(VIIRS20, 44.5001, -0.9001, "2026-07-12", "1250", "N20", "h"),
    det(VIIRS21, 44.5002, -0.9002, "2026-07-12", "1340", "N21", "n"),
    det(VIIRS20, 44.5201, -0.9201, "2026-07-13", "1250", "N20", "n"),
    # Confiance faible dans les Bouches-du-Rhône.
    det(VIIRS20, 43.4, 5.0, "2026-07-12", "1250", "N20", "l"),
    # Usine dans les Bouches-du-Rhône : même maille, 4 jours étalés sur 45 jours.
    det(VIIRS20, 43.3001, 4.8001, "2026-01-01"),
    det(VIIRS20, 43.3002, 4.8002, "2026-01-15"),
    det(VIIRS20, 43.3003, 4.8003, "2026-02-01"),
    det(VIIRS20, 43.3004, 4.8004, "2026-02-15"),
    # MODIS (feu probable, mais ignoré pour la saison).
    det(MODIS, 43.6, 5.5, "2026-03-01", "1030", "Aqua", "85"),
    # En Espagne : hors de France.
    det(VIIRS20, 42.0, -3.0, "2026-07-12"),
]


# Feux déclarés (BDIFF) en Gironde, autour du feu satellite du 12 juillet (44,50 ; -0,90).
COMMUNES = [
    ("33001", "Commune A", "33", json.dumps(rectangle(-1.0, 44.4, -0.8, 44.6))),
    ("33002", "Commune B", "33", json.dumps(rectangle(-0.3, 44.1, -0.1, 44.3))),
    # Le feu satellite est à ~1,4 km de cette commune : dans la marge de 2 km.
    ("33003", "Commune C", "33", json.dumps(rectangle(-0.89, 44.4, -0.80, 44.49))),
    # Autour de l'usine des Bouches-du-Rhône, et du point de confiance faible.
    ("13001", "Commune D", "13", json.dumps(rectangle(4.78, 43.28, 4.82, 43.32))),
    ("13002", "Commune E", "13", json.dumps(rectangle(4.98, 43.38, 5.02, 43.42))),
]
EXPORT_BDIFF = "\r\n".join(
    [
        '"Nombre d\'incendies suivant les critères de sélection : 5"',
        '"Critères de sélection =>";"France entière"',
        'Année;Numéro;Département;"Code INSEE";"Nom de la commune";'
        '"Date de première alerte";"Surface parcourue (m2)";"Surface forêt (m2)";'
        '"Précision des surfaces";Nature',
        # Vu : dans la commune, le jour même.
        '2026;1;"33";"33001";"Commune A";"2026-07-12 11:00:00";500000;500000;"Mesurées";',
        # Pas vu : aucune détection près de la commune.
        '2026;2;"33";"33002";"Commune B";"2026-07-12 11:00:00";5000;0;"Estimées";',
        # Pas vu : bonne commune, mais six semaines plus tôt.
        '2026;3;"33";"33001";"Commune A";"2026-06-01 15:00:00";20000;0;"Estimées";',
        # Vu : à moins de 2 km de la commune.
        '2026;4;"33";"33003";"Commune C";"2026-07-12 10:00:00";20000;0;"Estimées";',
        # Commune disparue : pas de contour, donc pas localisable.
        '2026;5;"33";"33999";"Disparue";"2026-07-12 10:00:00";;;"Estimées";',
        # Outre-mer : hors de la zone interrogée, ni vu ni compté comme manqué.
        '2026;6;"974";"97411";"Saint-Denis";"2026-07-12 10:00:00";30000;0;"Estimées";',
        # Vu : la seule détection est écartée des cartes (site industriel), mais elle compte
        # pour l'appariement.
        '2026;7;"13";"13001";"Commune D";"2026-01-15 12:00:00";5000;0;"Estimées";',
        # Pas vu : la seule détection est de confiance faible.
        '2026;8;"13";"13002";"Commune E";"2026-07-12 12:00:00";5000;0;"Estimées";',
    ]
)


# Surfaces brûlées EFFIS : une à ~0,8 km de la commune B, qui a grandi la veille de l'alerte
# du feu 2 (jamais vu par FIRMS) ; une sur la commune A, mais un mois avant le feu 3.
SURFACES_EFFIS = [
    (
        "e1",
        datetime(2026, 7, 10, 12),
        datetime(2026, 7, 11, 13),
        None,
        "Gironde",
        "B",
        40.0,
        "FireSeason",
        json.dumps(rectangle(-0.09, 44.2, -0.08, 44.21)),
    ),
    (
        "e2",
        datetime(2026, 5, 1, 12),
        None,
        None,
        "Gironde",
        "A",
        35.0,
        "FireSeason",
        json.dumps(rectangle(-0.95, 44.45, -0.94, 44.46)),
    ),
]


def insert_detections(db: Path, rows, now: datetime) -> None:
    con = storage.connect(db)
    con.executemany(
        "insert into raw.firms_detections (source, latitude, longitude, acq_date, acq_time, "
        "satellite, confidence, bright_ti4, brightness, frp, daynight, run_id, ingested_at) "
        "values (?, ?, ?, ?, ?, ?, ?, '330.5', '320.4', '5.0', 'D', 'test', ?)",
        [(*r, now) for r in rows],
    )
    con.execute(
        "insert into meta.ingestion_windows values "
        "('test', 'VIIRS_NOAA20_NRT', '2026-01-01', '2026-07-15', 'success', 0, 0, 0, null)"
    )
    con.close()


def query(db: Path, sql: str):
    con = duckdb.connect(str(db))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


@pytest.fixture
def db(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "feux.duckdb"
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("DUCKDB_PATH", str(path))
    con = storage.connect(path)
    reference.load_departements(
        con, _rows(DEPARTEMENTS), source_url="test", now=datetime(2026, 7, 1)
    )
    # Registre IREP : l'« usine » des Bouches-du-Rhône y figure ; un autre site, loin des feux.
    industriels.charger(
        con,
        [
            industriels.Site("1", "Usine test", None, 43.305, 4.805, 2154),
            industriels.Site("2", "Autre site", None, 47.0, 2.0, 2154),
        ],
        source_url="test",
        now=datetime(2026, 7, 1),
    )
    # Contours déjà chargés (aucun téléchargement en test), puis les feux déclarés.
    bdiff.charger_communes(
        con,
        COMMUNES,
        ["33001", "33002", "33003", "33999", "97411", "13001", "13002"],
        centres=[
            ("33001", "Commune A", "33", -0.9, 44.5, '{"type":"Polygon","coordinates":[]}'),
            ("33002", "Commune B", "33", -0.2, 44.2, '{"type":"Polygon","coordinates":[]}'),
        ],
        source_url="test",
        now=datetime(2026, 7, 1),
    )
    con.close()
    dossier = tmp_path / "bdiff"
    dossier.mkdir()
    (dossier / "bdiff-2026.csv").write_text(EXPORT_BDIFF, encoding="utf-8")
    monkeypatch.setenv("BDIFF_DIR", str(dossier))
    bdiff.run(load_settings(require_key=False))
    # Surfaces brûlées EFFIS, chargées « maintenant » : le job Dagster ne les retélécharge pas.
    con = storage.connect(path)
    effis.charger(
        con, SURFACES_EFFIS, source_url="test", now=datetime.now(UTC).replace(tzinfo=None)
    )
    con.close()
    insert_detections(path, DETECTIONS, datetime(2026, 7, 14, 6))
    # Occupation du sol des deux mailles du feu de Gironde (déjà chargée : pas de
    # téléchargement dans le job) et de la maille de lande du feu de mars des Bouches-du-Rhône.
    con = storage.connect(path)
    occupation_sol.charger(
        con,
        [
            ("4450_-91", 0.8, 0.0, 0.2, 0.0, 0.0),
            ("4452_-93", 0.4, 0.2, 0.4, 0.0, 0.0),
            ("4360_550", 0.2, 0.6, 0.2, 0.0, 0.0),
        ],
        source_url="test",
        now=datetime(2026, 7, 1),
    )
    con.close()
    # Météo de la Gironde autour du feu des 12-13 juillet : sèche depuis le 5.
    con = storage.connect(path)
    meteo.charger(
        con,
        [
            ("33", date(2026, 7, j), 44.75, -0.75, 30.0, 4.0 if j <= 5 else 0.0, 20, 25, 6.0, 2.5)
            for j in range(1, 15)
        ],
        now=datetime(2026, 7, 14),
    )
    con.close()
    # Une ingestion réussie il y a une heure : la fraîcheur est bonne.
    con = storage.connect(path)
    recent = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
    con.execute(
        "insert into meta.ingestion_runs (run_id, started_at, finished_at, status) "
        "values ('test', ?, ?, 'success')",
        [recent, recent],
    )
    con.close()
    return path


def _rows(text: str):
    # parse_departements exige au moins 96 départements : on contourne ce garde-fou ici.
    return [
        (
            f["properties"]["code"],
            f["properties"]["nom"],
            f["properties"]["region"],
            json.dumps(f["geometry"]),
        )
        for f in json.loads(text)["features"]
    ]


def test_dbt_build_end_to_end(db):
    assert transform.main(["build"]) == 0

    # Seules les détections situées en France arrivent dans la table de faits.
    assert query(db, "select count(*) from metier.fct_detections") == [(9,)]
    assert query(
        db, "select est_en_france from nettoye.int_detections_localisees where longitude = -3"
    ) == [(False,)]

    # Qualification : motif d'exclusion par département.
    motifs = query(
        db,
        "select code_departement, motif_exclusion, count(*) from metier.fct_detections "
        "group by all order by all",
    )
    assert motifs == [
        ("13", "confiance faible", 1),
        ("13", "site industriel", 4),  # connue du registre IREP
        ("13", None, 1),  # MODIS
        ("33", None, 3),
    ]

    # Deux satellites dans la même maille le même jour : 2 détections, 1 maille.
    assert query(
        db,
        "select nb_detections, nb_detections_viirs, nb_mailles_feu "
        "from metier.agg_feux_jour_departement "
        "where code_departement = '33' and date_acquisition = '2026-07-12'",
    ) == [(2, 2, 1)]

    # Saison estivale en Nouvelle-Aquitaine (75) : 2 mailles-jours, début le 12/07.
    assert query(
        db,
        "select nb_mailles_feu, date_debut_saison::varchar, nb_jours_saison "
        "from metier.agg_saison_region_annee where code_region = '75'",
    ) == [(2, "2026-07-12", 153)]

    # Mois par région : juillet 2026 en Nouvelle-Aquitaine, mêmes totaux que le quotidien.
    assert query(
        db,
        "select mois::varchar, nb_mailles_jours, nb_detections "
        "from metier.agg_feux_mois_region where code_region = '75'",
    ) == [("2026-07-01", 2, 3)]

    # Épisodes : les deux jours de feu en Gironde (mailles à 2 mailles d'écart, jours qui se
    # suivent) forment un seul épisode ; le feu MODIS de mars en est un autre.
    assert query(
        db,
        "select rang, libelle, nb_jours, nb_mailles_jours, nb_detections "
        "from metier.agg_episodes order by rang",
    ) == [
        (1, "Gironde, juillet 2026", 2, 2, 3),
        (2, "Bouches-du-Rhône, mars 2026", 1, 1, 1),
    ]

    # Type de feu : en moyenne 70 % de forêt et de lande sur les mailles-jours de Gironde ;
    # le feu de mars des Bouches-du-Rhône, surtout en lande, est un écobuage.
    assert query(
        db,
        "select rang, round(part_vegetation_naturelle, 2), type_feu "
        "from metier.agg_episodes order by rang",
    ) == [(1, 0.7, "végétation naturelle"), (2, 0.8, "écobuage")]
    assert query(
        db,
        "select code_region, mois::varchar, nb_mailles_jours, nb_mailles_jours_ecobuage, "
        "nb_mailles_jours_agricole from metier.agg_feux_mois_region order by all",
    ) == [("75", "2026-07-01", 2, 0, 0), ("93", "2026-03-01", 1, 1, 0)]

    # La collectivité d'outre-mer n'est pas un département.
    assert query(db, "select count(*) from metier.dim_departements") == [(2,)]

    # Dimensions : noms de régions venus du seed, surface plausible (2° x 1° vers 43,5° N).
    dep = query(
        db,
        "select nom_region, superficie_km2 from metier.dim_departements "
        "where code_departement = '13'",
    )
    assert dep[0][0] == "Provence-Alpes-Côte d'Azur"
    assert 15_000 < dep[0][1] < 20_000


def test_feux_declares_vus_par_satellite(db):
    assert transform.main(["build"]) == 0
    lignes = query(
        db,
        "select incendie_id, commune_trouvee, est_metropole, est_vu, est_vu_viirs, "
        "delai_detection_jours, classe_surface from metier.fct_incendies_declares order by numero",
    )
    assert lignes == [
        ("2026-33-1", True, True, True, True, 0, "10 à 100 ha"),
        # Vu par EFFIS seulement.
        ("2026-33-2", True, True, True, False, None, "moins de 1 ha"),
        ("2026-33-3", True, True, False, False, None, "1 à 10 ha"),
        ("2026-33-4", True, True, True, True, 0, "1 à 10 ha"),
        ("2026-33-5", False, True, False, False, None, "inconnue"),
        ("2026-974-6", False, False, False, False, None, "1 à 10 ha"),
        ("2026-13-7", True, True, True, True, 0, "moins de 1 ha"),
        ("2026-13-8", True, True, False, False, None, "moins de 1 ha"),
    ]
    assert query(
        db,
        "select incendie_id, nb_detections_ecartees from metier.fct_incendies_declares "
        "where nb_detections_ecartees > 0",
    ) == [("2026-13-7", 1)]
    assert query(
        db,
        "select incendie_id, est_vu_firms, surface_effis_max_ha from metier.fct_incendies_declares "
        "where est_vu_effis",
    ) == [("2026-33-2", False, 40.0)]
    # L'agrégat ne compte que les feux localisables.
    assert query(
        db,
        "select sum(nb_feux), sum(nb_vus), sum(nb_vus_firms), sum(nb_vus_effis_seul) "
        "from metier.agg_bdiff_detection",
    ) == [(6, 4, 3, 1)]
    # Index de la recherche par commune : centre et nom du département.
    assert query(
        db, "select code_commune, nom_departement from metier.dim_communes order by 1"
    ) == [("33001", "Gironde"), ("33002", "Gironde")]
    # Les régions ont un contour : l'union de leurs départements (carte du site).
    assert query(
        db, "select count(*) from metier.dim_regions where geometrie_geojson like '%Polygon%'"
    ) == [(2,)]


def test_meteo_et_depart_des_grands_feux(db, monkeypatch):
    # Seuil abaissé à 2 mailles-jours NOAA-20 : l'épisode de Gironde (12-13 juillet) en a 2.
    seuils = (
        "{grand_feu_capteurs: [{capteur: NOAA-20, depuis: '2000-01-01', min_mailles_jours: 2}]}"
    )
    assert transform.main(["build", "--vars", seuils]) == 0
    assert query(
        db,
        "select capteur_reference, nb_mailles_jours_reference, est_grand_feu "
        "from metier.agg_episodes where rang = 1",
    ) == [("NOAA-20", 2, True)]
    assert query(
        db,
        "select jour, jours_sans_pluie, pluie_7j_mm, nb_mailles_jours, est_depart_grand_feu "
        "from metier.fct_meteo_departement_jour where jour >= '2026-07-11' order by jour",
    ) == [
        (date(2026, 7, 11), 6, 4.0, 0, False),
        (date(2026, 7, 12), 7, 0.0, 1, True),
        (date(2026, 7, 13), 8, 0.0, 1, False),
        (date(2026, 7, 14), 9, 0.0, 0, False),
    ]
    # Le départ tombe dans la classe « 4 à 7 jours sans pluie », en saison.
    assert query(
        db,
        "select classe_id, nb_departements_jours, nb_departs_grands_feux "
        "from metier.agg_meteo_grands_feux where nb_departs_grands_feux > 0",
    ) == [("saison-3", 4, 1)]


def test_incremental_only_processes_new_rows(db):
    assert transform.main(["build"]) == 0
    first = query(db, "select max(ingere_le) from nettoye.int_detections_localisees")

    # Nouvelle détection arrivée plus tard.
    later = datetime(2026, 7, 15, 6)
    insert_detections(db, [det(VIIRS20, 44.9, -0.5, "2026-07-14")], later)
    assert transform.main(["build"]) == 0

    assert query(db, "select count(*) from nettoye.int_detections_localisees") == [(11,)]
    assert query(db, "select max(ingere_le) from nettoye.int_detections_localisees") == [(later,)]
    assert first[0][0] < later

    # Relancer sans nouvelle donnée ne change rien (idempotent).
    assert transform.main(["build"]) == 0
    assert query(db, "select count(*) from metier.fct_detections") == [(10,)]


def test_archive_sp_remplace_le_nrt(db):
    """Étape 9 : l'archive d'un jour remplace le NRT du même satellite, après coup."""
    assert transform.main(["build"]) == 0
    # L'archive NOAA-20 du 12/07 arrive : le même feu, géolocalisé un peu différemment.
    later = datetime(2026, 11, 1, 6)
    insert_detections(
        db, [det("VIIRS_NOAA20_SP", 44.50015, -0.90015, "2026-07-12", "1250", "N20", "h")], later
    )
    con = storage.connect(db)
    con.execute(
        "insert into meta.ingestion_windows values ('arch-historique-x', 'VIIRS_NOAA20_SP', "
        "'2026-07-12', '2026-07-12', 'success', 1, 1, 0, null)"
    )
    con.close()
    assert transform.main(["build"]) == 0

    # Le 12/07 en Gironde : l'archive NOAA-20 et le NRT NOAA-21 (pas d'archive pour lui).
    assert query(
        db,
        "select produit_firms from metier.fct_detections "
        "where code_departement = '33' and date_acquisition = '2026-07-12' order by 1",
    ) == [("VIIRS_NOAA20_SP",), ("VIIRS_NOAA21_NRT",)]
    # Tout le NRT NOAA-20 du 12/07 est remplacé, y compris la détection de confiance faible
    # des Bouches-du-Rhône, absente de l'archive : 9 - 2 + 1. Les autres jours sont gardés.
    assert query(db, "select count(*) from metier.fct_detections") == [(8,)]
    # La couche localisée garde les deux versions : rien n'est perdu.
    assert query(
        db, "select count(*) from nettoye.int_detections_localisees where est_en_france"
    ) == [(10,)]


# --- étape 4 : la qualité bloque la publication ------------------------------------------


@pytest.fixture
def pub_settings(db, tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLICATION_DIR", str(tmp_path / "publication"))
    return load_settings(require_key=False)


def manifest(settings) -> dict:
    return json.loads((settings.publication_dir / "manifest.json").read_text(encoding="utf-8"))


def test_publication_when_quality_is_green(pub_settings):
    assert publish.run(pub_settings) == 0
    m = manifest(pub_settings)
    assert m["lignes"]["fct_detections"] == 9
    assert m["controles"]["fraicheur"] == {"pass": 1}
    assert "fail" not in m["controles"]["build"] and "error" not in m["controles"]["build"]
    parquet = (pub_settings.publication_dir / "fct_detections.parquet").as_posix()
    assert query(pub_settings.duckdb_path, f"select count(*) from '{parquet}'") == [(9,)]
    # Chiffres clés mesurés sur les vrais modèles (les colonnes des indicateurs existent).
    assert m["chiffres_cles"]["lignes.fct_detections"] == 9
    assert "part_incendies_declares_vus" in m["chiffres_cles"]

    # Données ouvertes : GeoParquet sur les vraies colonnes, et documentation dbt statique.
    site = pub_settings.publication_dir.parent / "site"
    catalogue = donnees_ouvertes.construire(pub_settings.publication_dir, site)
    assert {c["table"]: c["lignes"] for c in catalogue}["fct_detections"] == 9
    assert all("geometry" in c["colonnes"] for c in catalogue)
    doc = (site / "dbt" / "index.html").read_text(encoding="utf-8")
    assert "fct_mailles_jours" in doc and "agg_episodes" in doc
    assert "../dbt/index.html" in (site / "donnees" / "index.html").read_text(encoding="utf-8")


def test_out_of_bounds_value_blocks_publication(pub_settings):
    assert publish.run(pub_settings) == 0
    before = manifest(pub_settings)

    # Une latitude impossible arrive dans la couche brute.
    insert_detections(
        pub_settings.duckdb_path,
        [det(VIIRS20, 95.0, 5.0, "2026-07-14")],
        datetime(2026, 7, 15, 6),
    )
    assert publish.run(pub_settings) == 1
    assert manifest(pub_settings) == before  # l'ancienne publication est intacte


def test_stale_ingestion_blocks_publication(pub_settings):
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=3)
    con = duckdb.connect(str(pub_settings.duckdb_path))
    con.execute("update meta.ingestion_runs set finished_at = ?", [old])
    con.close()
    assert publish.run(pub_settings) == 1
    assert not pub_settings.publication_dir.exists()


def _capteur_muet_statuses(db, sources_derniere_execution):
    con = storage.connect(db)
    # Ancienne exécution : S-NPP interrogé jusqu'au 31/12, sans aucune détection.
    con.execute(
        "insert into meta.ingestion_runs (run_id, started_at, finished_at, status) "
        "values ('ancien', '2026-01-01', '2026-01-01', 'success')"
    )
    con.execute(
        "insert into meta.ingestion_windows values ('ancien', 'VIIRS_SNPP_NRT', "
        "'2026-12-20', '2026-12-31', 'success', 0, 0, 0, null)"
    )
    for source in sources_derniere_execution:
        con.execute(
            "insert into meta.ingestion_windows values ('test', ?, "
            "'2026-12-20', '2026-12-31', 'success', 0, 0, 0, null)",
            [source],
        )
    con.close()
    # NOAA-20 voit un feu dans les 7 derniers jours.
    insert_detections(db, [det(VIIRS20, 44.0, 5.0, "2026-12-30")], datetime(2026, 12, 31))
    result = transform.invoke(
        ["test", "-s", "capteur_muet_alerte", "--vars", "{capteur_muet_alerte_min_autres: 1}"]
    )
    return publish.summarize("test", result).statuses


def test_capteur_retire_ne_declenche_plus_d_alerte(db):
    # S-NPP n'est plus dans la dernière exécution : pas d'alerte.
    assert _capteur_muet_statuses(db, []) == {"pass": 1}


def test_capteur_muet_interroge_declenche_une_alerte(db):
    # S-NPP encore interrogé lors de la dernière exécution, sans détection : alerte.
    assert _capteur_muet_statuses(db, ["VIIRS_SNPP_NRT"]) == {"warn": 1}


@pytest.mark.parametrize(
    ("muets", "actifs", "attendu"),
    [
        (["MODIS_NRT"], ["VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"], "pass"),
        (["VIIRS_NOAA21_NRT"], ["VIIRS_NOAA20_NRT"], "fail"),
        (["VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"], ["MODIS_NRT"], "fail"),
        (["VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"], [], "fail"),
    ],
)
def test_seul_un_viirs_interroge_et_muet_bloque(db, muets, actifs, attendu):
    con = storage.connect(db)
    # Ni un ancien capteur, ni une archive chargée après coup ne doivent compter : les deux
    # sont muets ici, et « MODIS muet » doit quand même passer.
    executions = [
        ("20261230T000000Z-ancien", "2026-12-30", ["VIIRS_SNPP_NRT"]),
        ("20261231T000000Z-jour", "2026-12-31", muets + actifs),
        ("20270101T000000Z-historique-x", "2027-01-01", ["VIIRS_NOAA20_SP"]),
    ]
    for run_id, debut, sources in executions:
        con.execute(
            "insert into meta.ingestion_runs (run_id, started_at, finished_at, status) "
            "values (?, ?, ?, 'success')",
            [run_id, debut, debut],
        )
        for source in sources:
            con.execute(
                "insert into meta.ingestion_windows values (?, ?, "
                "'2026-12-10', '2026-12-31', 'success', 0, 0, 0, null)",
                [run_id, source],
            )
    con.close()
    vus = [(source, *det(VIIRS20, 44.0, 5.0, "2026-12-30")[1:]) for source in actifs]
    if vus:
        insert_detections(db, vus, datetime(2026, 12, 31))
    result = transform.invoke(["test", "-s", "capteur_muet_bloquant"])
    assert publish.summarize("test", result).statuses == {attendu: 1}


# --- étape 5 : le job Dagster complet ------------------------------------------------------


def _job_quotidien(monkeypatch, pub_settings):
    """Exécute le job Dagster sans appeler l'API FIRMS (ingestion simulée)."""
    from feux_pipeline import ingest, orchestration

    monkeypatch.setenv("FIRMS_MAP_KEY", "test")
    monkeypatch.setattr(
        orchestration.ingest, "run", lambda settings: ingest.RunReport("test", windows_ok=1)
    )
    # Pas d'appel à Open-Meteo en test : la météo est déjà chargée par la fixture.
    monkeypatch.setattr(orchestration.meteo, "run", lambda settings: {"requetes": 0})
    job = orchestration.defs.resolve_job_def("pipeline_quotidien")
    return job.execute_in_process(raise_on_error=False)


def test_dagster_job_publishes(monkeypatch, pub_settings):
    result = _job_quotidien(monkeypatch, pub_settings)
    assert result.success
    assert manifest(pub_settings)["lignes"]["fct_detections"] == 9
    # Les tests dbt sont remontés dans Dagster comme contrôles d'assets.
    checks = [e for e in result.all_events if e.event_type_value == "ASSET_CHECK_EVALUATION"]
    assert len(checks) > 40
    # Observabilité : chaque étape est enregistrée sous l'identifiant du run Dagster, et le
    # manifeste le reprend pour que le site reconnaisse l'exécution qui l'a produit.
    etapes = dict(
        query(
            pub_settings.duckdb_path,
            f"select etape, statut from meta.pipeline_etapes where run_id = '{result.run_id}'",
        )
    )
    # Le registre IREP n'est pas téléchargé en test : « succes » s'il est déjà chargé,
    # « avertissement » sinon (étape non bloquante).
    assert etapes.pop("sites_industriels") in {"succes", "avertissement"}
    # Trop peu de données de test pour entraîner le modèle de risque : étape non bloquante.
    assert etapes.pop("prediction") == "avertissement"
    # Sans modèle, pas de risque du jour (et aucun appel aux prévisions) : non bloquant.
    assert etapes.pop("risque_jour") == "avertissement"
    assert etapes == {
        "ingestion": "succes",
        "departements": "succes",
        "bdiff": "succes",
        "effis": "succes",
        "occupation_sol": "succes",
        "meteo": "succes",
        "build": "succes",
        "fraicheur": "succes",
        "non_regression": "succes",
        "publication": "succes",
    }
    assert manifest(pub_settings)["run_id"] == result.run_id
    assert query(
        pub_settings.duckdb_path,
        f"select count(*) > 40 from meta.resultats_dbt where run_id = '{result.run_id}'",
    ) == [(True,)]


def test_dagster_job_blocks_publication_on_failed_check(monkeypatch, pub_settings):
    insert_detections(
        pub_settings.duckdb_path,
        [det(VIIRS20, 95.0, 5.0, "2026-07-14")],
        datetime(2026, 7, 15, 6),
    )
    result = _job_quotidien(monkeypatch, pub_settings)
    assert not result.success
    assert not pub_settings.publication_dir.exists()
    executed = {e.step_key for e in result.all_events if e.event_type_value == "STEP_SUCCESS"}
    assert "publication" not in executed
    # Le blocage est enregistré comme tel, avec les résultats qui l'expliquent.
    assert query(
        pub_settings.duckdb_path,
        f"select statut from meta.pipeline_etapes where run_id = '{result.run_id}' "
        "and etape = 'build'",
    ) == [("bloque",)]
    assert query(
        pub_settings.duckdb_path,
        f"select count(*) from meta.resultats_dbt where run_id = '{result.run_id}' "
        "and statut = 'fail'",
    ) != [(0,)]
