from __future__ import annotations

import json
from datetime import datetime

import duckdb
import numpy as np
import pytest

from feux_pipeline import prediction, storage


def carre(lon0: float, lat0: float, cote: float = 0.5) -> str:
    anneau = [
        [lon0, lat0],
        [lon0 + cote, lat0],
        [lon0 + cote, lat0 + cote],
        [lon0, lat0 + cote],
        [lon0, lat0],
    ]
    return json.dumps({"type": "Polygon", "coordinates": [anneau]})


def preparer(con: duckdb.DuckDBPyConnection) -> None:
    con.executemany(
        "insert into raw.ref_departements (code, nom, geometrie_geojson) values (?, ?, ?)",
        [
            ("13", "Bouches-du-Rhône", carre(5.0, 43.0)),
            ("33", "Gironde", carre(-1.0, 44.5)),
            ("971", "Guadeloupe", carre(-61.5, 16.0)),
        ],
    )
    con.executemany(
        "insert into raw.clc_mailles (maille_id, part_foret, part_lande, part_agricole, "
        "part_artificiel, part_autre) values (?, ?, ?, ?, ?, ?)",
        [
            ("4320_510", 0.6, 0.2, 0.1, 0.1, 0.0),
            ("4321_511", 0.4, 0.0, 0.5, 0.1, 0.0),
            ("4470_-80", 0.2, 0.0, 0.7, 0.1, 0.0),
            ("4700_200", 1.0, 0.0, 0.0, 0.0, 0.0),  # hors des deux départements
        ],
    )


def test_occupation_departements(tmp_path):
    con = storage.connect(tmp_path / "t.duckdb")
    preparer(con)
    occ = {
        code: (round(v, 3), round(a, 3)) for code, v, a in prediction.occupation_departements(con)
    }
    assert occ == {"13": (0.6, 0.3), "33": (0.2, 0.7)}


def test_rappel_au_sommet():
    y = np.array([1, 0, 0, 1, 0, 0, 0, 0, 0, 0])
    score = np.array([0.9, 0.8, 0.1, 0.2, 0, 0, 0, 0, 0, 0])
    assert prediction.rappel_au_sommet(y, score, part=0.2) == 0.5
    assert np.isnan(prediction.rappel_au_sommet(np.zeros(4), np.ones(4)))


def test_reference_climatologique_lissee():
    dep = np.array(["13"] * 4 + ["33"] * 4)
    mois = np.array([7] * 8)
    y = np.array([1, 1, 0, 0, 0, 0, 0, 0])
    ref = prediction.reference_climatologique(
        dep, mois, y, np.array(["13", "33", "2A"]), np.array([7, 7, 7])
    )
    national = 2 / 8
    k = prediction.LISSAGE_JOURS
    assert ref[0] == pytest.approx((2 + k * national) / (4 + k))
    assert ref[1] == pytest.approx((0 + k * national) / (4 + k))
    assert ref[2] == pytest.approx(national)  # département inconnu : taux national
    assert ref[0] > ref[2] > ref[1]


def creer_faits(con: duckdb.DuckDBPyConnection) -> None:
    """Deux départements de 2001 à 2020 : un grand feu démarre après plus de 56 jours secs
    en été, jamais sinon. Plus la météo brute, qui sert à compter les départements complets."""
    con.execute("create schema if not exists metier")
    con.execute(
        """
        create table metier.fct_meteo_departement_jour as
        with jours as (
            select d.code as code_departement, j::date as jour,
                   abs(hash(d.code, j)) % 60 as jours_sans_pluie
            from generate_series(date '2001-01-01', date '2020-12-31', interval 1 day) t(j)
            cross join (values ('13'), ('33')) d(code)
        )
        select
            code_departement, jour, month(jour) as mois,
            25.0 as temperature_max_c, 0.0 as precipitation_mm, 20.0 as vent_max_kmh,
            40.0 as humidite_min_pct, 4.0 as evapotranspiration_mm,
            2.0 as deficit_vapeur_max_kpa, 1.0 as pluie_7j_mm, 10.0 as pluie_30j_mm,
            100.0 as evapotranspiration_30j_mm, -90.0 as bilan_hydrique_30j_mm,
            jours_sans_pluie,
            0 as nb_mailles_jours,
            (jours_sans_pluie >= 57 and month(jour) between 6 and 9)::int
                as nb_departs_grands_feux,
            nb_departs_grands_feux > 0 as est_depart_grand_feu
        from jours
        """
    )
    con.execute(
        """
        insert into raw.meteo_jour (code_departement, jour, latitude, longitude)
        select d.code, j::date, 0, 0
        from generate_series(date '2000-11-01', current_date, interval 1 day) t(j)
        cross join (values ('13'), ('33')) d(code)
        """
    )
    # Département en cours de rattrapage : pas complet.
    con.execute(
        "insert into raw.meteo_jour (code_departement, jour, latitude, longitude) "
        "values ('83', date '2000-11-01', 0, 0)"
    )


