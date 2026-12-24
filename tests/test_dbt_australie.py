"""Les modèles dbt sur une petite base australienne (FEUX_PAYS=australie)."""

import json
from datetime import UTC, datetime, timedelta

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
    con.close()
    # Un feu de 9 mailles en 2024 : grand feu, alors que la référence française est Suomi NPP.
    feu = [det(VIIRS20, -32.495 + i / 100, 150.505, "2024-11-12") for i in range(9)]
    usine = [det(VIIRS20, -19.5, 130.5, j) for j in ("2024-11-12", "2024-11-13")]
    # En mer, et récente : NOAA-20 muet depuis 15 jours bloquerait la publication.
    insert_detections(base, [*feu, *usine, det(VIIRS20, -9.5, 125, "2026-07-14")], maintenant)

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
        base, "select code_departement, est_grand_feu, nb_mailles_jours from metier.agg_episodes"
    ) == [("1040", True, 9)]
