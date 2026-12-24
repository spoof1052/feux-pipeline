"""Pages du tableau de bord : chaque fonction interroge la publication et prépare le contexte
de son gabarit. Pour ajouter une analyse, écrire une fonction et l'ajouter à `PAGES`.

Toutes les mesures portent sur les **feux probables** (confiance suffisante, hors sites
industriels persistants), comme les agrégats de la couche métier.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from feux_pipeline import risque_jour
from feux_pipeline.tableau import alertes, carto, exploration, graphiques
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import MOIS_ETE
from feux_pipeline.tableau.graphiques import MOIS_AXE
from feux_pipeline.tableau.pays import PAYS, courant

# Nombre minimal d'années complètes pour tracer le début de saison d'une région.
MIN_ANNEES_TENDANCE = 2
# Types de feu retirés des bandes de saison : pas des incendies de végétation.
BRULAGES = "'agricole', 'écobuage', 'brûlage isolé'"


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
        "taux": _taux(t["nb_vus"], t["nb_localises"]),
        "part_surface": _taux(t["surface_vue_ha"] or 0, t["surface_ha"] or 0),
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


def _jours_dans_mois(mois: date) -> int:
    suivant = date(mois.year + mois.month // 12, mois.month % 12 + 1, 1)
    return (suivant - mois).days


def _mois_entre(debut: date, fin: date) -> list[date]:
    mois, courant = [], date(debut.year, debut.month, 1)
    while courant <= fin:
        mois.append(courant)
        courant = date(courant.year + courant.month // 12, courant.month % 12 + 1, 1)
    return mois


def secheresse(pub: Publication) -> dict[str, Any] | None:
    """Départs de grands feux selon le nombre de jours sans pluie (météo Open-Meteo)."""
    lignes = pub.lignes(
        """
        select est_saison, ordre_classe, classe_jours_sans_pluie, nb_departements_jours,
            nb_departs_grands_feux, departs_pour_1000_jours
        from agg_meteo_grands_feux
        order by est_saison desc, ordre_classe
        """
    )
    if not lignes:
        return None
    for ligne in lignes:
        ligne["departs_pour_1000_jours"] = float(ligne["departs_pour_1000_jours"])
    saison_ = [ligne for ligne in lignes if ligne["est_saison"]]
    pluie = next((ligne for ligne in saison_ if ligne["ordre_classe"] == 1), None)
    sec = max(saison_, key=lambda ligne: ligne["ordre_classe"], default=None)
    rapport = (
        round(sec["departs_pour_1000_jours"] / pluie["departs_pour_1000_jours"])
        if pluie and sec and pluie["departs_pour_1000_jours"]
        else None
    )
    return {
        "lignes": lignes,
        "nb_departements_jours": sum(ligne["nb_departements_jours"] for ligne in lignes),
        "nb_departs": sum(ligne["nb_departs_grands_feux"] for ligne in lignes),
        "rapport": rapport,
        "classe_seche": sec["classe_jours_sans_pluie"] if sec else None,
        "barres": graphiques.html(
            graphiques.barres_horizontales(
                [ligne["classe_jours_sans_pluie"] for ligne in saison_],
                [ligne["departs_pour_1000_jours"] for ligne in saison_],
                "Départs de grands feux pour 1 000 jours (juin à octobre)",
                ",.1f",
            ),
            "secheresse-grands-feux",
        )
        if saison_
        else None,
    }


def saison(pub: Publication) -> dict[str, Any]:
    """Question 2 : la saison des feux commence-t-elle plus tôt ?

    Deux temps : d'abord la répartition des feux sur l'année (ils ont lieu en toute saison),
    puis le début de la saison estivale, seule période où « plus tôt » a un sens.
    """
    lignes = pub.lignes(
        """
        select s.*, r.nom_region
        from agg_saison_region_annee as s
        join dim_regions as r using (code_region)
        order by r.nom_region, s.annee
        """
    )
    saisons_completes = sorted({r["annee"] for r in lignes if r["est_saison_complete"]})
    completes = {(r["instrument"], r["annee"]) for r in lignes if r["est_saison_complete"]}
    debut = None
    bandes = saisons_france(pub, completes)
    if bandes:
        debut = {
            "html": graphiques.html(graphiques.bandes_saison(bandes), "debut-saison", fixe=True),
            "resume": resume_bandes(bandes),
            "instrument": bandes["instrument"],
        }
    return {
        "periode": periode(pub),
        "secheresse": secheresse(pub),
        **chaleur_par_mois(pub),
        "saisons_completes": saisons_completes,
        "min_annees": MIN_ANNEES_TENDANCE,
        "debut": debut,
    }


def chaleur_par_mois(pub: Publication) -> dict[str, Any]:
    """Carte de chaleur région x mois. Par défaut sans écobuages ni brûlages (agricoles et
    isolés)."""
    entier = courant().entier
    par_mois = pub.lignes(
        """
        select m.mois, r.nom_region, m.nb_mailles_jours, m.nb_jours_couverts, m.est_mois_complet,
            greatest(
                m.nb_mailles_jours - m.nb_mailles_jours_ecobuage - m.nb_mailles_jours_agricole
                - m.nb_mailles_jours_brulage_isole, 0
            ) as nb_mailles_jours_vegetation
        from agg_feux_mois_region as m
        join dim_regions as r using (code_region)
        """
    )
    # France : comptée dans fct_mailles_jours (une ligne par maille et par jour), car sommer
    # les régions compterait deux fois une maille à cheval sur deux départements.
    france = pub.lignes(
        f"""
        with total as (
            select cast(date_trunc('month', m.date_acquisition) as date) as mois,
                count(*) as tous,
                count(*) filter (where coalesce(e.type_feu, '') not in ({BRULAGES})) as vegetation
            from fct_mailles_jours as m
            join dim_regions as r using (code_region)
            left join agg_episodes as e using (episode_id)
            where r.est_metropole
            group by all
        )
        select a.mois, '{entier}' as nom_region, a.est_mois_complet,
            coalesce(t.tous, 0) as nb_mailles_jours,
            coalesce(t.vegetation, 0) as nb_mailles_jours_vegetation
        from (select distinct mois, est_mois_complet from agg_feux_mois_region) as a
        left join total as t using (mois)
        """
    )
    regions_metro = [
        r["nom_region"]
        for r in pub.lignes(
            """
            select r.nom_region, coalesce(sum(m.nb_mailles_jours), 0) as total
            from dim_regions as r
            left join agg_feux_mois_region as m using (code_region)
            where r.est_metropole
            group by r.nom_region
            order by total desc, r.nom_region
            """
        )
    ]
    # Jours réellement collectés par mois (tous capteurs) : un mois sans collecte n'est pas
    # un mois sans feu. Sa case reste vide, au lieu d'un zéro trompeur.
    collectes = {
        r["mois"]: r["jours"]
        for r in pub.lignes(
            """
            select cast(date_trunc('month', jour) as date) as mois, count(distinct jour) as jours
            from obs_capteurs_jour group by all
            """
        )
    }
    chaleur, annees_chaleur = None, []
    if par_mois:
        # Les mois avec des feux portent leur couverture ; les autres, celle de la collecte.
        couverture_feux = {r["mois"]: r["nb_jours_couverts"] for r in par_mois}
        connus = [r["mois"] for r in par_mois] + list(collectes)
        mois = _mois_entre(min(connus), max(connus))
        jours_couverts = {m: max(collectes.get(m, 0), couverture_feux.get(m, 0)) for m in mois}
        lignes_chaleur = [entier, *regions_metro]
        vues = _vues_chaleur([*par_mois, *france], lignes_chaleur, jours_couverts)
        chaleur = graphiques.html(
            graphiques.carte_chaleur(list(MOIS_AXE), lignes_chaleur, vues), "chaleur"
        )
        annees_chaleur = [{"valeur": v["nom"], "libelle": v["titre"]} for v in vues]
    return {"chaleur": chaleur, "annees_chaleur": annees_chaleur}


# Saisons australiennes : (premier mois, nombre de mois). Celle du sud passe le 1er janvier.
SAISONS_AUSTRALIE = {"nord": (4, 8), "sud": (10, 6)}


def saison_australie(pub: Publication) -> dict[str, Any]:
    """Quand chaque moitié du pays brûle-t-elle ? Une description, sans conclure à une tendance."""
    zones = {}
    for zone in SAISONS_AUSTRALIE:
        if bandes := saisons_zone(pub, zone):
            zones[zone] = {
                "html": graphiques.html(
                    graphiques.bandes_saison(bandes), f"saison-{zone}", fixe=True
                ),
                "debut": graphiques.jour_lisible(round(statistics.median(bandes["debut"]))),
                "fin": graphiques.jour_lisible(round(statistics.median(bandes["fin"]))),
                "record": max(zip(bandes["total"], bandes["noms"], strict=True))[1],
                "nb": len(bandes["noms"]),
            }
    return {"periode": periode(pub), **chaleur_par_mois(pub), "zones": zones}


def saisons_zone(pub: Publication, zone: str) -> dict[str, Any] | None:
    """Même règle que `saisons_france` (10, 50 et 90 % des km² en feu, sans les feux agricoles),
    pour les saisons entièrement collectées d'une zone. Jours comptés depuis le 1er janvier de
    l'année où la saison commence : au-delà de 365, c'est l'année suivante."""
    premier_mois, nb_mois = SAISONS_AUSTRALIE[zone]
    codes = ", ".join(f"'{c}'" for c in sorted(courant().nord))
    saisons = pub.lignes(
        f"""
        with mois_complets as (
            select distinct mois, year(mois - interval {premier_mois - 1} month) as annee
            from agg_feux_mois_region
            where est_mois_complet
                and month(mois - interval {premier_mois - 1} month) <= {nb_mois}
        ),
        completes as (
            select annee from mois_complets group by annee having count(*) = {nb_mois}
        ),
        jour as (
            select c.annee, m.date_acquisition - make_date(c.annee, 1, 1) + 1 as jour,
                count(*) as nb
            from fct_mailles_jours as m
            join completes as c on m.date_acquisition >= make_date(c.annee, {premier_mois}, 1)
                and m.date_acquisition
                    < make_date(c.annee, {premier_mois}, 1) + interval {nb_mois} month
            left join agg_episodes as e using (episode_id)
            where (m.code_departement in ({codes})) = {zone == "nord"}
                and coalesce(e.type_feu, '') not in ({BRULAGES})
            group by all
        ),
        cumul as (
            select *, sum(nb) over (partition by annee order by jour) as cumul,
                sum(nb) over (partition by annee) as total
            from jour
        )
        select annee, any_value(total) as total,
            min(jour) filter (where cumul >= 0.1 * total) as debut,
            min(jour) filter (where cumul >= 0.5 * total) as milieu,
            min(jour) filter (where cumul >= 0.9 * total) as fin
        from cumul group by annee order by annee
        """
    )
    if not saisons:
        return None
    return {
        "annees": [s["annee"] for s in saisons],
        "noms": [
            str(s["annee"]) if zone == "nord" else f"{s['annee']}-{(s['annee'] + 1) % 100:02d}"
            for s in saisons
        ],
        **{c: [int(s[c]) for s in saisons] for c in ("debut", "milieu", "fin", "total")},
    }


