"""Détections Himawari-9 de DEA Hotspots pour le suivi des feux en cours."""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import numpy as np

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.himawari")
URL = "https://hotspots.dea.ga.gov.au/geoserver/public/wfs"
COUNT = 40000
BUDGET = 120.0  # secondes de réseau par exécution
JOURS = 10
JOURS_REDEMANDES = 3  # les retards de livraison atteignent deux jours
RAYON_KM = 4.0
CELLULE_DEG = 0.02
MIN_OBSERVATIONS = 3
DDL = """create schema if not exists raw;
create table if not exists raw.himawari_detections (
 id varchar, latitude double, longitude double, datetime timestamp, power double,
 confidence varchar, australian_state varchar, load_dt timestamp, jour date, loaded_at timestamp
)"""

# Résumé gardé pour toujours (quelques lignes par jour) : à quelles heures brûlent les grands feux.
DDL_SUIVI = """create table if not exists raw.himawari_suivi (
 episode_id varchar, jour date, premiere_heure timestamp, derniere_heure timestamp,
 heures_actives integer, heure_pic timestamp, primary key (episode_id, jour)
)"""

INSERTION = """insert into raw.himawari_detections
select r.id, r.latitude, r.longitude, r.datetime, r.power, r.confidence, r.australian_state,
    r.load_dt, r.jour, ?2
from (select unnest(from_json(?1, '[{"id": "VARCHAR", "latitude": "DOUBLE",
    "longitude": "DOUBLE", "datetime": "TIMESTAMP", "power": "DOUBLE", "confidence": "VARCHAR",
    "australian_state": "VARCHAR", "load_dt": "TIMESTAMP", "jour": "DATE"}]')) as r)"""


class HimawariError(RuntimeError):
    """Erreur de téléchargement ou de traitement Himawari."""


Detection = dict[str, Any]


def lire_csv(texte: str, jour: date) -> list[Detection]:
    if texte.lstrip().startswith("<") or "ExceptionReport" in texte[:1000]:
        raise HimawariError("DEA Hotspots a renvoyé une erreur XML")
    lecteur = csv.DictReader(io.StringIO(texte))
    if not lecteur.fieldnames or not {"id", "latitude", "longitude", "datetime"} <= set(
        lecteur.fieldnames
    ):
        raise HimawariError("Colonnes CSV Himawari absentes")
    lignes = list(lecteur)
    if len(lignes) >= COUNT:
        raise HimawariError(f"Réponse tronquée : au moins {COUNT} lignes")
    resultat = []
    for r in lignes:
        try:
            instant = datetime.fromisoformat(r["datetime"].replace("Z", "+00:00"))
            resultat.append(
                {
                    "id": r["id"],
                    "latitude": float(r["latitude"]),
                    "longitude": float(r["longitude"]),
                    "datetime": instant.replace(tzinfo=None),
                    "power": float(r["power"]) if r.get("power") else None,
                    "confidence": r.get("confidence", ""),
                    "australian_state": r.get("australian_state", ""),
                    "load_dt": r.get("load_dt") or None,
                    "jour": jour,
                }
            )
        except (ValueError, KeyError) as exc:
            raise HimawariError(f"Ligne CSV illisible : {exc}") from exc
    return resultat


