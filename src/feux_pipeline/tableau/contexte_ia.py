"""Résumé des données pour l'assistant conversationnel : `donnees/contexte-ia.md`.

Le proxy du chat (dossier `chat/`) lit ce fichier sur le site et le donne au modèle comme
seule source. Il ne contient que des agrégats déjà publiés, en tableaux Markdown compacts,
pour tenir en 2 000 jetons environ : le détail (département, région, commune, épisode,
année) est dans les fiches de `fiches_ia.py`, que le proxy ajoute selon la question.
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
        "- Maille : carré d'environ 1 km². Mailles-jours : somme, jour par jour, des mailles"
        " avec au moins un feu probable. C'est la mesure de référence, pas une surface"
        " brûlée. Elle augmente avec les satellites en service (environ trois fois plus depuis"
        " VIIRS en 2012) : ne pas comparer les années d'avant et d'après.",
        "- Épisode : groupe de mailles-jours voisines dans l'espace et le temps (un même"
        " incendie, à peu près).",
        "- Densité : mailles-jours pour 10 000 km².",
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


def par_annee(pub: Publication) -> str:
    """Une ligne par année : de quoi répondre à « quelle région en 2022 ? » sans fiche."""
    lignes = pub.lignes(
        """
        with dep as (
            select year(a.date_acquisition) as annee, d.nom_departement, d.nom_region,
                sum(a.nb_mailles_feu) as mailles
            from agg_feux_jour_departement as a
            join dim_departements as d using (code_departement)
            where d.est_metropole
            group by all
        ),
        reg as (
            select annee, nom_region, sum(mailles) as mailles from dep group by all
        ),
        episodes as (
            select year(date_debut) as annee,
                arg_min(libelle || ' (' || nb_mailles_jours || ')', rang) as episode
            from agg_episodes
            group by all
        ),
        bdiff as (
            select annee, sum(nb_feux) as feux, round(sum(surface_ha)) as surface_ha
            from agg_bdiff_detection
            group by annee
        ),
        annees as (
            select annee from dep union select annee from bdiff
        )
        select a.annee,
            (select sum(mailles) from dep where dep.annee = a.annee) as mailles,
            (select first(nom_region order by mailles desc, nom_region) from reg
                where reg.annee = a.annee)
                as region,
            (select first(nom_departement order by mailles desc, nom_departement) from dep
                where dep.annee = a.annee)
                as departement,
            e.episode, b.feux, b.surface_ha
        from annees as a
        left join episodes as e using (annee)
        left join bdiff as b using (annee)
        order by a.annee
        """
    )
    return tableau(
        lignes,
        {
            "annee": "Année",
            "mailles": "Mailles-jours",
            "region": "Région en tête",
            "departement": "Département en tête",
            "episode": "Plus grand épisode (mailles-jours)",
            "feux": "Feux déclarés",
            "surface_ha": "Surface déclarée (ha)",
        },
    )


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
        "Ce résumé ne garde que les classements. Quand la question nomme un département, une"
        " région, une commune ou une année, la fiche détaillée correspondante suit ce résumé.",
        "## Régions de métropole, toute la période",
        tableau(
            pub.lignes(
                """
                select r.nom_region,
                    coalesce(sum(a.nb_mailles_feu), 0) as mailles,
                    coalesce(sum(a.nb_detections), 0) as detections,
                    round(coalesce(sum(a.nb_mailles_feu), 0) * 10000 / r.superficie_km2, 1)
                        as densite
                from dim_regions as r
                left join agg_feux_jour_departement as a using (code_region)
                where r.est_metropole
                group by r.nom_region, r.superficie_km2
                order by mailles desc, r.nom_region
                """
            ),
            {
                "nom_region": "Région",
                "mailles": "Mailles-jours",
                "detections": "Détections",
                "densite": "Densité",
            },
        ),
        "## France métropolitaine, année par année",
        par_annee(pub),
        "## 15 départements les plus touchés, toute la période",
        tableau(
            pub.lignes(
                f"""
                select d.nom_departement, d.code_departement, d.nom_region,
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
                order by mailles desc, d.code_departement
                limit 15
                """
            ),
            {
                "nom_departement": "Département",
                "code_departement": "Code",
                "nom_region": "Région",
                "mailles": "Mailles-jours",
                "densite": "Densité",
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
                limit 10
                """
            ),
            {
                "nom_departement": "Département",
                "mailles": "Mailles-jours",
                "dernier_jour": "Dernier feu vu",
            },
        ),
        "## 10 plus grands épisodes de feu",
        tableau(
            pub.lignes(
                """
                select rang, libelle, date_debut, date_fin, nb_mailles_jours, nb_mailles,
                    type_feu
                from agg_episodes
                order by rang
                limit 10
                """
            ),
            {
                "rang": "Rang",
                "libelle": "Épisode",
                "date_debut": "Début",
                "date_fin": "Fin",
                "nb_mailles_jours": "Mailles-jours",
                "nb_mailles": "Surface approchée (km²)",
                "type_feu": "Type",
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
