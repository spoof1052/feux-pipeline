"""Ce que plusieurs pages partagent : période observée, jours sans satellite, taux."""

from __future__ import annotations

from datetime import date
from typing import Any

from feux_pipeline.tableau.donnees import Publication

# Types de feu retirés des bandes de saison : pas des incendies de végétation.
BRULAGES = "'agricole', 'écobuage', 'brûlage isolé'"


def periode(pub: Publication) -> dict[str, Any]:
    """Période observée et volume, communs à toutes les pages."""
    ligne = pub.lignes(
        """
        select
            min(date_acquisition) as debut,
            max(date_acquisition) as fin,
            count(*) as nb_detections,
            count(*) filter (where est_feu_probable) as nb_feux_probables
        from fct_detections
        """
    )[0]
    nb_jours = (ligne["fin"] - ligne["debut"]).days + 1 if ligne["debut"] else 0
    return {**ligne, "nb_jours": nb_jours - len(jours_absents(pub))}


def jours_absents(pub: Publication) -> list[date]:
    """Australie : jours où le satellite n'a rien envoyé, liste établie par dbt."""
    if not pub.a_table("int_jours_sans_satellite"):
        return []
    return [
        r["jour"] for r in pub.lignes("select jour from int_jours_sans_satellite order by jour")
    ]


def taux(vus: int, total: int) -> float | None:
    return round(100 * vus / total, 1) if total else None
