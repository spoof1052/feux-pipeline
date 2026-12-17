"""Pages du tableau de bord : chaque fonction interroge la publication et prépare le contexte
de son gabarit. Pour ajouter une analyse, écrire une fonction et l'ajouter à `PAGES`.

Toutes les mesures portent sur les **feux probables** (confiance suffisante, hors sites
industriels persistants), comme les agrégats de la couche métier.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import Any

from feux_pipeline import risque_jour
from feux_pipeline.tableau import alertes, carto, exploration, graphiques
from feux_pipeline.tableau.donnees import Publication

# Nombre minimal d'années complètes pour tracer le début de saison d'une région.
MIN_ANNEES_TENDANCE = 2
# Nombre minimal de saisons pour donner une pente (jours par décennie) : en dessous, une
# seule année atypique suffit à la faire basculer.
MIN_ANNEES_PENTE = 10
# Au-delà de cette durée, l'accueil passe d'une barre par jour à une ligne par mois.
JOURS_MAX_SERIE_QUOTIDIENNE = 400
# La chronologie mois par mois de la page saison se limite aux derniers mois : sur 25 ans,
# 300 colonnes deviendraient illisibles. Le profil saisonnier résume tout l'historique.
MOIS_CHRONOLOGIE = 24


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
        geojson, {d["code_departement"]: d["mailles"] for d in par_dep}, "km² en feu"
    )

    if per["nb_jours"] > JOURS_MAX_SERIE_QUOTIDIENNE:
        serie, jours, annees_serie = _serie_longue(pub)
    else:
        par_jour = {
            r["date_acquisition"]: r["mailles"]
            for r in pub.lignes(
                "select date_acquisition, sum(nb_mailles_feu) as mailles "
                "from agg_feux_jour_departement group by date_acquisition"
            )
        }
        les_jours = _jours(per["debut"], per["fin"]) if per["debut"] else []
        serie = graphiques.html(
            graphiques.serie_quotidienne(
                les_jours, [par_jour.get(j, 0) for j in les_jours], "km² en feu"
            ),
            "serie-quotidienne",
        )
        jours = [{"jour": j, "mailles": par_jour.get(j, 0)} for j in les_jours]
        annees_serie = []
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
        "nb_mailles_jours": sum(d["mailles"] for d in par_dep),
        "premier_departement": premier_departement(pub),
        "filtres": exploration.donnees_filtres(pub),
        "bdiff": resume_bdiff(pub),
        "carte": graphiques.html(carte, "carte-departements"),
        "serie": serie,
        "jours": jours,
        "annees_serie": annees_serie,
    }


# Saison estivale (juin à octobre), comme dans agg_saison_region_annee.
MOIS_ETE = (6, 10)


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


def _serie_longue(pub: Publication) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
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
    )
    if not lignes:
        return "", [], []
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
    return graphiques.html(figure, "serie-annuelle"), [], tableau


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
            (select max(m.frp_total_mw) from fct_mailles_jours as m
                where m.code_departement = d.code_departement) as frp_max_mw,
            round(100 * coalesce(sum(a.nb_mailles_feu) filter (
                where month(a.date_acquisition) between 6 and 10), 0)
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


MOIS_COURTS = (
    *("janv.", "févr.", "mars", "avr.", "mai", "juin"),
    *("juil.", "août", "sept.", "oct.", "nov.", "déc."),
)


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
    # 1. Carte de chaleur région x mois. Par défaut sans écobuages ni brûlages agricoles
    # (colonnes absentes d'une publication antérieure : pas de filtre).
    colonnes = {
        c[0] for c in pub.con.execute("select * from agg_feux_mois_region limit 0").description
    }
    filtre = {"nb_mailles_jours_ecobuage", "nb_mailles_jours_agricole"} <= colonnes
    retires = "m.nb_mailles_jours_ecobuage + m.nb_mailles_jours_agricole" if filtre else "0"
    par_mois = pub.lignes(
        f"""
        select m.mois, r.nom_region, m.nb_mailles_jours, m.nb_jours_couverts, m.est_mois_complet,
            greatest(m.nb_mailles_jours - ({retires}), 0) as nb_mailles_jours_vegetation
        from agg_feux_mois_region as m
        join dim_regions as r using (code_region)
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
    chaleur = None
    mois_couverts: list[dict[str, Any]] = []
    if par_mois:
        mois = _mois_entre(min(r["mois"] for r in par_mois), max(r["mois"] for r in par_mois))
        mois = mois[-MOIS_CHRONOLOGIE:]
        valeurs = {(r["mois"], r["nom_region"]): r["nb_mailles_jours"] for r in par_mois}
        vegetation = {
            (r["mois"], r["nom_region"]): r["nb_mailles_jours_vegetation"] for r in par_mois
        }
        # Les mois avec des feux portent leur couverture ; les autres, celle de la collecte.
        couverture_feux = {r["mois"]: r["nb_jours_couverts"] for r in par_mois}
        jours_couverts = {m: max(collectes.get(m, 0), couverture_feux.get(m, 0)) for m in mois}
        etiquettes = [
            f"{MOIS_COURTS[m.month - 1]} {m.year}"
            + ("" if jours_couverts[m] >= _jours_dans_mois(m) else " *")
            for m in mois
        ]

        def grille(v: dict[tuple[date, str], int]) -> list[list[float | None]]:
            return [
                [v.get((m, reg), 0) if jours_couverts[m] else None for m in mois]
                for reg in regions_metro
            ]

        figure = (
            graphiques.carte_chaleur(
                etiquettes,
                regions_metro,
                grille(vegetation),
                "km² en feu",
                z_tous=grille(valeurs),
            )
            if filtre
            else graphiques.carte_chaleur(etiquettes, regions_metro, grille(valeurs), "km² en feu")
        )
        chaleur = graphiques.html(figure, "chaleur-mois-regions")
        mois_couverts = [{"mois": m, "jours": jours_couverts[m]} for m in mois]
    profil = _profil_saisonnier(par_mois, regions_metro, filtre)

    # 2. Début de la saison estivale, année par année.
    lignes = pub.lignes(
        """
        select s.*, r.nom_region
        from agg_saison_region_annee as s
        join dim_regions as r using (code_region)
        order by r.nom_region, s.annee
        """
    )
    saisons_completes = sorted({r["annee"] for r in lignes if r["est_saison_complete"]})
    figures, pentes = [], []
    # Même échelle pour toutes les régions : sinon l'œil compare des pentes qui ne sont pas
    # à la même échelle.
    retenus = [r for r in lignes if r["est_saison_complete"] and r["jour_debut_saison"] is not None]
    plage = (
        (min(r["jour_debut_saison"] for r in retenus), max(r["jour_debut_saison"] for r in retenus))
        if retenus
        else None
    )
    etendue = (saisons_completes[0], saisons_completes[-1]) if saisons_completes else None
    if len(saisons_completes) >= MIN_ANNEES_TENDANCE:
        for region in sorted({r["nom_region"] for r in lignes}):
            series: dict[str, tuple[list[int], list[int]]] = {}
            for instrument in ("MODIS", "VIIRS"):
                points = [
                    r
                    for r in lignes
                    if r["nom_region"] == region
                    and r["instrument"] == instrument
                    and r["est_saison_complete"]
                    and r["jour_debut_saison"] is not None
                ]
                if len(points) < MIN_ANNEES_TENDANCE:
                    continue
                annees = [p["annee"] for p in points]
                jours = [p["jour_debut_saison"] for p in points]
                series[instrument] = (annees, jours)
                if len(points) >= MIN_ANNEES_PENTE:
                    pentes.append(
                        {
                            "region": region,
                            "instrument": instrument,
                            "nb_saisons": len(points),
                            "premiere": annees[0],
                            "derniere": annees[-1],
                            "pente": round(pente_par_decennie(annees, jours), 1),
                        }
                    )
            if series:
                fig = graphiques.debut_saison(
                    series, region, plage, etendue, min_tendance=MIN_ANNEES_PENTE
                )
                code = next(r["code_region"] for r in lignes if r["nom_region"] == region)
                figures.append({"region": region, "html": graphiques.html(fig, f"saison-{code}")})
    return {
        "periode": periode(pub),
        "secheresse": secheresse(pub),
        "chaleur": chaleur,
        "mois_couverts": mois_couverts,
        "mois_chronologie": MOIS_CHRONOLOGIE,
        "profil": profil,
        "filtre_ecobuages": filtre,
        "lignes": lignes,
        "saisons_completes": saisons_completes,
        "min_annees": MIN_ANNEES_TENDANCE,
        "min_annees_pente": MIN_ANNEES_PENTE,
        "figures": figures,
        "pentes": sorted(pentes, key=lambda p: (p["instrument"], p["pente"])),
        "points_pentes": graphiques.html(graphiques.points_pentes(pentes), "pentes-regions")
        if pentes
        else None,
    }


