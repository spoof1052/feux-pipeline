"""Les modèles dbt sur une petite base australienne (FEUX_PAYS=australie)."""

import json
from datetime import UTC, date, datetime, timedelta

from feux_pipeline import industriels, reference, storage, transform

from .geo import rectangle
from .test_dbt_models import ROOT, VIIRS20, det, insert_detections, pytestmark, query

__all__ = ["pytestmark"]


def test_dbt_build_australie(tmp_path, monkeypatch):
    # Le profil australien a des chemins fixes, relatifs au dossier courant.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FEUX_PAYS", "australie")
    monkeypatch.setenv("DUCKDB_PATH", "ignoree.duckdb")
    monkeypatch.setenv("DBT_PROJECT_DIR", str(ROOT / "transform"))
    base = tmp_path / "data/australie/feux.duckdb"
    maintenant = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(base)
    reference.load_departements(
        con,
        [
            ("1040", "Hunter", "NSW", json.dumps(rectangle(150, -33, 151, -32))),
            ("7010", "Northern Territory", "NT", json.dumps(rectangle(130, -20, 131, -19))),
        ],
        source_url="test",
        now=maintenant,
    )
    industriels.charger(
        con,
        [industriels.Site("1", "Mine", None, -19.5, 130.5, 4326)],
        source_url="test",
        now=maintenant,
    )
    con.execute(
        "insert into meta.ingestion_runs (run_id, started_at, finished_at, status) "
        "values ('test', ?, ?, 'success')",
        [maintenant - timedelta(hours=1)] * 2,
    )
    # Feux déclarés autour du feu et ailleurs : voir les attendus plus bas.
    declares = [
        ("1", "12", date(2024, 11, 11), 90, None, (150.50, -32.50, 150.51, -32.45)),
        ("2", "12", date(2024, 11, 11), 60, None, (150.50, -32.45, 150.51, -32.40)),
        ("3", None, date(2024, 11, 11), 20, None, (150.50, -32.50, 150.51, -32.47)),
        ("4", "0", date(2024, 11, 11), 30, "Ground intelligence", (150.8, -32.9, 150.81, -32.89)),
        ("5", "0", date(2024, 11, 11), 30, "Sentinel", (150.5, -32.5, 150.51, -32.49)),
        ("6", "0", date(2024, 1, 1), 30, None, (150.5, -32.5, 150.51, -32.49)),
        ("7", "0", date(2024, 11, 11), 5, None, (150.9, -32.5, 150.91, -32.49)),
        # Même numéro pour deux feux : le premier morceau, sans surface, date le second feu.
        ("8", "999", date(2023, 5, 1), 40, None, (150.2, -32.2, 150.21, -32.19)),
        ("9", "999", date(2024, 5, 1), 0, None, (150.3, -32.3, 150.301, -32.299)),
        ("10", "999", date(2024, 5, 20), 40, None, (150.3, -32.3, 150.31, -32.29)),
    ]
    for objectid, fire_id, jour, ha, methode, boite in declares:
        con.execute(
            "insert into raw.feux_declares_au (couche, objectid, fire_id, nom, date_depart, "
            "surface_ha, methode_releve, etat, geometrie_geojson) "
            "values (3, ?, ?, 'Feu', ?, ?, ?, 'NSW', ?)",
            [objectid, fire_id, jour, ha, methode, json.dumps(rectangle(*boite))],
        )
    con.execute(
        "insert into meta.ingestion_windows values "
        "('avant', 'VIIRS_NOAA20_NRT', '2023-01-01', '2025-01-01', 'success', 0, 0, 0, null)"
    )
    con.close()
    # Un feu de 9 mailles en 2024 : grand feu, alors que la référence française est Suomi NPP.
    feu = [det(VIIRS20, -32.495 + i / 100, 150.505, "2024-11-12") for i in range(9)]
    usine = [det(VIIRS20, -19.5, 130.5, j) for j in ("2024-11-12", "2024-11-13")]
    # Le même feu, vu avant et après deux jours sans satellite : un seul épisode.
    coupe = [det(VIIRS20, -32.105, 150.105, j) for j in ("2024-07-01", "2024-07-04")]
    panne = {date(2024, 7, 2), date(2024, 7, 3)}
    jours = [date(2023, 1, 1) + timedelta(i) for i in range(732)]
    temoin = [det(VIIRS20, -9.5, 125, j.isoformat()) for j in jours if j not in panne]
    # En mer, et récente : NOAA-20 muet depuis 15 jours bloquerait la publication.
    insert_detections(
        base, [*feu, *usine, *coupe, *temoin, det(VIIRS20, -9.5, 125, "2026-07-14")], maintenant
    )

    assert transform.main(["build"]) == 0

    assert query(
        base,
        "select code_region, nom_region, est_metropole from metier.dim_regions "
        "where nb_departements > 0 order by all",
    ) == [("NSW", "Nouvelle-Galles du Sud", True), ("NT", "Territoire du Nord", True)]
    assert query(base, "select count(*) from metier.dim_regions") == [(8,)]
    # 1° x 1° à 32,5° de latitude sud : environ 10 400 km².
    [(surface,)] = query(
        base, "select superficie_km2 from metier.dim_departements where code_departement = '1040'"
    )
    assert 10_300 < surface < 10_500
    assert query(
        base,
        "select code_departement, est_grand_feu, nb_mailles_jours from metier.agg_episodes "
        "order by nb_mailles_jours",
    ) == [("1040", False, 2), ("1040", True, 9)]
    # Juillet 2024 : 29 jours observés sur 31, mais entièrement collecté.
    assert query(
        base,
        "select nb_jours_couverts, est_mois_complet from metier.agg_feux_mois_region "
        "where mois = '2024-07-01'",
    ) == [(29, True)]
    # Le 12 réunit ses deux morceaux ; le 3 est son doublon ; le 5 vient d'un satellite, le 6 est
    # au 1er janvier, le 7 est trop petit.
    assert query(
        base,
        "select feu_id, date_depart, surface_ha, est_releve_terrain, est_vu, "
        "delai_detection_jours, est_vu_hasard from metier.fct_feux_declares_au order by feu_id",
    ) == [
        ("NSW-12", date(2024, 11, 11), 150, False, True, 1, False),
        ("NSW-999", date(2023, 5, 1), 40, False, False, None, False),
        ("NSW-999-1", date(2024, 5, 1), 40, False, False, None, False),
        ("NSW-sans-3-4", date(2024, 11, 11), 30, True, False, None, False),
    ]
