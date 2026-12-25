"""Lot 6 : ce que le modèle de risque change en Australie."""

from datetime import date, datetime

import numpy as np
import pytest
import yaml

from feux_pipeline import meteo, prediction, risque_jour, storage
from feux_pipeline.tableau.pays import AUSTRALIE

from .test_dbt_models import ROOT
from .test_prediction import carre


@pytest.fixture
def australie(monkeypatch):
    monkeypatch.setenv("FEUX_PAYS", "australie")


def test_memes_seuils_dans_dbt_et_sur_le_site():
    projet = yaml.safe_load((ROOT / "transform/dbt_project.yml").read_text(encoding="utf-8"))
    v = projet["vars"]
    assert set(v["depart_australie_nord"]) == AUSTRALIE.nord
    assert v["depart_australie_seuil"] == AUSTRALIE.seuil
    assert v["depart_australie_seuil_nord"] == AUSTRALIE.seuil_nord


def test_meteo_de_toutes_les_regions_depuis_2018(settings, australie):
    con = storage.connect(settings.duckdb_path)
    con.execute(
        "insert into raw.ref_departements (code, nom, geometrie_geojson) values "
        "('1040', 'Hunter', ?), ('7010', 'Territoire du Nord', ?)",
        [carre(150, -33), carre(130, -20)],
    )
    points = meteo.points_departements(con)
    assert [p.code_departement for p in points] == ["1040", "7010"]
    assert meteo.planifier(con, points, date(2018, 4, 1))[0].debut == date(2018, 3, 1)
    con.close()
    # Pas de modèle appris sur une partie du pays.
    with pytest.raises(prediction.PredictionError, match="0 régions sur 2"):
        prediction.run(settings, now=datetime(2026, 12, 24))


def test_chaque_zone_doit_battre_la_reference(australie):
    dep = np.array(["7010"] * 4 + ["1040"] * 4)
    y = np.array([1, 0, 0, 0] * 2)
    reference = np.full(8, 0.25)
    bon = np.array([0.9, 0.1, 0.1, 0.1] * 2)
    assert prediction.zones_non_battues(y, bon, reference, dep) == []
    # Mauvais au sud seulement : une bonne moyenne nationale ne suffit pas.
    sud_faux = np.array([0.9, 0.1, 0.1, 0.1, 0.1, 0.9, 0.1, 0.1])
    assert prediction.zones_non_battues(y, sud_faux, reference, dep) == ["sud"]
    # Bon classement, mais probabilités exagérées.
    exagere = np.array([0.9, 0.1, 0.1, 0.1, 0.99, 0.95, 0.95, 0.95])
    assert prediction.zones_non_battues(y, exagere, reference, dep) == ["sud"]


def test_modele_refuse_s_il_ne_bat_pas_la_reference(settings, australie, monkeypatch):
    jeu = prediction.JeuDonnees(*(np.ones(60, dtype=int) for _ in range(7)))
    monkeypatch.setattr(prediction, "charger_features", lambda con: jeu)
    monkeypatch.setattr(prediction, "evaluer", lambda jeu: {"zones_non_battues": ["sud"]})
    con = storage.connect(settings.duckdb_path)
    con.execute(prediction.DDL)
    with pytest.raises(prediction.PredictionError, match="moyenne historique : sud"):
        prediction.entrainer(con, datetime(2026, 12, 24), 57)
    assert storage.scalaire(con, "select count(*) from meta.modele_risque") == 0
    con.close()


def test_niveaux_australiens(australie):
    assert [risque_jour.niveau(p) for p in (0.019, 0.02, 0.1, 0.3)] == [
        "Faible",
        "Modéré",
        "Élevé",
        "Très élevé",
    ]


def test_bilan_par_zone_et_par_niveau(australie):
    y = np.array([1, 0, 0, 1])
    p = np.array([0.5, 0.05, 0.01, 0.01])
    bilan = prediction.bilan_zone(np.array([2024, 2024, 2025, 2025]), y, p, np.full(4, 0.25))
    assert [(c["niveau"], c["jours"], c["observes"]) for c in bilan["calibration"]] == [
        ("Faible", 2, 1), ("Modéré", 1, 0), ("Élevé", 0, 0), ("Très élevé", 1, 1)
    ]  # fmt: skip
    assert bilan["par_annee"][2024] == {"modele": 1.0, "reference": 0.5}
    # Une zone sans départ cette année-là n'a pas de note.
    assert prediction.bilan_zone(np.array([2024]), y[1:2], p[:1], p[:1])["total"] is None
