from __future__ import annotations

from datetime import date, datetime, timedelta

import httpx
import numpy as np
import pytest
import respx

from feux_pipeline import prediction, risque_jour, storage
from tests.test_prediction import creer_faits, preparer

AUJOURD_HUI = date(2021, 3, 1)


def test_niveaux():
    assert risque_jour.niveau(0.3) == "Très élevé"
    assert risque_jour.niveau(0.02) == "Très élevé"
    assert risque_jour.niveau(0.006) == "Élevé"
    assert risque_jour.niveau(0.001) == "Modéré"
    # Le plus risqué d'un jour calme reste faible : pas de classement.
    assert risque_jour.niveau(0.0007) == "Faible"


def test_rangs_centiles():
    historique = np.array([0.1, 0.2, 0.3, 0.4])
    rangs = risque_jour.rangs_centiles(historique, np.array([0.05, 0.2, 0.35, 0.9]))
    assert rangs.tolist() == [0.0, 0.5, 0.75, 1.0]


def preparer_base(settings) -> None:
    """Le jeu de test_prediction, avec une vraie météo (sèche) jusqu'au 27 février 2021."""
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.execute("delete from raw.meteo_jour where jour > date '2021-02-27'")
    con.execute(
        "update raw.meteo_jour set temperature_max_c = 20, precipitation_mm = "
        "case when jour = date '2021-02-10' then 5 else 0 end, vent_max_kmh = 30, "
        "humidite_min_pct = 40, evapotranspiration_mm = 2, deficit_vapeur_max_kpa = 1"
    )
    con.execute(
        "create table metier.fct_mailles_jours as select * from (values "
        "('13', date '2021-02-25'), ('13', date '2021-02-26'), ('13', date '2021-03-01'), "
        "('33', date '2021-02-20')) as t(code_departement, date_acquisition)"
    )
    con.close()
    prediction.run(settings, now=datetime(2021, 2, 1))


def prevision(request: httpx.Request) -> httpx.Response:
    q = request.url.params
    debut, fin = date.fromisoformat(q["start_date"]), date.fromisoformat(q["end_date"])
    jours = [str(debut + timedelta(k)) for k in range((fin - debut).days + 1)]
    valeurs = {"precipitation_sum": 0.0, "et0_fao_evapotranspiration": 3.0}
    return httpx.Response(
        200,
        json={
            "daily": {
                "time": jours,
                **{v: [valeurs.get(v, 25.0)] * len(jours) for v in risque_jour.VARIABLES},
            }
        },
    )


@respx.mock
def test_risque_du_jour_complete_la_meteo_par_les_previsions(settings):
    preparer_base(settings)
    route = respx.get(risque_jour.URL_PREVISION).mock(side_effect=prevision)

    resultat = risque_jour.run(settings, aujourd_hui=AUJOURD_HUI)

    assert resultat["departements"] == 2
    assert resultat["jours_prevus"] == 4  # 28 février et 1er mars, deux départements
    assert route.call_count == 2
    assert {c.request.url.params["start_date"] for c in route.calls} == {"2021-02-28"}
    con = storage.connect(settings.duckdb_path)
    lignes = con.execute(
        "select code_departement, jour, probabilite, rang_centile, niveau, jours_sans_pluie, "
        "pluie_30j_mm, meteo_prevue from prediction.risque_jour order by code_departement"
    ).fetchall()
    # Les prévisions ne vont jamais dans la météo d'apprentissage.
    assert storage.scalaire(con, "select max(jour) from raw.meteo_jour") == date(2021, 2, 27)
    con.close()
    assert [ligne[0] for ligne in lignes] == ["13", "33"]
    for _, jour, p, rang, niveau, sans_pluie, pluie_30j, prevue in lignes:
        assert jour == AUJOURD_HUI and 0 <= p <= 1 and 0 <= rang <= 1
        assert niveau == risque_jour.niveau(p)
        assert sans_pluie == 19 and pluie_30j == 5.0 and prevue

    # Relancé le même jour : la ligne est remplacée, pas dupliquée.
    risque_jour.run(settings, aujourd_hui=AUJOURD_HUI)
    con = storage.connect(settings.duckdb_path)
    assert storage.scalaire(con, "select count(*) from prediction.risque_jour") == 2
    con.close()


def test_features_identiques_a_l_apprentissage(settings):
    """Sans prévision, un jour passé donne exactement les features du jeu d'apprentissage."""
    preparer_base(settings)
    con = storage.connect(settings.duckdb_path)
    con.execute("drop table metier.fct_meteo_departement_jour")
    creer_faits_meteo_reelle(con)
    risque_jour.charger_prevision(con, None, [])  # type: ignore[arg-type]
    jour = date(2020, 8, 15)
    codes, prevue, x, _ = risque_jour.features_du_jour(con, jour)
    jeu = prediction.charger_features(con)
    con.close()
    sel = jeu.jours == np.datetime64(jour)
    assert codes == list(jeu.departements[sel]) and not prevue.any()
    np.testing.assert_allclose(x, jeu.x[sel], atol=0.051)


def creer_faits_meteo_reelle(con) -> None:
    """fct_meteo_departement_jour recalculée depuis raw.meteo_jour comme dans dbt."""
    con.execute(
        """
        create table metier.fct_meteo_departement_jour as
        select
            code_departement, jour, month(jour) as mois,
            temperature_max_c, precipitation_mm, vent_max_kmh, humidite_min_pct,
            evapotranspiration_mm, deficit_vapeur_max_kpa,
            round(sum(precipitation_mm) over w7, 1) as pluie_7j_mm,
            round(sum(precipitation_mm) over w30, 1) as pluie_30j_mm,
            round(sum(evapotranspiration_mm) over w30, 1) as evapotranspiration_30j_mm,
            round(sum(precipitation_mm) over w30 - sum(evapotranspiration_mm) over w30, 1)
                as bilan_hydrique_30j_mm,
            jour - max(case when precipitation_mm >= 1 then jour end) over (
                partition by code_departement order by jour
                range between unbounded preceding and current row) as jours_sans_pluie,
            coalesce(f.n, 0) as nb_mailles_jours,
            (dayofyear(jour) = 200)::int as nb_departs_grands_feux,
            dayofyear(jour) = 200 as est_depart_grand_feu
        from raw.meteo_jour
        left join (
            select code_departement, date_acquisition as jour, count(*) as n
            from metier.fct_mailles_jours group by all
        ) as f using (code_departement, jour)
        window
            w7 as (partition by code_departement order by jour
                   range between interval 6 day preceding and current row),
            w30 as (partition by code_departement order by jour
                    range between interval 29 day preceding and current row)
        """
    )


@respx.mock
def test_sans_modele(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.close()
    with pytest.raises(prediction.PredictionError):
        risque_jour.run(settings, aujourd_hui=date.today())
