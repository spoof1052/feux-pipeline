import os
from pathlib import Path

from feux_pipeline import transform


def test_default_is_build_on_transform_project(monkeypatch):
    monkeypatch.delenv("DBT_PROJECT_DIR", raising=False)
    absolute = str(Path("transform").resolve())
    assert transform.dbt_args([]) == [
        "build",
        "--project-dir",
        absolute,
        "--profiles-dir",
        absolute,
    ]


def test_user_arguments_are_kept():
    args = transform.dbt_args(["run", "-s", "fct_detections", "--profiles-dir", "x"], Path("p"))
    assert args == [
        "run",
        "-s",
        "fct_detections",
        "--profiles-dir",
        "x",
        "--project-dir",
        str(Path("p").resolve()),
    ]


def test_dbt_vise_la_base_du_pays_courant(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FEUX_PAYS", "australie")
    monkeypatch.setenv("DUCKDB_PATH", "base-francaise.duckdb")
    vus = []
    monkeypatch.setattr(
        "dbt.cli.main.dbtRunner.invoke", lambda *_: vus.append(os.environ["DUCKDB_PATH"])
    )
    transform.invoke(["parse"])
    assert vus == [str((tmp_path / "data/australie/feux.duckdb").resolve())]
