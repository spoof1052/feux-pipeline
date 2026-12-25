"""Orchestration Dagster : tout le pipeline, sous forme d'« assets » reliés entre eux.

Un asset est une donnée produite par le pipeline (une table, un dossier publié). Dagster en
déduit l'ordre d'exécution, affiche le graphe complet, de l'API FIRMS au tableau de bord,
et garde l'historique de chaque matérialisation.

    ingestion FIRMS (détections + historique) ─┐
                                               ├─> modèles dbt ─> publication
    référentiel des départements ──────────────┘

    (un asset par modèle dbt ; chaque test dbt devient un « asset check »)

Le même job sert partout :
- en local, avec l'interface : `uv run dagster dev -m feux_pipeline.orchestration` ;
- en ligne de commande ou sur GitHub Actions :
  `uv run dagster job execute -m feux_pipeline.orchestration -j pipeline_quotidien`.
"""

import json
import os
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dagster import (
    AssetExecutionContext,
    AssetKey,
    AssetSelection,
    AssetSpec,
    DefaultScheduleStatus,
    Definitions,
    Failure,
    MaterializeResult,
    ScheduleDefinition,
    asset,
    define_asset_job,
    in_process_executor,
    multi_asset,
)
from dagster_dbt import DagsterDbtTranslator, DbtCliResource, DbtProject, dbt_assets
from dotenv import load_dotenv

from feux_pipeline import (
    bdiff,
    effis,
    industriels,
    ingest,
    meteo,
    observabilite,
    occupation_sol,
    prediction,
    publish,
    reference,
    risque_jour,
    storage,
    transform,
)
from feux_pipeline.config import load_settings
from feux_pipeline.reference import ReferentielError

load_dotenv(override=False)  # DUCKDB_PATH, FIRMS_MAP_KEY... aussi pour le dbt lancé par Dagster
os.environ.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
# dbt est lancé depuis le dossier transform/ : un chemin relatif y désignerait une autre base.
os.environ["DUCKDB_PATH"] = str(load_settings(require_key=False).duckdb_path.resolve())

DBT_DIR = Path(os.environ.get("DBT_PROJECT_DIR", transform.DEFAULT_PROJECT_DIR)).resolve()
dbt_project = DbtProject(project_dir=DBT_DIR, profiles_dir=DBT_DIR)
dbt_project.prepare_if_dev()  # sous `dagster dev`, régénère le manifeste dbt
if not dbt_project.manifest_path.exists():  # premier lancement en ligne de commande
    transform.invoke(["parse"])


def build_summary_path() -> Path:
    """Résumé du dernier `dbt build`, transmis à la publication (et à l'observabilité)."""
    return (
        load_settings(require_key=False).publication_dir.parent / "qualite" / "dernier_build.json"
    )


def resumer_run_results(run_results: dict[str, Any]) -> dict[str, int]:
    """Nombre de nœuds dbt par statut (success, pass, warn, fail, error, skipped)."""
    return dict(Counter(str(r.get("status")).lower() for r in run_results.get("results", [])))


# --- Ingestion ----------------------------------------------------------------------------


@multi_asset(
    group_name="ingestion",
    specs=[
        AssetSpec(
            "detections_firms",
            description="Détections FIRMS chargées de façon incrémentale (raw.firms_detections).",
        ),
        AssetSpec(
            "historique_ingestion", description="Une ligne par exécution (meta.ingestion_runs)."
        ),
        AssetSpec(
            "fenetres_ingestion",
            description="Une ligne par fenêtre demandée (meta.ingestion_windows).",
        ),
    ],
)
def ingestion_firms(context: AssetExecutionContext) -> Iterator[MaterializeResult[Any]]:
    settings = load_settings()
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "ingestion") as suivi:
        report = ingest.run(settings)
        metadata: dict[str, Any] = {
            "statut": report.status,
            "fenetres_ok": report.windows_ok,
            "fenetres_en_echec": report.windows_failed,
            "lignes_recues": report.rows_fetched,
            "lignes_nouvelles": report.rows_inserted,
        }
        suivi.details = {**metadata, "ingestion_run_id": report.run_id}
        if report.status == "failed":
            # Rien n'a pu être chargé : inutile de transformer et de publier.
            suivi.statut = observabilite.ECHEC
            raise Failure(description=" | ".join(report.errors)[:1000], metadata=metadata)
        if report.status == "partial":
            # Les capteurs qui ont répondu sont chargés ; la fraîcheur et le capteur muet
            # décideront plus loin si la publication reste acceptable.
            suivi.statut = observabilite.AVERTISSEMENT
            context.log.warning("Ingestion partielle : %s", " | ".join(report.errors)[:1000])
    yield MaterializeResult(asset_key="detections_firms", metadata=metadata)
    yield MaterializeResult(asset_key="historique_ingestion")
    yield MaterializeResult(asset_key="fenetres_ingestion")


