"""Risque du jour : le modèle de `prediction` appliqué jour par jour, pour chaque département.

Chaque exécution note aujourd'hui et les 15 jours suivants (prévisions d'Open-Meteo, 16 jours
au plus), et complète les jours passés manquants sur un an (`JOURS_PASSES`). Un jour passé
déjà noté n'est jamais réécrit : on garde le risque annoncé ce jour-là. Un jour passé
recalculé après coup se reconnaît à `calcule_le` postérieur à `jour` ; le modèle a appris
sur ces jours, son score y est donc optimiste.

La réanalyse météo (`raw.meteo_jour`) s'arrête la veille au mieux. Les jours manquants
jusqu'à aujourd'hui sont pris dans les **prévisions** d'Open-Meteo (même format, mêmes
variables), sans être écrits dans `raw.meteo_jour` : le modèle n'apprend que sur la
réanalyse. Les features du jour sont recalculées ici comme dans
`metier.fct_meteo_departement_jour` (cumuls glissants) et `prediction.SQL_FEATURES`
(taux des années précédentes, activité des 7 jours précédents).

Niveau de risque : seuils fixes sur la probabilité, pas un classement. Un jour sans risque
reste « Faible » partout, même si un département est un peu au-dessus des autres. Le taux
moyen est d'environ 0,02 % par département et par jour (176 départs naturels sur 910 000
départements-jours) : « Modéré » est déjà 5 fois au-dessus. Le rang centile parmi les
scores historiques du même modèle est gardé à titre indicatif.

Les scores sont gardés jour après jour dans `prediction.risque_jour` : on pourra comparer
le risque annoncé aux départs observés.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

import duckdb
import httpx
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings, pays_courant
from feux_pipeline.meteo import (
    VARIABLES,
    ClientMeteo,
    MeteoError,
    Requete,
    lire_reponse,
    points_departements,
)
from feux_pipeline.prediction import DDL as DDL_MODELE
from feux_pipeline.prediction import (
    FEATURES,
    PredictionError,
    charger_features,
    charger_modele,
    occupation_departements,
)

log = logging.getLogger("feux_pipeline.risque_jour")

URL_PREVISION = "https://api.open-meteo.com/v1/forecast"
# Les prévisions d'Open-Meteo remontent au plus 92 jours en arrière.
RETARD_MAX_JOURS = 60
# Jours notés après aujourd'hui : les prévisions d'Open-Meteo couvrent 16 jours
# (aujourd'hui compris).
HORIZON_JOURS = 15
# Australie : le modèle s'appuie sur les feux des 7 derniers jours, inconnus à l'avance. À
# trois jours, il bat encore la moyenne historique dans les deux zones (cahier des charges, § 9
# sexies) ; au-delà, ce n'est pas mesuré.
HORIZON_AUSTRALIE = 3
# Jours passés complétés quand ils manquent.
JOURS_PASSES = 365
# Historique météo lu pour les cumuls (jours sans pluie : la plus longue sécheresse connue
# en métropole dure bien moins d'un an).
FENETRE_JOURS = 400
PLUIE_MIN_MM = 1  # var `pluie_min_mm` de dbt_project.yml
# Niveaux : (probabilité minimale d'un départ dans la journée, libellé), du plus haut au plus
# bas. Sur l'historique (modèle du 16 décembre 2026, scores en échantillon) : 2,1 % des
# départements-jours au moins « Modéré », 0,15 % « Très élevé », presque jamais en décembre.
NIVEAUX = (
    (0.02, "Très élevé"),  # 1 chance sur 50
    (0.005, "Élevé"),  # 1 sur 200
    (0.001, "Modéré"),  # 1 sur 1 000
    (0.0, "Faible"),
)
# Australie : les départs y sont cent fois plus fréquents. Avec les seuils français, les savanes
# du nord seraient « Très élevé » presque chaque jour.
NIVEAUX_AUSTRALIE = (
    (0.3, "Très élevé"),
    (0.1, "Élevé"),
    (0.02, "Modéré"),
    (0.0, "Faible"),
)

DDL = """
create schema if not exists prediction;
create table if not exists prediction.risque_jour (
    jour date not null,
    code_departement varchar not null,
    probabilite double,
    rang_centile double,
    niveau varchar,
    temperature_max_c double,
    vent_max_kmh double,
    humidite_min_pct double,
    pluie_30j_mm double,
    jours_sans_pluie integer,
    meteo_prevue boolean,
    modele_entraine_le timestamp,
    calcule_le timestamp,
    primary key (jour, code_departement)
);
"""

SQL_FEATURES_JOUR = """
with serie as (
    select code_departement, jour, {meteo}, false as prevue
    from raw.meteo_jour
    where jour between $debut - interval {fenetre} day and $fin
    union all
    select code_departement, jour, {meteo}, true as prevue
    from prevision
),
cumuls as (
    select
        *,
        round(sum(precipitation_mm) over w7, 1) as pluie_7j_mm,
        round(sum(precipitation_mm) over w30, 1) as pluie_30j_mm,
        round(sum(evapotranspiration_mm) over w30, 1) as evapotranspiration_30j_mm,
        round(sum(precipitation_mm) over w30 - sum(evapotranspiration_mm) over w30, 1)
            as bilan_hydrique_30j_mm,
        jour - max(case when precipitation_mm >= {pluie_min} then jour end) over (
            partition by code_departement order by jour
            range between unbounded preceding and current row
        ) as jours_sans_pluie,
        dayofyear(jour) as jour_annee
    from serie
    window
        w7 as (partition by code_departement order by jour
               range between interval 6 day preceding and current row),
        w30 as (partition by code_departement order by jour
                range between interval 29 day preceding and current row)
),
annees as (
    select code_departement, year(jour) as annee,
        sum(nb_departs_grands_feux) as departs, count(*) as jours
    from metier.fct_meteo_departement_jour
    group by all
),
historique as (
    -- Comme prediction.SQL_FEATURES : seulement les années strictement antérieures.
    select a.code_departement, y.annee,
        1000 * sum(a.departs) / sum(a.jours) as taux_departs_annees_precedentes
    from (select distinct year(jour) as annee from cumuls where jour between $debut and $fin)
        as y
    join annees as a on a.annee < y.annee
    group by all
),
recents as (
    select c.code_departement, c.jour, count(*) as nb_mailles_jours
    from cumuls as c
    join metier.fct_mailles_jours as m
        on m.code_departement = c.code_departement
        and m.date_acquisition between c.jour - interval 7 day and c.jour - interval 1 day
    where c.jour between $debut and $fin
    group by all
)
select
    c.code_departement,
    c.jour,
    c.prevue,
    {colonnes}
