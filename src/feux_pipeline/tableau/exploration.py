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
- `explorer/episodes.json` : les plus grands épisodes de chaque année et saison, pour
  nommer les feux sur la carte.

Les colonnes sont écrites en tableaux parallèles (une liste par colonne) : deux à trois fois
plus léger qu'une liste d'objets.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from feux_pipeline.tableau import graphiques
from feux_pipeline.tableau.donnees import Publication

# Saison estivale (juin à octobre), comme dans agg_saison_region_annee.
MOIS_ETE = (6, 10)
SAISONS = ("tout", "ete", "hors_ete")
JOUR_ZERO = date(2000, 1, 1)  # les dates sont écrites en jours depuis cette date
TAILLE_TUILE = 1.0  # degrés
NB_EPISODES = 4  # comme sur la carte des 30 derniers jours
# Un « grand feu » : un épisode d'au moins 5 mailles-jours. Une maille fait environ 1 km²
# (100 ha) : c'est l'ordre de grandeur des feux de 100 ha et plus de la BDIFF. En dessous,
# beaucoup d'écobuages et de brûlages agricoles d'un jour. C'est l'affichage par défaut ;
# chaque page garde une option « tous les feux ».
SEUIL_GRAND_FEU = 5
# Types de feu que la carte écarte par défaut (case à cocher pour les ajouter), codés dans les
# tuiles : 0 pour les autres feux.
TYPES_ECARTABLES = {"agricole": 1, "écobuage": 2}


def nom_tuile(lat: float, lon: float) -> str:
    """Tuile de 1° contenant le point : « 44_-1 » pour 44,5° N et 0,9° O."""
    return f"{math.floor(lat / TAILLE_TUILE)}_{math.floor(lon / TAILLE_TUILE)}"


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
            count(*) filter (where e.nb_mailles_jours >= {SEUIL_GRAND_FEU}) as grandes,
            sum(m.nb_detections) as detections,
            coalesce(sum(m.nb_detections) filter (
                where e.nb_mailles_jours >= {SEUIL_GRAND_FEU}), 0) as detections_grandes,
            max(m.frp_total_mw) as frp_max,
            max(m.frp_total_mw) filter (where e.nb_mailles_jours >= {SEUIL_GRAND_FEU})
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
        "seuil": SEUIL_GRAND_FEU,
        "couleurs": list(graphiques.COULEURS_CLASSES),  # mêmes classes que la carte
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


def tuiles_mailles(pub: Publication) -> dict[str, dict[str, list[Any]]]:
    """Chaque maille-jour en feu, rangée dans sa tuile de 1°."""
    lignes = pub.lignes(
        f"""
        select m.latitude, m.longitude,
            cast(m.date_acquisition - date '{JOUR_ZERO.isoformat()}' as integer) as jour,
            m.nb_detections, m.frp_total_mw, coalesce(e.nb_mailles_jours, 1) as taille_episode,
            e.rang, e.type_feu
        from fct_mailles_jours as m
        left join agg_episodes as e using (episode_id)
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
    return dict(tuiles)


def index_communes(pub: Publication) -> dict[str, list[Any]]:
    lignes = pub.lignes(
        """
        select code_commune, nom_commune, code_departement, latitude, longitude
        from dim_communes order by nom_commune, code_commune
        """
    )
    return {
        "code": [r["code_commune"] for r in lignes],
        "nom": [r["nom_commune"] for r in lignes],
        "dep": [r["code_departement"] for r in lignes],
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


def grands_episodes(pub: Publication) -> dict[str, list[dict[str, Any]]]:
    """Les plus grands épisodes de chaque année, par saison (« 2022-ete », « 2022-tout »)."""
    lignes = pub.lignes(
        """
        select rang, libelle, nom_departement, date_debut, date_fin, nb_mailles_jours, nb_mailles,
            nb_detections, latitude, longitude
        from agg_episodes
        order by nb_mailles_jours desc, date_debut
        """
    )
    resultat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in lignes:
        annee, saison = e["date_debut"].year, saison_du_mois(e["date_debut"].month)
        fiche = {
            "rang": e["rang"],
            "nom": e["nom_departement"],
            "debut": e["date_debut"].isoformat(),
            "fin": e["date_fin"].isoformat(),
            "mj": e["nb_mailles_jours"],
            "m": e["nb_mailles"],
            "n": e["nb_detections"],
            "lat": round(float(e["latitude"]), 4),
            "lon": round(float(e["longitude"]), 4),
        }
        for cle in (f"{annee}-tout", f"{annee}-{saison}"):
            if len(resultat[cle]) < NB_EPISODES:
                resultat[cle].append(fiche)
    return dict(resultat)


def ecrire(pub: Publication, dossier: Path) -> dict[str, int]:
    """Écrit les fichiers de l'exploration dans `dossier`. Renvoie leur taille en octets."""
    tailles: dict[str, int] = {}
    tuiles = tuiles_mailles(pub)
    for nom, contenu in tuiles.items():
        tailles[f"mailles/{nom}.json"] = _ecrire(dossier / "mailles" / f"{nom}.json", contenu)
    tailles["mailles/index.json"] = _ecrire(dossier / "mailles" / "index.json", sorted(tuiles))
    tailles["communes.json"] = _ecrire(dossier / "communes.json", index_communes(pub))
    for dep, contenu in feux_declares_par_departement(pub).items():
        tailles[f"bdiff/{dep}.json"] = _ecrire(dossier / "bdiff" / f"{dep}.json", contenu)
    tailles["episodes.json"] = _ecrire(dossier / "episodes.json", grands_episodes(pub))
    return tailles


def emprises_departements(geojson: dict[str, Any]) -> dict[str, list[float]]:
    """Rectangle englobant (lon min, lat min, lon max, lat max) de chaque département."""
    emprises: dict[str, list[float]] = {}

    def points(coords: Any) -> list[tuple[float, float]]:
        if coords and isinstance(coords[0], (int, float)):
            return [(coords[0], coords[1])]
        return [p for c in coords for p in points(c)]

    for f in geojson["features"]:
        pts = points(f["geometry"]["coordinates"])
        lons, lats = [p[0] for p in pts], [p[1] for p in pts]
        emprises[f["id"]] = [
            round(min(lons), 3),
            round(min(lats), 3),
            round(max(lons), 3),
            round(max(lats), 3),
        ]
    return emprises
