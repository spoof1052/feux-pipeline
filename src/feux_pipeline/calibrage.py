"""Calibrage des seuils de grand feu par satellite (variable dbt `grand_feu_capteurs`).

Un épisode est un grand feu s'il compte au moins N mailles-jours vues par son satellite de
référence. Pour MODIS, N = 5 (étape 11). Pour chaque satellite VIIRS, on cherche le seuil qui
donne autant de grands feux que MODIS à 5 sur les années pleines où les deux tournent, en
métropole. La série reste ainsi homogène quand la référence change de satellite.

Lecture seule : affiche les seuils, à reporter à la main dans `transform/dbt_project.yml`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

import duckdb

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, load_settings

SEUIL_MODIS = 5

# Mailles-jours de chaque épisode de métropole vues par chaque capteur (MODIS = Terra + Aqua).
TAILLES_SQL = """
with capteurs as (
    select distinct
        m.episode_id, m.maille_id, m.date_acquisition,
        case when d.instrument = 'MODIS' then 'MODIS' else d.plateforme end as capteur
    from metier.fct_mailles_jours as m
    inner join metier.fct_detections as d using (maille_id, date_acquisition)
    where d.est_feu_probable
)
select c.capteur, year(e.date_debut) as annee, e.episode_id, count(*) as nb_mailles_jours
from capteurs as c
inner join metier.agg_episodes as e using (episode_id)
where e.code_departement not like '97%'
group by all
"""

# Années pleines de chaque capteur : ni la première ni la dernière année de données.
ANNEES_SQL = """
select
    case when instrument = 'MODIS' then 'MODIS' else plateforme end as capteur,
    year(min(date_acquisition)) + 1 as premiere,
    year(max(date_acquisition)) - 1 as derniere
from metier.fct_detections
group by 1
"""


def seuil_equivalent(nb_cible: int, tailles: Sequence[int], seuil_max: int = 50) -> int:
    """Seuil T dont le nombre de tailles >= T est le plus proche de `nb_cible` (le plus petit
    T en cas d'égalité)."""
    if not tailles:
        raise ValueError("aucun épisode pour calibrer")
    return min(range(1, seuil_max + 1), key=lambda t: abs(sum(n >= t for n in tailles) - nb_cible))


def calibrer(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    annees = {c: (a, b) for c, a, b in con.execute(ANNEES_SQL).fetchall()}
    tailles: dict[str, list[tuple[int, int]]] = {}
    for capteur, annee, _, nb in con.execute(TAILLES_SQL).fetchall():
        tailles.setdefault(capteur, []).append((annee, nb))
    if "MODIS" not in annees:
        raise ValueError("pas de détections MODIS : rien pour calibrer")
    modis_debut, modis_fin = annees["MODIS"]
    resultats = []
    for capteur in sorted(c for c in annees if c != "MODIS"):
        debut, fin = max(annees[capteur][0], modis_debut), min(annees[capteur][1], modis_fin)
        if debut > fin:
            continue  # pas d'année pleine commune avec MODIS
        nb_modis = sum(n >= SEUIL_MODIS for a, n in tailles.get("MODIS", []) if debut <= a <= fin)
        siennes = [n for a, n in tailles.get(capteur, []) if debut <= a <= fin]
        if not siennes:
            continue
        seuil = seuil_equivalent(nb_modis, siennes)
        resultats.append(
            {
                "capteur": capteur,
                "annees": f"{debut}-{fin}",
                "grands_feux_modis": nb_modis,
                "seuil": seuil,
                "grands_feux_capteur": sum(n >= seuil for n in siennes),
            }
        )
    return resultats


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    con = storage.connect(settings.duckdb_path)
    try:
        print(json.dumps(calibrer(con), ensure_ascii=False, indent=2))
    except (duckdb.Error, ValueError) as exc:
        print(f"Échec du calibrage : {exc}", file=sys.stderr)
        return 1
    finally:
        con.close()
    return 0
