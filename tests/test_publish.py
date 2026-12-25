import json
from dataclasses import replace
from types import SimpleNamespace

import duckdb
import pytest

from feux_pipeline import publish


def res(status: str, name: str = "noeud"):
    return SimpleNamespace(status=status, node=SimpleNamespace(name=name))


def dbt_result(success: bool, *statuses: str, exception=None):
    results = [res(s, f"n{i}") for i, s in enumerate(statuses)]
    return SimpleNamespace(
        success=success, exception=exception, result=SimpleNamespace(results=results)
    )


class FakeDbt:
    def __init__(self, **by_command):
        self.by_command = by_command
        self.calls: list[list[str]] = []

    def __call__(self, args):
        self.calls.append(args)
        return self.by_command[args[0]]


@pytest.fixture
def pub_settings(settings, tmp_path):
    con = duckdb.connect(str(settings.duckdb_path))
    con.execute("create schema metier")
    con.execute("create schema observabilite")
    con.execute("create schema prediction")
    for schema, table in publish.tables_publiees():
        con.execute(f"create table {schema}.{table} as select 1 as x union all select 2")
    con.close()
    return replace(settings, publication_dir=tmp_path / "publication")


def test_summarize_counts_statuses_and_failures():
    report = publish.summarize("build", dbt_result(False, "pass", "pass", "warn", "fail"))
    assert report.statuses == {"pass": 2, "warn": 1, "fail": 1}
    assert report.failures == ["n3"] and not report.success


def test_publishes_when_all_green(pub_settings):
    dbt = FakeDbt(
        source=dbt_result(True, "pass"), build=dbt_result(True, "success", "pass", "warn")
    )
    assert publish.run(pub_settings, invoke=dbt) == 0
    assert dbt.calls == [["source", "freshness"], ["build"]]
    out = pub_settings.publication_dir
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [f"{t}.parquet" for _, t in publish.tables_publiees()] + ["manifest.json"]
    )
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["alertes"] == 1
    assert "https://bdiff.agriculture.gouv.fr" in manifest["source_bdiff"]
    assert "Licence Ouverte 2.0" in manifest["source_bdiff"]
    assert "11 décembre 2026" in manifest["source_bdiff"]
    assert manifest["lignes"]["fct_detections"] == 2
    assert manifest["lignes"]["obs_executions"] == 2
    # Observabilité : les trois étapes sont enregistrées, sous l'identifiant du manifeste.
    con = duckdb.connect(str(pub_settings.duckdb_path))
    etapes = con.execute(
        "select etape, statut, fin is not null from meta.pipeline_etapes "
        "where run_id = ? order by debut",
        [manifest["run_id"]],
    ).fetchall()
    con.close()
    assert etapes == [
        ("fraicheur", "succes", True),
        ("build", "succes", True),
        ("non_regression", "succes", True),
        ("publication", "succes", True),
    ]
    assert duckdb.sql(f"select count(*) from '{out / 'fct_detections.parquet'}'").fetchall() == [
        (2,)
    ]


@pytest.mark.parametrize(
    ("freshness", "build", "expected_calls"),
    [
        (dbt_result(False, "error"), dbt_result(True), 1),  # ingestion trop ancienne
        (dbt_result(True, "pass"), dbt_result(False, "pass", "fail"), 2),  # test en échec
        (dbt_result(True, "pass"), dbt_result(False, exception=RuntimeError("x")), 2),
    ],
)
def test_failure_blocks_and_keeps_previous_publication(
    pub_settings, freshness, build, expected_calls
):
    ok = FakeDbt(source=dbt_result(True, "pass"), build=dbt_result(True, "pass"))
    assert publish.run(pub_settings, invoke=ok) == 0
    before = (pub_settings.publication_dir / "manifest.json").read_text(encoding="utf-8")

    dbt = FakeDbt(source=freshness, build=build)
    assert publish.run(pub_settings, invoke=dbt) == 1
    assert len(dbt.calls) == expected_calls
    after = (pub_settings.publication_dir / "manifest.json").read_text(encoding="utf-8")
    assert after == before
    # Le blocage est enregistré : statut « bloque » sur l'étape fautive, pas de publication.
    con = duckdb.connect(str(pub_settings.duckdb_path))
    derniere = con.execute(
        "select etape, statut from meta.pipeline_etapes where run_id = "
        "(select run_id from meta.pipeline_etapes order by debut desc limit 1) order by debut"
    ).fetchall()
    con.close()
    assert derniere[-1][1] == "bloque"
    assert "publication" not in [e for e, _ in derniere]
    assert [p.name for p in pub_settings.publication_dir.parent.iterdir()].count("publication") == 1