from cumuls as c
left join historique as h
    on h.code_departement = c.code_departement and h.annee = year(c.jour)
left join recents as r on r.code_departement = c.code_departement and r.jour = c.jour
left join occupation as o on o.code_departement = c.code_departement
where c.jour between $debut and $fin
order by c.jour, c.code_departement
"""


def niveaux_courants() -> tuple[tuple[float, str], ...]:
    return NIVEAUX_AUSTRALIE if pays_courant() == "australie" else NIVEAUX


def niveau(probabilite: float) -> str:
    return next(libelle for seuil, libelle in niveaux_courants() if probabilite >= seuil)


def rangs_centiles(historique: np.ndarray, scores: np.ndarray) -> np.ndarray:
    """Part des scores historiques inférieurs ou égaux à chaque score (1.0 = le plus haut)."""
    triees = np.sort(historique)
    return np.searchsorted(triees, scores, side="right") / len(triees)


def requetes_prevision(
    con: duckdb.DuckDBPyConnection, aujourd_hui: date, fin: date
) -> list[Requete]:
    """Une requête par département, des jours absents de la réanalyse jusqu'à `fin`."""
    derniers = dict(
        con.execute(
            "select code_departement, max(jour) from raw.meteo_jour where jour <= ? group by all",
            [aujourd_hui],
        ).fetchall()
    )
    requetes = []
    for p in points_departements(con):
        dernier = derniers.get(p.code_departement)
        if dernier is None or (aujourd_hui - dernier).days > RETARD_MAX_JOURS:
            log.warning("Météo de %s trop ancienne ou absente : pas de score", p.code_departement)
            continue
        if dernier < fin:
            requetes.append(Requete(p, dernier + timedelta(1), fin))
    return requetes


def charger_prevision(
    con: duckdb.DuckDBPyConnection, client: ClientMeteo, requetes: list[Requete]
) -> int:
    """Les prévisions dans la table temporaire `prevision` (jamais dans raw.meteo_jour)."""
    con.execute(
        "create or replace temp table prevision as "
        "select * exclude (loaded_at) from raw.meteo_jour limit 0"
    )
    lignes = []
    for r in requetes:
        texte, _ = client.recuperer(r)
        lignes += lire_reponse(texte, r.point)
    if lignes:
        con.executemany(
            f"insert into prevision values ({', '.join(['?'] * (4 + len(VARIABLES)))})", lignes
        )
    return len(lignes)


def features(
    con: duckdb.DuckDBPyConnection, debut: date, fin: date
) -> tuple[list[tuple[str, date]], np.ndarray, np.ndarray, list[dict[str, Any]]]:
    """((département, jour), prévue ?, matrice des features, valeurs météo affichées)."""
    con.execute(
        "create or replace temp table occupation "
        "(code_departement varchar, part_vegetation_naturelle double, part_agricole double)"
    )
    con.executemany("insert into occupation values (?, ?, ?)", occupation_departements(con))
    sql = SQL_FEATURES_JOUR.format(
        meteo=", ".join(VARIABLES.values()),
        fenetre=FENETRE_JOURS,
        pluie_min=PLUIE_MIN_MM,
        colonnes=",\n    ".join(
            "coalesce(r.nb_mailles_jours, 0) as mailles_jours_7j_precedents"
            if f == "mailles_jours_7j_precedents"
            else f
            for f in FEATURES
        ),
    )
    lignes = con.execute(sql, {"debut": debut, "fin": fin}).fetchall()
    if not lignes:
        raise PredictionError(f"Aucune météo du {debut} au {fin} : pas de score")
    cles = [(ligne[0], ligne[1]) for ligne in lignes]
    prevue = np.array([bool(ligne[2]) for ligne in lignes])
    x = np.array([ligne[3:] for ligne in lignes], dtype=float)  # None -> nan
    affiche = [dict(zip(FEATURES, ligne[3:], strict=True)) for ligne in lignes]
    return cles, prevue, x, affiche


