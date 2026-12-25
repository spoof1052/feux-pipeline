"""Données des filtres et de la recherche par commune (étape 11).

Le site reste statique : pas de serveur ni de base interrogée en ligne. Les filtres et la
recherche fonctionnent dans le navigateur, sur de petits fichiers JSON préparés ici à partir
de la publication :

- `filtres` (écrit dans les pages) : mailles-jours en feu par année, saison et département,
  quelques milliers de lignes, de quoi refaire la carte et les classements de n'importe
  quelle période ;
- `explorer/mailles/<tuile>.json` : chaque maille-jour en feu, découpée en tuiles de 1° de
  côté. La recherche ne charge que les tuiles autour de la commune, la carte les charge
  toutes pour une année passée ;
- `explorer/communes.json` : nom, département et centre de chaque commune (l'index de la
  recherche) ;
- `explorer/bdiff/<département>.json` : les feux déclarés, commune par commune ;
- `explorer/episodes.json` : les grands feux de chaque année et saison, regroupés en
  ensembles, pour les nommer et les colorer sur la carte.

Les colonnes sont écrites en tableaux parallèles (une liste par colonne) : deux à trois fois
plus léger qu'une liste d'objets.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

from feux_pipeline.tableau import carto, graphiques
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.pays import FRANCE, courant

# Saison estivale (juin à octobre), comme dans agg_saison_region_annee.
MOIS_ETE = (6, 10)
SAISONS = ("tout", "ete", "hors_ete")
JOUR_ZERO = date(2000, 1, 1)  # les dates sont écrites en jours depuis cette date
NB_EPISODES = 4  # toujours nommés, même sous le seuil d'un grand feu
# Un « grand feu » : un épisode d'au moins 5 mailles-jours. Une maille fait environ 1 km²
# (100 ha) : c'est l'ordre de grandeur des feux de 100 ha et plus de la BDIFF. En dessous,
# beaucoup d'écobuages et de brûlages agricoles d'un jour. C'est l'affichage par défaut ;
# chaque page garde une option « tous les feux ».
SEUIL_GRAND_FEU = FRANCE.seuil
# Types de feu que la carte écarte par défaut (case à cocher pour les ajouter), codés dans les
# tuiles : 0 pour les autres feux.
TYPES_ECARTABLES = {"agricole": 1, "écobuage": 2}
# Ensemble de feux : des grands épisodes qui vont ensemble, nommés et colorés comme un seul.
# Deux épisodes sont du même ensemble si leurs centres sont à au plus ENSEMBLE_KM et s'ils
# brûlent à au plus ENSEMBLE_JOURS d'écart (de proche en proche). Exemple : les 24 écobuages
# des Pyrénées-Atlantiques en mars 2026 forment un ensemble, Landiras et La Teste (Gironde,
# juillet 2022, centres à plus de 30 km) restent deux feux.
ENSEMBLE_KM = 30
ENSEMBLE_JOURS = 7
# Deux ensembles à moins de VOISINS_KM l'un de l'autre ne prennent pas la même couleur
# (quand c'est possible : 4 couleurs seulement, lisibles par les daltoniens).
VOISINS_KM = 80
# Contours de la carte des feux, allégés selon l'échelle où on les voit : une région
# remplit la carte à un zoom d'environ 3, un département d'environ 8.
TOLERANCE_REGION = 0.006
TOLERANCE_DEPARTEMENT = 0.002


def nom_tuile(lat: float, lon: float) -> str:
    """Tuile contenant le point : « 44_-1 » pour 44,5° N et 0,9° O avec des tuiles de 1°."""
    taille = courant().taille_tuile
    return f"{math.floor(lat / taille)}_{math.floor(lon / taille)}"


def dans_la_maille(v: float) -> float:
    """Coordonnée arrondie à 3 décimales sans sortir de sa maille de 0,01°.

    La carte retrouve la maille par floor(v * 100) : un simple arrondi ferait passer un
    point du bord (43,0799 -> 43,080) dans la maille voisine. Décalage de 50 m au plus.
    """
    bas = math.floor(v * 100) / 100
    return round(min(max(v, bas + 0.001), bas + 0.009), 3)


def saison_du_mois(mois: int) -> str:
    return "ete" if MOIS_ETE[0] <= mois <= MOIS_ETE[1] else "hors_ete"


def _ecrire(chemin: Path, donnees: Any) -> int:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    texte = json.dumps(donnees, ensure_ascii=False, separators=(",", ":"))
    chemin.write_text(texte, encoding="utf-8")
    return len(texte.encode())


def _arrondi(v: Any) -> float | None:
    return None if v is None else round(float(v), 1)


def donnees_filtres(pub: Publication) -> dict[str, Any]:
    """Mailles-jours par année, saison et département (tous les feux, et les grands feux
    seulement), et le référentiel pour les recalculs.

    Assez petit pour être écrit dans la page (quelques dizaines de Ko) : les filtres
    marchent aussi quand on ouvre le site en local, sans serveur.
    """
    lignes = pub.lignes(
        f"""
        select year(m.date_acquisition) as annee,
            month(m.date_acquisition) between {MOIS_ETE[0]} and {MOIS_ETE[1]} as ete,
            m.code_departement,
            count(*) as mailles,
            count(*) filter (where {courant().grand()}) as grandes,
            sum(m.nb_detections) as detections,
            coalesce(sum(m.nb_detections) filter (
                where {courant().grand()}), 0) as detections_grandes,
            max(m.frp_total_mw) as frp_max,
            max(m.frp_total_mw) filter (where {courant().grand()})
                as frp_max_grandes
        from fct_mailles_jours as m
        left join agg_episodes as e using (episode_id)
        group by all
        order by annee, m.code_departement
        """
    )
    departements = pub.lignes(
        """
        select code_departement, nom_departement, code_region, nom_region, superficie_km2
        from dim_departements where est_metropole order by code_departement
        """
    )
    regions = pub.lignes(
        "select nom_region, superficie_km2 from dim_regions where est_metropole order by nom_region"
    )
    return {
        "annees": sorted({r["annee"] for r in lignes}),
        "a": [r["annee"] for r in lignes],
        "ete": [int(r["ete"]) for r in lignes],
        "dep": [r["code_departement"] for r in lignes],
        "seuil": courant().seuil,
        **({} if courant().code == "france" else {"unite": f" {courant().deps} touchées"}),
        "couleurs": list(graphiques.COULEURS_CARTE),  # mêmes classes que la carte
        "m": [r["mailles"] for r in lignes],
        "g": [r["grandes"] for r in lignes],
        "d": [r["detections"] for r in lignes],
        "dg": [r["detections_grandes"] for r in lignes],
        "frp": [_arrondi(r["frp_max"]) for r in lignes],
        "frpg": [_arrondi(r["frp_max_grandes"]) for r in lignes],
        "departements": {
            d["code_departement"]: {
                "nom": d["nom_departement"],
                "region": d["nom_region"],
                "km2": float(d["superficie_km2"]),
            }
            for d in departements
        },
        "regions": {r["nom_region"]: float(r["superficie_km2"]) for r in regions},
    }


def tuiles_mailles(pub: Publication) -> Iterator[tuple[str, dict[str, list[Any]]]]:
    """Chaque maille-jour en feu, rangée dans sa tuile : (nom, contenu).

    Une bande de latitude à la fois : neuf ans d'Australie ne tiendraient pas en mémoire."""
    bandes = pub.lignes(
        f"select distinct floor(latitude / {courant().taille_tuile}) as b from fct_mailles_jours "
        "order by b"
    )
    for bande in bandes:
        yield from _tuiles_d_une_bande(pub, bande["b"]).items()