def pente_par_decennie(annees: list[int], jours: list[int]) -> float:
    """Pente de la droite des moindres carrés, en jours par décennie.

    Négative : la saison commence plus tôt d'année en année. C'est une description, pas un
    test statistique : la variabilité d'une année à l'autre est grande.
    """
    n = len(annees)
    if n < 2:
        raise ValueError("Il faut au moins deux années")
    mx, my = sum(annees) / n, sum(jours) / n
    sxx = sum((x - mx) ** 2 for x in annees)
    if sxx == 0:
        raise ValueError("Années toutes identiques")
    sxy = sum((x - mx) * (y - my) for x, y in zip(annees, jours, strict=True))
    return sxy / sxx * 10


def _profil_saisonnier(
    par_mois: list[dict[str, Any]], regions_metro: list[str], filtre: bool = False
) -> dict[str, Any] | None:
    """Région x mois de l'année, en moyenne sur les mois entièrement collectés.

    Résume tout l'historique en une figure : quels mois brûlent, dans quelle région.
    N'apparaît qu'à partir de deux années collectées pour au moins un mois. Avec `filtre`,
    la figure montre d'abord les feux sans écobuages ni brûlages agricoles.
    """
    complets = [r for r in par_mois if r["est_mois_complet"]]
    nb_annees: dict[int, set[int]] = {}
    for r in complets:
        nb_annees.setdefault(r["mois"].month, set()).add(r["mois"].year)
    if not nb_annees or max(len(a) for a in nb_annees.values()) < 2:
        return None

    def moyennes(colonne: str) -> list[list[float | None]]:
        totaux: dict[tuple[int, str], float] = {}
        for r in complets:
            cle = (r["mois"].month, r["nom_region"])
            totaux[cle] = totaux.get(cle, 0) + r[colonne]
        return [
            [
                round(totaux.get((m, reg), 0) / len(nb_annees[m]), 1) if m in nb_annees else None
                for m in range(1, 13)
            ]
            for reg in regions_metro
        ]

    libelle = "km² en feu par an (moyenne)"
    figure = (
        graphiques.carte_chaleur(
            list(MOIS_COURTS),
            regions_metro,
            moyennes("nb_mailles_jours_vegetation"),
            libelle,
            z_tous=moyennes("nb_mailles_jours"),
        )
        if filtre
        else graphiques.carte_chaleur(
            list(MOIS_COURTS), regions_metro, moyennes("nb_mailles_jours"), libelle
        )
    )
    return {
        "html": graphiques.html(figure, "profil-saisonnier"),
        "annees_par_mois": [
            {"mois": MOIS_COURTS[m - 1], "annees": len(nb_annees.get(m, ()))} for m in range(1, 13)
        ],
    }


