"""Page « Prédiction » : risque de départ par jour, et ce que vaut le modèle."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from feux_pipeline import prediction
from feux_pipeline.tableau import carto, graphiques
from feux_pipeline.tableau.commun import periode
from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.pays import FRANCE, courant

# Du plus bas au plus haut : l'indice sert de classe sur la carte.
NIVEAUX_RISQUE = [libelle for _, libelle in reversed(FRANCE.niveaux_risque)]  # les mêmes partout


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


def _part_bas(calibration: list[dict[str, Any]], niveaux: set[str]) -> int | None:
    """Part (%) des départs observés un jour classé dans `niveaux`."""
    total = sum(c["observes"] for c in calibration)
    bas = sum(c["observes"] for c in calibration if c["niveau"] in niveaux)
    return round(100 * bas / total) if total else None


def fiabilite(pub: Publication) -> dict[str, Any] | None:
    """Ce que valent les niveaux de risque, d'après l'évaluation publiée avec les données."""
    mesures = pub.manifeste.get("modele")
    if not mesures:
        return None
    calibration = mesures["calibration"]
    hauts = [c for c in calibration if c["niveau"] in {"Élevé", "Très élevé"}]
    observes = sum(c["observes"] for c in hauts)
    bas = [c for c in calibration if c not in hauts]
    attendus_bas = sum(c["attendus"] for c in bas)
    for c in calibration:
        c["frequence"] = _une_chance_sur(c["observes"] / c["jours"] if c["jours"] else 0)
    zones = mesures.get("zones") or {}
    echeance, total = mesures.get("echeance"), sum(c["observes"] for c in calibration)
    return {
        "premiere": mesures["annees_test"][0],
        "derniere": mesures["annees_test"][-1],
        "calibration": calibration,
        # Probabilités hautes trop fortes (au-dessus de 1) ou trop faibles (en dessous).
        "exces": sum(c["attendus"] for c in hauts) / observes if observes else None,
        # Départs observés pour un départ annoncé, aux niveaux bas : l'erreur la moins prudente.
        "manque": sum(c["observes"] for c in bas) / attendus_bas if attendus_bas else None,
        "part_faible": _part_bas(calibration, {"Faible"}),
        "part_sud_bas": _part_bas(zones["sud"]["calibration"], {"Faible", "Modéré"})
        if "sud" in zones
        else None,
        "zones": zones,
        # Au dernier jour noté : départs qui manquent à l'annonce, en % des départs observés.
        "manque_echeance": round(100 * (1 - echeance["attendus"] / total))
        if echeance and total
        else None,
        "echecs": [
            {"zone": nom, "annee": annee}
            for nom, z in zones.items()
            for annee, v in z["par_annee"].items()
            if v and v["modele"] <= v["reference"]
        ],
    }


def prevision(pub: Publication) -> dict[str, Any]:
    """Risque de départ d'un grand feu naturel par département, pour chaque jour noté.

    Le jour affiché d'abord est celui du dernier calcul (en Australie le lendemain : le calcul
    y tourne le soir) ; les autres sont écrits dans la page
    (bloc JSON) et prediction.js les affiche au choix, sans appel réseau."""
    base = {"periode": periode(pub), "niveaux": NIVEAUX_RISQUE, "jour": None}
    base["fiabilite"] = fiabilite(pub)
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
    vise = aujourd_hui + timedelta(days=1) if courant().nord else aujourd_hui
    jour = max((j for j in jours if j <= vise), default=jours[0])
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
    # Australie : quelles régions portent les « Très élevé » ? Presque toujours les deux mêmes.
    hauts = Counter(x["nom_departement"] for x in toutes if x["niveau"] == NIVEAUX_RISQUE[-1])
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
        "tres_eleve": {"total": hauts.total(), "tete": hauts.most_common(2)},
        "seuils": {
            libelle: _une_chance_sur(seuil) for seuil, libelle in prediction.niveaux_courants()
        },
        "carte": graphiques.html(carte_, "carte-risque", fixe=True),
        "donnees_risque": {
            "aujourdHui": aujourd_hui.isoformat(),
            "niveaux": NIVEAUX_RISQUE,
            "sansCode": bool(courant().nord),
            "noms": {d["code_departement"]: d["nom_departement"] for d in departements},
            "jours": par_jour,
        },
    }
