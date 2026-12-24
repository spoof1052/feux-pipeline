"""Occupation du sol ABARES et localités : lecture et chargement, sans réseau."""

import json
from dataclasses import replace

import duckdb
import httpx
import numpy as np
import pytest

from feux_pipeline import localites, occupation_sol_au, storage
from feux_pipeline.config import load_settings
from feux_pipeline.occupation_sol import OccupationSolError
from feux_pipeline.reference import ReferentielError
from feux_pipeline.tableau.pays import AUSTRALIE, FRANCE

from .geo import rectangle


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("FEUX_PAYS", "australie")
    return replace(load_settings(require_key=False), duckdb_path=tmp_path / "au.duckdb")


@pytest.mark.parametrize(
    ("code", "milieu"),
    [
        (221, 0),  # forêt exploitée
        (113, 1),  # parc national
        (210, 1),  # pâturage de végétation naturelle : la savane
        (650, 1),  # zone humide
        (330, 2),  # culture
        (320, 2),  # prairie semée
        (580, 3),  # mine
        (610, 4),  # lac
        (0, -1),
        (65535, -1),
    ],
)
def test_milieu(code, milieu):
    assert occupation_sol_au.milieu(code) == milieu


def test_parts_lit_le_nord_en_haut():
    raster = np.full((10, 10), 610, dtype=np.uint16)  # 2 x 2 mailles d'eau
    raster[:5, :5] = 330  # en haut à gauche : nord-ouest
    raster[0, 0] = 113
    p, couvertes = occupation_sol_au.parts(raster)
    assert couvertes.tolist() == [[False, False], [True, False]]
    assert p[2][1, 0] == pytest.approx(24 / 25) and p[1][1, 0] == pytest.approx(1 / 25)


def test_occupation_du_sol_chargee_ou_rien(settings, monkeypatch):
    def bloc(client, ouest, sud, sleep):
        raster = np.full((2500, 3000), 330, dtype=np.uint16)
        return ouest, sud, raster if (ouest, sud) == (112, -44) else raster * 0

    monkeypatch.setattr(occupation_sol_au, "_bloc", bloc)
    with pytest.raises(OccupationSolError, match="source suspecte"):
        occupation_sol_au.run(settings, http=httpx.Client())
    con = storage.connect(settings.duckdb_path)
    assert storage.scalaire(con, "select count(*) from raw.clc_mailles") == 0
    con.close()
    monkeypatch.setattr(occupation_sol_au, "MIN_MAILLES", 1)
    assert occupation_sol_au.run(settings, http=httpx.Client()) == 300_000
    con = storage.connect(settings.duckdb_path)
    # Même identifiant de maille que les détections : partie entière de lat et lon x 100.
    assert con.execute(
        "select min(part_agricole), bool_or(maille_id = '-4400_11200'), "
        "bool_or(maille_id = '-3901_11799') from raw.clc_mailles"
    ).fetchall() == [(1.0, True, True)]
    con.close()


def test_localites(settings, monkeypatch):
    con = storage.connect(settings.duckdb_path)
    try:
        con.execute("install spatial; load spatial")
    except duckdb.Error:
        pytest.skip("extension spatiale absente")
    con.execute(
        "insert into raw.ref_departements values ('2020', 'East Gippsland', 'VIC', ?, null, null)",
        [json.dumps(rectangle(148, -39, 170, -36))],
    )
    con.close()

    def localite(code, nom, aire, lon, lat):
        attributs = {"loc_pid": code, "loc_name": nom, "Shape__Area": aire}
        return {"attributes": attributs, "centroid": {"x": lon, "y": lat}}

    lignes = [
        localite("a", "Mallacoota", 1, 149.0, -38.0),
        localite("a", "Mallacoota", 9, 149.8, -37.5),  # le plus grand morceau
        localite("b", "Ailleurs", 5, 120.0, -30.0),  # hors de toute région
        localite("c", "Norfolk Island", 5, 167.9, -37.0),  # hors de l'emprise
    ]

    def reponse(request):
        if "returnCountOnly" in request.url.params:
            return httpx.Response(200, json={"count": 4})
        debut = int(request.url.params["resultOffset"])
        return httpx.Response(200, json={"features": lignes[debut : debut + 2]})

    http = httpx.Client(transport=httpx.MockTransport(reponse))
    with pytest.raises(ReferentielError, match="source suspecte"):
        localites.run(settings, http=http)
    monkeypatch.setattr(localites, "MIN_LOCALITES", 1)
    monkeypatch.setattr(localites, "MAX_HORS_REGION", 0.9)
    assert localites.run(settings, http=http) == 1
    con = storage.connect(settings.duckdb_path)
    assert con.execute(
        "select nom, code_departement, longitude from raw.ref_communes_centres"
    ).fetchall() == [("Mallacoota", "2020", 149.8)]
    con.close()


def test_seuil_de_grand_feu_par_zone():
    assert (AUSTRALIE.seuil_de("7010"), AUSTRALIE.seuil_de("2020")) == (100, 20)
    assert AUSTRALIE.seuil_de(None) == 20
    con = duckdb.connect()
    assert con.execute(
        f"select {AUSTRALIE.grand()} from (values ('7010', 99), ('7010', 100), ('2020', 20)) "
        "as e(code_departement, nb_mailles_jours)"
    ).fetchall() == [(False,), (True,), (True,)]
    assert FRANCE.grand() == "e.nb_mailles_jours >= 5"
