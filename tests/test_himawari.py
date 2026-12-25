from datetime import date, datetime, timedelta

import duckdb
import httpx
import pytest

from feux_pipeline import himawari, storage


def detection(instant, lat=-30.0, lon=130.0, power=1.0):
    return {
        "id": str(instant),
        "latitude": lat,
        "longitude": lon,
        "datetime": instant,
        "power": power,
    }


def test_xml_et_reponse_tronquee():
    with pytest.raises(himawari.HimawariError, match="XML"):
        himawari.lire_csv("<ExceptionReport/>", date(2026, 1, 1))
    csv = "id,latitude,longitude,datetime\n" + "x,-30,130,2026-01-01 01:00:00\n" * himawari.COUNT
    with pytest.raises(himawari.HimawariError, match="tronquée"):
        himawari.lire_csv(csv, date(2026, 1, 1))


def test_signaux_seuil_noaa_solaire_et_industriel():
    jour = date(2026, 12, 1)
    ds = [detection(datetime(2026, 12, 1, h)) for h in (1, 2, 3)]
    assert himawari.signaux_a_confirmer([ds[0]] * 3) == []  # même instant, trois lignes
    assert himawari.signaux_a_confirmer(ds[:2]) == []
    assert len(himawari.signaux_a_confirmer(ds)) == 1
    assert himawari.signaux_a_confirmer(ds, [detection(ds[0]["datetime"], -30, 130.02)]) == []
    assert himawari.signaux_a_confirmer(ds, sites_industriels=[(-30, 130)]) == []
    _, setting = himawari.lever_coucher(jour, -29.99, 130.01)
    solaire = [detection(setting + timedelta(minutes=m)) for m in (-20, 0, 20)]
    assert himawari.signaux_a_confirmer(solaire) == []
    # Le lever de soleil suivant : même jour UTC que le coucher, un jour local plus tard.
    lever = himawari.lever_coucher(jour + timedelta(1), -29.99, 130.01)[0]
    assert lever.date() == jour
    assert (
        himawari.signaux_a_confirmer([detection(lever + timedelta(minutes=m)) for m in (0, 10, 20)])
        == []
    )


def test_noaa20_hors_delai_ou_trop_loin_ne_confirme_pas():
    ds = [detection(datetime(2026, 12, 2, h)) for h in (1, 2, 3)]
    ancien = detection(datetime(2026, 12, 1, 0, 30))
    loin = detection(ds[0]["datetime"], lon=130.1)
    assert len(himawari.signaux_a_confirmer(ds, [ancien, loin])) == 1


def test_suivi_heures_actives_et_pic():
    jour = datetime(2026, 12, 1)
    ds = [
        detection(jour.replace(hour=1), power=2),
        detection(jour.replace(hour=1, minute=20), power=5),
        detection(jour.replace(hour=3), power=10),
        detection(jour.replace(hour=4), lat=-31, power=99),
    ]
    r = himawari.suivi_horaire(
        ds, [{"id": "f", "positions": [(-30, 130)], "debut": jour.date(), "fin": jour.date()}]
    )
    assert len(r) == 1
    assert (
        r[0]["heures_actives"],
        r[0]["premiere_heure"].hour,
        r[0]["derniere_heure"].hour,
        r[0]["heure_pic"].hour,
    ) == (2, 1, 3, 3)


def test_run_remplace_purge_et_garde_jour_en_echec(settings):
    today = date(2026, 12, 24)
    con = storage.connect(settings.duckdb_path)
    con.execute(himawari.DDL)
    old = today - timedelta(3)
    row = (
        "ancien",
        -30,
        130,
        datetime.combine(old, datetime.min.time()),
        1,
        "",
        "",
        None,
        old,
        datetime.now(),
    )
    con.execute("insert into raw.himawari_detections values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
    stale = (
        "vieux",
        -30,
        130,
        datetime.combine(today - timedelta(10), datetime.min.time()),
        1,
        "",
        "",
        None,
        today - timedelta(10),
        datetime.now(),
    )
    con.execute("insert into raw.himawari_detections values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", stale)
    con.close()

    def handler(request):
        q = request.url.params["cql_filter"]
        if old.isoformat() in q:
            return httpx.Response(200, text="<ExceptionReport/>")
        return httpx.Response(
            200,
            text="id,latitude,longitude,datetime,power,confidence,australian_state,load_dt\n"
            "nouveau,-30,130,2026-12-24 01:00:00,2,high,NSW,\n",
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = himawari.run(settings, http=client, aujourd_hui=today)
    finally:
        client.close()
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    rows = con.execute("select id from raw.himawari_detections order by id").fetchall()
    con.close()
    assert result["erreurs"]
    assert ("ancien",) in rows
    assert ("nouveau",) in rows
    assert ("vieux",) not in rows


def test_un_jour_charge_trop_tot_est_redemande(settings):
    """Trois jours sans exécution : le jour chargé en cours de route n'est pas complet."""
    jour = date(2026, 12, 20)
    con = storage.connect(settings.duckdb_path)
    con.execute(himawari.DDL)
    for d, charge in (
        (jour, datetime(2026, 12, 20, 10)),
        (jour - timedelta(1), datetime(2026, 12, 23)),
    ):
        con.execute(
            "insert into raw.himawari_detections values (?, -30, 130, ?, 1, '', '', null, ?, ?)",
            [str(d), datetime.combine(d, datetime.min.time()), d, charge],
        )
    con.close()
    demandes = []

    def handler(request):
        demandes.append(request.url.params["cql_filter"][13:23])
        return httpx.Response(
            200,
            text="id,latitude,longitude,datetime,power,confidence,australian_state,load_dt\n",
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        himawari.run(settings, http=client, aujourd_hui=date(2026, 12, 24))
    assert jour.isoformat() in demandes
    assert (jour - timedelta(1)).isoformat() not in demandes