@asset(
    group_name="ingestion",
    description="Contours des départements (data.gouv.fr), dans raw.ref_departements.",
)
def referentiel_departements(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "departements") as suivi:
        nb = reference.run(settings)
        suivi.details = {"departements": nb}
    return MaterializeResult(metadata={"departements": nb})


@asset(
    group_name="ingestion",
    description=(
        "Sites industriels du Registre des émissions polluantes (IREP), dans "
        "raw.ref_sites_industriels. Non bloquant : en cas d'échec, l'ancienne liste est gardée."
    ),
)
def referentiel_industriels(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(
        settings.duckdb_path, context.run.run_id, "sites_industriels"
    ) as suivi:
        try:
            nb = industriels.run(settings)
        except (ReferentielError, OSError) as exc:
            # Sans ce registre, seule la règle statistique (étape 3) écarte les sites
            # industriels : le pipeline reste juste, un peu moins précis. On prévient sans
            # bloquer.
            context.log.warning("Registre des sites industriels non chargé : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
            con = storage.connect(settings.duckdb_path)
            try:
                nb = storage.scalaire(con, "select count(*) from raw.ref_sites_industriels")
            finally:
                con.close()
        suivi.details["sites"] = nb
    return MaterializeResult(metadata={"sites": nb})


@multi_asset(
    group_name="ingestion",
    specs=[
        AssetSpec(
            "feux_declares_bdiff",
            description=(
                "Feux de forêt déclarés, exports BDIFF de data/bdiff/ (raw.bdiff_incendies). "
                "Non bloquant : en cas d'échec, les données déjà chargées sont gardées."
            ),
        ),
        AssetSpec(
            "communes_bdiff",
            description="Contours des communes citées par la BDIFF (raw.ref_communes).",
        ),
        AssetSpec(
            "communes_centres",
            description=(
                "Centre de chaque commune de métropole, index de la recherche du site "
                "(raw.ref_communes_centres)."
            ),
        ),
    ],
)
def feux_declares_bdiff(context: AssetExecutionContext) -> Iterator[MaterializeResult[Any]]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "bdiff") as suivi:
        try:
            suivi.details = dict(bdiff.run(settings))
        except (bdiff.BdiffError, ReferentielError, OSError) as exc:
            # Sans la BDIFF, seule la question 3 reste sans réponse : on prévient sans bloquer.
            context.log.warning("Feux déclarés (BDIFF) non chargés : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    yield MaterializeResult(asset_key="feux_declares_bdiff", metadata=dict(suivi.details))
    yield MaterializeResult(asset_key="communes_bdiff")
    yield MaterializeResult(asset_key="communes_centres")


@asset(
    group_name="ingestion",
    description=(
        "Surfaces brûlées en France cartographiées par EFFIS (raw.effis_surfaces_brulees), "
        "rechargées quand les exports BDIFF changent. Non bloquant : en cas d'échec, "
        "les contours déjà chargés sont gardés."
    ),
)
def surfaces_brulees_effis(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "effis") as suivi:
        try:
            suivi.details = dict(effis.run(settings))
        except (effis.EffisError, OSError) as exc:
            # Sans EFFIS, l'appariement des feux déclarés se fait avec FIRMS seul.
            context.log.warning("Surfaces brûlées EFFIS non chargées : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    return MaterializeResult(metadata=dict(suivi.details))


@asset(
    group_name="ingestion",
    description=(
        "Occupation du sol de chaque maille de métropole d'après Corine Land Cover 2018 "
        "(raw.clc_mailles). Données statiques, calculées une seule fois. Non bloquant : sans "
        "elles, les épisodes restent sans type de feu."
    ),
)
def occupation_sol_clc(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "occupation_sol") as suivi:
        try:
            suivi.details = dict(occupation_sol.run(settings))
        except (occupation_sol.OccupationSolError, OSError) as exc:
            context.log.warning("Occupation du sol CLC non chargée : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    return MaterializeResult(metadata=dict(suivi.details))


@asset(
    group_name="ingestion",
    deps=["referentiel_departements"],
    description=(
        "Météo quotidienne au centre de chaque département (Open-Meteo, ERA5) : mise à jour "
        "des derniers jours, puis rattrapage de l'historique dans la limite du quota gratuit "
        "(raw.meteo_jour). Non bloquant."
    ),
)
def meteo_departements(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "meteo") as suivi:
        try:
            suivi.details = dict(meteo.run(settings))
        except (meteo.MeteoError, OSError) as exc:
            # Sans météo, seule l'analyse météo reste sur les données déjà chargées.
            context.log.warning("Météo non chargée : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    return MaterializeResult(metadata=dict(suivi.details))


# --- Transformation et qualité (dbt) ------------------------------------------------------


class Traducteur(DagsterDbtTranslator):
    """Range les modèles dbt par couche dans l'interface (nettoye, metier, referentiel)."""

    def get_group_name(self, dbt_resource_props: Mapping[str, Any]) -> str | None:
        if dbt_resource_props.get("resource_type") == "seed":
            return "referentiel"
        fqn = dbt_resource_props.get("fqn", [])
        return fqn[1] if len(fqn) > 2 else super().get_group_name(dbt_resource_props)


@dbt_assets(manifest=dbt_project.manifest_path, dagster_dbt_translator=Traducteur())
def modeles_dbt(context: AssetExecutionContext, dbt: DbtCliResource) -> Iterator[Any]:
    """`dbt build` : chaque modèle devient un asset, chaque test dbt un contrôle (asset check)."""
    db = load_settings(require_key=False).duckdb_path
    with observabilite.etape(db, context.run.run_id, "build") as suivi:
        invocation = dbt.cli(["build"], context=context, raise_on_error=False)
        yield from invocation.stream()
        resultats = invocation.get_artifact("run_results.json")
        resume = resumer_run_results(resultats)
        observabilite.enregistrer_resultats_dbt(db, context.run.run_id, resultats)
        suivi.details = resume
        path = build_summary_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"termine_le": datetime.now(UTC).isoformat(timespec="seconds"), **resume}),
            encoding="utf-8",
        )
        context.log.info("dbt build : %s", resume)
        if not invocation.is_successful():
            suivi.statut = observabilite.BLOQUE
            raise Failure(description=f"Contrôles dbt en échec : {resume}. Publication bloquée.")


# --- Publication --------------------------------------------------------------------------


@asset(
    group_name="publication",
    deps=[AssetKey([schema, table]) for schema, table in publish.tables_publiees()],
    description=(
        "Tables métier exportées en Parquet pour le tableau de bord, seulement si la fraîcheur "
        "et tous les contrôles bloquants passent."
    ),
)
def publication(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    started = datetime.now(UTC)
    statuts = json.loads(build_summary_path().read_text(encoding="utf-8"))
    statuts.pop("termine_le", None)
    # L'asset dbt lève une erreur si un contrôle bloquant échoue : on n'arrive ici qu'avec un
    # build réussi. La porte de qualité le vérifie quand même (règle partagée avec la CLI).
    build = publish.StepReport("build", True, Counter(statuts))
    try:
        fraicheur = publish.verifier_fraicheur(settings, context.run.run_id)
        rows = publish.publier(settings, [fraicheur, build], started, context.run.run_id)
    except publish.PublicationBloqueeError as exc:
        raise Failure(description=str(exc)) from exc
    return MaterializeResult(
        metadata={
            "dossier": str(settings.publication_dir),
            "alertes": build.statuses.get("warn", 0),
            **{f"lignes_{t}": n for t, n in rows.items()},
        }
    )


# --- Modèle de risque ---------------------------------------------------------------------


@asset(
    group_name="prediction",
    deps=[AssetKey(["metier", "fct_meteo_departement_jour"])],
    description=(
        "Modèle de risque de départ d'un grand feu par département et par jour, évalué en "
        "validation temporelle (meta.modele_risque). Réentraîné chaque année après le 1er "
        "novembre, ou quand le nombre de départements à météo complète change. Non bloquant."
    ),
)
def modele_risque(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "prediction") as suivi:
        try:
            resultat = prediction.run(settings)
            suivi.details = {
                k: resultat[k]
                for k in ("entraine", "nb_departements_complets", "nb_departs", "modele")
                if k in resultat
            }
        except (prediction.PredictionError, OSError) as exc:
            context.log.warning("Modèle de risque non entraîné : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    return MaterializeResult(metadata={k: str(v) for k, v in suivi.details.items()})


@asset(
    key=AssetKey(["prediction", "risque_jour"]),
    group_name="prediction",
    deps=[
        modele_risque,
        meteo_departements,
        AssetKey(["metier", "fct_meteo_departement_jour"]),
        AssetKey(["metier", "fct_mailles_jours"]),
    ],
    description=(
        "Risque de départ d'un grand feu aujourd'hui, par département : le modèle appliqué à "
        "la météo du jour (prévisions Open-Meteo pour les jours absents de la réanalyse). "
        "Non bloquant : sans score, la table reste en place et le site affiche le dernier jour."
    ),
)
def risque_du_jour(context: AssetExecutionContext) -> MaterializeResult[Any]:
    settings = load_settings(require_key=False)
    risque_jour.creer_table(settings)
    with observabilite.etape(settings.duckdb_path, context.run.run_id, "risque_jour") as suivi:
        try:
            suivi.details = risque_jour.run(settings)
        except (prediction.PredictionError, meteo.MeteoError, OSError) as exc:
            context.log.warning("Risque du jour non calculé : %s", exc)
            suivi.statut = observabilite.AVERTISSEMENT
            suivi.details["erreur"] = str(exc)[:300]
    return MaterializeResult(metadata={k: str(v) for k, v in suivi.details.items()})


# --- Job et planification -----------------------------------------------------------------

# Exécution dans un seul processus : DuckDB n'accepte qu'un écrivain à la fois, et
# l'ingestion et le référentiel écrivent dans le même fichier.
pipeline_quotidien = define_asset_job(
    "pipeline_quotidien",
    selection=AssetSelection.all(),
    executor_def=in_process_executor,
    description="Ingestion, transformation et contrôles dbt, puis publication si tout est vert.",
)

# Planification locale, désactivée par défaut : l'exécution de référence est celle de
# GitHub Actions. À activer dans l'interface pour faire tourner le pipeline sur ce poste.
planification_quotidienne = ScheduleDefinition(
    name="planification_quotidienne",
    job=pipeline_quotidien,
    cron_schedule="0 7 * * *",
    execution_timezone="Europe/Paris",
    default_status=DefaultScheduleStatus.STOPPED,
)

defs = Definitions(
    assets=[
        ingestion_firms,
        referentiel_departements,
        referentiel_industriels,
        feux_declares_bdiff,
        surfaces_brulees_effis,
        occupation_sol_clc,
        meteo_departements,
        modeles_dbt,
        publication,
        modele_risque,
        risque_du_jour,
    ],
    jobs=[pipeline_quotidien],
    schedules=[planification_quotidienne],
    resources={"dbt": DbtCliResource(project_dir=dbt_project)},
)
