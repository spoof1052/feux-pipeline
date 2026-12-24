"""Rattrapage de l'historique FIRMS, aussi loin que l'archive le permet.

L'ingestion quotidienne (`feux-ingest`) ne demande que les derniers jours, en NRT. Ce module
la complète une fois pour toutes par le passé :

- FIRMS publie deux versions des mêmes détections. L'archive « SP » (standard processing),
  retraitée et définitive, mais en retard de plusieurs mois ; le « NRT » (quasi temps réel),
  qui couvre seulement la période que l'archive n'a pas encore rattrapée ;
- pour chaque satellite, on demande donc l'archive SP sur toute sa période, puis le NRT
  après la dernière date de l'archive. Les dates viennent de l'API `data_availability` au
  moment du lancement : rien n'est codé en dur ;
- par fenêtres de 5 jours (le maximum que l'API accepte), avec un budget de transactions par
  10 minutes sous le quota du MAP_KEY (5000) ;
- reprise : une fenêtre déjà chargée avec succès n'est jamais redemandée. Si le rattrapage
  est interrompu, on le relance tel quel ;
- une fenêtre en échec n'arrête pas le rattrapage (il n'y a pas d'état à protéger ici) :
  elle est notée, et la relance la redemande. Mais si FIRMS refuse `MAX_ECHECS_CONSECUTIFS`
  fenêtres de suite, le problème est systématique (format de requête, clé) : on arrête au
  lieu de dépenser le quota et des heures pour rien.

Les doublons entre SP et NRT (même détection, deux produits) sont retirés dans dbt
(modèle int_detections_retenues), pas ici : la couche brute garde tout ce qui a été reçu.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

import duckdb

from feux_pipeline import storage
from feux_pipeline.config import MAX_DAY_RANGE, ConfigError, Settings, load_settings
from feux_pipeline.firms_client import FirmsClient, FirmsError, FirmsRetryableError, RetryPolicy
from feux_pipeline.ingest import RunReport, Window, _ingest_window, setup_logging

log = logging.getLogger("feux_pipeline.historique")

# Satellite -> (produit d'archive SP, produit NRT). NOAA-21 n'a pas (encore) d'archive SP.
# S-NPP n'est plus produit depuis novembre 2026, mais son archive couvre 2012 à 2024 : c'est
# le seul VIIRS avant NOAA-20 (2018).
PLATEFORMES: dict[str, tuple[str | None, str]] = {
    "MODIS": ("MODIS_SP", "MODIS_NRT"),
    "VIIRS_SNPP": ("VIIRS_SNPP_SP", "VIIRS_SNPP_NRT"),
    "VIIRS_NOAA20": ("VIIRS_NOAA20_SP", "VIIRS_NOAA20_NRT"),
    "VIIRS_NOAA21": (None, "VIIRS_NOAA21_NRT"),
}
PLATEFORME_AUSTRALIE = "VIIRS_NOAA20"  # seul satellite des statistiques australiennes

# Le quota est de 5000 transactions par 10 minutes, et « une requête de 7 jours peut compter
# pour plusieurs » (page MAP_KEY de FIRMS), sans dire combien. On compte une unité par jour
# demandé. Mesuré le 2026-12-11 : FIRMS a refusé au bout de ~2 450 jours demandés en 6 minutes,
# donc un jour coûte plus d'une transaction. Budget : 2 000 jours par 10 minutes. Et si FIRMS
# refuse quand même, le client attend que la fenêtre de 10 minutes soit passée (POLITIQUE).
BUDGET_TRANSACTIONS = 2000
POLITIQUE = RetryPolicy(max_attempts=4, rate_limit_delay_s=610.0)
PERIODE_QUOTA_S = 600.0
# Prefixe du run_id : les contrôles « dernière ingestion » ne regardent que l'ingestion
# quotidienne, pas un rattrapage lancé à côté.
MARQUEUR_RUN = "historique"
# Le client réessaie déjà chaque fenêtre (erreurs passagères) : autant d'échecs d'affilée
# signalent un refus systématique. Premier lancement réel : 1 917 fenêtres refusées en
# 44 minutes pour un seul paramètre devenu invalide.
MAX_ECHECS_CONSECUTIFS = 10


class SourceHistorique(Protocol):
    requests_made: int

    def availability(self) -> dict[str, tuple[date, date]]: ...

    def fetch_csv(self, source: str, bbox: str, start: date, day_range: int) -> str: ...


class RattrapageArreteError(RuntimeError):
    """FIRMS refuse toutes les requêtes : inutile de continuer."""


@dataclass(frozen=True)
class Segment:
    """Une période continue à demander à un produit FIRMS."""

    plateforme: str
    source: str
    debut: date
    fin: date

    @property
    def nb_jours(self) -> int:
        return (self.fin - self.debut).days + 1

    def fenetres(self, taille: int = MAX_DAY_RANGE) -> list[Window]:
        fenetres, debut = [], self.debut
        while debut <= self.fin:
            jours = min(taille, (self.fin - debut).days + 1)
            fenetres.append(Window(debut, jours))
            debut += timedelta(days=jours)
        return fenetres


def planifier(
    dispo: dict[str, tuple[date, date]],
    plateformes: list[str],
    depuis: date | None,
    jusqu_a: date,
) -> list[Segment]:
    """Pour chaque satellite : l'archive SP d'abord, puis le NRT après sa dernière date.

    `depuis=None` : aussi loin que l'archive remonte.
    """
    segments: list[Segment] = []
    for plateforme in plateformes:
        sp, nrt = PLATEFORMES[plateforme]
        fin_sp: date | None = None
        if sp and sp in dispo:
            sp_min, sp_max = dispo[sp]
            debut, fin = max(depuis or sp_min, sp_min), min(jusqu_a, sp_max)
            if debut <= fin:
                segments.append(Segment(plateforme, sp, debut, fin))
            fin_sp = sp_max
        if nrt in dispo:
            nrt_min, nrt_max = dispo[nrt]
            debut = max(depuis or nrt_min, nrt_min)
            if fin_sp is not None:
                debut = max(debut, fin_sp + timedelta(days=1))
            fin = min(jusqu_a, nrt_max)
            if debut <= fin:
                segments.append(Segment(plateforme, nrt, debut, fin))
        if not any(s.plateforme == plateforme for s in segments):
            log.warning("%s : aucune donnée disponible sur la période demandée", plateforme)
    return segments


class Quota:
    """Fenêtre glissante : jamais plus de `budget` transactions par `periode_s` secondes."""

    def __init__(
        self,
        budget: int = BUDGET_TRANSACTIONS,
        periode_s: float = PERIODE_QUOTA_S,
        *,
        horloge: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self.budget = budget
        self.periode_s = periode_s
        self.horloge = horloge
        self.dormir = dormir
        self.depenses: deque[tuple[float, int]] = deque()
        self.attente_totale_s = 0.0

    def _purger(self, maintenant: float) -> None:
        while self.depenses and self.depenses[0][0] <= maintenant - self.periode_s:
            self.depenses.popleft()

    def consommer(self, cout: int) -> None:
        """Attend si besoin, puis enregistre la dépense."""
        if cout > self.budget:
            raise ValueError(f"Une requête de coût {cout} dépasse le budget {self.budget}")
        maintenant = self.horloge()
        self._purger(maintenant)
        while sum(c for _, c in self.depenses) + cout > self.budget:
            attente = self.depenses[0][0] + self.periode_s - maintenant
            if attente >= 1:
                log.info("Quota FIRMS : pause de %.0f s", attente)
            self.dormir(attente)
            self.attente_totale_s += attente
            maintenant = self.horloge()
            self._purger(maintenant)
        self.depenses.append((maintenant, cout))


def deja_chargee(con: duckdb.DuckDBPyConnection, source: str, fenetre: Window) -> bool:
    """Vrai si une fenêtre réussie couvre déjà toute cette période pour ce produit."""
    return bool(
        storage.scalaire(
            con,
            """
            select count(*) > 0 from meta.ingestion_windows
            where source = ? and status = 'success' and window_start <= ? and window_end >= ?
            """,
            [source, fenetre.start, fenetre.end],
        )
    )


@dataclass(frozen=True)
class Estimation:
    nb_requetes: int
    nb_transactions: int
    duree_min_s: float


def estimer(segments: list[Segment], *, budget: int = BUDGET_TRANSACTIONS) -> Estimation:
    """Ordre de grandeur : ~2 s par requête, et au moins le temps imposé par le quota."""
    nb_requetes = sum(len(s.fenetres()) for s in segments)
    nb_transactions = sum(s.nb_jours for s in segments)
    duree = max(nb_requetes * 2.5, (nb_transactions / budget - 1) * PERIODE_QUOTA_S)
    return Estimation(nb_requetes, nb_transactions, duree)


def run(
    settings: Settings,
    *,
    depuis: date | None,
    jusqu_a: date | None = None,
    plateformes: list[str] | None = None,
    client: SourceHistorique | None = None,
    quota: Quota | None = None,
    pause_s: float = 0.5,
) -> RunReport:
    jusqu_a = jusqu_a or datetime.now(UTC).date()
    plateformes = plateformes or list(PLATEFORMES)
    run_id = (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + f"-{MARQUEUR_RUN}-" + uuid.uuid4().hex[:6]
    )
    report = RunReport(run_id)
    client = client or FirmsClient(settings.map_key, retry=POLITIQUE)
    quota = quota or Quota()
    t0 = time.monotonic()

    segments = planifier(client.availability(), plateformes, depuis, jusqu_a)
    est = estimer(segments)
    for s in segments:
        log.info(
            "%s : %s du %s au %s (%d jours)", s.plateforme, s.source, s.debut, s.fin, s.nb_jours
        )
    log.info(
        "%d requêtes, ~%d transactions, au moins %.0f min",
        est.nb_requetes,
        est.nb_transactions,
        est.duree_min_s / 60,
    )

    con = storage.connect(settings.duckdb_path)
    con.execute(
        "insert into meta.ingestion_runs (run_id, started_at, status, bbox, sources) "
        "values (?, ?, 'running', ?, ?)",
        [
            run_id,
            datetime.now(UTC).replace(tzinfo=None),
            settings.bbox_str,
            ",".join(s.source for s in segments),
        ],
    )
    deja = echecs_consecutifs = 0
    try:
        for segment in segments:
            for fenetre in segment.fenetres():
                if deja_chargee(con, segment.source, fenetre):
                    deja += 1
                    continue
                quota.consommer(fenetre.days)
                if _ingest_window(con, client, settings, segment.source, fenetre, report):
                    echecs_consecutifs = 0
                else:
                    echecs_consecutifs += 1
                    if echecs_consecutifs >= MAX_ECHECS_CONSECUTIFS:
                        raise RattrapageArreteError(
                            f"{echecs_consecutifs} fenêtres refusées d'affilée, arrêt du "
                            f"rattrapage. Dernière erreur : {report.errors[-1]}"
                        )
                time.sleep(pause_s)
    except RattrapageArreteError as exc:
        log.error("%s", exc)
        report.errors.append(str(exc))
    finally:
        duree = time.monotonic() - t0
        con.execute(
            """
            update meta.ingestion_runs set
                finished_at = ?, status = ?, windows_ok = ?, windows_failed = ?,
                http_requests = ?, rows_fetched = ?, rows_inserted = ?, duration_s = ?, error = ?
            where run_id = ?
            """,
            [
                datetime.now(UTC).replace(tzinfo=None),
                report.status,
                report.windows_ok,
                report.windows_failed,
                client.requests_made,
                report.rows_fetched,
                report.rows_inserted,
                round(duree, 2),
                " | ".join(report.errors)[:2000] or None,
                run_id,
            ],
        )
        con.close()
        log.info(
            "Fin %s : statut=%s, fenêtres chargées=%d, en échec=%d, déjà présentes=%d, "
            "lignes reçues=%d, nouvelles=%d, durée=%.0f min (dont %.0f min de pause quota)",
            run_id,
            report.status,
            report.windows_ok,
            report.windows_failed,
            deja,
            report.rows_fetched,
            report.rows_inserted,
            duree / 60,
            quota.attente_totale_s / 60,
        )
    return report


def _date(texte: str) -> date:
    try:
        return date.fromisoformat(texte)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"date attendue au format AAAA-MM-JJ : {texte!r}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rattrapage de l'historique NASA FIRMS (archive SP puis NRT)"
    )
    parser.add_argument(
        "--depuis",
        type=_date,
        help="première date (AAAA-MM-JJ) ; par défaut, le plus loin possible",
    )
    parser.add_argument("--jusqu-a", type=_date, help="dernière date ; par défaut, aujourd'hui")
    parser.add_argument(
        "--plateformes",
        help=f"satellites, séparés par des virgules (défaut : {','.join(PLATEFORMES)} ; "
        f"en Australie, {PLATEFORME_AUSTRALIE} seul)",
    )
    parser.add_argument(
        "--simulation",
        action="store_true",
        help="affiche le plan (périodes, requêtes, durée) sans rien télécharger",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    choix = ",".join(PLATEFORMES) if args.plateformes is None else args.plateformes
    plateformes = [p.strip().upper() for p in choix.split(",") if p.strip()]
    inconnues = sorted(set(plateformes) - set(PLATEFORMES))
    if inconnues or not plateformes:
        print(f"Plateformes inconnues : {inconnues or 'liste vide'}", file=sys.stderr)
        return 2
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    if args.plateformes is None and settings.pays == "australie":
        plateformes = [PLATEFORME_AUSTRALIE]
    setup_logging(settings.log_dir, args.log_level)
    jusqu_a = args.jusqu_a or datetime.now(UTC).date()

    if args.simulation:
        client = FirmsClient(settings.map_key)
        try:
            dispo = client.availability()
        except (FirmsError, FirmsRetryableError) as exc:
            log.error("Disponibilité FIRMS illisible : %s", exc)
            return 1
        segments = planifier(dispo, plateformes, args.depuis, jusqu_a)
        for s in segments:
            print(f"{s.plateforme:13} {s.source:17} {s.debut} -> {s.fin}  ({s.nb_jours} jours)")
        est = estimer(segments)
        print(
            f"\n{est.nb_requetes} requêtes, ~{est.nb_transactions} transactions "
            f"(budget {BUDGET_TRANSACTIONS} / 10 min), au moins {est.duree_min_s / 60:.0f} min."
        )
        return 0

    report = run(settings, depuis=args.depuis, jusqu_a=jusqu_a, plateformes=plateformes)
    return 0 if report.status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
