from datetime import date, datetime

import httpx
import pytest

from feux_pipeline import feux_declares_au as fd
from feux_pipeline import storage

NOW = datetime(2026, 12, 24)
CARRE = {
    "type": "Polygon",
    "coordinates": [[[150, -34], [151, -34], [151, -33], [150, -33], [150, -34]]],
}


def entite(objectid, etat="NSW (New South Wales)", **props):
    base = {
        "objectid": objectid,
        "fire_id": " ",
        "fire_name": "Feu",
        "ignition_date": 1609459200000 + 86400000,  # 2 janvier 2021, 0 h UTC
        "capture_date": "texte libre" if etat != "NT" else 1609459200000,
        "extinguish_date": None,
        "ignition_cause": None,
        "capt_method": None,
        "area_ha": 12.5,
        "state": etat,
        "agency": "RFS",
    }
    return {"properties": {**base, **props}, "geometry": CARRE}


def client(couches, total=None):
    """Service simulé : {couche: entités}, avec un total annoncé éventuellement faux."""

    def repondre(request):
        assert "%E2%80%93" in str(request.url)
        entites = couches[int(request.url.path.split("/")[-2])]
        q = request.url.params
        if "returnCountOnly" in q:
            return httpx.Response(200, json={"count": total or len(entites)})
        if "objectIds" in q:  # contour perdu, redemandé : toujours absent ici
            return httpx.Response(200, json={"features": []})
        debut = int(q["resultOffset"])
        # Le service peut rendre moins que demandé quand les contours sont lourds.
        return httpx.Response(200, json={"features": entites[debut : debut + 2]})

    return httpx.Client(transport=httpx.MockTransport(repondre))


def test_lit_les_deux_couches_page_par_page():
    feux = fd.telecharger(client({0: [entite(1, "NT")], 3: [entite(i) for i in range(5)]}))
    assert [(f["couche"], f["objectid"]) for f in feux] == [(0, 1)] + [(3, i) for i in range(5)]
    assert (feux[0]["etat"], feux[1]["etat"]) == ("NT", "NSW")
    assert feux[1]["date_depart"] == date(2021, 1, 2)
    assert feux[1]["fire_id"] is None
    assert [feux[1][c] for c in ("ouest", "sud", "est", "nord")] == [150, -34, 151, -33]


def test_contour_perdu_par_la_simplification_est_redemande():
    def repondre(request):
        q = request.url.params
        couche = int(request.url.path.split("/")[-2])
        if "returnCountOnly" in q:
            return httpx.Response(200, json={"count": 0 if couche == 0 else 2})
        if "objectIds" in q:
            assert q["objectIds"] == "2" and "maxAllowableOffset" not in q
            return httpx.Response(200, json={"features": [entite(2)]})
        return httpx.Response(200, json={"features": [entite(1), {**entite(2), "geometry": None}]})

    feux = fd.telecharger(httpx.Client(transport=httpx.MockTransport(repondre)))
    assert [f["ouest"] for f in feux] == [150, 150]


def test_total_incoherent_refuse():
    with pytest.raises(fd.FeuxDeclaresError, match="annoncés"):
        fd.telecharger(client({0: [entite(1, "NT")], 3: []}, total=2))


def test_erreur_arcgis_en_statut_200_puis_reprise():
    reponses = [{"error": {"code": 500}}, {"count": 0}, {"count": 0}]
    http = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reponses.pop(0)))
    )
    pauses = []
    assert fd.telecharger(http, sleep=pauses.append) == []
    assert len(pauses) == 1
    http = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"error": "refus"}))
    )
    with pytest.raises(fd.FeuxDeclaresError, match="refus"):
        fd.telecharger(http, sleep=lambda _: None)


def test_etat_inconnu_refuse():
    with pytest.raises(fd.FeuxDeclaresError, match="État inconnu"):
        fd.normaliser_etat("Fidji")


def test_charge_garde_l_ancienne_table_en_cas_d_echec(settings, monkeypatch):
    monkeypatch.setattr(fd, "MIN_FEUX", 2)
    http = client({0: [entite(1, "NT")], 3: [entite(1), {**entite(2), "geometry": None}]})
    assert fd.run(settings, http=http) == 3
    assert fd.run(settings, http=client({0: [], 3: []})) == 3  # déjà chargé : aucun appel utile
    with pytest.raises(fd.FeuxDeclaresError, match="Seulement"):
        fd.run(settings, force=True, http=client({0: [], 3: []}))
    con = storage.connect(settings.duckdb_path)
    lignes = con.execute(
        "select couche, objectid, date_depart, surface_ha, geometrie_geojson is null "
        "from raw.feux_declares_au order by all"
    ).fetchall()
    con.close()
    jour = date(2021, 1, 2)
    assert lignes == [
        (0, 1, jour, 12.5, False),
        (3, 1, jour, 12.5, False),
        (3, 2, jour, 12.5, True),
    ]
