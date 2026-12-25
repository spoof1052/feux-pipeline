"""Résumé des données pour l'assistant conversationnel : `donnees/contexte-ia.md`.

Le proxy du chat (dossier `chat/`) lit ce fichier sur le site et le donne au modèle comme
seule source. Il ne contient que des agrégats déjà publiés, en tableaux Markdown compacts,
pour tenir en quelques milliers de jetons.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from feux_pipeline.bdiff import SOURCE_BDIFF
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import MOIS_ETE

FICHIER = "contexte-ia.md"

DEFINITIONS = "\n".join(
    [
        "Définitions :",
        "- Détection : point chaud vu par un satellite (NASA FIRMS, capteurs VIIRS 375 m"
        " depuis 2012 et MODIS 1 km depuis 2000).",
        "- Feu probable : détection ni de confiance faible, ni sur un site industriel ou une"
        " source de chaleur persistante.",
        "- km² en feu : somme, jour par jour, des carrés d'environ 1 km² avec au moins un feu"
        " probable. Un km² qui brûle 3 jours compte 3 fois. C'est la mesure de référence, pas"
        " une surface brûlée. Elle augmente avec les satellites en service (environ trois fois"
        " plus depuis VIIRS en 2012) : ne pas comparer les années d'avant et d'après.",
        "- Épisode : groupe de km² en feu voisins dans l'espace et le temps (un même"
        " incendie, à peu près).",
        "- Densité : km² en feu pour 10 000 km² de territoire.",
        "- Grand feu (tableau sécheresse) : au moins 8 km² en feu vus par NOAA-20, ou l'équivalent"
        " pour les satellites d'avant.",
        "- BDIFF : base nationale des feux de forêt déclarés. Un feu déclaré est « vu » si un"
        " satellite (FIRMS) ou un contour EFFIS le recoupe.",
        f"- Source BDIFF : {SOURCE_BDIFF} Les tables croisées avec les satellites sont une "
        "version transformée par l'auteur de ce projet.",
        "- Une détection satellite n'est pas un incendie confirmé. Les petits feux et les feux"
        " sous nuages échappent aux satellites.",
    ]
)


def _cellule(valeur: Any) -> str:
    if valeur is None:
        return "-"
    if isinstance(valeur, float | Decimal):
        return f"{float(valeur):g}"
    return str(valeur).replace("|", "/").replace("\n", " ")


def tableau(lignes: list[dict[str, Any]], colonnes: dict[str, str]) -> str:
    """Tableau Markdown : `colonnes` associe le nom SQL à l'en-tête affiché."""
    if not lignes:
        return "(aucune donnée)"
    entete = "| " + " | ".join(colonnes.values()) + " |"
    separation = "|" + "---|" * len(colonnes)
    corps = ["| " + " | ".join(_cellule(r[c]) for c in colonnes) + " |" for r in lignes]
    return "\n".join([entete, separation, *corps])


def par_annee_et_region(pub: Publication) -> str:
    """Tableau croisé année x région : bien plus court qu'une ligne par couple."""
    lignes = pub.lignes(
        """
        select year(a.date_acquisition) as annee, r.nom_region, sum(a.nb_mailles_feu) as mailles
        from agg_feux_jour_departement as a
        join dim_regions as r using (code_region)
        where r.est_metropole
        group by all
        """
    )
    regions = sorted({r["nom_region"] for r in lignes})
    valeurs = {(r["annee"], r["nom_region"]): r["mailles"] for r in lignes}
    croise = [
        {"annee": a, **{n: valeurs.get((a, n), 0) for n in regions}}
        for a in sorted({r["annee"] for r in lignes})
    ]
    return tableau(croise, {"annee": "Année", **{n: n for n in regions}})


