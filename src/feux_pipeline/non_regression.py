"""Non-régression des chiffres clés : repérer une dérive d'un jour à l'autre.

Les tests dbt vérifient que chaque table est *cohérente*. Ils ne voient pas une table
cohérente mais amputée : un filtre trop large, une jointure qui perd des lignes, une
source qui renvoie moins de jours. Ici, on compare les chiffres clés du jour à ceux de la
dernière publication, enregistrés dans `meta.chiffres_cles`.

Deux sortes de chiffres :
- les **stocks** (nombres de lignes, de feux) ne font que croître, l'historique ne se perd
  pas. Une baisse de plus de 1 % bloque la publication ; une hausse de plus de 25 % alerte
  (normale pendant un rattrapage, suspecte sinon) ;
- les **parts** (en %) bougent peu d'un jour à l'autre : un écart de plus d'un point alerte.

Une baisse voulue (changement de règle de qualification) s'accepte une fois, avec la
variable `FEUX_ACCEPTER_BAISSE=1` : elle passe alors en alerte et devient la nouvelle base.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from feux_pipeline import storage

log = logging.getLogger("feux_pipeline.non_regression")

BAISSE_MAX = 0.01  # stock : baisse relative au-delà de laquelle la publication est bloquée
HAUSSE_MAX = 0.25  # stock : hausse relative au-delà de laquelle on alerte
ECART_PART_MAX = 1.0  # part : écart en points de pourcentage au-delà duquel on alerte

STOCK, PART = "stock", "part"


@dataclass(frozen=True)
class Indicateur:
    nom: str
    sorte: str
    table: str  # schéma.table interrogée
    colonnes: tuple[str, ...]  # colonnes requises (sinon l'indicateur est ignoré)
    sql: str  # expression agrégée sur la table


INDICATEURS = (
    Indicateur(
        "feux_probables",
        STOCK,
        "metier.fct_detections",
        ("est_feu_probable",),
        "count(*) filter (where est_feu_probable)",
    ),
    Indicateur(
        "mailles_jours_grands_feux",
        STOCK,
        "metier.agg_episodes",
        ("nb_mailles_jours",),
        "coalesce(sum(nb_mailles_jours) filter (where nb_mailles_jours >= 5), 0)",
    ),
    Indicateur(
        "part_feux_probables",
        PART,
        "metier.fct_detections",
        ("est_feu_probable",),
        "100.0 * count(*) filter (where est_feu_probable) / nullif(count(*), 0)",
    ),
    Indicateur(
        "part_incendies_declares_vus",
        PART,
        "metier.fct_incendies_declares",
        ("est_vu", "est_metropole"),
        "100.0 * count(*) filter (where est_vu and est_metropole)"
        " / nullif(count(*) filter (where est_metropole), 0)",
    ),
    Indicateur(
        "part_surface_declaree_vue",
        PART,
        "metier.fct_incendies_declares",
        ("est_vu", "est_metropole", "surface_ha"),
        "100.0 * sum(surface_ha) filter (where est_vu and est_metropole)"
        " / nullif(sum(surface_ha) filter (where est_metropole), 0)",
    ),
)

DDL = """
create schema if not exists meta;
create table if not exists meta.chiffres_cles (
    run_id varchar not null,
    mesure_le timestamp not null,
    indicateur varchar not null,
    sorte varchar not null,
    valeur double,
    primary key (run_id, indicateur)
);
"""


@dataclass
class Verdict:
    valeurs: dict[str, float | None]
    bloquants: list[str] = field(default_factory=list)
    alertes: list[str] = field(default_factory=list)

    @property
    def bloque(self) -> bool:
        return bool(self.bloquants)

    def details(self) -> dict[str, Any]:
        return {"bloquants": self.bloquants, "alertes": self.alertes, "valeurs": self.valeurs}


def mesurer(con: duckdb.DuckDBPyConnection, tables: list[tuple[str, str]]) -> dict[str, Any]:
    """Chiffres clés de la base : lignes de chaque table métier, puis les indicateurs."""
    valeurs: dict[str, float | None] = {}
    sortes: dict[str, str] = {}
    for schema, table in tables:
        if schema != "metier":  # l'observabilité grossit et rétrécit au gré des runs
            continue
        valeurs[f"lignes.{table}"] = float(
            con.execute(f"select count(*) from {schema}.{table}").fetchone()[0]  # type: ignore[index]
        )
        sortes[f"lignes.{table}"] = STOCK
    colonnes = {
        (s, t, c)
        for s, t, c in con.execute(
            "select schema_name, table_name, column_name from duckdb_columns()"
        ).fetchall()
    }
    for ind in INDICATEURS:
        schema, table = ind.table.split(".")
        if not all((schema, table, c) in colonnes for c in ind.colonnes):
            continue
        valeur = con.execute(f"select {ind.sql} from {ind.table}").fetchone()[0]  # type: ignore[index]
        valeurs[ind.nom] = None if valeur is None else round(float(valeur), 4)
        sortes[ind.nom] = ind.sorte
    return {"valeurs": valeurs, "sortes": sortes}


def precedentes(con: duckdb.DuckDBPyConnection) -> dict[str, float | None]:
    """Dernière valeur publiée de chaque indicateur."""
    con.execute(DDL)
    return dict(
        con.execute(
            """
            select indicateur, valeur from meta.chiffres_cles
            qualify row_number() over (partition by indicateur order by mesure_le desc) = 1
            """
        ).fetchall()
    )


def comparer(
    actuelles: dict[str, float | None],
    sortes: dict[str, str],
    avant: dict[str, float | None],
    *,
    accepter_baisse: bool = False,
) -> Verdict:
    verdict = Verdict(dict(actuelles))
    for nom, valeur in actuelles.items():
        ancienne = avant.get(nom)
        if valeur is None or ancienne is None:
            continue
        if sortes[nom] == PART:
            if abs(valeur - ancienne) > ECART_PART_MAX:
                verdict.alertes.append(f"{nom} : {ancienne:.2f} % → {valeur:.2f} %")
            continue
        if ancienne == 0:
            continue
        variation = (valeur - ancienne) / ancienne
        message = f"{nom} : {ancienne:,.0f} → {valeur:,.0f} ({variation:+.1%})".replace(",", " ")
        if variation < -BAISSE_MAX:
            (verdict.alertes if accepter_baisse else verdict.bloquants).append(message)
        elif variation > HAUSSE_MAX:
            verdict.alertes.append(message)
    return verdict


def controler(db_path: Path, tables: list[tuple[str, str]]) -> tuple[Verdict, dict[str, str]]:
    """Mesure les chiffres du jour et les compare à ceux de la dernière publication."""
    con = storage.connect(db_path)
    try:
        mesure = mesurer(con, tables)
        avant = precedentes(con)
    finally:
        con.close()
    accepter = os.environ.get("FEUX_ACCEPTER_BAISSE", "").strip().lower() in ("1", "true", "oui")
    verdict = comparer(mesure["valeurs"], mesure["sortes"], avant, accepter_baisse=accepter)
    for message in verdict.bloquants:
        log.error("Non-régression : baisse anormale, %s", message)
    for message in verdict.alertes:
        log.warning("Non-régression : variation inhabituelle, %s", message)
    return verdict, mesure["sortes"]


def enregistrer(db_path: Path, run_id: str, verdict: Verdict, sortes: dict[str, str]) -> None:
    """Enregistre les chiffres publiés : ils deviennent la base de la prochaine comparaison."""
    maintenant = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(db_path)
    try:
        con.execute(DDL)
        con.executemany(
            "insert or replace into meta.chiffres_cles values (?, ?, ?, ?, ?)",
            [(run_id, maintenant, n, sortes[n], v) for n, v in verdict.valeurs.items()],
        )
    finally:
        con.close()