JOURS_CARTE = 30  # la carte montre les détections des 30 derniers jours publiés
# Grille de la carte : vue de loin, les mailles-jours en feu sont comptées dans des carrés
# de 0,15° (~15 km) ; à partir de ce zoom, chaque maille de 1 km apparaît.
PAS_GRILLE = 0.15
ZOOM_GRILLE_FINE = 7.5
BORNES_GRILLE = (2, 5, 15, 50)  # classes fixes : 1, 2-4, 5-14, 15-49, 50 et plus
# Plus soutenue que celle des départements en bas de l'échelle : la classe « 1 maille-jour »,
# la plus fréquente, doit rester visible sur le plan clair.
COULEURS_GRILLE = ("#fdba74", "#fb923c", "#ea580c", "#c2410c", "#7c2d12")


def _infobulle(p: dict[str, Any]) -> str:
    """Texte de l'info-bulle d'une détection (HTML échappé)."""
    statut = "Feu probable" if p["est_feu_probable"] else f"Écartée : {p['motif_exclusion']}"
    if p.get("site_industriel_proche"):
        statut += f" ({p['site_industriel_proche']})"
    if p.get("libelle_episode"):
        statut += f" · feu {p['libelle_episode']}"
    pixel = ""
    if p["taille_pixel_scan_km"] and p["taille_pixel_trace_km"]:
        pixel = (
            f"<br>Pixel au sol : {p['taille_pixel_scan_km'] * 1000:.0f} m"
            f" \N{MULTIPLICATION SIGN} {p['taille_pixel_trace_km'] * 1000:.0f} m"
        )
    frp = "" if p["frp_mw"] is None else f"<br>Puissance : {p['frp_mw']:.1f} MW".replace(".", ",")
    lignes = [
        f"<b>{escape(statut)}</b>",
        f"{p['acquis_le_utc']:%d/%m/%Y %H:%M} UTC",
        f"{escape(p['plateforme'])} ({escape(p['instrument'])}),"
        f" confiance {escape(p['classe_confiance'])}",
        f"{escape(p['nom_departement'])} ({escape(p['code_departement'])})",
        f"{p['latitude']:.4f}, {p['longitude']:.4f}".replace(".", ","),
    ]
    return "<br>".join(lignes) + frp + pixel


