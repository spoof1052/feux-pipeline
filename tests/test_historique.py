from dataclasses import replace
from datetime import date

import duckdb
import pytest

from feux_pipeline import historique
from feux_pipeline.firms_client import FirmsError, FirmsRetryableError, parse_availability
from feux_pipeline.historique import Quota, Segment, estimer, planifier
from feux_pipeline.ingest import Window

from .conftest import FakeClient, modis_csv, viirs_csv

DISPO = {
    "MODIS_SP": (date(2000, 11, 1), date(2026, 6, 30)),
    "MODIS_NRT": (date(2026, 7, 1), date(2026, 12, 10)),
    "VIIRS_SNPP_SP": (date(2012, 1, 20), date(2024, 1, 31)),
    "VIIRS_SNPP_NRT": (date(2026, 7, 1), date(2026, 11, 2)),
    "VIIRS_NOAA20_SP": (date(2018, 4, 1), date(2026, 5, 31)),
    "VIIRS_NOAA20_NRT": (date(2026, 6, 1), date(2026, 12, 10)),
    "VIIRS_NOAA21_NRT": (date(2024, 1, 17), date(2026, 12, 10)),
}
FIN = date(2026, 12, 10)


def test_lecture_disponibilite():
    texte = (
        "data_id,min_date,max_date\n"
        "MODIS_SP,2000-11-01,2026-06-30\n"
        "VIIRS_NOAA21_NRT,2024-01-17,2026-12-10\n"
        "LANDSAT_NRT,illisible,2026-12-10\n"
    )
    assert parse_availability(texte) == {
        "MODIS_SP": (date(2000, 11, 1), date(2026, 6, 30)),
        "VIIRS_NOAA21_NRT": (date(2024, 1, 17), date(2026, 12, 10)),
    }


@pytest.mark.parametrize(
    ("texte", "erreur"),
    [("Invalid MAP_KEY.", FirmsError), ("<html>maintenance</html>", FirmsRetryableError)],
)
def test_lecture_disponibilite_refusee(texte, erreur):
    with pytest.raises(erreur):
        parse_availability(texte)


def test_le_plus_loin_possible_archive_puis_nrt():
    segments = planifier(DISPO, list(historique.PLATEFORMES), None, FIN)
    assert [(s.source, s.debut, s.fin) for s in segments] == [
        ("MODIS_SP", date(2000, 11, 1), date(2026, 6, 30)),
        ("MODIS_NRT", date(2026, 7, 1), FIN),
        ("VIIRS_SNPP_SP", date(2012, 1, 20), date(2024, 1, 31)),
        # Trou de l'archive S-NPP (février 2024 à juin 2026) : pas de NRT si ancien.
        ("VIIRS_SNPP_NRT", date(2026, 7, 1), date(2026, 11, 2)),
        ("VIIRS_NOAA20_SP", date(2018, 4, 1), date(2026, 5, 31)),
        ("VIIRS_NOAA20_NRT", date(2026, 6, 1), FIN),
        # Pas d'archive SP pour NOAA-21 : tout en NRT.
        ("VIIRS_NOAA21_NRT", date(2024, 1, 17), FIN),
    ]


def test_le_nrt_ne_double_jamais_l_archive():
    # Si le NRT remonte plus loin que la fin de l'archive, on ne le demande qu'après.
    dispo = {
        "MODIS_SP": (date(2020, 1, 1), date(2026, 6, 30)),
        "MODIS_NRT": (date(2026, 1, 1), FIN),
    }
    segments = planifier(dispo, ["MODIS"], date(2025, 1, 1), FIN)
    assert [(s.source, s.debut, s.fin) for s in segments] == [
        ("MODIS_SP", date(2025, 1, 1), date(2026, 6, 30)),
        ("MODIS_NRT", date(2026, 7, 1), FIN),
    ]


def test_periode_demandee_bornee():
    segments = planifier(DISPO, ["VIIRS_NOAA20"], date(2023, 12, 11), date(2024, 12, 31))
    assert [(s.source, s.debut, s.fin) for s in segments] == [
        ("VIIRS_NOAA20_SP", date(2023, 12, 11), date(2024, 12, 31)),
    ]
    assert planifier(DISPO, ["VIIRS_NOAA21"], date(2020, 1, 1), date(2023, 1, 1)) == []


def test_fenetres_de_cinq_jours_sans_trou():
    # L'API refuse plus de 5 jours (« Invalid day range. Expects [1..5]. »).
    s = Segment("MODIS", "MODIS_SP", date(2024, 1, 1), date(2024, 1, 12))
    assert s.fenetres() == [
        Window(date(2024, 1, 1), 5),
        Window(date(2024, 1, 6), 5),
        Window(date(2024, 1, 11), 2),
    ]


def test_estimation():
    segments = planifier(DISPO, list(historique.PLATEFORMES), None, FIN)
    est = estimer(segments)
    assert est.nb_transactions == sum(s.nb_jours for s in segments)
    assert est.nb_requetes == sum(len(s.fenetres()) for s in segments)
    # Plus de transactions que le budget : la durée est au moins dictée par le quota.
    assert est.duree_min_s >= (est.nb_transactions / historique.BUDGET_TRANSACTIONS - 1) * 600


class Horloge:
    def __init__(self):
        self.t = 0.0
        self.pauses: list[float] = []

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.pauses.append(s)
        self.t += s


