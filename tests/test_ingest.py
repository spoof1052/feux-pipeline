from dataclasses import replace
from datetime import date
from itertools import pairwise

import duckdb
import pytest

from feux_pipeline import ingest
from feux_pipeline.firms_client import FirmsRetryableError
from feux_pipeline.ingest import Window, plan_windows

from .conftest import FakeClient, modis_csv, viirs_csv

TODAY = date(2026, 7, 10)


# --- planification des fenêtres -------------------------------------------------------


def test_first_run_backfills():
    w = plan_windows(None, TODAY, backfill_days=5, chunk_days=2, overlap_days=1)
    assert w == [Window(date(2026, 7, 6), 2), Window(date(2026, 7, 8), 2), Window(TODAY, 1)]


def test_incremental_refetches_last_day_only():
    w = plan_windows(TODAY, TODAY, backfill_days=5, chunk_days=5, overlap_days=1)
    assert w == [Window(TODAY, 1)]


def test_incremental_after_gap():
    w = plan_windows(date(2026, 7, 7), TODAY, backfill_days=5, chunk_days=10, overlap_days=1)
    assert w == [Window(date(2026, 7, 7), 4)]


def test_no_overlap():
    assert plan_windows(TODAY, TODAY, backfill_days=5, chunk_days=5, overlap_days=0) == []


@pytest.mark.parametrize("chunk", range(1, 11))
def test_windows_cover_period_without_gaps(chunk):
    w = plan_windows(None, TODAY, backfill_days=37, chunk_days=chunk, overlap_days=1)
    assert all(1 <= x.days <= chunk for x in w)
    assert w[0].start == date(2026, 6, 4) and w[-1].end == TODAY
    assert all(a.end.toordinal() + 1 == b.start.toordinal() for a, b in pairwise(w))


# --- exécution de bout en bout ---------------------------------------------------------


def q(settings, sql):
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_first_run_loads_and_records(settings):
    client = FakeClient(
        {
            ("VIIRS_NOAA20_NRT", date(2026, 7, 7)): viirs_csv(
                ("43.1", "5.9", "2026-07-07", "1250"), ("43.2", "6.0", "2026-07-08", "0130")
            ),
            ("VIIRS_NOAA20_NRT", date(2026, 7, 9)): viirs_csv(
                ("44.0", "4.1", "2026-07-10", "1300")
            ),
        }
    )
    report = ingest.run(settings, client=client, today=TODAY, pause_s=0)

    assert report.status == "success"
    assert [c[1:] for c in client.calls] == [(date(2026, 7, 7), 2), (date(2026, 7, 9), 2)]
    assert q(settings, "select count(*) from raw.firms_detections") == [(3,)]
    assert q(settings, "select last_end_date from meta.ingestion_state") == [(TODAY,)]
    runs = q(
        settings, "select status, windows_ok, rows_fetched, rows_inserted from meta.ingestion_runs"
    )
    assert runs == [("success", 2, 3, 3)]
    assert (settings.landing_dir / "firms/VIIRS_NOAA20_NRT/2026-07-07_2d.csv").exists()


def test_rerun_is_idempotent_and_incremental(settings):
    rows = viirs_csv(("44.0", "4.1", "2026-07-10", "1300"))
    client = FakeClient(
        {("VIIRS_NOAA20_NRT", TODAY): rows, ("VIIRS_NOAA20_NRT", date(2026, 7, 9)): rows}
    )
    ingest.run(settings, client=client, today=TODAY, pause_s=0)
    client.calls.clear()

    # Le lendemain : on ne redemande que le dernier jour chargé et le nouveau jour.
    report = ingest.run(settings, client=client, today=date(2026, 7, 11), pause_s=0)
    assert [c[1:] for c in client.calls] == [(TODAY, 2)]
    assert report.rows_fetched == 1 and report.rows_inserted == 0  # doublon ignoré
    assert q(settings, "select count(*) from raw.firms_detections") == [(1,)]


def test_failure_stops_source_and_resumes_next_run(settings):
    ok = viirs_csv(("43.1", "5.9", "2026-07-07", "1250"))
    client = FakeClient(
        {
            ("VIIRS_NOAA20_NRT", date(2026, 7, 7)): ok,
            ("VIIRS_NOAA20_NRT", date(2026, 7, 9)): FirmsRetryableError("HTTP 503"),
        }
    )
    report = ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert report.status == "partial"
    assert q(settings, "select last_end_date from meta.ingestion_state") == [(date(2026, 7, 8),)]
    assert q(
        settings,
        "select status, error is not null from meta.ingestion_windows order by window_start",
    ) == [("success", False), ("failed", True)]

    # Reprise : l'API répond de nouveau, on repart du dernier jour validé.
    client.responses[("VIIRS_NOAA20_NRT", date(2026, 7, 9))] = viirs_csv(
        ("44.0", "4.1", "2026-07-10", "1300")
    )
    client.calls.clear()
    report = ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert report.status == "success"
    assert [c[1:] for c in client.calls] == [(date(2026, 7, 8), 2), (TODAY, 1)]
    assert q(settings, "select last_end_date from meta.ingestion_state") == [(TODAY,)]


