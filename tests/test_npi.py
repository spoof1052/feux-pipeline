"""Tests du téléchargement et du chargement NPI sans réseau."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from feux_pipeline import npi, storage
from feux_pipeline.industriels import Site
from feux_pipeline.reference import ReferentielError


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_pagination():
    calls = []

    def handler(request):
        params = dict(request.url.params)
        calls.append(params)
        if params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 5001})
        offset = int(params["resultOffset"])
        count = min(1000, 5001 - offset)
        return httpx.Response(
            200,
            json={
                "features": [
                    {
                        "attributes": {
                            "facility_id": str(i),
                            "facility_name": f"F{i}",
                            "latitude": -30,
                            "longitude": 140,
                            "primary_anzsic_class_name": "Mining",
                        }
                    }
                    for i in range(offset, offset + count)
                ]
            },
        )

    sites = npi.telecharger(http=client_for(handler), sleep=lambda _: None)
    assert len(sites) == 5001
    offsets = [int(c["resultOffset"]) for c in calls if "resultOffset" in c]
    assert offsets == [
        0,
        1000,
        2000,
        3000,
        4000,
        5000,
    ]
    assert sites[0].epsg_source == 4326


def test_erreur_arcgis_http_200():
    client = client_for(lambda _: httpx.Response(200, json={"error": {"message": "bad"}}))
    with pytest.raises(ReferentielError, match="ArcGIS"):
        npi.telecharger(http=client, attempts=1)


def test_total_incoherent():
    def handler(request):
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 5000})
        return httpx.Response(200, json={"features": []})

    with pytest.raises(ReferentielError, match="incohérent"):
        npi.telecharger(http=client_for(handler), attempts=1)


@pytest.mark.parametrize(
    "attrs",
    [
        {"facility_id": "x", "latitude": None, "longitude": 140},
        {"facility_id": "x", "latitude": -30, "longitude": 111},
    ],
)
def test_coordonnees_invalides(attrs):
    def handler(request):
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 1})
        return httpx.Response(200, json={"features": [{"attributes": attrs}]})

    with pytest.raises(ReferentielError, match=r"(?i)coordonnées|emprise"):
        npi.telecharger(http=client_for(handler), attempts=1)


def test_quelques_sites_hors_emprise_sont_ecartes(monkeypatch):
    monkeypatch.setattr(npi, "MIN_SITES", 100)

    def handler(request):
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 101})
        sites = [{"facility_id": i, "latitude": -30, "longitude": 140} for i in range(100)]
        sites.append({"facility_id": 100, "latitude": -10.4, "longitude": 105.7})
        return httpx.Response(200, json={"features": [{"attributes": s} for s in sites]})

    assert len(npi.telecharger(http=client_for(handler), attempts=1)) == 100


def test_seuil_minimal():
    def handler(request):
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 1})
        return httpx.Response(
            200,
            json={
                "features": [
                    {
                        "attributes": {
                            "facility_id": "x",
                            "latitude": -30,
                            "longitude": 140,
                        }
                    }
                ]
            },
        )

    with pytest.raises(ReferentielError, match="au moins 5000"):
        npi.telecharger(http=client_for(handler), attempts=1)


def test_echec_garde_ancienne_table(settings, monkeypatch):
    con = storage.connect(settings.duckdb_path)
    old = Site("old", "Ancien", None, -30, 140, 4326)
    from feux_pipeline import industriels

    industriels.charger(con, [old], source_url="old", now=datetime(2026, 1, 1))
    con.close()
    monkeypatch.setattr(
        npi,
        "telecharger",
        lambda **_: (_ for _ in ()).throw(ReferentielError("échec")),
    )
    with pytest.raises(ReferentielError):
        npi.run(settings, force=True)
    con = storage.connect(settings.duckdb_path)
    assert con.execute("select identifiant from raw.ref_sites_industriels").fetchall() == [("old",)]
    con.close()


def test_recharge_seulement_avec_force(settings, monkeypatch):
    con = storage.connect(settings.duckdb_path)
    from feux_pipeline import industriels

    industriels.charger(
        con,
        [Site("old", "Ancien", None, -30, 140, 4326)],
        source_url="old",
        now=datetime(2026, 1, 1),
    )
    con.close()
    calls = []
    monkeypatch.setattr(
        npi,
        "telecharger",
        lambda **_: calls.append(1) or [Site("new", "Nouveau", None, -30, 140, 4326)],
    )
    assert npi.run(settings) == 1
    assert not calls
    assert npi.run(settings, force=True) == 1
    assert len(calls) == 1
