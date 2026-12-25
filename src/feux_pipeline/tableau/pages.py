"""Pages du tableau de bord : chaque fonction interroge la publication et prépare le contexte
de son gabarit. Pour ajouter une analyse, écrire une fonction et l'ajouter à `PAGES`.

Toutes les mesures portent sur les **feux probables** (confiance suffisante, hors sites
industriels persistants), comme les agrégats de la couche métier.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from feux_pipeline.tableau import carto, exploration, graphiques
from feux_pipeline.tableau.accueil import regions, vue_ensemble
from feux_pipeline.tableau.commun import jours_absents, periode
from feux_pipeline.tableau.declares import detection, detection_australie
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import MOIS_ETE
from feux_pipeline.tableau.feux import carte, feux_en_cours
from feux_pipeline.tableau.pays import PAYS, courant
from feux_pipeline.tableau.risque import prevision
from feux_pipeline.tableau.saisons import saison, saison_australie


@dataclass(frozen=True)
class Page:
    fichier: str  # chemin de sortie, ex. « regions.html »
    titre: str  # titre court, utilisé dans le menu
    gabarit: str
    contexte: Callable[[Publication], dict[str, Any]]
    menu: str = ""  # libellé court dans le menu (par défaut : le titre)
    dans_menu: bool = True  # False : page liée depuis le pied de page seulement

    @property
    def libelle_menu(self) -> str:
        return self.menu or self.titre


def methode(pub: Publication) -> dict[str, Any]:
    exclusions = pub.lignes(
        """
        select coalesce(motif_exclusion, 'feu probable') as motif, count(*) as nb
        from fct_detections group by all order by nb desc
        """
    )
    capteurs = pub.lignes(
        """
        select plateforme, instrument, min(date_acquisition) as depuis, count(*) as nb
        from fct_detections group by all order by depuis
        """
    )
    return {
        "periode": periode(pub),
        "exclusions": exclusions,
        "capteurs": capteurs,
        "seuil_grand_feu": courant().seuil,
        "jours_absents": jours_absents(pub),
    }


STATUTS_EXECUTION = {
    "publiee": "✅ Publiée",
    "bloquee": "⛔ Bloquée par un contrôle",
    "echec": "❌ Échec",
    "incomplete": "⏳ Incomplète",
}


JOURS_SANTE = 30  # historique affiché sur la page de santé


def sante(pub: Publication) -> dict[str, Any]:
    """Santé du pipeline : exécutions, capteurs, contrôles (étape 7, observabilité)."""
    run_courant = pub.manifeste.get("run_id")
    executions = pub.lignes(
        f"""
        select * from obs_executions
        where debut > (select max(debut) from obs_executions) - interval {JOURS_SANTE} day
        order by debut desc
        """
    )
    for e in executions:
        e["est_courante"] = False
        # L'exécution qui a produit cette publication était « incomplete » au moment où dbt
        # a construit la table : elle a depuis publié, sinon cette page n'existerait pas.
        if run_courant and e["run_id"] == run_courant:
            e["statut"] = "publiee"
            e["est_courante"] = True
        e["libelle_statut"] = STATUTS_EXECUTION.get(e["statut"], e["statut"])
    courante = next((e for e in executions if e.get("est_courante")), None)
    premiere = pub.valeur("select min(debut) from obs_executions")

    par_capteur = pub.lignes(
        f"""
        -- Seuls les capteurs encore demandés (un capteur retiré, comme VIIRS S-NPP à
        -- l'étape 2, ne doit pas ressembler à une panne).
        select jour, produit_firms, nb_detections from obs_capteurs_jour
        where jour > (select max(jour) from obs_capteurs_jour) - {JOURS_SANTE}
            and est_capteur_actif
        order by jour
        """
    )
    figure_capteurs = tableau_capteurs = None
    if par_capteur:
        jours = sorted({r["jour"] for r in par_capteur})
        valeurs = {(r["jour"], r["produit_firms"]): r["nb_detections"] for r in par_capteur}
        noms = sorted({r["produit_firms"] for r in par_capteur})
        # Un jour non interrogé pour un capteur reste vide (None), il n'est pas compté à zéro.
        series: dict[str, list[float | None]] = {
            n: [valeurs.get((j, n)) for j in jours] for n in noms
        }
        tableau_capteurs = {
            "noms": noms,
            "lignes": [(j, [valeurs.get((j, n)) for n in noms]) for j in reversed(jours)],
        }
        figure_capteurs = graphiques.html(
            graphiques.series_capteurs(jours, series, "Détections reçues"), "capteurs-jour"
        )

    controles = pub.lignes(
        """
        select nom, type_noeud, nb_executions, nb_alertes, nb_echecs, dernier_statut,
            dernier_probleme_le
        from obs_controles
        where nb_alertes + nb_echecs > 0
        order by dernier_probleme_le desc, nom
        """
    )
    build = pub.manifeste.get("controles", {}).get("build", {})
    return {
        "periode": periode(pub),
        "executions": executions,
        "courante": courante,
        "nb_publiees": sum(1 for e in executions if e["statut"] == "publiee"),
        "jours_sante": JOURS_SANTE,
        "premiere_execution": premiere,
        "capteurs": figure_capteurs,
        "tableau_capteurs": tableau_capteurs,
        "controles_a_surveiller": controles,
        "nb_controles": pub.valeur("select count(*) from obs_controles"),
        "controles_reussis": build.get("pass", 0),
        "controles_alertes": build.get("warn", 0),
    }


RAYONS_KM = (2, 5, 10, 20)  # choix proposés pour la recherche autour d'une commune


RAYONS_AUSTRALIE_KM = (5, 10, 20, 50)  # localités plus vastes et plus espacées


def recherche(pub: Publication) -> dict[str, Any]:
    """Question 4 : y a-t-il eu des feux près de chez moi ?"""
    contours = carto.collection_departements(
        pub.lignes(
            "select code_departement, nom_departement, geometrie_geojson from dim_departements "
            "where est_metropole"
        )
    )
    france = courant().code == "france"
    per = periode(pub)
    return {
        "periode": per,
        "mot": "commune" if france else "localité",
        "nb_communes": pub.valeur("select count(*) from dim_communes"),
        "rayons": RAYONS_KM if france else RAYONS_AUSTRALIE_KM,
        "rayon_defaut": 5 if france else 20,
        "parametres": {
            "jour_zero": exploration.JOUR_ZERO.isoformat(),
            "taille_tuile": courant().taille_tuile,
            "mois_ete": list(MOIS_ETE),
            "seuil": courant().seuil,
            "couleurs": {"recent": graphiques.COULEURS_CARTE[2], "ancien": graphiques.ANCIENS},
            **(
                {}
                if france
                else {"mot": "localité", "declares": False, "annee_debut": per["debut"].year}
            ),
        },
        "carte": graphiques.html(graphiques.carte_recherche(contours), "carte-recherche"),
        "barres": graphiques.html(graphiques.barres_annees("km² en feu"), "recherche-annees"),
    }


PAGES: tuple[Page, ...] = (
    Page("index.html", "Vue d'ensemble", "index.html.j2", vue_ensemble, menu="Accueil"),
    Page("carte.html", "Carte des feux", "carte.html.j2", carte, menu="Carte"),
    Page("en-cours.html", "Feux en cours", "en_cours.html.j2", feux_en_cours, menu="En cours"),
    Page(
        "recherche.html",
        "Des feux près de chez moi ?",
        "recherche.html.j2",
        recherche,
        menu="Ma commune",
    ),
    Page(
        "prediction.html",
        "Risque de départ de feu, jour par jour",
        "prediction.html.j2",
        prevision,
        menu="Prédiction",
    ),
    Page(
        "regions.html",
        "Quelles régions brûlent le plus ?",
        "regions.html.j2",
        regions,
        menu="Régions",
    ),
    Page(
        "saison.html",
        "La saison commence-t-elle plus tôt ?",
        "saison.html.j2",
        saison,
        menu="Saisons",
    ),
    Page(
        "detection.html",
        "Les satellites voient-ils les feux déclarés ?",
        "detection.html.j2",
        detection,
        menu="Feux déclarés",
    ),
    Page("methode.html", "Aspects techniques", "methode.html.j2", methode, menu="Technique"),
    Page("sante.html", "Santé du pipeline", "sante.html.j2", sante, dans_menu=False),
)


# Australie : les autres pages arrivent avec leurs données (voir le cahier des charges).
PAGES_AUSTRALIE: tuple[Page, ...] = (
    *(p for p in PAGES if p.fichier in {"index.html", "carte.html", "en-cours.html"}),
    Page(
        "recherche.html",
        "Des feux près de chez moi ?",
        "recherche.html.j2",
        recherche,
        menu="Ma localité",
    ),
    *(p for p in PAGES if p.fichier == "regions.html"),
    Page(
        "saison.html",
        "Quand chaque région brûle-t-elle ?",
        "saison_australie.html.j2",
        saison_australie,
        menu="Saisons",
    ),
    Page(
        "detection.html",
        "Le satellite voit-il les feux déclarés ?",
        "detection_australie.html.j2",
        detection_australie,
        menu="Feux déclarés",
    ),
    Page(
        "prediction.html",
        "Risque de départ de feu, jour par jour",
        "prediction.html.j2",
        prevision,
        menu="Prédiction",
    ),
    Page(
        "methode.html",
        "Aspects techniques",
        "methode_australie.html.j2",
        methode,
        menu="Technique",
    ),
    *(p for p in PAGES if p.fichier == "sante.html"),
)


PAGES_PAR_PAYS = {"france": PAGES, "australie": PAGES_AUSTRALIE}


def liens_pays(fichier: str) -> list[dict[str, Any]]:
    """Menu « Pays » : la même page dans l'autre pays, ou son accueil si elle n'existe pas."""
    ici = courant()
    racine = "../" if ici.prefixe else ""
    return [
        {
            "nom": p.nom,
            "actuel": p is ici,
            "lien": racine
            + p.prefixe
            + (
                fichier
                if any(q.fichier == fichier for q in PAGES_PAR_PAYS[p.code])
                else "index.html"
            ),
        }
        for p in PAYS.values()
    ]
