"""Risque de départ d'un grand feu, par département et par jour : features, modèle, évaluation.

Cible : un grand feu de végétation naturelle (`metier.agg_episodes.est_grand_feu`, seuil propre
au satellite, `type_feu` « végétation naturelle ») démarre ce jour-là dans le département
(`metier.fct_meteo_departement_jour.est_depart_grand_feu`). Écobuages et brûlages agricoles,
feux surtout volontaires, n'en sont pas.

Features, toutes connues le jour même ou avant (rien du jour J côté feux) :
- météo du jour et cumuls (pluie 7 et 30 jours, bilan hydrique, jours sans pluie...) ;
- saison : jour de l'année ;
- occupation du sol du département (part de forêt et lande, part agricole), calculée en
  rastérisant les contours des départements sur la grille des mailles CLC ;
- historique : taux de départs de grands feux du département les années précédentes, et
  mailles-jours en feu des 7 jours précédents.

Modèle : gradient boosting sur arbres (scikit-learn), qui gère les valeurs manquantes.
Validation temporelle : pour chaque année de test, entraînement sur les années antérieures
seulement ; les prédictions de toutes les années de test sont évaluées ensemble. Le modèle
doit battre la référence climatologique : le taux de départs par département et par mois,
appris sur les mêmes années d'entraînement.

Réentraînement : le modèle final est enregistré dans `meta.modele_risque` avec ses scores.
Il est réentraîné une fois par an, au premier passage à partir du 1er novembre (saison des
feux terminée), sur toutes les données antérieures : années complètes plus janvier-octobre
de l'année en cours. Il l'est aussi quand le nombre de départements dont la météo est
complète change (rattrapage météo), quand le nombre de départs appris change (nouvelle
définition de la cible, données corrigées), ou avec --force.
"""

from __future__ import annotations

import argparse
import json
import logging
import pickle
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import duckdb
import numpy as np
from rasterio import features
from rasterio.transform import from_origin
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from feux_pipeline import storage
from feux_pipeline.bdiff import est_metropole
from feux_pipeline.config import ConfigError, Settings, load_settings
from feux_pipeline.meteo import debut_meteo
from feux_pipeline.tableau.pays import courant

log = logging.getLogger("feux_pipeline.prediction")

PAS_DEG = 0.01  # grille des mailles CLC (`occupation_sol.TAILLE_MAILLE_DEG`)
PREMIERE_ANNEE_TEST = 2016
# Part des départements-jours les plus risqués retenue pour mesurer le rappel.
PART_ALERTE = 0.05
# Lissage de la référence climatologique : taux national, poids en jours.
LISSAGE_JOURS = 300
# Moins de départs que ça dans l'entraînement : évaluation trop bruitée, on n'entraîne pas.
MIN_DEPARTS = 50
# Moins de départs que ça hors apprentissage : trop peu pour corriger les probabilités.
MIN_DEPARTS_CORRECTION = 30

FEATURES = (
    "temperature_max_c",
    "precipitation_mm",
    "vent_max_kmh",
    "humidite_min_pct",
    "evapotranspiration_mm",
    "deficit_vapeur_max_kpa",
    "pluie_7j_mm",
    "pluie_30j_mm",
    "evapotranspiration_30j_mm",
    "bilan_hydrique_30j_mm",
    "jours_sans_pluie",
    "jour_annee",
    "part_vegetation_naturelle",
    "part_agricole",
    "taux_departs_annees_precedentes",
    "mailles_jours_7j_precedents",
)

DDL = """
create schema if not exists meta;
create table if not exists meta.modele_risque (
    entraine_le timestamp,
    nb_departements_complets integer,
    nb_departements integer,
    premiere_annee integer,
    derniere_annee integer,
    nb_lignes bigint,
    nb_departs integer,
    scores json,
    modele blob
);
"""

