"""Météo quotidienne de chaque département de métropole, depuis la fin de l'an 2000.

Les grands feux dépendent du temps qu'il fait : sécheresse, chaleur, vent, air sec. Pour
relier les feux à la météo (et plus tard prévoir le risque), on charge chaque jour, pour le
centre de chaque département, six variables de la réanalyse ERA5 servie par Open-Meteo
(gratuit sans clé pour un usage non commercial, données sous CC BY 4.0).

Le quota gratuit est de 10 000 « appels » par jour et 5 000 par heure. Un appel couvre deux
semaines et dix variables pour un point : 26 ans pour un point en coûtent environ 408, les
96 départements environ 39 000. Le rattrapage se fait donc par morceaux :

- chaque exécution dépense au plus `BUDGET` appels (sous le quota horaire), puis s'arrête ;
- elle reprend là où la précédente s'est arrêtée : pour chaque département, on ne demande
  que les jours après le dernier jour chargé ;
- les derniers jours (réanalyse provisoire, publiée avec quelques jours de retard) sont
  redemandés à chaque exécution, et remplacent les anciennes valeurs ;
- les mises à jour des départements déjà rattrapés passent avant le rattrapage, pour que
  la météo récente soit toujours à jour.

Un département est représenté par un seul point, son centre : c'est grossier pour un grand
département de montagne, mais assez pour dire s'il fait sec et chaud.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import duckdb
import httpx

from feux_pipeline import storage
from feux_pipeline.bdiff import centre_geometrie, est_metropole
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.meteo")

# Variables Open-Meteo -> colonnes de raw.meteo_jour.
VARIABLES = {
    "temperature_2m_max": "temperature_max_c",
    "precipitation_sum": "precipitation_mm",
    "wind_speed_10m_max": "vent_max_kmh",
    "relative_humidity_2m_min": "humidite_min_pct",
    "et0_fao_evapotranspiration": "evapotranspiration_mm",
    "vapour_pressure_deficit_max": "deficit_vapeur_max_kpa",
}
# Premier jour des données FIRMS : la météo avant ne sert à rien.
DEBUT = date(2000, 11, 1)
# La réanalyse est publiée avec quelques jours de retard, puis consolidée : on redemande
# toujours les derniers jours.
RECOUVREMENT_JOURS = 10
TRANCHE_JOURS = 366
# Sous le quota horaire de 5 000 appels, avec de la marge pour les autres exécutions.
BUDGET = 4500.0
# Limite de 600 appels par minute : Open-Meteo répond 429 « Minutely API request limit
# exceeded » ; on attend la minute suivante au lieu d'arrêter le run.
PAUSE_MINUTE_S = 61.0


class MeteoError(RuntimeError):
    """Réponse illisible ou refus durable d'Open-Meteo."""


class QuotaAtteintError(MeteoError):
    """Open-Meteo refuse pour quota : on garde ce qui est chargé, la suite au prochain run."""


@dataclass(frozen=True)
class Point:
    code_departement: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Requete:
    point: Point
    debut: date
    fin: date

    @property
    def nb_jours(self) -> int:
        return (self.fin - self.debut).days + 1

    @property
    def cout(self) -> float:
        """Coût estimé en appels (règle publiée par Open-Meteo, vérifiée : 408,5 pour 26 ans)."""
        return max(1.0, self.nb_jours / 14 * len(VARIABLES) / 10)


def points_departements(con: duckdb.DuckDBPyConnection) -> list[Point]:
    """Le centre de chaque département de métropole, d'après raw.ref_departements."""
    points = []
    for code, geojson in con.execute(
        "select code, geometrie_geojson from raw.ref_departements order by code"
    ).fetchall():
        if not est_metropole(code):
            continue
        lon, lat = centre_geometrie(json.loads(geojson))
        points.append(Point(code, round(lat, 3), round(lon, 3)))
    return points


def _derniers_jours(con: duckdb.DuckDBPyConnection) -> dict[str, date]:
    return dict(
        con.execute(
            "select code_departement, max(jour) from raw.meteo_jour group by all"
        ).fetchall()
    )


