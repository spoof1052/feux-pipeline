"""Porte de qualité : ne publie les tables métier que si tous les contrôles bloquants passent.

Pourquoi une étape à part ? Avec `dbt build`, une table est reconstruite *puis* testée.
Si un test échoue, dbt arrête la suite, mais la table fautive est déjà remplacée dans la base.
Le tableau de bord ne lit donc jamais la base de travail : il lit un **export** (Parquet)
qui n'est remplacé que si tout est au vert. En cas d'échec, l'export précédent reste en place.

Séquence :
1. `dbt source freshness` : l'ingestion a-t-elle tourné récemment ?
2. `dbt build` : modèles, tests unitaires et tests de données ;
3. export des tables métier dans un dossier temporaire, puis bascule en une fois.

Les contrôles de sévérité « warn » n'empêchent pas la publication ; ils sont comptés dans
le manifeste publié avec les données.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from feux_pipeline import transform
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.publish")

# Tables lues par le tableau de bord (étape 6).
TABLES = (
    "dim_departements",
    "dim_regions",
    "fct_detections",
    "agg_feux_jour_departement",
    "agg_saison_region_annee",
    "agg_feux_mois_region",
    "fct_mailles_jours",
    "agg_episodes",
)

BLOCKING = frozenset({"error", "fail", "runtime error"})


@dataclass
class StepReport:
    name: str
    success: bool
    statuses: Counter = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)


def summarize(name: str, result) -> StepReport:
    """Résume un dbtRunnerResult : nombre de résultats par statut, noms des échecs."""
    report = StepReport(name, bool(result.success) and result.exception is None)
    for res in getattr(result.result, "results", None) or []:
        status = str(getattr(res.status, "value", res.status)).lower()
        report.statuses[status] += 1
        if status in BLOCKING:
            report.failures.append(res.node.name if res.node else "?")
    if result.exception is not None:
        report.failures.append(f"exception : {result.exception}")
    return report


def export_tables(db_path: Path, target: Path, manifest: dict) -> dict[str, int]:
    """Exporte les tables métier en Parquet, puis remplace l'ancienne publication d'un coup."""
    tmp = target.with_name(f"{target.name}.tmp-{uuid.uuid4().hex[:6]}")
    tmp.mkdir(parents=True)
    rows: dict[str, int] = {}
    try:
        con = duckdb.connect(str(db_path))
        try:
            for table in TABLES:
                path = (tmp / f"{table}.parquet").as_posix()
                con.execute(f"copy (select * from metier.{table}) to '{path}' (format parquet)")
                rows[table] = con.execute(f"select count(*) from metier.{table}").fetchone()[0]
        finally:
            con.close()
        manifest = {**manifest, "lignes": rows}
        (tmp / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        old = target.with_name(f"{target.name}.old")
        if old.exists():
            shutil.rmtree(old)
        if target.exists():
            target.rename(old)
        tmp.rename(target)
        if old.exists():
            shutil.rmtree(old)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return rows


def controler(name: str, args: list[str], invoke: Callable = transform.invoke) -> StepReport:
    """Lance une commande dbt et résume son résultat."""
    log.info("Contrôle %s : dbt %s", name, " ".join(args))
    step = summarize(name, invoke(args))
    log.info("%s : %s", name, dict(step.statuses))
    if not step.success:
        log.error(
            "Publication BLOQUÉE : échec de l'étape %s (%s). La publication précédente "
            "reste en place.",
            name,
            ", ".join(step.failures) or "voir la sortie de dbt",
        )
    return step


def publier(settings: Settings, steps: list[StepReport], started: datetime) -> dict[str, int]:
    """Exporte les tables métier ; à n'appeler que si tous les contrôles ont réussi."""
    manifest = {
        "publie_le": started.isoformat(timespec="seconds"),
        "controles": {s.name: dict(s.statuses) for s in steps},
        "alertes": sum(s.statuses.get("warn", 0) for s in steps),
    }
    rows = export_tables(settings.duckdb_path, settings.publication_dir, manifest)
    log.info("Publication mise à jour dans %s : %s", settings.publication_dir, rows)
    return rows


def run(settings: Settings, *, invoke: Callable = transform.invoke) -> int:
    started = datetime.now(UTC)
    steps: list[StepReport] = []
    for name, args in (("fraicheur", ["source", "freshness"]), ("build", ["build"])):
        step = controler(name, args, invoke)
        steps.append(step)
        if not step.success:
            return 1
    publier(settings, steps, started)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Contrôle la qualité puis publie les tables métier (Parquet)"
    )
    parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    return run(settings)


if __name__ == "__main__":
    raise SystemExit(main())