def test_un_trou_laisse_par_le_rattrapage_est_redemande(settings):
    """Une fenêtre ancienne a échoué, les suivantes ont réussi : l'état est déjà passé devant."""
    ancien = date(2026, 5, 1)
    ingest.run(settings, client=FakeClient({}), today=TODAY, pause_s=0)
    con = duckdb.connect(str(settings.duckdb_path))
    con.execute(
        "insert into meta.ingestion_windows values "
        "('histo', 'VIIRS_NOAA20_SP', date '2026-05-01', date '2026-05-02', 'failed', 0, 0, 0, 'x')"
    )
    con.close()
    panne = FakeClient({("VIIRS_NOAA20_SP", ancien): FirmsRetryableError("HTTP 503")})
    # Un nouvel échec du rattrapage ne bloque pas les données du jour, et il est limité.
    for _ in range(ingest.ESSAIS_MAX + 2):
        assert ingest.run(settings, client=panne, today=TODAY, pause_s=0).status == "success"
    assert [c[0] for c in panne.calls].count("VIIRS_NOAA20_SP") == ingest.ESSAIS_MAX - 1

    con = duckdb.connect(str(settings.duckdb_path))
    con.execute("delete from meta.ingestion_windows where status = 'failed' and run_id <> 'histo'")
    con.close()
    client = FakeClient(
        {("VIIRS_NOAA20_SP", ancien): viirs_csv(("43.1", "5.9", "2026-05-01", "1250"))}
    )
    ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert ("VIIRS_NOAA20_SP", ancien, 2) in client.calls
    client.calls.clear()
    ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert [c[0] for c in client.calls] == ["VIIRS_NOAA20_NRT"]  # le trou est comblé
    # Une archive rechargée ne doit pas passer pour un capteur quotidien (« capteur muet »).
    reprises = q(settings, "select distinct run_id from meta.ingestion_windows "
        "where source = 'VIIRS_NOAA20_SP' and run_id <> 'histo'")  # fmt: skip
    assert reprises and all("-historique-" in r for (r,) in reprises)


def test_modis_and_viirs_share_raw_table(settings):
    settings = replace(settings, sources=("VIIRS_NOAA20_NRT", "MODIS_NRT"), backfill_days=1)
    client = FakeClient(
        {
            ("VIIRS_NOAA20_NRT", TODAY): viirs_csv(("43.1", "5.9", "2026-07-10", "1250")),
            ("MODIS_NRT", TODAY): modis_csv(("43.1", "5.9", "2026-07-10", "1250")),
        }
    )
    assert ingest.run(settings, client=client, today=TODAY, pause_s=0).status == "success"
    rows = q(
        settings, "select source, brightness, bright_ti4 from raw.firms_detections order by source"
    )
    assert rows == [("MODIS_NRT", "320.4", None), ("VIIRS_NOAA20_NRT", None, "330.1")]


def test_main_without_key_returns_2(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FIRMS_MAP_KEY", "")  # vide : un .env local ne la remplace pas
    assert ingest.main([]) == 2
    assert "FIRMS_MAP_KEY" in capsys.readouterr().err


def test_warns_when_source_returns_nothing(settings, caplog):
    client = FakeClient({})  # en-tête seul pour toutes les fenêtres
    with caplog.at_level("WARNING"):
        report = ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert report.status == "success"
    assert "aucune détection" in caplog.text


def test_snpp_not_in_default_sources(monkeypatch, tmp_path):
    from feux_pipeline.config import load_settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FIRMS_MAP_KEY", "abc")
    monkeypatch.delenv("FIRMS_SOURCES", raising=False)
    assert "VIIRS_SNPP_NRT" not in load_settings().sources


def test_erreur_enregistree_sans_la_cle(settings):
    # meta.ingestion_windows est sauvegardée dans la release publique : la clé (TESTKEY) que
    # contiendrait un message d'erreur, par exemple une URL, doit y être masquée.
    client = FakeClient(
        {("VIIRS_NOAA20_NRT", date(2026, 7, 7)): FirmsRetryableError("GET /csv/TESTKEY/x : 503")}
    )
    report = ingest.run(settings, client=client, today=TODAY, pause_s=0)
    assert report.errors and all("TESTKEY" not in e for e in report.errors)
    [(erreur,)] = q(settings, "select error from meta.ingestion_windows where status = 'failed'")
    assert "/csv/***/x" in erreur and "TESTKEY" not in erreur
