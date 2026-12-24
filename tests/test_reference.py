import json
from dataclasses import replace

import duckdb
import httpx
import pytest
import respx

from feux_pipeline import industriels, reference
from feux_pipeline.reference import ReferentielError, parse_departements, parse_regions_nrm

from .geo import collection, fake_france, feature, rectangle

URL = "https://example.test/departements.geojson"


def test_parse_ok():
    rows = parse_departements(fake_france())
    assert len(rows) == 96
    code, nom, region, geom = rows[0]
    assert (code, nom, region) == ("00", "Dep 0", "11")
    assert json.loads(geom)["type"] == "Polygon"


@pytest.mark.parametrize(
    "text",
    [
        "pas du json",
        json.dumps({"type": "Feature"}),
        collection([feature("01", "Ain", "84", rectangle(0, 0, 1, 1))]),  # trop peu
        collection([feature("01", "Ain", "84", {"type": "Point", "coordinates": [0, 0]})] * 96),
    ],
)
def test_parse_rejects_bad_files(text):
    with pytest.raises(ReferentielError):
        parse_departements(text)


def test_parse_rejects_duplicates():
    features = [feature("01", "Ain", "84", rectangle(0, 0, 1, 1))] * 96
    with pytest.raises(ReferentielError, match="double"):
        parse_departements(collection(features))


def test_parse_rejects_incomplete_feature():
    bad = json.loads(fake_france())
    del bad["features"][3]["properties"]["nom"]
    with pytest.raises(ReferentielError, match="incomplète"):
        parse_departements(json.dumps(bad))


@respx.mock
def test_run_downloads_once_then_skips(settings):
    settings = replace(settings, ref_departements_url=URL)
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=fake_france()))
    assert reference.run(settings) == 96
    assert reference.run(settings) == 96  # déjà chargé : pas de second téléchargement
    assert route.call_count == 1
    assert (settings.landing_dir / "reference" / "departements.geojson").exists()

    assert reference.run(settings, force=True) == 96  # rechargement complet, sans doublon
    assert route.call_count == 2
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    assert con.execute("select count(*) from raw.ref_departements").fetchone()[0] == 96
    con.close()


@respx.mock
def test_bad_file_keeps_previous_reference(settings):
    settings = replace(settings, ref_departements_url=URL)
    respx.get(URL).mock(return_value=httpx.Response(200, text=fake_france()))
    reference.run(settings)
    respx.get(URL).mock(return_value=httpx.Response(200, text="{}"))
    with pytest.raises(ReferentielError):
        reference.run(settings, force=True)
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    assert con.execute("select count(*) from raw.ref_departements").fetchone()[0] == 96
    con.close()


@respx.mock
def test_download_retries_server_errors():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("coupure"),
            httpx.Response(200, text="ok"),
        ]
    )
    waits: list[float] = []
    assert reference.download(URL, sleep=waits.append) == "ok"
    assert route.call_count == 3 and waits == [5.0, 10.0]


@respx.mock
def test_download_gives_up():
    respx.get(URL).mock(return_value=httpx.Response(500))
    with pytest.raises(ReferentielError, match="3 essais"):
        reference.download(URL, sleep=lambda _s: None)


@respx.mock
def test_download_client_error_is_final():
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(ReferentielError, match="refusé"):
        reference.download(URL, sleep=lambda _s: None)
    assert route.call_count == 1


@respx.mock
def test_main(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "f.duckdb"))
    monkeypatch.setenv("LANDING_DIR", str(tmp_path / "landing"))
    monkeypatch.setenv("REF_DEPARTEMENTS_URL", URL)
    appels = []
    # Le registre des sites industriels a ses propres tests (test_industriels.py).
    monkeypatch.setattr(industriels, "run", lambda settings, force=False: appels.append(force))
    respx.get(URL).mock(return_value=httpx.Response(200, text="{}"))
    assert reference.main([]) == 1
    assert appels == []  # les départements ont échoué : on s'arrête là
    respx.get(URL).mock(return_value=httpx.Response(200, text=fake_france()))
    assert reference.main(["--force"]) == 0
    assert appels == [True]


def test_regions_nrm():
    def region(code, etat="NSW"):
        return {
            "type": "Feature",
            "properties": {"NRM_ID": code, "NRM_REGION": f"R{code}", "STATE": etat},
            "geometry": {"type": "Polygon", "coordinates": []},
        }

    gardees = [region(2000 + i) for i in range(57)]
    ecartees = [region(1061), region(6031, "TAS"), region(9020, "External Territory")]
    rows = parse_regions_nrm(json.dumps({"features": gardees + ecartees}))
    assert len(rows) == 57
    assert rows[0][:3] == ("2000", "R2000", "NSW")
    for mauvais in ({"features": gardees[1:]}, {"error": {"code": 500}}):
        with pytest.raises(ReferentielError):
            parse_regions_nrm(json.dumps(mauvais))
