"""Page « Feux déclarés » : ce que les satellites voient des feux déclarés."""

from __future__ import annotations

from typing import Any

from feux_pipeline.tableau import graphiques
from feux_pipeline.tableau.commun import periode, taux
from feux_pipeline.tableau.donnees import Publication

# Part des feux « vus » par pur hasard, par classe de surface : même appariement (FIRMS seul,
# 2013-2024), avec des dates décalées de 364 jours avant puis après. Mesuré le 23/12/2026,
# à refaire si la règle d'appariement change.
VUS_PAR_HASARD = {
    "moins de 1 ha": "environ 4 %",
    "1 à 10 ha": "environ 3 %",
    "10 à 100 ha": "environ 4 %",
    "100 ha et plus": "environ 5 %",
}


# En dessous de ce nombre de feux, un taux par classe de surface ne veut rien dire.
MIN_FEUX_PAR_CLASSE = 20


CLASSES_AUSTRALIE = {
    1: "10 à 50 ha",
    2: "50 à 100 ha",
    3: "100 à 500 ha",
    4: "500 à 1 000 ha",
    5: "1 000 ha et plus",
}


def detection_australie(pub: Publication) -> dict[str, Any]:
    """Quelle part des feux déclarés d'au moins 10 ha NOAA-20 voit-il ? Avec deux contrôles :
    les seuls relevés au sol ou aériens, et le hasard (mêmes lieux, un an d'écart)."""
    base = {"periode": periode(pub), "min_feux": MIN_FEUX_PAR_CLASSE}
    comptes = """
        count(*) as nb, count(*) filter (where est_vu) as nb_vus,
        count(*) filter (where est_releve_terrain) as nb_terrain,
        count(*) filter (where est_releve_terrain and est_vu) as nb_terrain_vus,
        count(est_vu_hasard) as nb_temoins, count(*) filter (where est_vu_hasard) as nb_hasard
    """
    if not pub.a_table("fct_feux_declares_au"):
        return {**base, "total": {"nb": 0}}
    total = pub.lignes(
        f"select {comptes}, min(annee) as premiere_annee, max(annee) as derniere_annee "
        "from fct_feux_declares_au"
    )[0]
    classes = pub.lignes(
        f"select ordre_classe_surface as ordre, {comptes} from fct_feux_declares_au "
        "group by ordre order by ordre"
    )
    etats = pub.lignes(
        f"select r.nom_region, {comptes} from fct_feux_declares_au "
        "join dim_regions as r using (code_region) group by r.nom_region order by nb desc"
    )
    for ligne in (total, *classes, *etats):
        ligne["taux"] = taux(ligne["nb_vus"], ligne["nb"])
        ligne["taux_terrain"] = taux(ligne["nb_terrain_vus"], ligne["nb_terrain"])
        ligne["taux_hasard"] = taux(ligne["nb_hasard"], ligne["nb_temoins"])
    for c in classes:
        c["classe"] = CLASSES_AUSTRALIE[c["ordre"]]
    fiables = [c for c in classes if c["nb"] >= MIN_FEUX_PAR_CLASSE]
    # Les relevés au sol ou aériens viennent presque tous d'un seul État : on le nomme.
    controle = max(etats, key=lambda e: e["nb_terrain"], default=None)
    if controle:
        controle["taux_autres"] = taux(
            controle["nb_vus"] - controle["nb_terrain_vus"], controle["nb"] - controle["nb_terrain"]
        )
        if (
            controle["nb_terrain"] < max(MIN_FEUX_PAR_CLASSE, 0.8 * total["nb_terrain"])
            or controle["taux_autres"] is None
        ):
            controle = None
    return {
        **base,
        "total": total,
        "controle": controle,
        "classes": classes,
        "etats": etats,
        "grands_feux": pub.lignes(
            "select nom, code_region, date_depart, surface_ha, nb_detections, "
            "delai_detection_jours from fct_feux_declares_au order by surface_ha desc limit 15"
        ),
        "barres": graphiques.html(
            graphiques.barres_horizontales(
                [c["classe"] for c in fiables],
                [c["taux"] or 0 for c in fiables],
                "Feux déclarés vus par NOAA-20 (%)",
                ",.1f",
            ),
            "detection-classes",
        )
        if fiables
        else None,
    }


# EFFIS vise les feux d'environ 30 ha et plus : on mesure son apport sur les feux de 100 ha et
# plus, ceux qu'il est censé voir à coup sûr.
SEUIL_EFFIS_HA = 100


