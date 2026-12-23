import json
from types import SimpleNamespace

import duckdb
import pytest

from feux_pipeline import donnees_ouvertes as do

CARRE = '{"type":"Polygon","coordinates":[[[2,48],[3,48],[3,49],[2,49],[2,48]]]}'


@pytest.fixture
def publication(tmp_path):
    pub = tmp_path / "publication"
    pub.mkdir()
    con = duckdb.connect()
    tables = {
        "fct_detections": "select 1 as detection_id, 2.35 as longitude, 48.85 as latitude, "
        "true as est_feu_probable",
        "fct_mailles_jours": "select 'm1' as maille_id, -1.2 as longitude, 44.5 as latitude",
        "agg_episodes": "select 7 as episode_id, 5.1 as longitude, 43.3 as latitude, "
        "12 as nb_mailles_jours",
        "fct_incendies_declares": "select * from (values (1, '33001'), (2, '99999')) "
        "t(incendie_id, code_insee)",
        "dim_communes": "select '33001' as code_commune, -0.5 as longitude, 44.9 as latitude",
        "dim_departements": f"select '75' as code_departement, '{CARRE}' as geometrie_geojson",
    }
    for nom, sql in tables.items():
        con.execute(f"copy ({sql}) to '{(pub / f'{nom}.parquet').as_posix()}' (format parquet)")
    con.close()
    (pub / "manifest.json").write_text(json.dumps({"publie_le": "2026-12-12T05:30:00"}))
    return pub


def lire_geo(chemin):
    con = duckdb.connect()
    meta = dict(
        con.execute(
            f"select key::varchar, value::varchar from parquet_kv_metadata('{chemin}')"
        ).fetchall()
    )
    lignes = con.execute(f"select st_astext(geometry) from '{chemin}'").fetchall()
    con.close()
    return meta, [r[0] for r in lignes]


def test_tables_principales_en_geoparquet(publication, tmp_path):
    site = tmp_path / "site"
    catalogue = do.construire(publication, site, doc_dbt=False)
    assert [c["table"] for c in catalogue] == [c.table for c in do.COUCHES]
    geo = site / "donnees" / "geo"
    meta, points = lire_geo(geo / "fct_detections.parquet")
    assert "geo" in meta and points == ["POINT (2.35 48.85)"]
    _, communes = lire_geo(geo / "fct_incendies_declares.parquet")
    assert sorted(communes, key=lambda x: x or "") == [None, "POINT (-0.5 44.9)"]
    _, deps = lire_geo(geo / "dim_departements.parquet")
    assert deps[0].startswith("POLYGON")
    page = (site / "donnees" / "index.html").read_text(encoding="utf-8")
    assert "geo/agg_episodes.parquet" in page and "documentation dbt" not in page
    assert "BDIFF, https://bdiff.agriculture.gouv.fr</a>" in page
    assert "mentions légales" in page and "Version transformée" in page
    assert "Licence Ouverte 2.0" in page and "11 décembre 2026" in page
    catalogue_json = json.loads((geo / "catalogue.json").read_text(encoding="utf-8"))
    assert "Licence Ouverte 2.0" in catalogue_json["licences"]
    assert "https://bdiff.agriculture.gouv.fr" in catalogue_json["licences"]
    assert "11 décembre 2026" in catalogue_json["licences"]
    assert "Version transform" in catalogue_json["couches"][3]["description"]
    assert catalogue_json["couches"][2]["lignes"] == 1


def test_doc_dbt_copiee_ou_ignoree(tmp_path, monkeypatch):
    projet = tmp_path / "transform"
    (projet / "target").mkdir(parents=True)
    monkeypatch.setenv("DBT_PROJECT_DIR", str(projet))
    ok = SimpleNamespace(success=True, exception=None)
    assert not do.generer_doc_dbt(tmp_path / "dbt", invoke=lambda a: ok)  # pas de page
    (projet / "target" / "static_index.html").write_text("<html>lignée</html>")
    appels = []
    assert do.generer_doc_dbt(tmp_path / "dbt", invoke=lambda a: appels.append(a) or ok)
    assert appels == [["docs", "generate", "--static"]]
    assert (tmp_path / "dbt" / "index.html").read_text() == "<html>lignée</html>"
    ko = SimpleNamespace(success=False, exception=RuntimeError("base absente"))
    assert not do.generer_doc_dbt(tmp_path / "autre", invoke=lambda a: ko)


def test_main_sans_publication(tmp_path):
    assert do.main(["--publication", str(tmp_path), "--sortie", str(tmp_path / "s")]) == 2