def saisons_france(pub: Publication, completes: set[tuple[str, int]]) -> dict[str, Any] | None:
    """Saison estivale de la France métropolitaine, année par année, pour un satellite.

    Même règle que agg_saison_region_annee, à l'échelle de la France : début le jour où le
    cumul des mailles en feu de l'été atteint 10 %, milieu à 50 %, fin à 90 % ; `total` :
    mailles-jours en feu de l'été (environ des km², l'intensité de la saison). Sans les
    brûlages (agricoles, écobuages, isolés), comme la carte de chaleur par défaut : en 2003,
    les brûlages de chaumes faisaient la moitié des mailles-jours MODIS de l'été. Un seul
    instrument (homogène dans le temps) : celui qui couvre le plus de saisons complètes,
    MODIS à égalité. Seules les saisons complètes (`completes`) sont retenues.
    """
    lignes = pub.lignes(
        f"""
        with jour as (
            select d.instrument, year(d.date_acquisition) as annee, d.date_acquisition as jour,
                count(distinct d.maille_id) as nb
            from fct_detections as d
            join dim_regions as r using (code_region)
            left join fct_mailles_jours as m using (maille_id, date_acquisition)
            left join agg_episodes as e using (episode_id)
            where d.est_feu_probable and r.est_metropole and d.instrument in ('MODIS', 'VIIRS')
                and month(d.date_acquisition) between {MOIS_ETE[0]} and {MOIS_ETE[1]}
                and coalesce(e.type_feu, '') not in ({BRULAGES})
            group by all
        ),
        cumul as (
            select *,
                sum(nb) over (partition by instrument, annee order by jour) as cumul,
                sum(nb) over (partition by instrument, annee) as total
            from jour
        )
        select instrument, annee, any_value(total) as total,
            dayofyear(min(jour) filter (where cumul >= 0.1 * total)) as debut,
            dayofyear(min(jour) filter (where cumul >= 0.5 * total)) as milieu,
            dayofyear(min(jour) filter (where cumul >= 0.9 * total)) as fin
        from cumul
        group by all
        order by instrument, annee
        """
    )
    par_instrument: dict[str, list[dict[str, Any]]] = {}
    for ligne in lignes:
        if (ligne["instrument"], ligne["annee"]) in completes:
            par_instrument.setdefault(ligne["instrument"], []).append(ligne)
    if not par_instrument:
        return None
    instrument = max(par_instrument, key=lambda i: (len(par_instrument[i]), i == "MODIS"))
    saisons = par_instrument[instrument]
    if len(saisons) < MIN_ANNEES_TENDANCE:
        return None
    return {
        "instrument": instrument,
        "annees": [s["annee"] for s in saisons],
        "debut": [s["debut"] for s in saisons],
        "milieu": [s["milieu"] for s in saisons],
        "fin": [s["fin"] for s in saisons],
        "total": [s["total"] for s in saisons],
    }