def detection(pub: Publication) -> dict[str, Any]:
    """Question 3 : quelle part des feux déclarés (BDIFF) les satellites détectent-ils ?"""
    total = pub.lignes(
        """
        select
            count(*) as nb_feux,
            count(*) filter (where commune_trouvee and est_metropole) as nb_localises,
            count(*) filter (where not est_metropole) as nb_outre_mer,
            count(*) filter (where est_vu) as nb_vus,
            count(*) filter (where est_vu_effis and not est_vu_firms) as nb_vus_effis_seul,
            min(annee) as premiere_annee,
            max(annee) as derniere_annee,
            coalesce(sum(surface_ha) filter (where commune_trouvee and est_metropole), 0)
                as surface_ha,
            coalesce(sum(surface_ha) filter (where est_vu), 0) as surface_vue_ha
        from fct_incendies_declares
        """
    )[0]
    if not total["nb_localises"]:
        return {"periode": periode(pub), "total": total, "classes": [], "annees": []}
    classes = pub.lignes(
        """
        select
            classe_surface,
            sum(nb_feux) as nb_feux,
            sum(nb_vus) as nb_vus,
            sum(nb_vus_modis) as nb_vus_modis,
            sum(nb_vus_viirs) as nb_vus_viirs,
            sum(nb_feux_periode_viirs) as nb_feux_periode_viirs,
            sum(nb_vus_effis_seul) as nb_vus_effis_seul
        from agg_bdiff_detection
        where classe_surface <> 'inconnue'
        group by classe_surface, ordre_classe_surface
        order by ordre_classe_surface
        """
    )
    for c in classes:
        c["taux"] = taux(c["nb_vus"], c["nb_feux"])
        c["taux_modis"] = taux(c["nb_vus_modis"], c["nb_feux"])
        c["taux_viirs"] = taux(c["nb_vus_viirs"], c["nb_feux_periode_viirs"])
        c["fiable"] = c["nb_feux"] >= MIN_FEUX_PAR_CLASSE
        c["hasard"] = VUS_PAR_HASARD[c["classe_surface"]]
    annees = pub.lignes(
        """
        select
            annee,
            sum(nb_feux) as nb_feux,
            sum(nb_vus) as nb_vus,
            sum(nb_feux) filter (where ordre_classe_surface >= 3) as nb_grands,
            sum(nb_vus) filter (where ordre_classe_surface >= 3) as nb_grands_vus,
            sum(surface_ha) as surface_ha,
            coalesce(sum(surface_vue_ha), 0) as surface_vue_ha
        from agg_bdiff_detection
        group by annee
        order by annee
        """
    )
    for a in annees:
        a["taux"] = taux(a["nb_vus"], a["nb_feux"])
        a["taux_grands"] = taux(a["nb_grands_vus"] or 0, a["nb_grands"] or 0)
        a["part_surface_vue"] = taux(a["surface_vue_ha"], a["surface_ha"] or 0)
    grands_feux = pub.lignes(
        """
        select
            i.nom_commune, i.code_departement, i.date_alerte, i.surface_ha, i.est_vu,
            i.est_vu_firms, i.est_vu_effis, i.surface_effis_max_ha,
            i.nb_detections, i.delai_detection_jours
        from fct_incendies_declares as i
        where i.surface_ha is not null and i.est_metropole
        order by i.surface_ha desc
        limit 15
        """
    )
    for f in grands_feux:
        f["vu_par"] = " et ".join(
            nom for nom, vu in (("FIRMS", f["est_vu_firms"]), ("EFFIS", f["est_vu_effis"])) if vu
        )
    # Ce qu'apporte EFFIS, là où il couvre la France (depuis 2016), sur les grands feux.
    effis = pub.lignes(
        f"""
        select
            count(*) as nb_feux,
            count(*) filter (where est_vu_firms) as nb_vus_firms,
            count(*) filter (where est_vu_effis) as nb_vus_effis,
            count(*) filter (where est_vu) as nb_vus
        from fct_incendies_declares
        where commune_trouvee and est_metropole and effis_disponible
            and surface_ha >= {SEUIL_EFFIS_HA}
        """
    )[0]
    for cle in ("firms", "effis"):
        effis[f"taux_{cle}"] = taux(effis[f"nb_vus_{cle}"], effis["nb_feux"])
    effis["taux"] = taux(effis["nb_vus"], effis["nb_feux"])
    effis["seuil_ha"] = SEUIL_EFFIS_HA
    fiables = [c for c in classes if c["fiable"]]
    annees_grands = [a for a in annees if a["nb_grands"]]
    return {
        "periode": periode(pub),
        "total": total,
        "taux_global": taux(total["nb_vus"], total["nb_localises"]),
        "part_surface_vue": taux(total["surface_vue_ha"], total["surface_ha"]),
        "classes": classes,
        "annees": annees,
        "grands_feux": grands_feux,
        "effis": effis if effis["nb_feux"] else None,
        "courbe_annees": graphiques.html(
            graphiques.taux_par_annee(
                [a["annee"] for a in annees_grands],
                [a["taux_grands"] for a in annees_grands],
                [a["nb_grands"] for a in annees_grands],
                "Feux de 10 ha et plus vus",
            ),
            "detection-annees",
        )
        if annees_grands
        else None,
        "barres_classes": graphiques.html(
            graphiques.barres_horizontales(
                [c["classe_surface"] for c in fiables],
                [c["taux"] or 0 for c in fiables],
                "Feux déclarés vus par satellite (%)",
                ",.1f",
            ),
            "detection-classes",
        )
        if fiables
        else None,
    }
