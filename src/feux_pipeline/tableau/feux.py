"""Carte des feux et page « Feux en cours »."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from feux_pipeline.tableau import alertes, carto, exploration, graphiques
from feux_pipeline.tableau.commun import periode
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.graphiques import MOIS_AXE
from feux_pipeline.tableau.pays import courant

JOURS_CARTE = 30  # la carte montre les détections des 30 derniers jours publiés


def nom_court_episode(e: dict[str, Any]) -> str:
    """« Lozère, 7-8 déc. » : assez précis pour distinguer deux épisodes du même mois."""
    debut, fin = e["date_debut"], e["date_fin"]
    mois_fin = MOIS_AXE[fin.month - 1]
    if debut == fin:
        jours = f"{debut.day} {mois_fin}"
    elif (debut.year, debut.month) == (fin.year, fin.month):
        jours = f"{debut.day}\N{EN DASH}{fin.day} {mois_fin}"
    else:
        jours = f"{debut.day} {MOIS_AXE[debut.month - 1]} \N{EN DASH} {fin.day} {mois_fin}"
    return f"{e['nom_departement']}, {jours}"


def carte(pub: Publication) -> dict[str, Any]:
    """Carte des feux : résumé, filtres et étiquettes ; le dessin est fait par carte.js."""
    fenetre = (
        f"f.date_acquisition > (select max(date_acquisition) from fct_detections) - {JOURS_CARTE}"
    )
    # Épisodes de la fenêtre, le plus grand d'abord : les grands feux (et au moins les 4 plus
    # grands) sont nommés, regroupés en ensembles de feux qui vont ensemble.
    lignes = pub.lignes(
        f"""
        select distinct
            e.episode_id, e.rang, e.date_debut, e.date_fin, e.nb_mailles_jours,
            e.nb_detections, e.latitude, e.longitude, e.nom_departement, e.code_departement
        from fct_detections as f
        join fct_mailles_jours as m using (maille_id, date_acquisition)
        join agg_episodes as e using (episode_id)
        where f.est_feu_probable and {fenetre}
        order by e.rang
        """
    )
    fiches = [
        {
            "rang": e["rang"],
            "nom": e["nom_departement"],
            "dep": e["code_departement"],  # le seuil d'un grand feu en dépend (Australie)
            "debut": e["date_debut"],
            "fin": e["date_fin"],
            "mj": e["nb_mailles_jours"],
            "n": e["nb_detections"],
            "lat": float(e["latitude"]),
            "lon": float(e["longitude"]),
        }
        for e in lignes
    ]
    episodes = exploration.regrouper(
        [f for i, f in enumerate(fiches, start=1) if exploration.a_nommer(f, i)]
    )
    episodes = episodes[: exploration.MAX_ENSEMBLES]
    for g in episodes:
        g["nom_court"] = nom_court_episode(
            {"nom_departement": g["nom"], "date_debut": g["debut"], "date_fin": g["fin"]}
        )
    # Résumé des 30 derniers jours, sous les filtres (la carte le remplace une fois chargée).
    resume = pub.lignes(
        f"""
        select
            count(*) as nb_points,
            count(*) filter (where f.est_feu_probable) as nb_probables,
            count(distinct m.episode_id) as nb_episodes,
            min(f.acquis_le_utc) as debut
        from fct_detections as f
        left join fct_mailles_jours as m
            on f.est_feu_probable
            and m.maille_id = f.maille_id
            and m.date_acquisition = f.date_acquisition
        where {fenetre}
        """
    )[0]
    departements = pub.lignes(
        "select code_departement, nom_departement from dim_departements where est_metropole"
    )
    per = periode(pub)
    return {
        "periode": per,
        "filtres_carte": {
            "annees": sorted(
                {
                    r["annee"]
                    for r in pub.lignes(
                        "select distinct year(date_acquisition) as annee from fct_mailles_jours"
                    )
                },
                reverse=True,
            ),
            "departements": {d["code_departement"]: d["nom_departement"] for d in departements},
            "jour_zero": exploration.JOUR_ZERO.isoformat(),
            "seuil": courant().seuil,
            "jours_carte": JOURS_CARTE,
            "carte": courant().carte,
        },
        # Au début de la collecte, la fenêtre de 30 jours n'est pas remplie : on annonce les
        # jours réellement montrés.
        "jours_carte": min(JOURS_CARTE, per["nb_jours"]),
        "nb_points": resume["nb_points"],
        "nb_probables": resume["nb_probables"],
        "nb_episodes": resume["nb_episodes"],
        "episodes": episodes,
        "etiquettes": [
            {
                "g": g["g"],
                "rangs": g["rangs"],
                "nom": g["nom_court"],
                "couleur": g["couleur"],
                "lat": g["lat"],
                "lon": g["lon"],
            }
            for g in episodes
        ],
        "debut_carte": resume["debut"],
        # La carte (moteur maison, carte.js) dessine les mailles en feu de toutes les années.
        "carte": bool(pub.valeur("select count(*) from fct_mailles_jours")),
    }


# Lignes montrées dans les tableaux de « Feux en cours » : au-delà, on dit combien il en reste.
MAX_LIGNES = 50


MAX_ALERTES = 15  # alertes montrées d'emblée, les autres dans un volet


PEREMPTION_HIMAWARI = timedelta(hours=36)


def suivi_himawari(pub: Publication, en_cours: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Ce que Himawari-9 ajoute à « Feux en cours » (Australie) ; None pour la France.

    Complète chaque feu de `en_cours` avec son dernier jour suivi, en heure locale."""
    fuseaux = courant().fuseaux
    if not fuseaux:
        return None
    for e in en_cours:
        e["himawari"] = None
    derniere = None
    if pub.a_table("himawari_etat"):
        derniere = pub.valeur("select derniere_observation from himawari_etat")
    publie = datetime.fromisoformat(pub.manifeste["publie_le"]).replace(tzinfo=None)
    # DEA en panne : mieux vaut dire que le suivi manque que montrer celui d'avant-hier.
    if derniere is None or publie - derniere > PEREMPTION_HIMAWARI:
        return {"derniere": None, "signaux": []}

    def locale(t: datetime, code_region: str | None) -> datetime:
        fuseau = ZoneInfo(fuseaux.get(code_region or "", "Australia/Sydney"))
        return t.replace(tzinfo=UTC).astimezone(fuseau)

    suivi = {}
    if pub.a_table("himawari_suivi"):
        suivi = {
            r["episode_id"]: r
            for r in pub.lignes(
                "select * from himawari_suivi qualify row_number() over "
                "(partition by episode_id order by jour desc) = 1"
            )
        }
    for e in en_cours:
        if s := suivi.get(e["episode_id"]):
            e["himawari"] = {
                "vu": locale(s["derniere_heure"], e["code_region"]),
                "pic": locale(s["heure_pic"], e["code_region"]),
                "heures": s["heures_actives"],
            }
    signaux = pub.lignes(
        "select * from himawari_signaux order by observations desc, derniere_vue desc"
    )
    for s in signaux:
        s["debut"] = locale(s["premiere_vue"], s["code_region"])
        s["fin"] = locale(s["derniere_vue"], s["code_region"])
    return {
        "derniere": derniere,
        "signaux": signaux,
    }


def feux_en_cours(pub: Publication) -> dict[str, Any]:
    contexte = alertes.en_cours(pub)
    himawari = suivi_himawari(pub, contexte["en_cours"])
    carte_ = None
    if contexte["fin"] is not None:
        contours = carto.collection_departements(
            pub.lignes(
                "select code_departement, nom_departement, geometrie_geojson "
                "from dim_departements where est_metropole"
            )
        )
        fig = graphiques.carte_alertes(
            contours,
            contexte["en_cours"],
            contexte["recentes"],
            alertes.JOURS_FLUX,
            himawari["signaux"] if himawari else [],
        )
        carte_ = graphiques.html(fig, "carte-alertes", fixe=True)
    return {
        "periode": periode(pub),
        **contexte,
        "carte": carte_,
        "seuils": alertes.seuils(),
        "himawari": himawari,
        "max_lignes": MAX_LIGNES,
        "max_alertes": MAX_ALERTES,
        "jours_flux": alertes.JOURS_FLUX,
        "flux": alertes.FICHIER_FLUX,
        "lien_carte": alertes.lien_carte,
    }