def resume_bandes(bandes: dict[str, Any]) -> str:
    """Une phrase : date habituelle du début de saison, première moitié puis seconde."""
    annees, debuts = bandes["annees"], bandes["debut"]
    moitie = len(annees) // 2
    d1, d2 = statistics.median(debuts[:moitie]), statistics.median(debuts[moitie:])
    p1, p2 = (
        str(a) if a == b else f"{a}-{b}"
        for a, b in ((annees[0], annees[moitie - 1]), (annees[moitie], annees[-1]))
    )
    phrase = (
        f"En France métropolitaine, la saison démarrait d'habitude vers le "
        f"{graphiques.jour_lisible(round(d1))} en {p1}, vers le "
        f"{graphiques.jour_lisible(round(d2))} en {p2}"
    )
    ecart = d2 - d1
    if round(ecart):
        phrase += f" : {graphiques.ecart_lisible(ecart)}"
    phrase += "" if phrase.endswith(".") else "."  # « juil. » porte son point
    if "total" in bandes:
        # À 10 % près, deux saisons sont à égalité : un satellite à 1 km ne les départage pas.
        haut = max(bandes["total"])
        tetes = [str(a) for a, t in zip(annees, bandes["total"], strict=True) if t >= 0.9 * haut]
        if len(tetes) == 1:
            phrase += f" Saison la plus intense : {tetes[0]}."
        else:
            phrase += (
                f" Saisons les plus intenses, à égalité : {', '.join(tetes[:-1])} et {tetes[-1]}."
            )
    return phrase