def nom_court_episode(e: dict[str, Any]) -> str:
    """« Lozère, 7-8 déc. » : assez précis pour distinguer deux épisodes du même mois."""
    debut, fin = e["date_debut"], e["date_fin"]
    mois_fin = MOIS_COURTS[fin.month - 1]
    if debut == fin:
        jours = f"{debut.day} {mois_fin}"
    elif (debut.year, debut.month) == (fin.year, fin.month):
        jours = f"{debut.day}\N{EN DASH}{fin.day} {mois_fin}"
    else:
        jours = f"{debut.day} {MOIS_COURTS[debut.month - 1]} \N{EN DASH} {fin.day} {mois_fin}"
    return f"{e['nom_departement']}, {jours}"


def carte(pub: Publication) -> dict[str, Any]:
    """Chaque point de feu à la précision du satellite, coloré par épisode."""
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
    for g in episodes:
        g["nom_court"] = nom_court_episode(
            {"nom_departement": g["nom"], "date_debut": g["debut"], "date_fin": g["fin"]}
        )
    ensemble_par_rang = {r: g["g"] for g in episodes for r in g["rangs"]}
    rang_par_episode = {e["episode_id"]: ensemble_par_rang.get(e["rang"]) for e in lignes}

    points = pub.lignes(
        f"""
        select
            f.acquis_le_utc, f.latitude, f.longitude, f.instrument, f.plateforme,
            f.classe_confiance, f.frp_mw, f.taille_pixel_scan_km, f.taille_pixel_trace_km,
            f.est_feu_probable, f.motif_exclusion, f.site_industriel_proche,
            f.code_departement, d.nom_departement, m.episode_id, e.libelle as libelle_episode
        from fct_detections as f
        join dim_departements as d using (code_departement)
        left join fct_mailles_jours as m
            on f.est_feu_probable
            and m.maille_id = f.maille_id
            and m.date_acquisition = f.date_acquisition
        left join agg_episodes as e on e.episode_id = m.episode_id
        where {fenetre}
        order by f.acquis_le_utc
        """
    )
    for p in points:
        for col in (
            "latitude",
            "longitude",
            "frp_mw",
            "taille_pixel_scan_km",
            "taille_pixel_trace_km",
        ):
            p[col] = None if p[col] is None else float(p[col])  # DECIMAL -> float pour le calcul
        p["ensemble"] = rang_par_episode.get(p["episode_id"])
        p["infobulle"] = _infobulle(p)
    contours = carto.collection_departements(
        pub.lignes(
            "select code_departement, nom_departement, geometrie_geojson from dim_departements "
            "where est_metropole"
        )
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
            "emprises": exploration.emprises_departements(contours),
            "departements": {f["id"]: f["properties"]["nom"] for f in contours["features"]},
            "jour_zero": exploration.JOUR_ZERO.isoformat(),
            "seuil": exploration.SEUIL_GRAND_FEU,
            "jours_carte": JOURS_CARTE,
            "grille": {
                "pas": PAS_GRILLE,
                "zoom_fin": ZOOM_GRILLE_FINE,
                "bornes": list(BORNES_GRILLE),
                "couleurs": list(COULEURS_GRILLE),
                "autres": graphiques.AUTRES_EPISODES,
            },
        },
        # Au début de la collecte, la fenêtre de 30 jours n'est pas remplie : on annonce les
        # jours réellement montrés.
        "jours_carte": min(JOURS_CARTE, per["nb_jours"]),
        "nb_points": len(points),
        "nb_probables": sum(1 for p in points if p["est_feu_probable"]),
        "nb_episodes": len({p["episode_id"] for p in points if p["episode_id"]}),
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
        "debut_carte": points[0]["acquis_le_utc"] if points else None,
        "carte": graphiques.html(
            graphiques.carte_points(points, episodes, contours), "carte-points"
        )
        if points
        else None,
    }