def test_quota_attend_que_la_fenetre_glisse():
    h = Horloge()
    quota = Quota(25, 600, horloge=h, dormir=h.dormir)
    for _ in range(2):
        quota.consommer(10)
        h.t += 1
    assert h.pauses == []
    quota.consommer(10)  # 30 > 25 : attendre que la première dépense sorte de la fenêtre
    assert h.pauses == [598.0]
    assert quota.attente_totale_s == 598.0
    with pytest.raises(ValueError):
        quota.consommer(26)


class FakeHistorique(FakeClient):
    def __init__(self, responses, dispo):
        super().__init__(responses)
        self.dispo = dispo

    def availability(self):
        self.requests_made += 1
        return self.dispo


def q(settings, sql):
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_rattrapage_charge_reprend_et_continue_apres_un_echec(settings, monkeypatch):
    monkeypatch.setattr(historique.time, "sleep", lambda s: None)
    dispo = {
        "VIIRS_NOAA20_SP": (date(2024, 7, 1), date(2024, 7, 20)),
        "VIIRS_NOAA20_NRT": (date(2024, 7, 21), date(2024, 7, 25)),
        "MODIS_SP": (date(2024, 7, 1), date(2024, 7, 25)),
    }
    reponses = {
        ("VIIRS_NOAA20_SP", date(2024, 7, 1)): viirs_csv(("44.5", "-0.9", "2024-07-02", "1300")),
        ("VIIRS_NOAA20_SP", date(2024, 7, 11)): FirmsRetryableError("HTTP 503"),
        ("VIIRS_NOAA20_NRT", date(2024, 7, 21)): viirs_csv(
            ("43.5", "5.1", "2024-07-22", "0142"), ("43.6", "5.2", "2024-07-22", "0142")
        ),
        ("MODIS_SP", date(2024, 7, 1)): modis_csv(("44.5", "-0.9", "2024-07-02", "1030")),
    }
    client = FakeHistorique(reponses, dispo)
    rapport = historique.run(
        settings,
        depuis=None,
        jusqu_a=date(2024, 7, 25),
        plateformes=["VIIRS_NOAA20", "MODIS"],
        client=client,
        quota=Quota(100),
    )
    assert rapport.status == "partial"
    assert rapport.windows_failed == 1
    assert rapport.rows_inserted == 4
    assert "-historique-" in rapport.run_id
    assert q(
        settings, "select source, count(*) from raw.firms_detections group by 1 order by 1"
    ) == [("MODIS_SP", 1), ("VIIRS_NOAA20_NRT", 2), ("VIIRS_NOAA20_SP", 1)]
    assert q(settings, "select status, windows_failed from meta.ingestion_runs") == [("partial", 1)]

    # Relance : seule la fenêtre en échec est redemandée.
    reponses[("VIIRS_NOAA20_SP", date(2024, 7, 11))] = viirs_csv(
        ("45.0", "1.0", "2024-07-12", "1300")
    )
    client2 = FakeHistorique(reponses, dispo)
    rapport2 = historique.run(
        settings,
        depuis=None,
        jusqu_a=date(2024, 7, 25),
        plateformes=["VIIRS_NOAA20", "MODIS"],
        client=client2,
        quota=Quota(100),
    )
    assert rapport2.status == "success"
    assert client2.calls == [("VIIRS_NOAA20_SP", date(2024, 7, 11), 5)]
    assert q(settings, "select count(*) from raw.firms_detections") == [(5,)]


class ToujoursRefuse(FakeHistorique):
    def fetch_csv(self, source, bbox, start, day_range):
        self.calls.append((source, start, day_range))
        self.requests_made += 1
        raise FirmsError("HTTP 400 : Invalid day range. Expects [1..5].")


def test_refus_systematique_arrete_le_rattrapage(settings, monkeypatch):
    monkeypatch.setattr(historique.time, "sleep", lambda s: None)
    dispo = {"MODIS_SP": (date(2020, 1, 1), date(2024, 12, 31))}
    client = ToujoursRefuse({}, dispo)
    rapport = historique.run(
        settings,
        depuis=None,
        jusqu_a=date(2024, 12, 31),
        plateformes=["MODIS"],
        client=client,
        quota=Quota(100),
    )
    # 366 fenêtres prévues : on s'arrête au 10e refus d'affilée.
    assert len(client.calls) == historique.MAX_ECHECS_CONSECUTIFS
    assert rapport.status == "failed"
    assert "d'affilée" in rapport.errors[-1] and "Expects [1..5]" in rapport.errors[-1]
    assert q(settings, "select status from meta.ingestion_runs") == [("failed",)]


def test_simulation_ne_telecharge_rien(settings, monkeypatch, capsys):
    client = FakeHistorique({}, DISPO)
    monkeypatch.setattr(historique, "load_settings", lambda: settings)
    monkeypatch.setattr(historique, "FirmsClient", lambda key: client)
    assert (
        historique.main(["--simulation", "--depuis", "2023-12-11", "--jusqu-a", "2026-12-10"]) == 0
    )
    sortie = capsys.readouterr().out
    assert "VIIRS_NOAA20_SP" in sortie and "requêtes" in sortie
    assert client.calls == []
    assert not settings.duckdb_path.exists()


def test_australie_noaa20_seul_par_defaut(settings, monkeypatch, capsys):
    monkeypatch.setattr(historique, "load_settings", lambda: replace(settings, pays="australie"))
    monkeypatch.setattr(historique, "FirmsClient", lambda key: FakeHistorique({}, DISPO))
    assert historique.main(["--simulation"]) == 0
    sortie = capsys.readouterr().out
    assert "VIIRS_NOAA20_SP" in sortie
    assert "MODIS" not in sortie and "SNPP" not in sortie


def test_plateforme_inconnue():
    assert historique.main(["--plateformes", "GOES"]) == 2
