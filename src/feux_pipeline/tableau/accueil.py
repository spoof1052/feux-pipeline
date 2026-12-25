"""Accueil et classement des régions."""

from __future__ import annotations

from typing import Any

from feux_pipeline.tableau import carto, exploration, graphiques
from feux_pipeline.tableau.commun import jours_absents, periode, taux
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import MOIS_ETE
from feux_pipeline.tableau.feux import JOURS_CARTE
from feux_pipeline.tableau.pays import courant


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
        geojson, {d["code_departement"]: d["mailles"] for d in par_dep}, "km² en feu"
    )

    serie, annees_serie = _serie_annuelle(pub)
    nb_departements_touches = sum(1 for d in par_dep if d["mailles"] > 0)
    return {
        "periode": per,
        "jours_absents": jours_absents(pub),
        "nb_departements_touches": nb_departements_touches,
        # Sur 26 ans, tous les départements ont brûlé au moins une fois : le chiffre utile
        # est celui des derniers jours.
        "nb_departements_recents": pub.valeur(
            f"""
            select count(distinct code_departement) from agg_feux_jour_departement
            where nb_mailles_feu > 0 and date_acquisition >
                (select max(date_acquisition) from agg_feux_jour_departement) - {JOURS_CARTE}
            """
        ),
        "jours_recents": min(JOURS_CARTE, per["nb_jours"]),
        # La zone interrogée couvre la métropole : les 5 départements d'outre-mer, présents
        # dans le référentiel, ne doivent pas grossir le dénominateur.
        "nb_departements": pub.valeur("select count(*) from dim_departements where est_metropole"),
        # Pas la somme des départements : une maille à cheval sur deux compte dans chacun.
        "nb_mailles_jours": pub.valeur("select count(*) from fct_mailles_jours"),
        # L'explication (écobuages d'hiver) ne vaut que pour la France.
        "premier_departement": premier_departement(pub) if courant().code == "france" else None,
        "filtres": exploration.donnees_filtres(pub),
        "bdiff": resume_bdiff(pub),
        "carte": graphiques.html(carte, "carte-departements", fixe=True),
        "serie": serie,
        "annees_serie": annees_serie,
    }


def premier_departement(pub: Publication) -> dict[str, Any] | None:
    """Le département aux plus nombreuses mailles-jours, et sa part hors saison estivale.

    En tête de tous les classements, les Pyrénées-Atlantiques brûlent surtout en hiver
    (écobuage pastoral) : sans cette précision, on les prendrait pour le département le
    plus touché par les incendies de forêt.
    """
    lignes = pub.lignes(
        f"""
        select d.nom_departement, d.code_departement, sum(a.nb_mailles_feu) as mailles,
            sum(a.nb_mailles_feu) filter (
                where month(a.date_acquisition) not between {MOIS_ETE[0]} and {MOIS_ETE[1]}
            ) as mailles_hors_ete
        from agg_feux_jour_departement as a
        join dim_departements as d using (code_departement)
        group by all
        order by mailles desc, d.code_departement
        limit 1
        """
    )
    if not lignes or not lignes[0]["mailles"]:
        return None
    d = lignes[0]
    return {**d, "part_hors_ete": round(100 * (d["mailles_hors_ete"] or 0) / d["mailles"])}


def resume_bdiff(pub: Publication) -> dict[str, Any] | None:
    """Réponse courte à « quelle part des feux déclarés est vue ? », pour l'accueil."""
    t = pub.lignes(
        """
        select count(*) filter (where commune_trouvee and est_metropole) as nb_localises,
            count(*) filter (where est_vu) as nb_vus,
            sum(surface_ha) filter (where commune_trouvee and est_metropole) as surface_ha,
            sum(surface_ha) filter (where est_vu) as surface_vue_ha,
            min(annee) as premiere_annee
        from fct_incendies_declares
        """
    )[0]
    if not t["nb_localises"]:
        return None
    return {
        "taux": taux(t["nb_vus"], t["nb_localises"]),
        "part_surface": taux(t["surface_vue_ha"] or 0, t["surface_ha"] or 0),
        "premiere_annee": t["premiere_annee"],
    }


def _serie_annuelle(pub: Publication) -> tuple[str, list[dict[str, Any]]]:
    """Mailles-jours en feu par an, une ligne par instrument.

    Sur plusieurs années, une barre par jour (ou un point par mois) devient illisible ; et
    additionner MODIS et VIIRS ferait croire à une hausse en 2012, quand VIIRS (qui voit
    des feux plus petits) arrive. Chaque instrument a donc sa ligne.
    """
    lignes = pub.lignes(
        """
        select year(date_acquisition) as annee, instrument,
            count(distinct (maille_id, date_acquisition)) as mailles
        from fct_detections
        where est_feu_probable and instrument in ('MODIS', 'VIIRS')
        group by all
        order by annee
        """
        if courant().code == "france"
        # Un seul satellite, et des détections publiées sans leur maille (trop lourdes).
        else """
        select year(date_acquisition) as annee, 'VIIRS' as instrument, count(*) as mailles
        from fct_mailles_jours group by all order by annee
        """
    )
    if not lignes:
        return "", []
    annees = list(range(lignes[0]["annee"], lignes[-1]["annee"] + 1))
    valeurs = {(r["annee"], r["instrument"]): r["mailles"] for r in lignes}
    instruments = [i for i in ("MODIS", "VIIRS") if any(r["instrument"] == i for r in lignes)]
    # Avant la première année d'un instrument (VIIRS avant 2012), pas de point : il
    # n'existait pas encore, ce n'est pas un zéro.
    debuts = {i: min(r["annee"] for r in lignes if r["instrument"] == i) for i in instruments}
    series: dict[str, list[float | None]] = {
        i: [valeurs.get((a, i), 0) if a >= debuts[i] else None for a in annees] for i in instruments
    }
    figure = graphiques.series_annuelles(annees, series, "km² en feu")
    tableau = [{"annee": a, **{i: series[i][k] for i in instruments}} for k, a in enumerate(annees)]
    return graphiques.html(figure, "serie-annuelle"), tableau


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
        f"""
        select
            d.nom_departement,
            d.code_departement,
            d.nom_region,
            sum(a.nb_mailles_feu) as mailles,
            sum(a.nb_detections) as detections,
            round(sum(a.nb_mailles_feu) * 10000 / d.superficie_km2, 2) as densite,
            (select max(m.frp_total_mw) from fct_mailles_jours as m
                where m.code_departement = d.code_departement) as frp_max_mw,
            round(100 * coalesce(sum(a.nb_mailles_feu) filter (
                where month(a.date_acquisition) between {MOIS_ETE[0]} and {MOIS_ETE[1]}), 0)
                / sum(a.nb_mailles_feu)) as part_ete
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
                "km² en feu",
            ),
            "regions-total",
        ),
        "barres_densite": graphiques.html(
            graphiques.barres_horizontales(
                [r["nom_region"] for r in par_densite],
                [r["densite"] for r in par_densite],
                "km² en feu pour 10 000 km²",
            ),
            "regions-densite",
        ),
        "top_departements": top_departements,
        "filtres": exploration.donnees_filtres(pub),
    }
