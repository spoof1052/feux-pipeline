"""Porte de qualité : ne publie les tables métier que si tous les contrôles bloquants passent.

Pourquoi une étape à part ? Avec `dbt build`, une table est reconstruite *puis* testée.
Si un test échoue, dbt arrête la suite, mais la table fautive est déjà remplacée dans la base.
Le tableau de bord ne lit donc jamais la base de travail : il lit un **export** (Parquet)
qui n'est remplacé que si tout est au vert. En cas d'échec, l'export précédent reste en place.

Séquence :
1. `dbt source freshness` : l'ingestion a-t-elle tourné récemment ?
2. `dbt build` : modèles, tests unitaires et tests de données ;
3. non-régression : les chiffres clés ne doivent pas chuter depuis la dernière publication
   (`non_regression.py`) ;
4. export des tables métier dans un dossier temporaire, puis bascule en une fois.

Les contrôles de sévérité « warn » n'empêchent pas la publication ; ils sont comptés dans
le manifeste publié avec les données.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from feux_pipeline import (
    himawari,
    non_regression,
    observabilite,
    prediction,
    risque_jour,
    storage,
    transform,
)
from feux_pipeline.bdiff import SOURCE_BDIFF
from feux_pipeline.config import ConfigError, Settings, load_settings, pays_courant
from feux_pipeline.tableau.pays import AUSTRALIE
from feux_pipeline.transform import Invocateur

if TYPE_CHECKING:
    from dbt.cli.main import dbtRunnerResult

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
    "fct_incendies_declares",
    "agg_bdiff_detection",
    "dim_communes",
    "fct_meteo_departement_jour",
    "agg_meteo_grands_feux",
)
# Propres à l'Australie, facultatives pour le site (une ancienne publication ne les a pas).
TABLES_AUSTRALIE = (("metier", "fct_feux_declares_au"), ("nettoye", "int_jours_sans_satellite"))
# Tables d'observabilité (étape 7) : santé du pipeline, publiée avec les données.
TABLES_OBSERVABILITE = (
    "obs_executions",
    "obs_capteurs_jour",
    "obs_controles",
)
# Risque du jour (`risque_jour.py`), hors dbt : exporté s'il existe, facultatif pour le site.
TABLES_PREDICTION = ("risque_jour",)
# Himawari-9 (`himawari.py`), Australie seulement : exportées si elles existent. Hors du
# contrôle de non-régression, car les signaux changent librement d'un jour à l'autre.
TABLES_HIMAWARI = (
    ("raw", "himawari_suivi"),
    ("himawari", "himawari_signaux"),
    ("himawari", "himawari_etat"),
)


# En Australie, les détections feraient 1 Go : on publie ce que le site compte, et le détail
# (maille, heure) des derniers jours seulement, que lit la carte.
DETECTIONS_AUSTRALIE = """
select date_acquisition, plateforme, instrument, est_feu_probable, motif_exclusion,
    case when recent then maille_id end as maille_id,
    case when recent then acquis_le_utc end as acquis_le_utc
