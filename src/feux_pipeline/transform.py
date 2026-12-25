"""Lance dbt sur le projet `transform/` avec la configuration du fichier .env.

`uv run feux-transform` équivaut à `dbt build` (modèles + tests + seeds) ;
`uv run feux-transform run -s fct_detections` passe les arguments tels quels à dbt.
Sans ce raccourci, il faudrait taper `--project-dir` et `--profiles-dir` à chaque fois,
et dbt ne lirait pas le fichier .env (où se trouve DUCKDB_PATH).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, load_settings

if TYPE_CHECKING:
    from dbt.cli.main import dbtRunnerResult

# Chemin relatif à la racine du dépôt, comme DUCKDB_PATH : on lance tout depuis la racine.
DEFAULT_PROJECT_DIR = "transform"


def dbt_args(argv: list[str], project_dir: Path | None = None) -> list[str]:
    # Chemin absolu : dbt enregistre ce chemin dans son manifeste, et Dagster relance dbt
    # depuis un autre dossier ; un chemin relatif y désignerait des fichiers inexistants.
    project_dir = (
        project_dir or Path(os.environ.get("DBT_PROJECT_DIR", DEFAULT_PROJECT_DIR))
    ).resolve()
    args = list(argv) or ["build"]
    if "--project-dir" not in args:
        args += ["--project-dir", str(project_dir)]
    if "--profiles-dir" not in args:
        args += ["--profiles-dir", str(project_dir)]
    return args


# Lance dbt : `invoke`, ou un faux dans les tests.
Invocateur = Callable[[list[str]], "dbtRunnerResult"]


def invoke(argv: list[str]) -> dbtRunnerResult:
    """Lance une commande dbt dans ce processus et renvoie son résultat (dbtRunnerResult)."""
    load_dotenv(override=False)
    settings = load_settings(require_key=False)
    # La base du pays courant (profiles.yml lit DUCKDB_PATH), après contrôle de sa marque.
    storage.connect(settings.duckdb_path).close()
    os.environ["DUCKDB_PATH"] = str(settings.duckdb_path.resolve())
    # Pas de statistiques d'usage envoyées à dbt Labs.
    os.environ.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
    from dbt.cli.main import dbtRunner  # import tardif : dbt est lourd à charger

    return dbtRunner().invoke(dbt_args(argv))


def main(argv: list[str] | None = None) -> int:
    try:
        result = invoke(sys.argv[1:] if argv is None else argv)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    if result.exception is not None:
        print(f"Erreur dbt : {result.exception}", file=sys.stderr)
        return 2
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