# Une ligne par département-jour. Le taux des années précédentes ne voit que les années
# strictement antérieures ; l'activité récente s'arrête la veille.
SQL_FEATURES = """
with base as (
    select
        m.*,
        year(m.jour) as annee,
        dayofyear(m.jour) as jour_annee,
        sum(m.nb_mailles_jours) over (
            partition by m.code_departement order by m.jour
            range between interval 7 day preceding and interval 1 day preceding
        ) as mailles_jours_7j_precedents,
        coalesce(sum(m.nb_mailles_jours) over (
            partition by m.code_departement order by m.jour
            range between interval 7 day preceding and interval {echeance} day preceding
        ), 0) as mailles_jours_connues
    from metier.fct_meteo_departement_jour as m
),
annees as (
    select code_departement, annee, sum(nb_departs_grands_feux) as departs, count(*) as jours
    from base
    group by all
),
historique as (
    select
        code_departement,
        annee,
        1000 * sum(departs) over w / sum(jours) over w as taux_departs_annees_precedentes
    from annees
    window w as (
        partition by code_departement order by annee
        rows between unbounded preceding and 1 preceding
    )
)
select
    b.code_departement,
    b.jour,
    b.annee,
    b.mois,
    {colonnes},
    b.mailles_jours_connues,
    b.est_depart_grand_feu::int as cible
from base as b
left join historique as h using (code_departement, annee)
left join occupation as o using (code_departement)
where b.annee >= {premiere_annee}
order by b.jour, b.code_departement
"""


class PredictionError(RuntimeError):
    """Données insuffisantes pour entraîner ou évaluer le modèle."""


@dataclass
class JeuDonnees:
    x: np.ndarray
    y: np.ndarray
    annees: np.ndarray
    mois: np.ndarray
    departements: np.ndarray
    jours: np.ndarray
    # Feux des 7 jours précédents tels qu'on les connaît `horizon_risque` jours à l'avance.
    feux_connus: np.ndarray


# --- Occupation du sol par département ------------------------------------------------------


def maille_par_departement(
    con: duckdb.DuckDBPyConnection,
) -> tuple[np.ndarray, list[str], int, int]:
    """Raster des départements de métropole sur la grille des mailles (0 = hors métropole).

    Renvoie (raster, codes, i_haut, j_gauche) : la maille « i_j » est au pixel
    (i_haut - i, j - j_gauche), et la valeur k > 0 désigne codes[k - 1].
    """
    lignes = [
        (code, json.loads(geo))
        for code, geo in con.execute(
            "select code, geometrie_geojson from raw.ref_departements order by code"
        ).fetchall()
        if est_metropole(code)
    ]
    if not lignes:
        raise PredictionError("Aucun département de métropole dans raw.ref_departements")
    i_bas, i_haut, j_gauche, j_droite = 4100, 5120, -520, 980  # métropole et Corse
    raster = features.rasterize(
        ((geo, k) for k, (_, geo) in enumerate(lignes, start=1)),
        out_shape=(i_haut - i_bas + 1, j_droite - j_gauche + 1),
        # Le pixel (0, 0) couvre la maille i_haut_j_gauche ; rasterize teste son centre.
        transform=from_origin(j_gauche * PAS_DEG, (i_haut + 1) * PAS_DEG, PAS_DEG, PAS_DEG),
        fill=0,
        dtype="uint8",
    )
    return raster, [code for code, _ in lignes], i_haut, j_gauche


def occupation_departements(con: duckdb.DuckDBPyConnection) -> list[tuple[str, float, float]]:
    """(département, part de forêt et lande, part agricole), moyenne de ses mailles CLC."""
    if courant().nord:
        # Australie : colonnes neutres. Une constante par région n'apprend rien de plus que le
        # taux des années passées, et la grille fait 7 millions de mailles.
        return [
            (code, 0.0, 0.0)
            for (code,) in con.execute(
                "select code from raw.ref_departements order by code"
            ).fetchall()
        ]
    raster, codes, i_haut, j_gauche = maille_par_departement(con)
    sommes: dict[str, list[float]] = {}
    for maille_id, vegetation, agricole in con.execute(
        "select maille_id, part_foret + part_lande, part_agricole from raw.clc_mailles"
    ).fetchall():
        i, j = (int(v) for v in maille_id.split("_"))
        lig, col = i_haut - i, j - j_gauche
        if not (0 <= lig < raster.shape[0] and 0 <= col < raster.shape[1]):
            continue
        k = int(raster[lig, col])
        if k:
            s = sommes.setdefault(codes[k - 1], [0.0, 0.0, 0.0])
            s[0] += vegetation
            s[1] += agricole
            s[2] += 1
    return [(code, v / n, a / n) for code, (v, a, n) in sorted(sommes.items())]


# --- Jeu de données ---------------------------------------------------------------------------