def _vues_chaleur(
    par_mois: list[dict[str, Any]],
    regions_metro: list[str],
    jours_couverts: dict[date, int],
) -> list[dict[str, Any]]:
    """Vues de la carte de chaleur région x mois : l'année type, puis chaque année.

    L'année type fait la moyenne de chaque mois sur les années où il a été entièrement
    collecté ; elle n'apparaît qu'à partir de deux années pour au moins un mois. Pour une
    année, un mois sans collecte reste vide et un mois collecté en partie le dit au survol.
    Chaque vue montre d'abord les feux sans écobuages ni brûlages.
    """
    vegetation = "nb_mailles_jours_vegetation"
    valeurs = {(r["mois"], r["nom_region"]): r for r in par_mois}
    vues = []

    complets = [r for r in par_mois if r["est_mois_complet"]]
    nb_annees: dict[int, set[int]] = {}
    for r in complets:
        nb_annees.setdefault(r["mois"].month, set()).add(r["mois"].year)
    if nb_annees and max(len(a) for a in nb_annees.values()) >= 2:

        def moyennes(colonne: str) -> list[list[float | None]]:
            totaux: dict[tuple[int, str], float] = {}
            for r in complets:
                cle = (r["mois"].month, r["nom_region"])
                totaux[cle] = totaux.get(cle, 0) + r[colonne]
            return [
                [
                    round(totaux.get((m, reg), 0) / len(nb_annees[m]), 1)
                    if m in nb_annees
                    else None
                    for m in range(1, 13)
                ]
                for reg in regions_metro
            ]

        notes = [
            [f"<br>moyenne sur {len(nb_annees.get(m, ()))} ans" for m in range(1, 13)]
            for _ in regions_metro
        ]
        annees = sorted({a for ans in nb_annees.values() for a in ans})
        vues.append(
            {
                "nom": "moyenne",
                "titre": f"Année type ({annees[0]}-{annees[-1]})",
                "libelle": "km² en feu par an (moyenne)",
                "z": moyennes(vegetation),
                "z_tous": moyennes("nb_mailles_jours"),
                "notes": notes,
            }
        )

    for annee in sorted({m.year for m in jours_couverts}, reverse=True):
        mois = [date(annee, m, 1) for m in range(1, 13)]

        def grille(colonne: str, mois: list[date] = mois) -> list[list[float | None]]:
            return [
                [
                    (valeurs[(m, reg)][colonne] if (m, reg) in valeurs else 0)
                    if jours_couverts.get(m)
                    else None
                    for m in mois
                ]
                for reg in regions_metro
            ]

        note = [
            f"<br>collecté {jours_couverts[m]} jours sur {_jours_dans_mois(m)}"
            if 0 < jours_couverts.get(m, 0) < _jours_dans_mois(m)
            else ""
            for m in mois
        ]
        vues.append(
            {
                "nom": str(annee),
                "titre": str(annee),
                "libelle": "km² en feu",
                "z": grille(vegetation),
                "z_tous": grille("nb_mailles_jours"),
                "notes": [note for _ in regions_metro],
            }
        )
    return vues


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
            e.nb_detections, e.latitude, e.longitude, e.nom_departement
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
        "jours_flux": alertes.JOURS_FLUX,
        "flux": alertes.FICHIER_FLUX,
        "lien_carte": alertes.lien_carte,
    }