def _colonnes(detections: Sequence[Detection]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Latitudes, longitudes et instants (en secondes) d'une liste de détections."""
    return (
        np.array([d["latitude"] for d in detections], dtype=float),
        np.array([d["longitude"] for d in detections], dtype=float),
        np.array([d["datetime"] for d in detections], dtype="datetime64[s]").astype("int64"),
    )


def _distance_km(lat: float, lon: float, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    dy = (lats - lat) * 111.0
    dx = (lons - lon) * (111.0 * math.cos(math.radians(lat)))
    return np.hypot(dx, dy)


def suivi_horaire(
    detections: Sequence[Detection], feux: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Activité de chaque feu, par jour UTC, d'après les détections à moins de RAYON_KM.

    Un feu : `id`, `positions` (liste de (latitude, longitude)), `debut` et `fin` (dates)."""
    lats, lons, _ = _colonnes(detections)
    resultat = []
    for feu in feux:
        proche = np.zeros(len(detections), dtype=bool)
        for lat, lon in feu["positions"]:
            proche |= _distance_km(lat, lon, lats, lons) <= RAYON_KM
        puissances: dict[date, dict[datetime, float]] = {}
        for i in np.flatnonzero(proche):
            d = detections[int(i)]
            jour = d["datetime"].date()
            if feu["debut"] <= jour <= feu["fin"]:
                heure = d["datetime"].replace(minute=0, second=0, microsecond=0)
                heures = puissances.setdefault(jour, {})
                heures[heure] = heures.get(heure, 0.0) + (d["power"] or 0.0)
        for jour, heures in sorted(puissances.items()):
            resultat.append(
                {
                    "id": feu["id"],
                    "jour": jour,
                    "premiere_heure": min(heures),
                    "derniere_heure": max(heures),
                    "heures_actives": len(heures),
                    "heure_pic": max(heures.items(), key=lambda h: h[1])[0],
                }
            )
    return resultat


def lever_coucher(jour: date, latitude: float, longitude: float) -> tuple[datetime, datetime]:
    """Lever et coucher approximatifs par formule solaire NOAA, en UTC."""
    n = jour.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    eq = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    dec = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    c = (math.sin(math.radians(-0.833)) - math.sin(math.radians(latitude)) * math.sin(dec)) / (
        math.cos(math.radians(latitude)) * math.cos(dec)
    )
    delta = 720 if c >= 1 else 0 if c <= -1 else 4 * math.degrees(math.acos(c))
    midi = 720 - 4 * longitude - eq
    base = datetime.combine(jour, datetime.min.time())
    return (base + timedelta(minutes=midi - delta), base + timedelta(minutes=midi + delta))


def _pres_du_soleil_rasant(instants: Sequence[datetime], lat: float, lon: float) -> bool:
    """Vrai si toutes les observations sont à moins d'une heure du lever ou du coucher."""
    bascules = lever_coucher(instants[0].date(), lat, lon)

    def ecart(a: datetime, b: datetime) -> float:
        # Écart d'horloge : en Australie, le lever du soleil tombe souvent la veille en UTC.
        s = (a - b).total_seconds() % 86400
        return min(s, 86400 - s)

    return all(min(ecart(t, b) for b in bascules) <= 3600 for t in instants)


def signaux_a_confirmer(
    detections: Sequence[Detection],
    noaa20: Sequence[Detection] = (),
    sites_industriels: Sequence[tuple[float, float]] = (),
) -> list[dict[str, Any]]:
    """Cellules de 2 km vues plusieurs fois dans la journée, mais pas par NOAA-20."""
    groupes: dict[tuple[date, int, int], set[datetime]] = {}
    for d in detections:
        cle = (
            d["datetime"].date(),
            math.floor(d["latitude"] / CELLULE_DEG),
            math.floor(d["longitude"] / CELLULE_DEG),
        )
        groupes.setdefault(cle, set()).add(d["datetime"])
    nlat, nlon, ninstant = _colonnes(noaa20)
    slat = np.array([s[0] for s in sites_industriels], dtype=float)
    slon = np.array([s[1] for s in sites_industriels], dtype=float)
    resultat = []
    for (jour, ligne, colonne), vus in sorted(groupes.items()):
        if len(vus) < MIN_OBSERVATIONS:
            continue
        instants = sorted(vus)
        lat, lon = (ligne + 0.5) * CELLULE_DEG, (colonne + 0.5) * CELLULE_DEG
        if (_distance_km(lat, lon, slat, slon) <= RAYON_KM).any():
            continue
        debut, fin = np.array([instants[0], instants[-1]], dtype="datetime64[s]").astype("int64")
        recent = (ninstant >= debut - 86400) & (ninstant <= fin + 86400)
        if (_distance_km(lat, lon, nlat[recent], nlon[recent]) <= RAYON_KM).any():
            continue
        if _pres_du_soleil_rasant(instants, lat, lon):
            continue
        resultat.append(
            {
                "jour": jour,
                "latitude": lat,
                "longitude": lon,
                "observations": len(instants),
                "premiere_vue": instants[0],
                "derniere_vue": instants[-1],
            }
        )
    return resultat


def _telecharger(client: httpx.Client, jour: date, deadline: float) -> list[Detection]:
    debut, fin = jour.isoformat() + "T00:00:00Z", (jour + timedelta(1)).isoformat() + "T00:00:00Z"
    params: dict[str, str | int] = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "public:hotspots",
        "outputFormat": "csv",
        "count": COUNT,
        "cql_filter": f"datetime >= '{debut}' AND datetime < '{fin}' AND product='BRIGHT AHI'",
    }
    for essai in range(3):
        try:
            restant = deadline - time.monotonic()
            if restant <= 0:
                raise HimawariError("Budget réseau de deux minutes épuisé")
            r = client.get(URL, params=params, timeout=min(20, restant))
            r.raise_for_status()
            return lire_csv(r.text, jour)
        except (httpx.HTTPError, HimawariError) as exc:
            if essai == 2 or time.monotonic() >= deadline:
                raise HimawariError(f"Échec du {jour} : {exc}") from exc
            time.sleep(min(1 + essai, max(0, deadline - time.monotonic())))
    raise AssertionError("inatteignable")


def run(
    settings: Settings,
    *,
    http: httpx.Client | None = None,
    aujourd_hui: date | None = None,
) -> dict[str, Any]:
    """Rafraîchit les dix derniers jours ; une erreur de jour conserve ses anciennes lignes."""
    today = aujourd_hui or datetime.now(UTC).date()
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    client = http or httpx.Client()
    erreurs = []
    try:
        con.execute(DDL)
        jours = [today - timedelta(i) for i in range(JOURS)]
        reseau = 0.0
        # Un jour n'est complet que s'il a été chargé après le délai des retards de livraison.
        complets = {
            r[0]
            for r in con.execute(
                "select jour from raw.himawari_detections group by jour "
                "having max(loaded_at)::date >= jour + ?",
                [JOURS_REDEMANDES],
            ).fetchall()
        }
        a_charger = [j for j in jours if j not in complets]
        for jour in a_charger:
            transaction = False
            try:
                debut = time.monotonic()
                try:
                    rows = _telecharger(client, jour, debut + BUDGET - reseau)
                finally:
                    reseau += time.monotonic() - debut
                con.execute("begin transaction")
                transaction = True
                con.execute("delete from raw.himawari_detections where jour = ?", [jour])
                # En bloc : ligne par ligne, 10 jours prenaient près de 3 minutes.
                con.execute(INSERTION, [json.dumps(rows, default=str), now])
                con.execute("commit")
                transaction = False
            except Exception as exc:
                if transaction:
                    con.execute("rollback")
                log.warning("Himawari, %s non mis à jour : %s", jour, exc)
                erreurs.append(f"{jour} : {exc}")
        con.execute(
            "delete from raw.himawari_detections where jour < ?", [today - timedelta(JOURS - 1)]
        )
        return {"jours": len(a_charger) - len(erreurs), "erreurs": erreurs}
    finally:
        con.close()
        if http is None:
            client.close()


def calculer(settings: Settings, *, grand: str) -> dict[str, int]:
    """Après dbt : suivi des grands feux récents et signaux à confirmer.

    `grand` : condition SQL d'un grand feu sur l'épisode `e` (`tableau.pays.Pays.grand`).
    Écrit `raw.himawari_suivi` (cumulé) et le schéma `himawari` (refait à chaque fois). Rien de
    tout cela n'entre dans les statistiques."""
    con = storage.connect(settings.duckdb_path)
    try:
        con.execute("load spatial")
        con.execute(DDL)
        con.execute(DDL_SUIVI)
        curseur = con.execute("select * from raw.himawari_detections")
        colonnes = [d[0] for d in curseur.description or []]
        detections = [dict(zip(colonnes, r, strict=True)) for r in curseur.fetchall()]

        feux = [
            {
                "id": ident,
                "positions": positions,
                "debut": debut,
                # Le feu a pu continuer après le dernier passage de NOAA-20.
                "fin": fin + timedelta(1),
            }
            for ident, debut, fin, positions in con.execute(
                f"""
                select e.episode_id, any_value(e.date_debut), any_value(e.date_fin),
                    list(distinct (
                        round(m.latitude / 0.02) * 0.02, round(m.longitude / 0.02) * 0.02
                    ))
                from metier.agg_episodes as e
                join metier.fct_mailles_jours as m using (episode_id)
                where {grand} and e.date_fin >= current_date - ?
                group by e.episode_id
                """,
                [JOURS],
            ).fetchall()
        ]
        suivi = suivi_horaire(detections, feux)
        if suivi:
            con.executemany(
                "insert or replace into raw.himawari_suivi values (?, ?, ?, ?, ?, ?)",
                [tuple(s.values()) for s in suivi],
            )

        noaa20 = [
            {"latitude": lat, "longitude": lon, "datetime": t}
            for lat, lon, t in con.execute(
                "select latitude, longitude, acquis_le_utc from nettoye.int_detections_retenues "
                "where date_acquisition >= current_date - ?",
                [JOURS + 2],
            ).fetchall()
        ]
        sites = con.execute("select latitude, longitude from raw.ref_sites_industriels").fetchall()
        # Les signaux des deux derniers jours seulement : plus anciens, ils n'aident plus.
        dernier = max((d["jour"] for d in detections), default=None)
        recentes = [d for d in detections if dernier and (dernier - d["jour"]).days < 2]
        signaux = signaux_a_confirmer(recentes, noaa20, sites)
        con.execute("create schema if not exists himawari")
        con.execute(
            "create or replace temp table s (jour date, latitude double, longitude double, "
            "observations integer, premiere_vue timestamp, derniere_vue timestamp)"
        )
        if signaux:
            con.executemany(
                "insert into s values (?, ?, ?, ?, ?, ?)", [tuple(s.values()) for s in signaux]
            )
        # Sur terre seulement : le rectangle interrogé couvre aussi l'Indonésie.
        con.execute(
            """
            create or replace table himawari.himawari_signaux as
            select s.*, d.nom_departement, d.code_region
            from s join nettoye.stg_ref__departements as d
                on ST_Contains(d.geometrie, ST_Point(s.longitude, s.latitude))
            """
        )
        con.execute(
            "create or replace table himawari.himawari_etat as "
            "select max(datetime) as derniere_observation from raw.himawari_detections"
        )
        nb = storage.scalaire(con, "select count(*) from himawari.himawari_signaux")
        return {"feux_suivis": len({s["id"] for s in suivi}), "signaux": nb}
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(
        description="Charge les détections Himawari de DEA Hotspots"
    ).parse_args(argv)
    try:
        settings = load_settings(require_key=False)
        result = run(settings)
        return 1 if result["erreurs"] else 0
    except (ConfigError, HimawariError, OSError) as exc:
        log.error("Échec Himawari : %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