def charger_features(con: duckdb.DuckDBPyConnection) -> JeuDonnees:
    occupation = occupation_departements(con)
    if not occupation:
        raise PredictionError("Occupation du sol absente (raw.clc_mailles vide)")
    con.execute(
        "create or replace temp table occupation "
        "(code_departement varchar, part_vegetation_naturelle double, part_agricole double)"
    )
    con.executemany("insert into occupation values (?, ?, ?)", occupation)
    colonnes = ",\n    ".join(FEATURES)
    # Première année entière de FIRMS : 2001 (MODIS), 2019 en Australie (NOAA-20).
    sql = SQL_FEATURES.format(
        colonnes=colonnes, premiere_annee=debut_meteo().year + 1, echeance=courant().horizon_risque
    )
    lignes = con.execute(sql).fetchall()
    if not lignes:
        raise PredictionError("Aucune ligne de features (météo pas encore chargée ?)")
    dep, jour, annee, mois, *_ = zip(*lignes, strict=True)
    x = np.array([ligne[4:-2] for ligne in lignes], dtype=float)  # None -> nan
    y = np.array([ligne[-1] for ligne in lignes], dtype=int)
    connus = np.array([ligne[-2] for ligne in lignes], dtype=float)
    return JeuDonnees(x, y, np.array(annee), np.array(mois), np.array(dep), np.array(jour), connus)


# --- Modèles et évaluation --------------------------------------------------------------------


def nouveau_modele() -> HistGradientBoostingClassifier:
    # Peu de départs (quelques centaines) : arbres petits, feuilles larges, pour ne pas
    # apprendre par cœur. Graine fixe : l'arrêt anticipé tire un jeu de validation au hasard.
    return HistGradientBoostingClassifier(
        learning_rate=0.05,
        max_iter=300,
        max_leaf_nodes=15,
        min_samples_leaf=200,
        l2_regularization=1.0,
        random_state=0,
    )


def reference_climatologique(
    dep: np.ndarray,
    mois: np.ndarray,
    y: np.ndarray,
    dep_test: np.ndarray,
    mois_test: np.ndarray,
) -> np.ndarray:
    """Taux de départs du département pour ce mois, lissé vers le taux national du mois."""
    taux: dict[tuple[str, int], float] = {}
    national: dict[int, float] = {}
    for m in np.unique(mois):
        sel = mois == m
        national[int(m)] = float(y[sel].mean())
    cles = np.char.add(dep.astype(str), np.char.mod("-%02d", mois))
    uniques, inverse = np.unique(cles, return_inverse=True)
    departs = np.bincount(inverse, weights=y)
    jours = np.bincount(inverse)
    for cle, d, n in zip(uniques, departs, jours, strict=True):
        code, m = str(cle).rsplit("-", 1)
        taux[(code, int(m))] = (d + LISSAGE_JOURS * national[int(m)]) / (n + LISSAGE_JOURS)
    return np.array(
        [
            taux.get((str(c), int(m)), national.get(int(m), float(y.mean())))
            for c, m in zip(dep_test, mois_test, strict=True)
        ]
    )


def rappel_au_sommet(y: np.ndarray, score: np.ndarray, part: float = PART_ALERTE) -> float:
    """Part des départs tombés dans la fraction `part` des départements-jours les mieux notés."""
    if y.sum() == 0:
        return float("nan")
    k = max(1, round(part * len(y)))
    sommet = np.argsort(-score, kind="stable")[:k]
    return float(y[sommet].sum() / y.sum())


def scores(y: np.ndarray, score: np.ndarray) -> dict[str, float]:
    return {
        "precision_moyenne": round(float(average_precision_score(y, score)), 4),
        "auc_roc": round(float(roc_auc_score(y, score)), 4),
        f"rappel_top_{round(PART_ALERTE * 100)}pct": round(rappel_au_sommet(y, score), 4),
    }


def reference_par_zone(jeu: JeuDonnees, entr: np.ndarray, test: np.ndarray) -> np.ndarray:
    """`reference_climatologique`, lissée vers le taux de la zone (une seule en France)."""
    nord = np.isin(jeu.departements, sorted(courant().nord))
    ref = np.zeros(int(test.sum()))
    for zone in (nord, ~nord):
        if (zone & test).any() and (zone & entr).any():
            e, s = zone & entr, zone & test
            ref[zone[test]] = reference_climatologique(
                jeu.departements[e], jeu.mois[e], jeu.y[e], jeu.departements[s], jeu.mois[s]
            )
    return ref


