"""Ce que plusieurs pages partagent : période observée, jours sans satellite, taux."""

from __future__ import annotations

from datetime import date
from typing import Any

from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.pays import courant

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
    """Australie : jours sans aucune détection, même écartée. Il y a toujours un feu quelque part
    dans le pays : ces jours-là, c'est le satellite qui s'est tu (`int_jours_sans_satellite`)."""
    if not courant().nord:
        return []
    return [
        r["jour"]
        for r in pub.lignes(
            """
            select cast(j as date) as jour
            from (select min(date_acquisition) as a, max(date_acquisition) as b
                  from fct_detections),
                unnest(generate_series(a, b, interval 1 day)) as s(j)
            where cast(j as date) not in (select date_acquisition from fct_detections)
            order by jour
            """
        )
    ]


def taux(vus: int, total: int) -> float | None:
    return round(100 * vus / total, 1) if total else None