def test_entrainement_puis_rien_a_faire(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.close()
    maintenant = datetime(2021, 3, 1)

    resultat = prediction.run(settings, now=maintenant)
    assert resultat["entraine"] is True
    assert resultat["nb_departements_complets"] == 2
    assert resultat["nb_departements"] == 2
    assert resultat["derniere_annee"] == 2020
    assert resultat["annees_test"] == [2016, 2017, 2018, 2019, 2020]
    # La règle est apprise : le modèle bat nettement la référence mois x département.
    assert resultat["modele"]["precision_moyenne"] > 0.9
    assert resultat["reference_mois_departement"]["precision_moyenne"] < 0.2

    # Couverture inchangée : pas de nouvel entraînement.
    assert prediction.run(settings, now=maintenant)["entraine"] is False

    con = storage.connect(settings.duckdb_path)
    assert storage.scalaire(con, "select count(*) from meta.modele_risque") == 1
    modele, _ = prediction.charger_modele(con)
    con.close()
    assert modele.n_features_in_ == len(prediction.FEATURES)

    # --force réentraîne quand même.
    assert prediction.run(settings, force=True, now=maintenant)["entraine"] is True


def test_dates_fixes():
    assert prediction.derniere_date_fixe(datetime(2025, 10, 31)) == datetime(2024, 11, 1)
    assert prediction.derniere_date_fixe(datetime(2025, 11, 1)) == datetime(2025, 11, 1)
    assert prediction.coupure_entrainement(datetime(2025, 10, 31)) == datetime(2025, 1, 1)
    assert prediction.coupure_entrainement(datetime(2025, 12, 5)) == datetime(2025, 11, 1)


def test_reentrainement_annuel_apres_la_saison(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.close()

    assert prediction.run(settings, now=datetime(2020, 6, 1))["derniere_annee"] == 2019
    # Saison en cours : pas de réentraînement.
    assert prediction.run(settings, now=datetime(2020, 10, 31))["entraine"] is False
    # 1er novembre passé : réentraîné avec janvier-octobre 2020.
    resultat = prediction.run(settings, now=datetime(2020, 11, 2))
    assert resultat["entraine"] is True
    assert resultat["derniere_annee"] == 2020
    assert resultat["nb_lignes"] == 2 * (6939 + 305)  # 2001-2019 + 2020 jusqu'au 31 octobre
    assert prediction.run(settings, now=datetime(2021, 10, 31))["entraine"] is False
    assert prediction.run(settings, now=datetime(2021, 11, 1))["entraine"] is True


def test_reentrainement_quand_la_cible_change(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.close()
    maintenant = datetime(2021, 3, 1)
    nb = prediction.run(settings, now=maintenant)["nb_departs"]
    assert prediction.run(settings, now=maintenant)["entraine"] is False

    # Nouvelle règle dans dbt : une partie des départs n'en sont plus.
    con = storage.connect(settings.duckdb_path)
    con.execute(
        "update metier.fct_meteo_departement_jour set est_depart_grand_feu = false, "
        "nb_departs_grands_feux = 0 where code_departement = '33' and year(jour) = 2005"
    )
    con.close()
    lendemain = datetime(2021, 3, 2)
    resultat = prediction.run(settings, now=lendemain)
    assert resultat["entraine"] is True and resultat["nb_departs"] < nb
    assert prediction.run(settings, now=lendemain)["entraine"] is False


def test_modele_sans_mesure_de_fiabilite_est_refait(settings):
    """Un modèle enregistré avant la correction des probabilités n'a pas de quoi l'appliquer."""
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.close()
    maintenant = datetime(2021, 3, 1)
    prediction.run(settings, now=maintenant)
    con = storage.connect(settings.duckdb_path)
    assert prediction.evaluation(con)["annees_test"] == [2016, 2017, 2018, 2019, 2020]
    con.execute("update meta.modele_risque set scores = '{\"calibration\": []}'")
    assert prediction.evaluation(con) is None
    assert prediction.charger_modele(con)[1] == 1.0
    con.close()
    assert prediction.run(settings, now=maintenant)["entraine"] is True


def test_une_annee_sans_depart_compte_dans_la_fiabilite(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    con.execute(
        "update metier.fct_meteo_departement_jour set est_depart_grand_feu = false, "
        "nb_departs_grands_feux = 0 where year(jour) = 2018"
    )
    mesures = prediction.evaluer(prediction.charger_features(con))
    con.close()
    assert 2018 in mesures["annees_test"] and 2018 not in mesures["par_annee"]
    assert sum(c["jours"] for c in mesures["calibration"]) == 2 * (366 * 2 + 365 * 3)


def test_une_annee_n_est_jamais_corrigee_par_elle_meme(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    jeu = prediction.charger_features(con)
    con.close()
    avant = prediction.evaluer(jeu)
    jeu.y[jeu.annees == 2020] = 0
    apres = prediction.evaluer(jeu)
    assert apres["corrections"] == avant["corrections"]
    assert apres["correction"] < avant["correction"]


def test_echeance_ne_voit_pas_les_feux_des_jours_d_ici_la(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    # Un feu la veille de chaque départ, et rien d'autre pour l'annoncer.
    con.execute(
        "update metier.fct_meteo_departement_jour set jours_sans_pluie = 0, "
        "est_depart_grand_feu = hash(code_departement, jour) % 20 = 0, "
        "nb_departs_grands_feux = (hash(code_departement, jour) % 20 = 0)::int, "
        "nb_mailles_jours = 50 * (hash(code_departement, jour + 1) % 20 = 0)::int"
    )
    jeu = prediction.charger_features(con)
    con.close()
    mesures = prediction.evaluer(jeu)
    assert mesures["echeance"]["jours"] == 15
    assert mesures["echeance"]["attendus"] < 0.2 * mesures["departs_test"]
    assert sum(c["attendus"] for c in mesures["calibration"]) > 0.8 * mesures["departs_test"]


def test_correction_annee_lit_celle_du_dernier_modele(settings):
    con = storage.connect(settings.duckdb_path)
    assert prediction.correction_annee(con, 2020) == 1.0  # aucun modèle enregistré
    con.executemany(
        "insert into meta.modele_risque (entraine_le, scores) values (?, ?)",
        [
            (datetime(2021, 1, 1), json.dumps({"corrections": {"2020": 0.9}})),
            (datetime(2022, 1, 1), json.dumps({"corrections": {"2020": 0.6}})),
        ],
    )
    assert prediction.correction_annee(con, 2020) == 0.6
    assert prediction.correction_annee(con, 2015) == 1.0
    con.close()


def test_correction_des_probabilites():
    assert prediction.facteur_correction(40, 80.0) == 0.5
    assert prediction.facteur_correction(prediction.MIN_DEPARTS_CORRECTION - 1, 80.0) == 1.0
    assert prediction.corriger(np.array([0.2, 0.8]), 2.0).tolist() == [0.4, 1.0]


def test_sans_occupation_du_sol(settings):
    con = storage.connect(settings.duckdb_path)
    con.execute(
        "insert into raw.ref_departements (code, nom, geometrie_geojson) values (?, ?, ?)",
        ["13", "Bouches-du-Rhône", carre(5.0, 43.0)],
    )
    creer_faits(con)
    con.close()
    with pytest.raises(prediction.PredictionError, match="Occupation du sol"):
        prediction.run(settings)


def test_bilan_saison(settings):
    con = storage.connect(settings.duckdb_path)
    preparer(con)
    creer_faits(con)
    # Un départ que la règle n'explique pas : jamais vu en janvier, il doit être manqué.
    con.execute(
        "update metier.fct_meteo_departement_jour set est_depart_grand_feu = true, "
        "nb_departs_grands_feux = 1 where code_departement = '33' and jour = date '2020-01-15'"
    )
    jeu = prediction.charger_features(con)
    con.close()

    bilan = prediction.bilan_saison(jeu, 2020)
    assert bilan["entraine_jusqu_au"] == "2019-10-31"
    attendus = int(jeu.y[jeu.annees == 2020].sum())
    assert bilan["departs"] == attendus
    assert sum(m["departs"] for m in bilan["par_mois"]) == attendus
    assert sum(d["departs"] for d in bilan["par_departement"]) == attendus
    assert [m["mois"] for m in bilan["par_mois"]] == list(range(1, 13))
    janvier = bilan["par_mois"][0]
    assert janvier["departs"] == 1 and janvier["departs_en_alerte"] == 0
    pire = bilan["departs_manques"][0]
    assert (pire["departement"], pire["jour"]) == ("33", "2020-01-15")
    # Les départs d'été suivent la règle : quasiment tous en alerte.
    ete = sum(m["departs_en_alerte"] for m in bilan["par_mois"][5:9])
    assert ete >= 0.9 * sum(m["departs"] for m in bilan["par_mois"][5:9])

    with pytest.raises(prediction.PredictionError, match="Aucune donnée"):
        prediction.bilan_saison(jeu, 2021)