def niveaux_courants() -> tuple[tuple[float, str], ...]:
    return courant().niveaux_risque


def niveau(probabilite: float) -> str:
    return next(libelle for seuil, libelle in niveaux_courants() if probabilite >= seuil)


def par_niveau(y: np.ndarray, p: np.ndarray) -> list[dict[str, Any]]:
    """Ce que vaut chaque niveau : jours notés, départs attendus et départs observés."""
    seuils = [s for s, _ in niveaux_courants()]
    rang = np.array([next(k for k, s in enumerate(seuils) if v >= s) for v in p])
    return [
        {
            "niveau": libelle,
            "jours": int((rang == k).sum()),
            "attendus": round(float(p[rang == k].sum()), 1),
            "observes": int(y[rang == k].sum()),
        }
        for k, (_, libelle) in reversed(list(enumerate(niveaux_courants())))
    ]


def bilan_zone(annees: np.ndarray, y: np.ndarray, p: np.ndarray, r: np.ndarray) -> dict[str, Any]:
    """Australie : le modèle face à la moyenne historique, année par année, dans une zone."""

    def precisions(sel: np.ndarray) -> dict[str, float] | None:
        if y[sel].sum() == 0:
            return None
        return {
            "modele": round(float(average_precision_score(y[sel], p[sel])), 3),
            "reference": round(float(average_precision_score(y[sel], r[sel])), 3),
        }

    return {
        "total": precisions(np.ones(len(y), dtype=bool)),
        "par_annee": {int(a): precisions(annees == a) for a in np.unique(annees)},
        "calibration": par_niveau(y, p),
    }


def zones_non_battues(y: np.ndarray, p: np.ndarray, r: np.ndarray, dep: np.ndarray) -> list[str]:
    """Australie (cahier des charges, D10) : zones où le modèle ne fait pas mieux que la
    référence, à la fois pour classer les jours et pour l'exactitude des probabilités."""
    nord = np.isin(dep, sorted(courant().nord))
    return [
        nom
        for nom, z in (("nord", nord), ("sud", ~nord))
        if y[z].sum() == 0
        or average_precision_score(y[z], p[z]) <= average_precision_score(y[z], r[z])
        or brier_score_loss(y[z], p[z]) >= brier_score_loss(y[z], r[z])
    ]


def facteur_correction(observes: int, attendus: float) -> float:
    """Départs observés / départs annoncés, sur des années que le modèle n'avait pas vues."""
    if not courant().corriger_risque or observes < MIN_DEPARTS_CORRECTION:
        return 1.0
    return observes / attendus


def corriger(p: np.ndarray, facteur: float) -> np.ndarray:
    return np.minimum(p * facteur, 1.0)


def evaluer(jeu: JeuDonnees, premiere_annee_test: int = PREMIERE_ANNEE_TEST) -> dict[str, Any]:
    """Validation temporelle : chaque année de test est prédite par les années d'avant.

    Le modèle annonce trop ou trop peu de départs selon les périodes : chaque année est corrigée
    par le rapport observés / annoncés des années précédentes, jamais par elle-même."""
    y_tous, p_modele, p_ref, deps = [], [], [], []
    par_annee, annees_test = {}, []
    observes, attendus = 0, 0.0
    corrections: dict[int, float] = {}
    attendus_echeance = 0.0
    for annee in (int(a) for a in np.unique(jeu.annees)):
        entr, test = jeu.annees < annee, jeu.annees == annee
        if jeu.y[entr].sum() < MIN_DEPARTS:
            continue
        modele = nouveau_modele().fit(jeu.x[entr], jeu.y[entr])
        brut = modele.predict_proba(jeu.x[test])[:, 1]
        corrections[annee] = round(facteur_correction(observes, attendus), 4)
        p = corriger(brut, corrections[annee])
        observes += int(jeu.y[test].sum())
        attendus += float(brut.sum())
        if annee < premiere_annee_test:
            continue
        annees_test.append(annee)
        a_l_avance = jeu.x[test].copy()
        a_l_avance[:, FEATURES.index("mailles_jours_7j_precedents")] = jeu.feux_connus[test]
        loin = corriger(modele.predict_proba(a_l_avance)[:, 1], corrections[annee])
        attendus_echeance += float(loin.sum())
        r = reference_par_zone(jeu, entr, test)
        deps.append(jeu.departements[test])
        y_tous.append(jeu.y[test])
        p_modele.append(p)
        p_ref.append(r)
        if jeu.y[test].sum() == 0:
            continue  # la précision moyenne n'est pas définie sans départ ; le reste compte
        par_annee[annee] = {
            "departs": int(jeu.y[test].sum()),
            "precision_moyenne_modele": round(float(average_precision_score(jeu.y[test], p)), 4),
            "precision_moyenne_reference": round(float(average_precision_score(jeu.y[test], r)), 4),
        }
    if not par_annee:
        raise PredictionError("Aucune année de test avec assez de départs pour évaluer")
    y, pm, pr = (np.concatenate(v) for v in (y_tous, p_modele, p_ref))
    zones: dict[str, Any] = {}
    if courant().nord:
        dep = np.concatenate(deps)
        nord = np.isin(dep, sorted(courant().nord))
        annees = np.repeat(annees_test, [len(v) for v in y_tous])
        zones = {
            "zones_non_battues": zones_non_battues(y, pm, pr, dep),
            "zones": {
                nom: bilan_zone(annees[z], y[z], pm[z], pr[z])
                for nom, z in (("nord", nord), ("sud", ~nord))
                if z.any()
            },
        }
    return {
        "annees_test": annees_test,
        "correction": round(facteur_correction(observes, attendus), 4),
        "corrections": corrections,
        # Au dernier jour noté, une partie des feux des 7 jours précédents est encore inconnue.
        "echeance": {"jours": courant().horizon_risque, "attendus": round(attendus_echeance, 1)},
        "departs_test": int(y.sum()),
        "taux_base": round(float(y.mean()), 5),
        "modele": scores(y, pm),
        "reference_mois_departement": scores(y, pr),
        "par_annee": par_annee,
        "calibration": par_niveau(y, pm),
        **zones,
    }