from (
    select *, date_acquisition > max(date_acquisition) over () - 45 as recent
    from metier.fct_detections
)
order by date_acquisition, plateforme, est_feu_probable, motif_exclusion
"""


def tables_publiees() -> list[tuple[str, str]]:
    """(schéma, table) de toutes les tables exportées."""
    propres = TABLES_AUSTRALIE if pays_courant() == "australie" else ()
    return (
        [*(("metier", t) for t in TABLES), *propres]
        + [("observabilite", t) for t in TABLES_OBSERVABILITE]
        + [("prediction", t) for t in TABLES_PREDICTION]
    )


BLOCKING = frozenset({"error", "fail", "runtime error"})


@dataclass
class StepReport:
    name: str
    success: bool
    statuses: Counter[str] = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)


def summarize(name: str, result: dbtRunnerResult) -> StepReport:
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


def export_tables(db_path: Path, target: Path, manifest: dict[str, Any]) -> dict[str, int]:
    """Exporte les tables métier en Parquet, puis remplace l'ancienne publication d'un coup."""
    tmp = target.with_name(f"{target.name}.tmp-{uuid.uuid4().hex[:6]}")
    tmp.mkdir(parents=True)
    rows: dict[str, int] = {}
    try:
        con = storage.connect(db_path)
        try:
            existantes = set(
                con.execute("select schema_name, table_name from duckdb_tables()").fetchall()
            )
            for schema, table in (*tables_publiees(), *TABLES_HIMAWARI):
                if schema in {"prediction", "raw", "himawari"} and (
                    (schema, table) not in existantes
                ):
                    continue
                path = (tmp / f"{table}.parquet").as_posix()
                requete = (
                    DETECTIONS_AUSTRALIE
                    if table == "fct_detections" and pays_courant() == "australie"
                    else f"select * from {schema}.{table}"
                )
                con.execute(f"copy ({requete}) to '{path}' (format parquet)")
                rows[table] = storage.scalaire(con, f"select count(*) from {schema}.{table}")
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


class PublicationBloqueeError(RuntimeError):
    """Un contrôle bloquant a échoué : la publication précédente reste en place."""


def controler(name: str, args: list[str], invoke: Invocateur | None = None) -> StepReport:
    """Lance une commande dbt (par défaut `transform.invoke`) et résume son résultat."""
    log.info("Contrôle %s : dbt %s", name, " ".join(args))
    step = summarize(name, (invoke or transform.invoke)(args))
    log.info("%s : %s", name, dict(step.statuses))
    if not step.success:
        log.error(
            "Publication BLOQUÉE : échec de l'étape %s (%s). La publication précédente "
            "reste en place.",
            name,
            ", ".join(step.failures) or "voir la sortie de dbt",
        )
    return step


# La porte de qualité tient en deux fonctions, partagées par `feux-publish` (ci-dessous) et
# par l'asset Dagster `publication` : une seule règle, quel que soit le lanceur.


def verifier_fraicheur(
    settings: Settings, run_id: str, invoke: Invocateur | None = None
) -> StepReport:
    """`dbt source freshness`, enregistré comme étape ; lève PublicationBloqueeError si en échec."""
    with observabilite.etape(settings.duckdb_path, run_id, "fraicheur") as suivi:
        fraicheur = controler("fraicheur", ["source", "freshness"], invoke)
        suivi.details = dict(fraicheur.statuses)
        if not fraicheur.success:
            suivi.statut = observabilite.BLOQUE
            raise PublicationBloqueeError("Fraîcheur en échec : publication bloquée.")
    return fraicheur


def publier(
    settings: Settings, steps: list[StepReport], started: datetime, run_id: str | None = None
) -> dict[str, int]:
    """Exporte les tables métier, seulement si toutes les étapes de contrôle ont réussi."""
    echecs = [s.name for s in steps if not s.success]
    if echecs:
        raise PublicationBloqueeError(f"Contrôles en échec : {', '.join(echecs)}.")
    with observabilite.etape(settings.duckdb_path, run_id or "?", "non_regression") as suivi:
        verdict, sortes = non_regression.controler(settings.duckdb_path, tables_publiees())
        suivi.details = verdict.details()
        if verdict.bloque:
            suivi.statut = observabilite.BLOQUE
            raise PublicationBloqueeError(
                "Chiffres clés en baisse : " + " ; ".join(verdict.bloquants)
            )
        if verdict.alertes:
            suivi.statut = observabilite.AVERTISSEMENT
    manifest = {
        "publie_le": started.isoformat(timespec="seconds"),
        "pays": settings.pays,
        **({"source_bdiff": SOURCE_BDIFF} if settings.pays == "france" else {}),
        "run_id": run_id,
        "controles": {s.name: dict(s.statuses) for s in steps},
        "alertes": sum(s.statuses.get("warn", 0) for s in steps) + len(verdict.alertes),
        "chiffres_cles": verdict.valeurs,
    }
    if settings.pays == "australie":
        # Des compléments, jamais des conditions : le site dit ce qui manque, et le rapport le
        # signale. Le modèle lit les tables que dbt vient de construire. S'il n'est pas
        # réentraîné (météo incomplète, référence non battue), l'ancien continue de servir.
        complements: dict[str, Callable[[], Any]] = {
            "suivi_himawari": lambda: himawari.calculer(settings, grand=AUSTRALIE.grand()),
            "modele_risque": lambda: prediction.run(settings),
            "risque_jour": lambda: risque_jour.run(settings),
        }
        for nom, calcul in complements.items():
            with observabilite.etape(settings.duckdb_path, run_id or "?", nom) as suivi:
                try:
                    log.info("%s : %s", nom, calcul())
                except Exception as exc:
                    attendu = isinstance(exc, prediction.PredictionError)
                    log.warning("%s : %s", nom, exc, exc_info=not attendu)
                    suivi.statut = observabilite.AVERTISSEMENT
                    suivi.details["erreur"] = str(exc)[:300]
    con = storage.connect(settings.duckdb_path)
    try:
        manifest["modele"] = prediction.evaluation(con)
    finally:
        con.close()
    with observabilite.etape(settings.duckdb_path, run_id or "?", "publication") as suivi:
        rows = export_tables(settings.duckdb_path, settings.publication_dir, manifest)
        suivi.details = {"tables": len(rows), "lignes": sum(rows.values())}
    non_regression.enregistrer(settings.duckdb_path, run_id or "?", verdict, sortes)
    log.info("Publication mise à jour dans %s : %s", settings.publication_dir, rows)
    return rows


def run_results(result: dbtRunnerResult) -> dict[str, Any]:
    """Résultat d'un appel dbt en mémoire, au format du fichier run_results.json."""
    return {
        "results": [
            {
                "unique_id": getattr(r.node, "unique_id", None)
                or f"?.?.{getattr(r.node, 'name', '?')}",
                "status": str(getattr(r.status, "value", r.status)),
                "failures": getattr(r, "failures", None),
                "execution_time": getattr(r, "execution_time", None),
                "message": getattr(r, "message", None),
            }
            for r in getattr(result.result, "results", None) or []
            if getattr(r, "node", None) is not None
        ]
    }