def _tuiles_d_une_bande(pub: Publication, bande: float) -> dict[str, dict[str, list[Any]]]:
    lignes = pub.lignes(
        f"""
        select m.latitude, m.longitude,
            cast(m.date_acquisition - date '{JOUR_ZERO.isoformat()}' as integer) as jour,
            m.nb_detections, m.frp_total_mw, coalesce(e.nb_mailles_jours, 1) as taille_episode,
            e.rang, e.type_feu, coalesce({courant().grand()}, false) as grand
        from fct_mailles_jours as m
        left join agg_episodes as e using (episode_id)
        where floor(m.latitude / {courant().taille_tuile}) = {bande}
        order by m.date_acquisition, m.latitude, m.longitude
        """
    )
    tuiles: dict[str, dict[str, list[Any]]] = defaultdict(
        lambda: {"lat": [], "lon": [], "j": [], "n": [], "frp": [], "e": [], "ep": [], "a": []}
    )
    for r in lignes:
        lat, lon = float(r["latitude"]), float(r["longitude"])
        t = tuiles[nom_tuile(lat, lon)]
        t["lat"].append(dans_la_maille(lat))
        t["lon"].append(dans_la_maille(lon))
        t["j"].append(r["jour"])
        t["n"].append(r["nb_detections"])
        t["frp"].append(_arrondi(r["frp_total_mw"]))
        t["e"].append(r["taille_episode"])  # taille de l'épisode : « grand feu » ou non
        t["ep"].append(r["rang"])  # rang de l'épisode : le relie à son nom sur la carte
        t["a"].append(TYPES_ECARTABLES.get(r["type_feu"], 0))  # 1 agricole, 2 écobuage
        if courant().nord:  # le seuil dépend de la région : le navigateur ne peut pas le savoir
            t.setdefault("g", []).append(int(r["grand"]))
    if courant().maille_annees:  # colonnes lues par la carte seulement, qui a ses propres fichiers
        for t in tuiles.values():
            del t["ep"], t["a"]
    return dict(tuiles)