def _a_rattraper(dernier: date | None, fin: date) -> bool:
    return dernier is None or fin - dernier > timedelta(TRANCHE_JOURS)


def departements_a_rattraper(
    con: duckdb.DuckDBPyConnection, points: Iterable[Point], fin: date
) -> list[str]:
    """Les départements dont l'historique n'est pas encore chargé jusqu'à `fin`."""
    derniers = _derniers_jours(con)
    return [
        p.code_departement for p in points if _a_rattraper(derniers.get(p.code_departement), fin)
    ]


def planifier(con: duckdb.DuckDBPyConnection, points: Iterable[Point], fin: date) -> list[Requete]:
    """Les requêtes à faire : mises à jour d'abord, rattrapage ensuite, par tranches d'un an."""
    derniers = _derniers_jours(con)
    mises_a_jour: list[Requete] = []
    rattrapage: list[Requete] = []
    for p in points:
        dernier = derniers.get(p.code_departement)
        debut = (
            DEBUT if dernier is None else max(DEBUT, dernier - timedelta(RECOUVREMENT_JOURS - 1))
        )
        liste = rattrapage if _a_rattraper(dernier, fin) else mises_a_jour
        while debut <= fin:
            fin_tranche = min(fin, debut + timedelta(TRANCHE_JOURS - 1))
            liste.append(Requete(p, debut, fin_tranche))
            debut = fin_tranche + timedelta(1)
    return mises_a_jour + rattrapage


def lire_reponse(texte: str, point: Point) -> list[tuple[Any, ...]]:
    """Les lignes d'une réponse Open-Meteo ; les jours sans aucune valeur sont ignorés."""
    try:
        data = json.loads(texte)
        quotidien = data["daily"]
        jours = quotidien["time"]
        colonnes = [quotidien[v] for v in VARIABLES]
    except (ValueError, KeyError, TypeError) as exc:
        raise MeteoError(f"Réponse Open-Meteo illisible : {exc}") from exc
    lignes = []
    for i, jour in enumerate(jours):
        valeurs = [c[i] for c in colonnes]
        if all(v is None for v in valeurs):
            continue  # pas encore publié
        lignes.append(
            (
                point.code_departement,
                date.fromisoformat(jour),
                point.latitude,
                point.longitude,
                *valeurs,
            )
        )
    return lignes


def charger(con: duckdb.DuckDBPyConnection, lignes: list[tuple[Any, ...]], now: datetime) -> int:
    if lignes:
        con.executemany(
            f"insert or replace into raw.meteo_jour values ({', '.join(['?'] * 11)})",
            [(*ligne, now) for ligne in lignes],
        )
    return len(lignes)


