import json
from dataclasses import replace
from datetime import date, datetime

import httpx
import pytest
import respx

from feux_pipeline import meteo, reference, storage
from feux_pipeline.meteo import MeteoError, Point, QuotaAtteintError, Requete

from .geo import feature, rectangle

URL = "https://example.test/archive"


def _departements(con):
    reference.load_departements(
        con,
        [
            (
                f["properties"]["code"],
                f["properties"]["nom"],
                f["properties"]["region"],
                json.dumps(f["geometry"]),
            )
            for f in (
                feature("33", "Gironde", "75", rectangle(-1.0, 44.0, 0.0, 45.0)),
                feature("2A", "Corse-du-Sud", "94", rectangle(8.6, 41.4, 9.4, 42.2)),
                feature("971", "Guadeloupe", "01", rectangle(-61.8, 15.9, -61.0, 16.5)),
            )
        ],
        source_url="test",
        now=datetime(2026, 1, 1),
    )


@pytest.fixture
def con(settings):
    c = storage.connect(settings.duckdb_path)
    _departements(c)
    yield c
    c.close()


def reponse(debut: date, fin: date, *, vides: int = 0) -> dict:
    """Une réponse Open-Meteo ; les `vides` derniers jours ne sont pas encore publiés."""
    jours = [date.fromordinal(o) for o in range(debut.toordinal(), fin.toordinal() + 1)]
    n = len(jours)

    def valeurs(v):
        return [v] * (n - vides) + [None] * vides

    return {
        "latitude": 44.5,
        "longitude": -0.5,
        "daily": {
            "time": [j.isoformat() for j in jours],
            "temperature_2m_max": valeurs(25.0),
            "precipitation_sum": valeurs(0.0),
            "wind_speed_10m_max": valeurs(12.0),
            "relative_humidity_2m_min": valeurs(30),
            "et0_fao_evapotranspiration": valeurs(5.0),
            "vapour_pressure_deficit_max": valeurs(2.1),
        },
    }


def test_points_de_metropole_seulement(con):
    assert meteo.points_departements(con) == [
        Point("2A", 41.8, 9.0),
        Point("33", 44.5, -0.5),
    ]


def test_cout_d_une_requete():
    p = Point("33", 44.5, -0.5)
    # Mesuré sur l'API : 408,47 appels pour 26 ans avec six variables.
    assert Requete(p, date(2000, 11, 1), date(2026, 12, 5)).cout == pytest.approx(408.47, abs=0.1)
    # Une requête coûte au moins un appel.
    assert Requete(p, date(2026, 7, 1), date(2026, 7, 3)).cout == 1.0


def test_planification_mises_a_jour_d_abord(con):
    gironde, corse = Point("33", 44.5, -0.5), Point("2A", 41.8, 9.0)
    meteo.charger(
        con,
        meteo.lire_reponse(json.dumps(reponse(date(2026, 12, 1), date(2026, 12, 9))), gironde),
        now=datetime(2026, 12, 10),
    )
    plan = meteo.planifier(con, [corse, gironde], date(2026, 12, 11))
    # La Gironde, déjà à jour : une seule requête, qui redemande les 10 derniers jours chargés.
    assert plan[0] == Requete(gironde, date(2026, 11, 30), date(2026, 12, 11))
    # La Corse, jamais chargée : tout l'historique, par tranches d'un an au plus.
    rattrapage = plan[1:]
    assert rattrapage[0].debut == meteo.DEBUT
    assert rattrapage[-1].fin == date(2026, 12, 11)
    assert all(r.point == corse and r.nb_jours <= meteo.TRANCHE_JOURS for r in rattrapage)
    assert sum(r.nb_jours for r in rattrapage) == (date(2026, 12, 11) - meteo.DEBUT).days + 1


def test_lire_reponse_ignore_les_jours_pas_encore_publies():
    texte = json.dumps(reponse(date(2026, 12, 8), date(2026, 12, 11), vides=2))
    lignes = meteo.lire_reponse(texte, Point("33", 44.5, -0.5))
    assert [ligne[1] for ligne in lignes] == [date(2026, 12, 8), date(2026, 12, 9)]
    assert lignes[0] == ("33", date(2026, 12, 8), 44.5, -0.5, 25.0, 0.0, 12.0, 30, 5.0, 2.1)


def test_lire_reponse_illisible():
    with pytest.raises(MeteoError, match="illisible"):
        meteo.lire_reponse('{"error": true, "reason": "x"}', Point("33", 44.5, -0.5))


def test_une_ligne_rechargee_remplace_l_ancienne(con):
    p = Point("33", 44.5, -0.5)
    meteo.charger(
        con, [("33", date(2026, 12, 9), 44.5, -0.5, 1, 1, 1, 1, 1, 1)], datetime(2026, 12, 10)
    )
    meteo.charger(
        con, [("33", date(2026, 12, 9), 44.5, -0.5, 2, 2, 2, 2, 2, 2)], datetime(2026, 12, 11)
    )
    assert con.execute("select temperature_max_c from raw.meteo_jour").fetchall() == [(2.0,)]
    assert p.code_departement == "33"