def resume(pub: Publication) -> str:
    """Texte complet donné au modèle."""
    periode = pub.lignes(
        "select min(date_acquisition) as debut, max(date_acquisition) as fin "
        "from agg_feux_jour_departement"
    )[0]
    sections = [
        "# Données du site « Feux détectés par satellite en France »",
        f"Période couverte : du {periode['debut']} au {periode['fin']}. "
        f"Publication du {pub.manifeste.get('publie_le', '?')}.",
        DEFINITIONS,
        "Total France métropolitaine : "
        f"{pub.valeur('select count(*) from fct_mailles_jours')} km² en feu, chacun compté une "
        "fois. Un carré à cheval sur deux départements compte dans chacun : la somme "
        "des régions ou des départements est un peu plus élevée.",
        "## Régions de métropole, toute la période",
        tableau(
            pub.lignes(
                """
                select r.nom_region,
                    coalesce(sum(a.nb_mailles_feu), 0) as mailles,
                    coalesce(sum(a.nb_detections), 0) as detections,
                    round(coalesce(sum(a.nb_mailles_feu), 0) * 10000 / r.superficie_km2, 1)
                        as densite,
                    coalesce(sum(a.nb_mailles_feu)
                        filter (where year(a.date_acquisition) >= 2012), 0) as depuis_viirs
                from dim_regions as r
                left join agg_feux_jour_departement as a using (code_region)
                where r.est_metropole
                group by r.nom_region, r.superficie_km2
                order by mailles desc, r.nom_region
                """
            ),
            {
                "nom_region": "Région",
                "mailles": "km² en feu",
                "depuis_viirs": "dont depuis 2012 (VIIRS)",
                "detections": "Détections",
                "densite": "Densité",
            },
        ),
        "## km² en feu par année (lignes) et par région (colonnes), métropole",
        par_annee_et_region(pub),
        "## 30 départements les plus touchés depuis 2012",
        "Classés sur les années depuis 2012 (satellites VIIRS ; leur nombre augmente depuis 2018 :"
        " ne pas comparer les années entre elles), tous feux probables compris :"
        " la page Régions du site montre d'abord les grands feux seulement, d'où des totaux plus"
        " bas et un ordre différent. Pour « le plus touché », utiliser la colonne depuis 2012.",
        tableau(
            pub.lignes(
                f"""
                select d.nom_departement, d.code_departement, d.nom_region,
                    coalesce(sum(a.nb_mailles_feu)
                        filter (where year(a.date_acquisition) >= 2012), 0) as depuis_viirs,
                    sum(a.nb_mailles_feu) as mailles,
                    round(sum(a.nb_mailles_feu) * 10000 / d.superficie_km2, 1) as densite,
                    round(100 * coalesce(sum(a.nb_mailles_feu) filter (
                        where month(a.date_acquisition)
                            between {MOIS_ETE[0]} and {MOIS_ETE[1]}), 0)
                        / sum(a.nb_mailles_feu)) as part_ete
                from agg_feux_jour_departement as a
                join dim_departements as d using (code_departement)
                group by d.nom_departement, d.code_departement, d.nom_region,
                    d.superficie_km2
                order by depuis_viirs desc, d.code_departement
                limit 30
                """
            ),
            {
                "nom_departement": "Département",
                "code_departement": "Code",
                "nom_region": "Région",
                "depuis_viirs": "km² en feu depuis 2012",
                "mailles": "Toute la période (deux générations de satellites)",
                "densite": "Densité, toute la période",
                "part_ete": "% juin-octobre",
            },
        ),
        "## Activité des 30 derniers jours, par département",
        tableau(
            pub.lignes(
                """
                select d.nom_departement, sum(a.nb_mailles_feu) as mailles,
                    max(a.date_acquisition) as dernier_jour
                from agg_feux_jour_departement as a
                join dim_departements as d using (code_departement)
                where a.date_acquisition > (select max(date_acquisition) - 30
                    from agg_feux_jour_departement)
                group by all
                order by mailles desc, d.nom_departement
                limit 20
                """
            ),
            {
                "nom_departement": "Département",
                "mailles": "km² en feu",
                "dernier_jour": "Dernier feu vu",
            },
        ),
        "## 25 plus grands épisodes de feu",
        tableau(
            pub.lignes(
                """
                select rang, libelle, date_debut, date_fin, nb_mailles_jours, nb_mailles,
                    type_feu
                from agg_episodes
                order by rang
                limit 25
                """
            ),
            {
                "rang": "Rang",
                "libelle": "Épisode",
                "date_debut": "Début",
                "date_fin": "Fin",
                "nb_mailles_jours": "km² en feu",
                "nb_mailles": "Surface approchée (km²)",
                "type_feu": "Type",
            },
        ),
        "## Saison estivale des feux par région (VIIRS, saisons complètes)",
        "Début : jour où 10 % des km² en feu de juin à octobre sont atteints ; fin : 90 %.",
        tableau(
            pub.lignes(
                """
                select s.annee, r.nom_region, s.nb_mailles_feu, s.date_debut_saison,
                    s.date_pic, s.date_fin_saison
                from agg_saison_region_annee as s
                join dim_regions as r using (code_region)
                where s.instrument = 'VIIRS' and s.est_saison_complete and r.est_metropole
                order by s.annee, r.nom_region
                """
            ),
            {
                "annee": "Année",
                "nom_region": "Région",
                "nb_mailles_feu": "km² en feu",
                "date_debut_saison": "Début",
                "date_pic": "Pic",
                "date_fin_saison": "Fin",
            },
        ),
        "## Feux de forêt déclarés (BDIFF) vus par satellite, par année",
        tableau(
            pub.lignes(
                """
                select annee, sum(nb_feux) as feux, sum(nb_vus) as vus,
                    round(100 * sum(nb_vus) / sum(nb_feux), 1) as part_vus,
                    round(sum(surface_ha)) as surface_ha,
                    round(100 * sum(surface_vue_ha) / nullif(sum(surface_ha), 0), 1)
                        as part_surface_vue
                from agg_bdiff_detection
                group by annee
                order by annee
                """
            ),
            {
                "annee": "Année",
                "feux": "Feux déclarés",
                "vus": "Vus",
                "part_vus": "% vus",
                "surface_ha": "Surface (ha)",
                "part_surface_vue": "% de la surface vue",
            },
        ),
        "## Feux déclarés vus selon leur taille, toutes années",
        tableau(
            pub.lignes(
                """
                select classe_surface, sum(nb_feux) as feux,
                    round(100 * sum(nb_vus) / sum(nb_feux), 1) as part_vus
                from agg_bdiff_detection
                group by classe_surface, ordre_classe_surface
                order by ordre_classe_surface
                """
            ),
            {"classe_surface": "Surface", "feux": "Feux déclarés", "part_vus": "% vus"},
        ),
        "## Sécheresse et départs de grands feux",
        "Départs de grands feux pour 1 000 départements-jours, selon les jours sans pluie.",
        tableau(
            pub.lignes(
                """
                select case when est_saison then 'juin-octobre' else 'hors saison' end
                        as periode,
                    classe_jours_sans_pluie, nb_departements_jours, nb_departs_grands_feux,
                    departs_pour_1000_jours
                from agg_meteo_grands_feux
                order by est_saison desc, ordre_classe
                """
            ),
            {
                "periode": "Période",
                "classe_jours_sans_pluie": "Jours sans pluie",
                "nb_departements_jours": "Départements-jours",
                "nb_departs_grands_feux": "Départs de grands feux",
                "departs_pour_1000_jours": "Pour 1 000",
            },
        ),
    ]
    return "\n\n".join(sections) + "\n"