JOURS_RECENTS = 30  # la carte montre par défaut les 30 derniers jours publiés


def carte_par_periode(pub: Publication, maille: float) -> dict[str, dict[str, Any]]:
    """Les feux de la carte, un fichier par période (Australie : trop de mailles pour tout
    charger). `recent` : tous les feux des 30 derniers jours, au km près. `<année>` : les
    grands feux seulement, en cases de `maille` degrés ; `p` compte les km² de la case.

    `d` donne la région de chaque case : la carte n'a pas à la chercher dans les contours."""
    colonnes = f"""cast(m.date_acquisition - date '{JOUR_ZERO.isoformat()}' as integer) as j,
        m.code_departement as d, e.nb_mailles_jours as e, e.rang as ep, count(*) as p,
        ({courant().grand()})::int as g, (e.type_feu = 'agricole')::int as a"""
    source = "from fct_mailles_jours as m join agg_episodes as e using (episode_id)"

    def fichier(filtre: str, pas: float) -> dict[str, Any]:
        lignes = pub.lignes(
            f"""
            select (floor(m.latitude / {pas} + 1e-6) + 0.5) * {pas} as lat,
                (floor(m.longitude / {pas} + 1e-6) + 0.5) * {pas} as lon, {colonnes}
            {source} where {filtre} group by all order by j, ep, lat, lon, d
            """
        )
        decimales = {"lat": 3, "lon": 3}
        return {
            "pas": pas,
            **{
                c: [round(float(r[c]), decimales[c]) if c in decimales else r[c] for r in lignes]
                for c in ("lat", "lon", "j", "d", "e", "ep", "p", "g", "a")
            },
        }

    recents = (
        "m.date_acquisition > "
        f"(select max(date_acquisition) from fct_mailles_jours) - {JOURS_RECENTS}"
    )
    fichiers = {"recent": fichier(recents, 0.01)}
    for r in pub.lignes("select distinct year(date_acquisition) as a from fct_mailles_jours"):
        fichiers[str(r["a"])] = fichier(
            f"year(m.date_acquisition) = {r['a']} and {courant().grand()}",
            maille,
        )
    return fichiers


# Au-delà, les noms ne tiennent plus sur la carte.
MAX_ENSEMBLES = 200