@respx.mock
def test_run_respecte_le_budget_puis_reprend(settings, con):
    con.close()
    s = replace(settings, meteo_url=URL)

    def repondre(request):
        q = request.url.params
        corps = reponse(date.fromisoformat(q["start_date"]), date.fromisoformat(q["end_date"]))
        return httpx.Response(200, json=corps, headers={"X-RateLimit-Cost": "15.7"})

    route = respx.get(URL).mock(side_effect=repondre)
    # 16 tranches par département ; un budget de 40 appels n'en permet que 2.
    r1 = meteo.run(s, budget=40, aujourd_hui=date(2016, 12, 12))
    assert (r1["requetes"], r1["appels"], r1["arret"]) == (2, 31.4, "budget")
    assert r1["departements_complets"] == 0
    # Les runs suivants reprennent là où le précédent s'est arrêté, jusqu'au bout.
    for _ in range(20):
        r = meteo.run(s, budget=200, aujourd_hui=date(2016, 12, 12))
        if not r["arret"]:
            break
    assert r["departements_complets"] == 2 and r["appels_restants"] == 0
    # Une fois tout chargé, un run ne demande plus que les derniers jours.
    avant = route.call_count
    r = meteo.run(s, budget=200, aujourd_hui=date(2016, 12, 13))
    assert r["requetes"] == 2 and route.call_count == avant + 2
    c = storage.connect(s.duckdb_path)
    jours = c.execute(
        "select count(*), count(distinct jour), min(jour), max(jour) from raw.meteo_jour "
        "where code_departement = '33'"
    ).fetchall()
    c.close()
    nb = (date(2016, 12, 12) - meteo.DEBUT).days + 1
    assert jours == [(nb, nb, meteo.DEBUT, date(2016, 12, 12))]


@respx.mock
def test_run_s_arrete_au_quota_sans_erreur(settings, con):
    con.close()
    s = replace(settings, meteo_url=URL)
    respx.get(URL).mock(return_value=httpx.Response(429, json={"reason": "Daily limit exceeded"}))
    r = meteo.run(s, aujourd_hui=date(2026, 12, 12))
    assert (r["requetes"], r["arret"]) == (0, "quota")


@respx.mock
def test_run_sans_departements(settings):
    with pytest.raises(MeteoError, match="feux-ref"):
        meteo.run(replace(settings, meteo_url=URL), aujourd_hui=date(2026, 12, 12))


@respx.mock
def test_client_reessaie_apres_une_erreur_serveur():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(502),
            httpx.Response(200, json=reponse(date(2026, 1, 1), date(2026, 1, 2))),
        ]
    )
    client = meteo.ClientMeteo(URL, sleep=lambda _: None)
    texte, cout = client.recuperer(
        Requete(Point("33", 44.5, -0.5), date(2026, 1, 1), date(2026, 1, 2))
    )
    assert route.call_count == 2 and cout == 1.0 and "daily" in texte


@respx.mock
def test_client_requete_refusee():
    respx.get(URL).mock(return_value=httpx.Response(400, json={"reason": "bad"}))
    client = meteo.ClientMeteo(URL, sleep=lambda _: None)
    with pytest.raises(MeteoError, match="refusée"):
        client.recuperer(Requete(Point("33", 44.5, -0.5), date(2026, 1, 1), date(2026, 1, 2)))


MINUTE = {
    "error": True,
    "reason": "Minutely API request limit exceeded. Please try again in one minute.",
}
HEURE = {
    "error": True,
    "reason": "Hourly API request limit exceeded. Please try again in the next hour.",
}
REQ = Requete(Point("33", 44.5, -0.5), date(2026, 1, 1), date(2026, 1, 2))


@respx.mock
def test_client_attend_apres_la_limite_par_minute():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, json=MINUTE),
            httpx.Response(200, json=reponse(date(2026, 1, 1), date(2026, 1, 2))),
        ]
    )
    pauses: list[float] = []
    meteo.ClientMeteo(URL, sleep=pauses.append).recuperer(REQ)
    assert route.call_count == 2 and pauses == [meteo.PAUSE_MINUTE_S]


@respx.mock
def test_client_limite_par_minute_persistante_arrete():
    route = respx.get(URL).mock(return_value=httpx.Response(429, json=MINUTE))
    with pytest.raises(QuotaAtteintError, match="Minutely"):
        meteo.ClientMeteo(URL, sleep=lambda _: None).recuperer(REQ)
    assert route.call_count == 3


@respx.mock
def test_client_limite_horaire_arrete_sans_attendre():
    respx.get(URL).mock(return_value=httpx.Response(429, json=HEURE))
    pauses: list[float] = []
    with pytest.raises(QuotaAtteintError, match="Hourly"):
        meteo.ClientMeteo(URL, sleep=pauses.append).recuperer(REQ)
    assert pauses == []


def test_quota_est_une_erreur_meteo():
    assert issubclass(QuotaAtteintError, MeteoError)


def test_main_en_erreur(monkeypatch, tmp_path):
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "x.duckdb"))

    def echec(settings, budget):
        raise MeteoError("boom")

    monkeypatch.setattr(meteo, "run", echec)
    assert meteo.main([]) == 1


def test_departements_a_rattraper(con):
    gironde, corse = Point("33", 44.5, -0.5), Point("2A", 41.8, 9.0)
    meteo.charger(
        con,
        meteo.lire_reponse(json.dumps(reponse(date(2026, 12, 1), date(2026, 12, 9))), gironde),
        now=datetime(2026, 12, 10),
    )
    assert meteo.departements_a_rattraper(con, [corse, gironde], date(2026, 12, 11)) == ["2A"]
    # Plus d'un an sans données : la Gironde repasse en rattrapage.
    assert meteo.departements_a_rattraper(con, [gironde], date(2027, 12, 11)) == ["33"]


def test_main_reste(monkeypatch, settings, con, capsys):
    monkeypatch.setenv("DUCKDB_PATH", str(settings.duckdb_path))
    con.close()
    assert meteo.main(["--reste"]) == 0
    assert capsys.readouterr().out.strip() == "2"


def test_main_reste_sans_departements(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "x.duckdb"))
    assert meteo.main(["--reste"]) == 1
    assert capsys.readouterr().out == ""