def feux_en_cours(pub: Publication) -> dict[str, Any]:
    return {
        "periode": periode(pub),
        **alertes.en_cours(pub),
        "seuils": {"vegetation": alertes.SEUIL_VEGETATION, "tous": alertes.SEUIL_TOUS},
        "jours_flux": alertes.JOURS_FLUX,
        "flux": alertes.FICHIER_FLUX,
        "lien_carte": alertes.lien_carte,
    }


# Du plus bas au plus haut : l'indice sert de classe sur la carte.
NIVEAUX_RISQUE = [libelle for _, libelle in reversed(risque_jour.NIVEAUX)]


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
        "seuils": {libelle: _une_chance_sur(seuil) for seuil, libelle in risque_jour.NIVEAUX},
        "carte": graphiques.html(carte_, "carte-risque"),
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
        "seuil_grand_feu": exploration.SEUIL_GRAND_FEU,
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


# En dessous de ce nombre de feux, un taux par classe de surface ne veut rien dire.
MIN_FEUX_PAR_CLASSE = 20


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


def recherche(pub: Publication) -> dict[str, Any]:
    """Question 4 : y a-t-il eu des feux près de chez moi ?"""
    contours = carto.collection_departements(
        pub.lignes(
            "select code_departement, nom_departement, geometrie_geojson from dim_departements "
            "where est_metropole"
        )
    )
    return {
        "periode": periode(pub),
        "nb_communes": pub.valeur("select count(*) from dim_communes"),
        "rayons": RAYONS_KM,
        "rayon_defaut": 5,
        "parametres": {
            "jour_zero": exploration.JOUR_ZERO.isoformat(),
            "taille_tuile": exploration.TAILLE_TUILE,
            "mois_ete": list(exploration.MOIS_ETE),
            "seuil": exploration.SEUIL_GRAND_FEU,
            "couleurs": {"recent": graphiques.ORANGE, "ancien": graphiques.ANCIENS},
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