def _precisions(lignes: list[dict[str, Any]]) -> list[str]:
    """Écrit entre parenthèses après le nom d'une localité australienne : « Richmond (VIC) ».

    Deux localités du même nom dans le même État : la région en plus, puis la position si
    elles sont aussi dans la même région."""
    par_etat = Counter((r["nom_commune"], r["code_region"]) for r in lignes)
    par_region = Counter((r["nom_commune"], r["nom_departement"]) for r in lignes)
    textes = []
    for r in lignes:
        texte = r["code_region"]
        if par_etat[r["nom_commune"], r["code_region"]] > 1:
            texte += ", " + (r["nom_departement"] or "?").removesuffix(f" ({r['code_region']})")
        if par_region[r["nom_commune"], r["nom_departement"]] > 1:
            lat, lon = (
                f"{abs(float(r[c])):.2f}".replace(".", ",") for c in ("latitude", "longitude")
            )
            texte += f", {lat}° S {lon}° E"
        textes.append(texte)
    return textes


def index_communes(pub: Publication) -> dict[str, list[Any]]:
    lignes = pub.lignes(
        """
        select c.code_commune, c.nom_commune, c.code_departement, c.latitude, c.longitude,
            d.code_region, d.nom_departement
        from dim_communes as c
        left join dim_departements as d using (code_departement)
        order by c.nom_commune, c.code_commune
        """
    )
    return {
        "code": [r["code_commune"] for r in lignes],
        "nom": [r["nom_commune"] for r in lignes],
        "dep": [r["code_departement"] for r in lignes]
        if courant().code == "france"
        else _precisions(lignes),
        "lat": [round(float(r["latitude"]), 4) for r in lignes],
        "lon": [round(float(r["longitude"]), 4) for r in lignes],
    }


def feux_declares_par_departement(pub: Publication) -> dict[str, dict[str, list[Any]]]:
    """Feux déclarés de métropole, rangés par département, pour la fiche d'une commune."""
    lignes = pub.lignes(
        """
        select code_departement, code_insee, date_alerte, surface_ha, est_vu, nb_detections
        from fct_incendies_declares
        where est_metropole
        order by date_alerte desc, code_insee
        """
    )
    par_dep: dict[str, dict[str, list[Any]]] = defaultdict(
        lambda: {"commune": [], "date": [], "ha": [], "vu": [], "n": []}
    )
    for r in lignes:
        d = par_dep[r["code_departement"]]
        d["commune"].append(r["code_insee"])
        d["date"].append(r["date_alerte"].isoformat())
        d["ha"].append(None if r["surface_ha"] is None else round(float(r["surface_ha"]), 2))
        d["vu"].append(bool(r["est_vu"]))
        d["n"].append(r["nb_detections"] or 0)
    return dict(par_dep)


def _distance_km(a: dict[str, Any], b: dict[str, Any]) -> float:
    dy = (a["lat"] - b["lat"]) * 111.2
    dx = (a["lon"] - b["lon"]) * 111.2 * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return math.hypot(dx, dy)


