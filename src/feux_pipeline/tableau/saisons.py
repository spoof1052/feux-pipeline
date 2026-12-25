"""Page « Saisons » : carte de chaleur par mois, début et fin de chaque saison."""

from __future__ import annotations

import statistics
from datetime import date
from typing import Any

from feux_pipeline.tableau import graphiques
from feux_pipeline.tableau.commun import BRULAGES, jours_absents, periode
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import MOIS_ETE
from feux_pipeline.tableau.graphiques import MOIS_AXE
from feux_pipeline.tableau.pays import courant

# Nombre minimal d'années complètes pour tracer le début de saison d'une région.
MIN_ANNEES_TENDANCE = 2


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
                "Départs pour 1 000 jours (juin-oct.)",
                ",.1f",
            ),
            "secheresse-grands-feux",
        )
        if saison_
        else None,
    }


def _lignes_bandes(bandes: dict[str, Any]) -> list[dict[str, Any]]:
    """Le tableau sous le graphique des bandes : dates lisibles et total de chaque saison."""
    return [
        {
            "nom": nom,
            **{c: graphiques.jour_lisible(j) for c, j in zip(BORNES, js, strict=True)},
            "total": total,
        }
        for nom, *js, total in zip(
            bandes.get("noms", bandes["annees"]),
            *(bandes[c] for c in BORNES),
            bandes["total"],
            strict=True,
        )
    ]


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
            "lignes": _lignes_bandes(bandes),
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
    for jour in jours_absents(pub):  # interrogés, mais sans réponse du satellite
        collectes[jour.replace(day=1)] = collectes.get(jour.replace(day=1), 1) - 1
    chaleur, annees_chaleur, tableau = None, [], None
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
        tableau = {
            "titre": vues[0]["titre"],
            "mois": MOIS_AXE,
            "lignes": list(zip(lignes_chaleur, vues[0]["z"], strict=True)),
        }
    return {"chaleur": chaleur, "annees_chaleur": annees_chaleur, "tableau_chaleur": tableau}


# Saisons australiennes : (premier mois, nombre de mois). Celle du sud passe le 1er janvier.
SAISONS_AUSTRALIE = {"nord": (4, 8), "sud": (10, 6)}


BORNES = ("debut", "milieu", "fin")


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
                "lignes": _lignes_bandes(bandes),
            }
    return {
        "periode": periode(pub),
        **chaleur_par_mois(pub),
        "zones": zones,
        "jours_absents": jours_absents(pub),
    }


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
