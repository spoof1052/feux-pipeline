"""Le graphe Dagster : bonnes dépendances, bon job, bonne planification."""

from dagster import AssetKey

from feux_pipeline import publish
from feux_pipeline.orchestration import defs, resumer_run_results


def graph():
    return defs.resolve_asset_graph()


def parents(key: list[str] | str) -> set[str]:
    return {k.to_user_string() for k in graph().get(AssetKey(key)).parent_keys}


def test_ingestion_feeds_dbt_sources():
    assert parents(["nettoye", "stg_firms__detections"]) == {"detections_firms"}
    assert parents(["nettoye", "stg_ref__departements"]) == {"referentiel_departements"}
    assert "fenetres_ingestion" in parents(["metier", "agg_saison_region_annee"])
    assert parents(["nettoye", "stg_ref__sites_industriels"]) == {"referentiel_industriels"}


def test_publication_waits_for_all_business_tables():
    assert parents("publication") == {f"{s}/{t}" for s, t in publish.tables_publiees()}
    assert "observabilite/obs_executions" in parents("publication")


def test_dbt_tests_become_asset_checks():
    checks = {c.name for c in graph().asset_check_keys}
    assert "not_null_stg_firms__detections_latitude" in checks
    assert len(checks) > 40


def test_job_and_schedule():
    job = defs.resolve_job_def("pipeline_quotidien")
    assert job.executor_def.name == "in_process"
    schedule = defs.resolve_schedule_def("planification_quotidienne")
    assert schedule.cron_schedule == "0 7 * * *"
    assert schedule.execution_timezone == "Europe/Paris"


def test_resumer_run_results():
    rr = {
        "results": [
            {"status": "pass"},
            {"status": "pass"},
            {"status": "warn"},
            {"status": "success"},
        ]
    }
    assert resumer_run_results(rr) == {"pass": 2, "warn": 1, "success": 1}


def test_manifest_uses_absolute_project_path():
    # Régression du premier lancement sur GitHub Actions : un manifeste généré avec un
    # chemin relatif empêchait dbt, relancé par Dagster depuis transform/, de trouver le seed.
    import json
    from pathlib import Path

    from feux_pipeline.orchestration import dbt_project

    manifest = json.loads(Path(dbt_project.manifest_path).read_text(encoding="utf-8"))
    assert Path(manifest["nodes"]["seed.feux.regions"]["root_path"]).is_absolute()


# --- La porte de qualité telle qu'elle tourne en production (asset Dagster) -------------


def _preparer(tmp_path, monkeypatch, *, fraicheur_ok: bool):
    """Base avec les tables publiées, résumé du build, et un faux dbt pour la fraîcheur."""
    import json
    from types import SimpleNamespace

    import duckdb

    from feux_pipeline import storage, transform

    db = tmp_path / "feux.duckdb"
    storage.connect(db).close()
    con = duckdb.connect(str(db))
    con.execute("create schema metier")
    con.execute("create schema observabilite")
    con.execute("create schema prediction")
    for schema, table in publish.tables_publiees():
        con.execute(f"create table {schema}.{table} as select 1 as x")
    con.close()
    pub = tmp_path / "publication"
    monkeypatch.setenv("DUCKDB_PATH", str(db))
    monkeypatch.setenv("PUBLICATION_DIR", str(pub))
    resume = tmp_path / "qualite" / "dernier_build.json"
    resume.parent.mkdir()
    resume.write_text(json.dumps({"termine_le": "x", "pass": 90, "warn": 2}), encoding="utf-8")

    statut = "pass" if fraicheur_ok else "error"
    resultat = SimpleNamespace(
        success=fraicheur_ok,
        exception=None,
        result=SimpleNamespace(
            results=[SimpleNamespace(status=statut, node=SimpleNamespace(name="firms"))]
        ),
    )
    appels: list[list[str]] = []

    def faux_dbt(args):
        appels.append(args)
        return resultat

    monkeypatch.setattr(transform, "invoke", faux_dbt)
    return db, pub, appels


def _materialiser():
    from dagster import materialize

    from feux_pipeline.orchestration import publication

    return materialize([publication], raise_on_error=False)


def test_publication_dagster_publie_si_tout_est_vert(tmp_path, monkeypatch):
    import json

    _, pub, appels = _preparer(tmp_path, monkeypatch, fraicheur_ok=True)
    resultat = _materialiser()
    assert resultat.success
    assert appels == [["source", "freshness"]]
    manifeste = json.loads((pub / "manifest.json").read_text(encoding="utf-8"))
    assert manifeste["controles"]["build"] == {"pass": 90, "warn": 2}
    assert manifeste["alertes"] == 2
    assert manifeste["run_id"] == resultat.run_id


def test_publication_dagster_bloquee_si_fraicheur_en_echec(tmp_path, monkeypatch):
    import duckdb

    db, pub, _ = _preparer(tmp_path, monkeypatch, fraicheur_ok=False)
    resultat = _materialiser()
    assert not resultat.success
    assert not pub.exists()  # rien n'est publié
    con = duckdb.connect(str(db))
    etapes = con.execute("select etape, statut from meta.pipeline_etapes order by debut").fetchall()
    con.close()
    assert etapes == [("fraicheur", "bloque")]
