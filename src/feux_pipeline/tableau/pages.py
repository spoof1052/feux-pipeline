"""Pages du tableau de bord : chaque fonction interroge la publication et prépare le contexte
de son gabarit. Pour ajouter une analyse, écrire une fonction et l'ajouter à `PAGES`.

Toutes les mesures portent sur les **feux probables** (confiance suffisante, hors sites
industriels persistants), comme les agrégats de la couche métier.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from feux_pipeline.tableau import carto, graphiques
from feux_pipeline.tableau.donnees import Publication

# Nombre minimal d'années complètes pour parler de tendance sur le début de saison.
MIN_ANNEES_TENDANCE = 2


@dataclass(frozen=True)
class Page:
    fichier: str  # chemin de sortie, ex. « regions.html »
    titre: str  # titre court, utilisé dans le menu
    gabarit: str
    contexte: Callable[[Publication], dict[str, Any]]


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
    return {**ligne, "nb_jours": nb_jours}


def _jours(debut: date, fin: date) -> list[date]:
    return [debut + timedelta(days=i) for i in range((fin - debut).days + 1)]


def vue_ensemble(pub: Publication) -> dict[str, Any]:
    per = periode(pub)
    par_dep = pub.lignes(
        """
        select code_departement, sum(nb_mailles_feu) as mailles
        from agg_feux_jour_departement group by code_departement
        """
    )
    departements = pub.lignes(
        "select code_departement, nom_departement, geometrie_geojson from dim_departements "
        "where est_metropole order by code_departement"
    )
    geojson = carto.collection_departements(departements)
    carte = graphiques.carte_departements(
        geojson, {d["code_departement"]: d["mailles"] for d in par_dep}, "Mailles-jours en feu"
    )

    par_jour = {
        r["date_acquisition"]: r["mailles"]
        for r in pub.lignes(
            "select date_acquisition, sum(nb_mailles_feu) as mailles "
            "from agg_feux_jour_departement group by date_acquisition"
        )
    }
    jours = _jours(per["debut"], per["fin"]) if per["debut"] else []
    serie = graphiques.serie_quotidienne(
        jours, [par_jour.get(j, 0) for j in jours], "Mailles en feu"
    )
    nb_departements_touches = sum(1 for d in par_dep if d["mailles"] > 0)
    return {
        "periode": per,
        "nb_departements_touches": nb_departements_touches,
        "nb_departements": pub.valeur("select count(*) from dim_departements"),
        "nb_mailles_jours": sum(d["mailles"] for d in par_dep),
        "carte": graphiques.html(carte, "carte-departements"),
        "serie": graphiques.html(serie, "serie-quotidienne"),
        "jours": [{"jour": j, "mailles": par_jour.get(j, 0)} for j in jours],
    }


def regions(pub: Publication) -> dict[str, Any]:
    """Question 1 : quelles régions brûlent le plus ?"""
    lignes = pub.lignes(
        """
        select
            r.nom_region,
            r.superficie_km2,
            coalesce(sum(a.nb_mailles_feu), 0) as mailles,
            coalesce(sum(a.nb_detections), 0) as detections,
            round(coalesce(sum(a.nb_mailles_feu), 0) * 10000 / r.superficie_km2, 2) as densite
        from dim_regions as r
        left join agg_feux_jour_departement as a using (code_region)
        where r.est_metropole
        group by r.nom_region, r.superficie_km2
        order by mailles desc, r.nom_region
        """
    )
    par_densite = sorted(lignes, key=lambda r: (-r["densite"], r["nom_region"]))
    top_departements = pub.lignes(
        """
        select
            d.nom_departement,
            d.code_departement,
            d.nom_region,
            sum(a.nb_mailles_feu) as mailles,
            sum(a.nb_detections) as detections,
            round(sum(a.nb_mailles_feu) * 10000 / d.superficie_km2, 2) as densite,
            max(a.frp_max_mw) as frp_max_mw
        from agg_feux_jour_departement as a
        join dim_departements as d using (code_departement)
        group by d.nom_departement, d.code_departement, d.nom_region, d.superficie_km2
        order by mailles desc, d.code_departement
        limit 15
        """
    )
    return {
        "periode": periode(pub),
        "regions": lignes,
        "barres_total": graphiques.html(
            graphiques.barres_horizontales(
                [r["nom_region"] for r in lignes],
                [r["mailles"] for r in lignes],
                "Mailles-jours en feu",
            ),
            "regions-total",
        ),
        "barres_densite": graphiques.html(
            graphiques.barres_horizontales(
                [r["nom_region"] for r in par_densite],
                [r["densite"] for r in par_densite],
                "Mailles-jours pour 10 000 km²",
                ",.2f",
            ),
            "regions-densite",
        ),
        "top_departements": top_departements,
    }


def saison(pub: Publication) -> dict[str, Any]:
    """Question 2 : la saison des feux commence-t-elle plus tôt ?"""
    lignes = pub.lignes(
        """
        select s.*, r.nom_region
        from agg_saison_region_annee as s
        join dim_regions as r using (code_region)
        order by r.nom_region, s.annee
        """
    )
    annees_completes = sorted({r["annee"] for r in lignes if r["est_annee_complete"]})
    jours_couverts = {r["annee"]: r["nb_jours_couverts"] for r in lignes}
    figures = []
    if len(annees_completes) >= MIN_ANNEES_TENDANCE:
        for region in sorted({r["nom_region"] for r in lignes}):
            points = [
                r
                for r in lignes
                if r["nom_region"] == region
                and r["est_annee_complete"]
                and r["jour_debut_saison"] is not None
            ]
            if len(points) >= MIN_ANNEES_TENDANCE:
                fig = graphiques.debut_saison(
                    [p["annee"] for p in points], [p["jour_debut_saison"] for p in points], region
                )
                ident = "saison-" + str(points[0]["code_region"])
                figures.append({"region": region, "html": graphiques.html(fig, ident)})
    return {
        "periode": periode(pub),
        "lignes": lignes,
        "annees_completes": annees_completes,
        "jours_couverts": dict(sorted(jours_couverts.items())),
        "min_annees": MIN_ANNEES_TENDANCE,
        "figures": figures,
    }


def methode(pub: Publication) -> dict[str, Any]:
    exclusions = pub.lignes(
        """
        select coalesce(motif_exclusion, 'feu probable') as motif, count(*) as nb
        from fct_detections group by all order by nb desc
        """
    )
    capteurs = pub.lignes(
        """
        select plateforme, instrument, count(*) as nb
        from fct_detections group by all order by plateforme
        """
    )
    return {
        "periode": periode(pub),
        "exclusions": exclusions,
        "capteurs": capteurs,
    }


PAGES: tuple[Page, ...] = (
    Page("index.html", "Vue d'ensemble", "index.html.j2", vue_ensemble),
    Page("regions.html", "Quelles régions brûlent le plus ?", "regions.html.j2", regions),
    Page("saison.html", "La saison commence-t-elle plus tôt ?", "saison.html.j2", saison),
    Page("methode.html", "Méthode et limites", "methode.html.j2", methode),
)
