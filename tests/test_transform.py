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