# Du plus bas au plus haut : l'indice sert de classe sur la carte.
NIVEAUX_RISQUE = [libelle for _, libelle in reversed(risque_jour.NIVEAUX)]  # les mêmes partout


# Ce que valent les niveaux : chaque année de 2016 à 2026 prédite par un modèle entraîné sur les
# années précédentes seulement. Mesuré le 23/12/2026, à refaire si le modèle ou les seuils
# changent. (niveau, départements-jours, départs attendus, départs observés, fréquence observée)
CALIBRATION = (
    ("Faible", 375_703, 16.8, 23, "1 sur 16 000"),
    ("Modéré", 6_219, 13.8, 19, "1 sur 330"),
    ("Élevé", 2_221, 21.3, 11, "1 sur 200"),
    ("Très élevé", 721, 36.7, 17, "1 sur 40"),
)

# Australie : même test, années 2020 à 2026, mesuré le 24/12/2026.
CALIBRATION_AUSTRALIE = (
    ("Faible", 113_628, 469.8, 469, "1 sur 240"),
    ("Modéré", 23_436, 955.3, 957, "1 sur 24"),
    ("Élevé", 5_974, 1022.6, 1_042, "1 sur 6"),
    ("Très élevé", 2_255, 988.5, 1_088, "1 sur 2"),
)


