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