def scorer(
    con: duckdb.DuckDBPyConnection,
    modele: HistGradientBoostingClassifier,
    debut: date,
    fin: date,
    now: datetime,
) -> list[tuple[Any, ...]]:
    entraine_le = con.execute("select max(entraine_le) from meta.modele_risque").fetchone()[0]  # type: ignore[index]
    cles, prevue, x, affiche = features(con, debut, fin)
    historique = modele.predict_proba(charger_features(con).x)[:, 1]
    p = modele.predict_proba(x)[:, 1]
    rangs = rangs_centiles(historique, p)
    return [
        (
            jour,
            code,
            float(pi),
            round(float(ri), 4),
            niveau(float(pi)),
            a["temperature_max_c"],
            a["vent_max_kmh"],
            a["humidite_min_pct"],
            a["pluie_30j_mm"],
            a["jours_sans_pluie"],
            bool(pr),
            entraine_le,
            now,
        )
        for (code, jour), pr, pi, ri, a in zip(cles, prevue, p, rangs, affiche, strict=True)
    ]


def run(
    settings: Settings,
    *,
    aujourd_hui: date | None = None,
    http: httpx.Client | None = None,
    url: str = URL_PREVISION,
    horizon: int | None = None,
    jours_passes: int = JOURS_PASSES,
) -> dict[str, Any]:
    """Scores d'aujourd'hui et des `horizon` jours suivants (remplacés à chaque exécution),
    et des `jours_passes` jours précédents qui manquent (jamais remplacés)."""
    if horizon is None:
        horizon = HORIZON_AUSTRALIE if pays_courant() == "australie" else HORIZON_JOURS
    aujourd_hui = aujourd_hui or datetime.now(UTC).date()
    debut = aujourd_hui - timedelta(jours_passes)
    fin = aujourd_hui + timedelta(horizon)
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    client = ClientMeteo(url, http=http)
    try:
        con.execute(DDL)
        con.execute(DDL_MODELE)
        # Pas de modèle : on s'arrête avant d'appeler Open-Meteo.
        modele = charger_modele(con)
        requetes = requetes_prevision(con, aujourd_hui, fin)
        nb_prevus = charger_prevision(con, client, requetes)
        lignes = scorer(con, modele, debut, fin, now)
        valeurs = ", ".join(["?"] * 13)
        passes = [ligne for ligne in lignes if ligne[0] < aujourd_hui]
        avenir = [ligne for ligne in lignes if ligne[0] >= aujourd_hui]
        avant = storage.scalaire(con, "select count(*) from prediction.risque_jour")
        if passes:
            con.executemany(
                f"insert or ignore into prediction.risque_jour values ({valeurs})", passes
            )
        nb_passes = storage.scalaire(con, "select count(*) from prediction.risque_jour") - avant
        if avenir:
            con.executemany(
                f"insert or replace into prediction.risque_jour values ({valeurs})", avenir
            )
        niveaux: dict[str, int] = {}
        for ligne in avenir:
            if ligne[0] == aujourd_hui:
                niveaux[ligne[4]] = niveaux.get(ligne[4], 0) + 1
        departements = sum(niveaux.values())
        log.info(
            "Risque du %s : %d départements (%d jours-départements prévus) : %s ; "
            "%d jours à venir, %d départements-jours passés complétés",
            aujourd_hui,
            departements,
            nb_prevus,
            niveaux,
            len({ligne[0] for ligne in avenir}),
            nb_passes,
        )
        return {
            "jour": aujourd_hui.isoformat(),
            "departements": departements,
            "jours_prevus": nb_prevus,
            "niveaux": niveaux,
            "jours_a_venir": len({ligne[0] for ligne in avenir}),
            "passes_completes": nb_passes,
        }
    finally:
        con.close()
        if http is None:
            client.http.close()


def creer_table(settings: Settings) -> None:
    """La table existe toujours, même vide : la publication l'exporte."""
    con = storage.connect(settings.duckdb_path)
    try:
        con.execute(DDL)
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Risque de départ d'un grand feu par département, d'un an avant "
        "aujourd'hui à 15 jours après"
    )
    parser.add_argument(
        "--jour", type=date.fromisoformat, help="jour pris pour aujourd'hui (AAAA-MM-JJ)"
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
        resultat = run(settings, aujourd_hui=args.jour)
    except (PredictionError, MeteoError, OSError) as exc:
        log.error("Échec : %s", exc)
        return 1
    print(json.dumps(resultat, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