def etapes_facultatives(db: Path, run_id: str, etapes: str) -> None:
    """Enregistre les étapes lancées avant `feux-publish`, dont l'échec ne bloque rien.

    `etapes` : « nom=résultat » séparés par des espaces (résultats de GitHub Actions)."""
    maintenant = datetime.now(UTC).replace(tzinfo=None)
    for nom, _, resultat in (e.partition("=") for e in etapes.split()):
        reussie = resultat == "success"
        observabilite.enregistrer_etape(
            db,
            run_id,
            nom,
            debut=maintenant,
            fin=maintenant,
            statut=observabilite.SUCCES if reussie else observabilite.AVERTISSEMENT,
            details=None if reussie else {"erreur": f"étape en échec ({resultat or 'inconnu'})"},
        )


def run(settings: Settings, *, invoke: Invocateur = transform.invoke) -> int:
    """`feux-publish` : fraîcheur, build, publication, chaque étape enregistrée."""
    started = datetime.now(UTC)
    run_id = "cli-" + started.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    db = settings.duckdb_path
    etapes_facultatives(db, run_id, os.environ.get("FEUX_ETAPES", ""))
    try:
        fraicheur = verifier_fraicheur(settings, run_id, invoke)
    except PublicationBloqueeError:
        return 1
    with observabilite.etape(db, run_id, "build") as suivi:
        result = invoke(["build"])
        build = summarize("build", result)
        log.info("build : %s", dict(build.statuses))
        suivi.details = dict(build.statuses)
        if not build.success:
            suivi.statut = observabilite.BLOQUE
            log.error(
                "Publication BLOQUÉE : échec du build (%s). La publication précédente "
                "reste en place.",
                ", ".join(build.failures) or "voir la sortie de dbt",
            )
    observabilite.enregistrer_resultats_dbt(db, run_id, run_results(result))
    if not build.success:
        return 1
    try:
        publier(settings, [fraicheur, build], started, run_id)
    except PublicationBloqueeError as exc:
        log.error("Publication BLOQUÉE : %s La publication précédente reste en place.", exc)
        return 1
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
    try:
        return run(settings)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