# --- Réentraînement -------------------------------------------------------------------------


def departements_complets(con: duckdb.DuckDBPyConnection) -> int:
    """Départements dont la météo couvre au moins 99 % des jours depuis le début."""
    return int(
        storage.scalaire(
            con,
            """
            select count(*) from (
                select code_departement
                from raw.meteo_jour
                group by all
                having count(*) >= 0.99 * (current_date - ?::date)
            )
            """,
            [debut_meteo()],
        )
    )


# Réentraînement annuel au 1er novembre : la saison des feux (juin-octobre) est terminée.
MOIS_REENTRAINEMENT = 11


def coupure_entrainement(now: datetime) -> datetime:
    """Début du mois exclu du modèle final : 1er novembre passé, sinon 1er janvier."""
    mois = MOIS_REENTRAINEMENT if now.month >= MOIS_REENTRAINEMENT else 1
    return datetime(now.year, mois, 1)


def derniere_date_fixe(now: datetime) -> datetime:
    """Dernier 1er novembre atteint : un modèle entraîné avant est à refaire."""
    annee = now.year if now.month >= MOIS_REENTRAINEMENT else now.year - 1
    return datetime(annee, MOIS_REENTRAINEMENT, 1)


def dernier_entrainement(con: duckdb.DuckDBPyConnection) -> tuple[int, datetime, int] | None:
    """(départements complets, date, départs appris) du dernier modèle enregistré."""
    ligne = con.execute(
        "select nb_departements_complets, entraine_le, nb_departs from meta.modele_risque "
        "order by entraine_le desc limit 1"
    ).fetchone()
    return None if ligne is None else (int(ligne[0]), ligne[1], int(ligne[2]))