def test_failed_export_leaves_no_partial_publication(pub_settings):
    con = duckdb.connect(str(pub_settings.duckdb_path))
    con.execute("drop table metier.agg_saison_region_annee")
    con.close()
    ok = FakeDbt(source=dbt_result(True, "pass"), build=dbt_result(True, "pass"))
    with pytest.raises(duckdb.Error):
        publish.run(pub_settings, invoke=ok)
    assert list(pub_settings.publication_dir.parent.glob("publication*")) == []


def test_main_reports_config_error(monkeypatch):
    monkeypatch.setenv("FIRMS_BBOX", "nimporte")
    assert publish.main([]) == 2


def test_chute_des_chiffres_cles_bloque_la_publication(pub_settings, monkeypatch):
    ok = FakeDbt(source=dbt_result(True, "pass"), build=dbt_result(True, "pass"))
    assert publish.run(pub_settings, invoke=ok) == 0
    before = (pub_settings.publication_dir / "manifest.json").read_text(encoding="utf-8")
    # Une table métier perd la moitié de ses lignes : les tests dbt n'y voient rien.
    con = duckdb.connect(str(pub_settings.duckdb_path))
    con.execute("delete from metier.fct_detections where x = 2")
    con.close()
    assert publish.run(pub_settings, invoke=ok) == 1
    after = (pub_settings.publication_dir / "manifest.json").read_text(encoding="utf-8")
    assert after == before
    con = duckdb.connect(str(pub_settings.duckdb_path))
    statut, details = con.execute(
        "select statut, details from meta.pipeline_etapes where etape = 'non_regression' "
        "order by debut desc limit 1"
    ).fetchone()
    con.close()
    assert statut == "bloque" and "lignes.fct_detections" in details
    # Baisse voulue : acceptée une fois, puis elle devient la nouvelle référence.
    monkeypatch.setenv("FEUX_ACCEPTER_BAISSE", "1")
    assert publish.run(pub_settings, invoke=ok) == 0
    monkeypatch.delenv("FEUX_ACCEPTER_BAISSE")
    assert publish.run(pub_settings, invoke=ok) == 0


def test_les_pannes_facultatives_sont_ecrites_dans_le_rapport(pub_settings, monkeypatch):
    monkeypatch.setenv("FEUX_PAYS", "australie")
    monkeypatch.setenv("FEUX_ETAPES", "himawari=failure meteo=success")
    settings = replace(pub_settings, pays="australie")
    con = duckdb.connect(str(settings.duckdb_path))
    con.execute("create table metier.fct_feux_declares_au as select 1 as x")
    con.execute("create schema nettoye")
    con.execute("create table nettoye.int_jours_sans_satellite as select 1 as x")
    con.execute("create schema meta")
    con.execute("create table meta.pays as select 'australie' as pays")
    con.close()
    monkeypatch.setattr(publish, "DETECTIONS_AUSTRALIE", "select 1 as x")
    monkeypatch.setattr(publish.himawari, "calculer", lambda *a, **k: {})

    def panne(_):
        raise RuntimeError("modèle illisible")

    monkeypatch.setattr(publish.prediction, "run", panne)
    monkeypatch.setattr(publish.risque_jour, "run", lambda _: {})
    dbt = FakeDbt(source=dbt_result(True, "pass"), build=dbt_result(True, "pass"))
    assert publish.run(settings, invoke=dbt) == 0
    con = duckdb.connect(str(settings.duckdb_path))
    statuts = dict(con.execute("select etape, statut from meta.pipeline_etapes").fetchall())
    con.close()
    assert statuts["himawari"] == statuts["modele_risque"] == "avertissement"
    assert statuts["meteo"] == statuts["risque_jour"] == statuts["publication"] == "succes"
    rapport = publish.observabilite.rapport(settings.duckdb_path)
    assert "⚠️ avertissement" in rapport and "modèle illisible" in rapport