def regrouper(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Range les épisodes en ensembles, le plus grand ensemble d'abord, et les colore.

    Épisode : dictionnaire avec rang, nom (département), debut, fin (dates), mj, n, lat, lon.
    Ensemble : `g` (rang de son plus grand épisode), `rangs` (ses épisodes), nom (départements),
    debut, fin, mj, n, nb (nombre d'épisodes), lat, lon (son plus grand épisode), couleur.
    """
    parent = list(range(len(episodes)))

    def racine(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Triés par début : dès qu'un épisode commence plus de ENSEMBLE_JOURS après la fin de i,
    # les suivants aussi.
    ordre = sorted(range(len(episodes)), key=lambda i: episodes[i]["debut"])
    for x, i in enumerate(ordre):
        a = episodes[i]
        for j in ordre[x + 1 :]:
            b = episodes[j]
            if (b["debut"] - a["fin"]).days > ENSEMBLE_JOURS:
                break
            if _distance_km(a, b) <= ENSEMBLE_KM:
                parent[racine(j)] = racine(i)

    membres: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for i, e in enumerate(episodes):
        membres[racine(i)].append(e)
    groupes = []
    for liste in membres.values():
        liste.sort(key=lambda e: (-e["mj"], e["rang"]))
        deps = list(dict.fromkeys(e["nom"] for e in liste))
        nom = (
            deps[0]
            if len(deps) == 1
            else f"{deps[0]} et {deps[1]}"
            if len(deps) == 2
            else f"{deps[0]} et {len(deps) - 1} autres {courant().deps}"
        )
        groupes.append(
            {
                "g": liste[0]["rang"],
                "rangs": [e["rang"] for e in liste],
                "nom": nom,
                "debut": min(e["debut"] for e in liste),
                "fin": max(e["fin"] for e in liste),
                "mj": sum(e["mj"] for e in liste),
                "n": sum(e["n"] for e in liste),
                "nb": len(liste),
                "lat": liste[0]["lat"],
                "lon": liste[0]["lon"],
            }
        )
    groupes.sort(key=lambda g: (-g["mj"], g["g"]))
    _colorer(groupes)
    return groupes


def _colorer(groupes: list[dict[str, Any]]) -> None:
    """Du plus grand au plus petit : la couleur la moins prise par les voisins, puis la moins
    prise en tout (4 ensembles ou moins ont ainsi 4 couleurs différentes, comme la légende)."""
    couleurs = graphiques.COULEURS_EPISODES
    for k, g in enumerate(groupes):
        prises = [h["couleur"] for h in groupes[:k] if _distance_km(g, h) <= VOISINS_KM]
        toutes = [h["couleur"] for h in groupes[:k]]
        g["couleur"] = min(couleurs, key=lambda c: (prises.count(c), toutes.count(c)))


def a_nommer(e: dict[str, Any], rang_periode: int) -> bool:
    """Épisode nommé sur la carte : un grand feu, ou l'un des 4 plus grands de la période."""
    return e["mj"] >= courant().seuil_de(e.get("dep")) or rang_periode <= NB_EPISODES


def grands_episodes(pub: Publication) -> dict[str, list[dict[str, Any]]]:
    """Ensembles de grands feux de chaque année, par saison (« 2022-ete », « 2022-tout »)."""
    lignes = pub.lignes(
        """
        select rang, nom_departement, code_departement, date_debut, date_fin, nb_mailles_jours,
            nb_detections, latitude, longitude
        from agg_episodes
        order by nb_mailles_jours desc, date_debut
        """
    )
    par_cle: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in lignes:
        debut, fin = e["date_debut"], e["date_fin"]
        saison = saison_du_mois(debut.month)
        fiche = {
            "rang": e["rang"],
            "nom": e["nom_departement"],
            "dep": e["code_departement"],
            "debut": e["date_debut"],
            "fin": e["date_fin"],
            "mj": e["nb_mailles_jours"],
            "n": e["nb_detections"],
            "lat": round(float(e["latitude"]), 4),
            "lon": round(float(e["longitude"]), 4),
        }
        # Un feu à cheval sur deux années est nommé dans les deux (été austral 2019-20).
        cles = [f"{debut.year}-tout", f"{debut.year}-{saison}"]
        for annee in range(debut.year + 1, fin.year + 1):
            cles += [f"{annee}-tout", f"{annee}-hors_ete"]
        for cle in cles:
            if a_nommer(fiche, len(par_cle[cle]) + 1):
                par_cle[cle].append(fiche)
    return {
        cle: [
            {**g, "debut": g["debut"].isoformat(), "fin": g["fin"].isoformat()}
            for g in regrouper(eps)
        ]
        for cle, eps in par_cle.items()
    }


def _entite(ident: str, nom: str, geojson: str, tolerance: float, **props: Any) -> dict[str, Any]:
    geometrie = json.loads(geojson)
    if tolerance:
        geometrie = carto.simplifier_geometrie(geometrie, tolerance)
    return {
        "type": "Feature",
        "id": ident,
        "properties": {"nom": nom, **props},
        "geometry": carto.orienter_pour_d3(geometrie),
    }


def fonds_de_carte(pub: Publication) -> dict[str, Any]:
    """Contours de la carte des feux : régions et départements de métropole, et les communes
    de chaque département (un fichier par département, chargé quand on zoome dessus)."""
    regions = pub.lignes(
        "select code_region, nom_region, geometrie_geojson from dim_regions "
        "where est_metropole and geometrie_geojson is not null order by code_region"
    )
    deps = pub.lignes(
        "select code_departement, nom_departement, code_region, geometrie_geojson "
        "from dim_departements where est_metropole and geometrie_geojson is not null "
        "order by code_departement"
    )
    communes = pub.lignes(
        "select code_commune, nom_commune, code_departement, contour_carte from dim_communes "
        "where contour_carte is not null order by code_commune"
    )
    par_dep: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in communes:
        par_dep[c["code_departement"]].append(
            # Contour déjà allégé à l'ingestion (feux-bdiff).
            _entite(c["code_commune"], c["nom_commune"], c["contour_carte"], 0)
        )

    def collection(features: list[dict[str, Any]]) -> dict[str, Any]:
        return {"type": "FeatureCollection", "features": features}

    return {
        "regions": collection(
            [
                _entite(r["code_region"], r["nom_region"], r["geometrie_geojson"], TOLERANCE_REGION)
                for r in regions
            ]
        ),
        "departements": collection(
            [
                _entite(
                    d["code_departement"],
                    d["nom_departement"],
                    d["geometrie_geojson"],
                    TOLERANCE_DEPARTEMENT,
                    region=d["code_region"],
                )
                for d in deps
            ]
        ),
        "communes": {dep: collection(f) for dep, f in par_dep.items()},
    }


def ecrire(pub: Publication, dossier: Path) -> dict[str, int]:
    """Écrit les fichiers de l'exploration dans `dossier`. Renvoie leur taille en octets."""
    tailles: dict[str, int] = {}
    tuiles = []
    for nom, contenu in tuiles_mailles(pub):
        tuiles.append(nom)
        tailles[f"mailles/{nom}.json"] = _ecrire(dossier / "mailles" / f"{nom}.json", contenu)
    tailles["mailles/index.json"] = _ecrire(dossier / "mailles" / "index.json", sorted(tuiles))
    tailles["communes.json"] = _ecrire(dossier / "communes.json", index_communes(pub))
    if maille := courant().maille_annees:
        for nom, contenu in carte_par_periode(pub, maille).items():
            tailles[f"carte/{nom}.json"] = _ecrire(dossier / "carte" / f"{nom}.json", contenu)
        for cle, ensembles in grands_episodes(pub).items():
            if cle.endswith("-tout"):
                tailles[f"episodes/{cle}.json"] = _ecrire(
                    dossier / "episodes" / f"{cle}.json", {cle: ensembles[:MAX_ENSEMBLES]}
                )
        fonds = fonds_de_carte(pub)
        for nom in ("regions", "departements"):
            tailles[f"fonds/{nom}.json"] = _ecrire(dossier / "fonds" / f"{nom}.json", fonds[nom])
        return tailles
    for dep, contenu in feux_declares_par_departement(pub).items():
        tailles[f"bdiff/{dep}.json"] = _ecrire(dossier / "bdiff" / f"{dep}.json", contenu)
    tailles["episodes.json"] = _ecrire(dossier / "episodes.json", grands_episodes(pub))
    fonds = fonds_de_carte(pub)
    for nom in ("regions", "departements"):
        tailles[f"fonds/{nom}.json"] = _ecrire(dossier / "fonds" / f"{nom}.json", fonds[nom])
    for dep, contenu in fonds["communes"].items():
        tailles[f"fonds/communes/{dep}.json"] = _ecrire(
            dossier / "fonds" / "communes" / f"{dep}.json", contenu
        )
    return tailles
