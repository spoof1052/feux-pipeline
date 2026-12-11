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