def _une_chance_sur(p: float) -> str:
    """0,0021 -> « 1 sur 480 » (2 chiffres significatifs, plus lisible qu'un pourcentage)."""
    if p <= 0:
        return "moins de 1 sur 1 000 000"
    n = 1 / p
    if n < 1.5:
        return "presque certain"
    puissance = 10 ** max(0, len(str(int(n))) - 2)
    return "1 sur " + f"{int(round(n / puissance) * puissance):,}".replace(",", "\u202f")


def _statut_jour(jour: date, calcule_le: datetime, aujourd_hui: date) -> str:
    """« prevision » après le jour du dernier calcul, « annonce » s'il a été noté au plus tard
    ce jour-là, « recalcule » s'il a été noté après coup."""
    if jour > aujourd_hui:
        return "prevision"
    return "annonce" if calcule_le.date() <= jour else "recalcule"


def prevision(pub: Publication) -> dict[str, Any]:
    """Risque de départ d'un grand feu naturel par département, pour chaque jour noté.

    Le jour affiché d'abord est celui du dernier calcul ; les autres sont écrits dans la page
    (bloc JSON) et prediction.js les affiche au choix, sans appel réseau."""
    base = {"periode": periode(pub), "niveaux": NIVEAUX_RISQUE, "jour": None}
    if not pub.a_table("risque_jour"):
        return base
    toutes = pub.lignes(
        """
        select r.*, d.nom_departement
        from risque_jour as r
        left join dim_departements as d using (code_departement)
        order by r.jour, r.probabilite desc, r.code_departement
        """
    )
    if not toutes:
        return base
    aujourd_hui = max(ligne["calcule_le"] for ligne in toutes).date()
    jours = sorted({ligne["jour"] for ligne in toutes})
    jour = max((j for j in jours if j <= aujourd_hui), default=jours[0])
    par_jour: dict[str, dict[str, Any]] = {}
    for ligne in toutes:
        ligne["chance"] = _une_chance_sur(ligne["probabilite"])
        ligne["classe"] = NIVEAUX_RISQUE.index(ligne["niveau"])
        j = par_jour.setdefault(
            ligne["jour"].isoformat(),
            {
                "calcule": ligne["calcule_le"].date().isoformat(),
                "modele": ligne["modele_entraine_le"].date().isoformat()
                if ligne["modele_entraine_le"]
                else None,
                "statut": _statut_jour(ligne["jour"], ligne["calcule_le"], aujourd_hui),
                "prevue": False,
                "d": [],
            },
        )
        j["prevue"] = j["prevue"] or bool(ligne["meteo_prevue"])
        j["d"].append(
            [
                ligne["code_departement"],
                ligne["classe"],
                float(f"{ligne['probabilite']:.3g}"),
                *(
                    None if ligne[k] is None else round(float(ligne[k]), 1)
                    for k in (
                        "temperature_max_c",
                        "vent_max_kmh",
                        "humidite_min_pct",
                        "pluie_30j_mm",
                        "jours_sans_pluie",
                    )
                ),
            ]
        )
    lignes = [ligne for ligne in toutes if ligne["jour"] == jour]
    comptes = {n: sum(1 for ligne in lignes if ligne["niveau"] == n) for n in NIVEAUX_RISQUE}
    departements = pub.lignes(
        "select code_departement, nom_departement, geometrie_geojson from dim_departements "
        "where est_metropole"
    )
    contours = carto.collection_departements(departements)
    carte_ = graphiques.carte_niveaux(
        contours,
        {ligne["code_departement"]: ligne["classe"] for ligne in lignes},
        NIVEAUX_RISQUE,
        {
            ligne["code_departement"]: f"Risque {ligne['niveau'].lower()} ({ligne['chance']})"
            for ligne in lignes
        },
    )
    return {
        **base,
        "jour": jour,
        "aujourd_hui": aujourd_hui,
        "premier_jour": jours[0],
        "dernier_jour": jours[-1],
        "statut": par_jour[jour.isoformat()]["statut"],
        "calcule_le": lignes[0]["calcule_le"],
        "modele_entraine_le": lignes[0]["modele_entraine_le"],
        "meteo_prevue": any(ligne["meteo_prevue"] for ligne in lignes),
        "lignes": lignes,
        "comptes": comptes,
        "calibration": CALIBRATION_AUSTRALIE if courant().nord else CALIBRATION,
        "seuils": {
            libelle: _une_chance_sur(seuil) for seuil, libelle in risque_jour.niveaux_courants()
        },
        "carte": graphiques.html(carte_, "carte-risque", fixe=True),
        "donnees_risque": {
            "aujourdHui": aujourd_hui.isoformat(),
            "niveaux": NIVEAUX_RISQUE,
            "noms": {d["code_departement"]: d["nom_departement"] for d in departements},
            "jours": par_jour,
        },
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
        select plateforme, instrument, min(date_acquisition) as depuis, count(*) as nb
        from fct_detections group by all order by depuis
        """
    )
    return {
        "periode": periode(pub),
        "exclusions": exclusions,
        "capteurs": capteurs,
        "seuil_grand_feu": courant().seuil,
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
    figure_capteurs = None
    if par_capteur:
        jours = sorted({r["jour"] for r in par_capteur})
        valeurs = {(r["jour"], r["produit_firms"]): r["nb_detections"] for r in par_capteur}
        noms = sorted({r["produit_firms"] for r in par_capteur})
        # Un jour non interrogé pour un capteur reste vide (None), il n'est pas compté à zéro.
        series: dict[str, list[float | None]] = {
            n: [valeurs.get((j, n)) for j in jours] for n in noms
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
        "controles_a_surveiller": controles,
        "nb_controles": pub.valeur("select count(*) from obs_controles"),
        "controles_reussis": build.get("pass", 0),
        "controles_alertes": build.get("warn", 0),
    }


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
        ligne["taux"] = _taux(ligne["nb_vus"], ligne["nb"])
        ligne["taux_terrain"] = _taux(ligne["nb_terrain_vus"], ligne["nb_terrain"])
        ligne["taux_hasard"] = _taux(ligne["nb_hasard"], ligne["nb_temoins"])
    for c in classes:
        c["classe"] = CLASSES_AUSTRALIE[c["ordre"]]
    fiables = [c for c in classes if c["nb"] >= MIN_FEUX_PAR_CLASSE]
    return {
        **base,
        "total": total,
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


def _taux(vus: int, total: int) -> float | None:
    return round(100 * vus / total, 1) if total else None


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
        c["taux"] = _taux(c["nb_vus"], c["nb_feux"])
        c["taux_modis"] = _taux(c["nb_vus_modis"], c["nb_feux"])
        c["taux_viirs"] = _taux(c["nb_vus_viirs"], c["nb_feux_periode_viirs"])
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
        a["taux"] = _taux(a["nb_vus"], a["nb_feux"])
        a["taux_grands"] = _taux(a["nb_grands_vus"] or 0, a["nb_grands"] or 0)
        a["part_surface_vue"] = _taux(a["surface_vue_ha"], a["surface_ha"] or 0)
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
        effis[f"taux_{cle}"] = _taux(effis[f"nb_vus_{cle}"], effis["nb_feux"])
    effis["taux"] = _taux(effis["nb_vus"], effis["nb_feux"])
    effis["seuil_ha"] = SEUIL_EFFIS_HA
    fiables = [c for c in classes if c["fiable"]]
    annees_grands = [a for a in annees if a["nb_grands"]]
    return {
        "periode": periode(pub),
        "total": total,
        "taux_global": _taux(total["nb_vus"], total["nb_localises"]),
        "part_surface_vue": _taux(total["surface_vue_ha"], total["surface_ha"]),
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
        "prediction_australie.html.j2",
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