def evaluation(con: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
    """Ce que vaut le dernier modèle, mesuré à son entraînement : publié avec les données.

    None sans modèle, ou si le modèle date d'avant ces mesures."""
    con.execute(DDL)
    ligne = con.execute(
        "select scores, entraine_le from meta.modele_risque order by entraine_le desc limit 1"
    ).fetchone()
    if ligne is None:
        return None
    mesures = json.loads(ligne[0])
    if "echeance" not in mesures:
        return None
    return {
        "entraine_le": ligne[1].isoformat(timespec="seconds"),
        **{
            c: mesures[c]
            for c in ("annees_test", "calibration", "zones", "echeance")
            if c in mesures
        },
    }


def departs_avant(con: duckdb.DuckDBPyConnection, coupure: datetime) -> int:
    """Départs que le modèle final apprendrait aujourd'hui (même filtre que `entrainer`).

    S'il diffère de celui du dernier modèle, la cible a changé (nouvelle règle dans dbt,
    données corrigées) : le modèle est à refaire.
    """
    return int(
        storage.scalaire(
            con,
            "select count(*) from metier.fct_meteo_departement_jour "
            "where est_depart_grand_feu and year(jour) >= ? and jour < ?",
            [debut_meteo().year + 1, coupure.date()],
        )
    )


def entrainer(con: duckdb.DuckDBPyConnection, now: datetime, nb_complets: int) -> dict[str, Any]:
    jeu = charger_features(con)
    if jeu.y.sum() < MIN_DEPARTS:
        raise PredictionError(f"Seulement {int(jeu.y.sum())} départs de grands feux : trop peu")
    evaluation = evaluer(jeu)
    if evaluation.get("zones_non_battues"):
        raise PredictionError(
            "Le modèle ne bat pas la moyenne historique : "
            + ", ".join(evaluation["zones_non_battues"])
        )
    # Modèle final : tous les mois avant la coupure (1er janvier ou 1er novembre).
    coupure = coupure_entrainement(now)
    complet = jeu.annees * 100 + jeu.mois < coupure.year * 100 + coupure.month
    modele = nouveau_modele().fit(jeu.x[complet], jeu.y[complet])
    resume = {
        "nb_departements_complets": nb_complets,
        "nb_departements": int(np.unique(jeu.departements).size),
        "premiere_annee": int(jeu.annees.min()),
        "derniere_annee": int(jeu.annees[complet].max()),
        "nb_lignes": int(complet.sum()),
        "nb_departs": int(jeu.y[complet].sum()),
    }
    con.execute(
        "insert into meta.modele_risque values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            now,
            *resume.values(),
            json.dumps({"features": list(FEATURES), **evaluation}),
            pickle.dumps(modele),
        ],
    )
    return {**resume, **evaluation}