class ClientMeteo:
    def __init__(
        self,
        url: str,
        *,
        http: httpx.Client | None = None,
        attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.url = url
        self.http = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
        self.attempts = attempts
        self.sleep = sleep

    def recuperer(self, requete: Requete) -> tuple[str, float]:
        """Le JSON de la requête et son coût réel (en-tête X-RateLimit-Cost s'il existe)."""
        params: dict[str, str | float] = {
            "latitude": requete.point.latitude,
            "longitude": requete.point.longitude,
            "start_date": requete.debut.isoformat(),
            "end_date": requete.fin.isoformat(),
            "daily": ",".join(VARIABLES),
            "timezone": "GMT",
        }
        for attempt in range(1, self.attempts + 1):
            try:
                resp = self.http.get(self.url, params=params)
            except httpx.TransportError as exc:
                error: Exception = exc
            else:
                if resp.status_code == 429:
                    motif = resp.text[:300]
                    if "minut" not in motif.lower() or attempt == self.attempts:
                        raise QuotaAtteintError(f"Quota Open-Meteo atteint : {motif}")
                    log.warning("Limite par minute (%s), pause de %.0f s", motif, PAUSE_MINUTE_S)
                    self.sleep(PAUSE_MINUTE_S)
                    continue
                if resp.status_code < 500:
                    if resp.status_code >= 400:
                        raise MeteoError(
                            f"Requête refusée (HTTP {resp.status_code}) : {resp.text[:200]}"
                        )
                    try:
                        cout = float(resp.headers.get("x-ratelimit-cost", requete.cout))
                    except ValueError:
                        cout = requete.cout
                    return resp.text, cout
                error = MeteoError(f"HTTP {resp.status_code}")
            if attempt < self.attempts:
                log.warning("Essai %d/%d échoué (%s), nouvel essai", attempt, self.attempts, error)
                self.sleep(5.0 * attempt)
        raise MeteoError(f"Échec après {self.attempts} essais : {error}")


def run(
    settings: Settings,
    *,
    budget: float = BUDGET,
    http: httpx.Client | None = None,
    aujourd_hui: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Met à jour la météo, puis rattrape l'historique dans la limite du budget d'appels."""
    aujourd_hui = aujourd_hui or datetime.now(UTC).date()
    fin = aujourd_hui - timedelta(1)
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    client = ClientMeteo(settings.meteo_url, http=http, sleep=sleep)
    try:
        points = points_departements(con)
        if not points:
            raise MeteoError("Aucun département chargé : lancer feux-ref d'abord")
        requetes = planifier(con, points, fin)
        depense, faites, lignes, arret = 0.0, 0, 0, ""
        for r in requetes:
            if depense + r.cout > budget:
                arret = "budget"
                break
            try:
                texte, cout = client.recuperer(r)
            except QuotaAtteintError as exc:
                log.warning("%s : la suite au prochain run", exc)
                arret = "quota"
                break
            depense += cout
            faites += 1
            lignes += charger(con, lire_reponse(texte, r.point), now)
        restant = sum(r.cout for r in requetes[faites:])
        complets = storage.scalaire(
            con,
            "select count(*) from (select code_departement from raw.meteo_jour "
            "group by all having min(jour) <= ? and max(jour) >= ?)",
            [DEBUT, fin - timedelta(RECOUVREMENT_JOURS)],
        )
        log.info(
            "%d requêtes, %.0f appels, %d jours-départements chargés ; %d départements sur %d "
            "complets, %.0f appels restants%s",
            faites,
            depense,
            lignes,
            complets,
            len(points),
            restant,
            f" (arrêt : {arret})" if arret else "",
        )
        return {
            "requetes": faites,
            "appels": round(depense, 1),
            "lignes": lignes,
            "departements_complets": complets,
            "departements": len(points),
            "appels_restants": round(restant),
            "arret": arret,
        }
    finally:
        con.close()
        if http is None:
            client.http.close()


def afficher_reste(settings: Settings) -> int:
    """Écrit sur la sortie standard le nombre de départements encore à rattraper.

    Sert au workflow, qui ne lance les exécutions de rattrapage de nuit que s'il en reste.
    Sans département chargé, ou si la base est illisible, renvoie une erreur : le workflow
    lance alors le pipeline par prudence.
    """
    try:
        con = storage.connect(settings.duckdb_path)
        try:
            points = points_departements(con)
            if not points:
                raise MeteoError("aucun département chargé")
            fin = datetime.now(UTC).date() - timedelta(1)
            print(len(departements_a_rattraper(con, points, fin)))
        finally:
            con.close()
    except (MeteoError, OSError, duckdb.Error) as exc:
        log.error("Impossible de compter les départements à rattraper : %s", exc)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Charge la météo quotidienne de chaque département (Open-Meteo, ERA5)"
    )
    parser.add_argument(
        "--budget", type=float, default=BUDGET, help=f"appels au plus (défaut {BUDGET:.0f})"
    )
    parser.add_argument(
        "--reste",
        action="store_true",
        help="affiche le nombre de départements encore à rattraper, sans rien télécharger",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    if args.reste:
        return afficher_reste(settings)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        run(settings, budget=args.budget)
    except (MeteoError, OSError) as exc:
        log.error("Échec du chargement de la météo : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