def run(settings: Settings, *, force: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Réentraîne si la couverture météo ou la cible a changé, ou si un 1er novembre est passé."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    try:
        con.execute(DDL)
        nb = departements_complets(con)
        total = storage.scalaire(con, "select count(*) from raw.ref_departements")
        if courant().nord and nb < total:
            raise PredictionError(f"Météo complète pour {nb} régions sur {total} : on attend")
        precedent = dernier_entrainement(con)
        if (
            not force
            and precedent is not None
            and precedent[0] == nb
            and precedent[1] >= derniere_date_fixe(now)
            and precedent[2] == departs_avant(con, coupure_entrainement(now))
            and evaluation(con) is not None
        ):
            log.info(
                "Modèle du %s, %d départements complets : rien à faire", precedent[1].date(), nb
            )
            return {"entraine": False, "nb_departements_complets": nb}
        resultat = entrainer(con, now, nb)
        log.info(
            "Modèle entraîné (%d départements, %d départs). Précision moyenne %.3f "
            "(référence mois x département %.3f)",
            resultat["nb_departements"],
            resultat["nb_departs"],
            resultat["modele"]["precision_moyenne"],
            resultat["reference_mois_departement"]["precision_moyenne"],
        )
        return {"entraine": True, **resultat}
    finally:
        con.close()


# --- Bilan de saison ------------------------------------------------------------------------


def _ecarts(
    cles: np.ndarray, y: np.ndarray, p: np.ndarray, r: np.ndarray, alerte: np.ndarray
) -> list[dict[str, Any]]:
    lignes = []
    for cle in np.unique(cles):
        sel = cles == cle
        departs = int(y[sel].sum())
        lignes.append(
            {
                "cle": cle.item(),
                "departs": departs,
                "attendus_modele": round(float(p[sel].sum()), 2),
                "attendus_reference": round(float(r[sel].sum()), 2),
                "jours_en_alerte": int(alerte[sel].sum()),
                "departs_en_alerte": int(y[sel & alerte].sum()),
            }
        )
    return lignes


def correction_annee(con: duckdb.DuckDBPyConnection, annee: int) -> float:
    """Correction que donnaient les seules années d'avant `annee` (1 si elle n'a pas été testée)."""
    con.execute(DDL)
    ligne = con.execute(
        "select scores from meta.modele_risque order by entraine_le desc limit 1"
    ).fetchone()
    return float(
        json.loads(ligne[0] if ligne else "{}").get("corrections", {}).get(str(annee), 1.0)
    )


def bilan_saison(jeu: JeuDonnees, annee: int, correction: float = 1.0) -> dict[str, Any]:
    """Risque prévu contre départs observés pour `annee`, avec le modèle de la saison."""
    coupure = (annee - 1) * 100 + MOIS_REENTRAINEMENT
    entr = jeu.annees * 100 + jeu.mois < coupure
    test = jeu.annees == annee
    if not test.any():
        raise PredictionError(f"Aucune donnée pour {annee}")
    if jeu.y[entr].sum() < MIN_DEPARTS:
        raise PredictionError(f"Trop peu de départs avant le 1er novembre {annee - 1}")
    modele = nouveau_modele().fit(jeu.x[entr], jeu.y[entr])
    y, dep, mois = jeu.y[test], jeu.departements[test], jeu.mois[test]
    p = corriger(modele.predict_proba(jeu.x[test])[:, 1], correction)
    r = reference_climatologique(jeu.departements[entr], jeu.mois[entr], jeu.y[entr], dep, mois)
    # Seuil d'alerte : les PART_ALERTE départements-jours les mieux notés de l'année.
    k = max(1, round(PART_ALERTE * len(p)))
    alerte = np.zeros(len(p), dtype=bool)
    alerte[np.argsort(-p, kind="stable")[:k]] = True
    # Rang centile du score de chaque départ manqué : 1.0 = jour le plus risqué de l'année.
    rang = np.empty(len(p))
    rang[np.argsort(p, kind="stable")] = np.arange(1, len(p) + 1) / len(p)
    manques = [
        {
            "departement": str(d),
            "jour": str(j),
            "probabilite": round(float(pi), 5),
            "rang_centile": round(float(ri), 3),
        }
        for d, j, pi, ri in zip(
            dep[(y == 1) & ~alerte],
            jeu.jours[test][(y == 1) & ~alerte],
            p[(y == 1) & ~alerte],
            rang[(y == 1) & ~alerte],
            strict=True,
        )
    ]
    par_departement = _ecarts(dep, y, p, r, alerte)
    for ligne in par_departement:
        ligne["departement"] = ligne.pop("cle")
    par_departement.sort(key=lambda d: -abs(d["departs"] - d["attendus_modele"]))
    par_mois = _ecarts(mois, y, p, r, alerte)
    for ligne in par_mois:
        ligne["mois"] = ligne.pop("cle")
    return {
        "annee": annee,
        "entraine_jusqu_au": f"{annee - 1}-10-31",
        "departs": int(y.sum()),
        "attendus_modele": round(float(p.sum()), 2),
        "attendus_reference": round(float(r.sum()), 2),
        "modele": scores(y, p) if 0 < y.sum() < len(y) else None,
        "reference_mois_departement": scores(y, r) if 0 < y.sum() < len(y) else None,
        "par_mois": par_mois,
        "par_departement": par_departement,
        "departs_manques": sorted(manques, key=lambda m: m["rang_centile"]),
    }


def charger_modele(
    con: duckdb.DuckDBPyConnection,
) -> tuple[HistGradientBoostingClassifier, float]:
    """Dernier modèle enregistré (écrit par ce module uniquement), et sa correction."""
    ligne = con.execute(
        "select modele, scores from meta.modele_risque order by entraine_le desc limit 1"
    ).fetchone()
    if ligne is None:
        raise PredictionError("Aucun modèle entraîné dans meta.modele_risque")
    modele = pickle.loads(ligne[0])  # blob écrit par `entrainer`, jamais externe
    if not isinstance(modele, HistGradientBoostingClassifier):
        raise PredictionError("meta.modele_risque ne contient pas un modèle attendu")
    return modele, float(json.loads(ligne[1]).get("correction", 1.0))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Entraîne et évalue le modèle de risque de grands feux par département"
    )
    parser.add_argument("--force", action="store_true", help="réentraîner même sans nouveauté")
    parser.add_argument(
        "--bilan",
        type=int,
        metavar="ANNEE",
        help="bilan de saison : risque prévu contre départs observés (n'entraîne rien)",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    try:
        if args.bilan is not None:
            con = storage.connect(settings.duckdb_path)
            try:
                resultat = bilan_saison(
                    charger_features(con), args.bilan, correction_annee(con, args.bilan)
                )
            finally:
                con.close()
        else:
            resultat = run(settings, force=args.force)
    except (PredictionError, OSError) as exc:
        log.error("Échec : %s", exc)
        return 1
    print(json.dumps(resultat, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
