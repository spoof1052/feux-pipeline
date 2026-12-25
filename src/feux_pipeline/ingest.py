"""Ingestion incrémentale des détections FIRMS.

Principe :
- pour chaque capteur, on lit la dernière date chargée (meta.ingestion_state) ;
- on redemande depuis cette date moins `overlap_days` (les données NRT d'une journée
  continuent d'arriver après coup), jusqu'à aujourd'hui (UTC), par fenêtres de 1 à 5 jours ;
- chaque fenêtre est d'abord écrite telle quelle sur disque (zone de dépôt), puis chargée
  dans DuckDB avec dédoublonnage par clé ; l'état n'avance qu'après un chargement réussi ;
- si une fenêtre échoue, on arrête ce capteur (pour ne pas créer de trou), on passe au
  suivant, et le code de sortie est non nul. Relancer reprend là où ça s'est arrêté.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings, masquer_secrets
from feux_pipeline.firms_client import FirmsClient, FirmsError, FirmsRetryableError, SourceFirms

log = logging.getLogger("feux_pipeline.ingest")

# Fenêtres en échec redemandées par exécution, et échecs après lesquels on abandonne.
RATTRAPAGE_MAX = 5
ESSAIS_MAX = 5


@dataclass(frozen=True)
class Window:
    start: date
    days: int

    @property
    def end(self) -> date:
        return self.start + timedelta(days=self.days - 1)


@dataclass
class RunReport:
    run_id: str
    windows_ok: int = 0
    windows_failed: int = 0
    rows_fetched: int = 0
    rows_inserted: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.windows_failed == 0:
            return "success"
        return "partial" if self.windows_ok else "failed"


def plan_windows(
    last_end: date | None,
    today: date,
    *,
    backfill_days: int,
    chunk_days: int,
    overlap_days: int,
) -> list[Window]:
    """Découpe la période à (re)demander en fenêtres de `chunk_days` jours au plus."""
    if last_end is None:
        start = today - timedelta(days=backfill_days - 1)
    else:
        # overlap_days=1 : on redemande le dernier jour chargé, encore incomplet en NRT.
        start = last_end - timedelta(days=overlap_days - 1)
    windows: list[Window] = []
    while start <= today:
        days = min(chunk_days, (today - start).days + 1)
        windows.append(Window(start, days))
        start += timedelta(days=days)
    return windows


def fenetres_a_rattraper(con: duckdb.DuckDBPyConnection, run_id: str) -> list[tuple[str, Window]]:
    """Fenêtres en échec dont un jour n'a jamais été chargé depuis (rattrapage interrompu).

    Celles de l'exécution `run_id` attendront la suivante. Sans cette reprise, l'ingestion du
    jour avance et le trou reste pour toujours. Au plus
    `RATTRAPAGE_MAX` par exécution, et une fenêtre refusée `ESSAIS_MAX` fois est abandonnée."""
    lignes = con.execute(
        """
        with jours as (
            select run_id, source, status, window_start, window_end,
                unnest(generate_series(window_start, window_end, interval 1 day))::date as jour
            from meta.ingestion_windows
        )
        select e.source, e.window_start, e.window_end
        from jours as e
        where e.status = 'failed' and e.run_id <> ? and not exists (
            select 1 from jours as s
            where s.status = 'success' and s.source = e.source and s.jour = e.jour
        )
        group by e.source, e.window_start, e.window_end
        having (
            select count(*) from meta.ingestion_windows as w
            where w.status = 'failed' and w.source = e.source
                and w.window_start = e.window_start and w.window_end = e.window_end
        ) < ?
        order by e.window_start, e.source limit ?
        """,
        [run_id, ESSAIS_MAX, RATTRAPAGE_MAX],
    ).fetchall()
    return [(s, Window(debut, (fin - debut).days + 1)) for s, debut, fin in lignes]


def landing_path(landing_dir: Path, source: str, window: Window) -> Path:
    return landing_dir / "firms" / source / f"{window.start.isoformat()}_{window.days}d.csv"


def run(
    settings: Settings,
    *,
    client: SourceFirms | None = None,
    today: date | None = None,
    pause_s: float = 1.0,
) -> RunReport:
    today = today or datetime.now(UTC).date()
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    report = RunReport(run_id)
    started = datetime.now(UTC).replace(tzinfo=None)
    t0 = time.monotonic()
    client = client or FirmsClient(settings.map_key)
    con = storage.connect(settings.duckdb_path)
    con.execute(
        "insert into meta.ingestion_runs (run_id, started_at, status, bbox, sources) "
        "values (?, ?, 'running', ?, ?)",
        [run_id, started, settings.bbox_str, ",".join(settings.sources)],
    )
    log.info("Début de l'exécution %s, emprise %s", run_id, settings.bbox_str)

    try:
        for source in settings.sources:
            last_end = storage.get_last_end_date(con, source, settings.bbox_str)
            windows = plan_windows(
                last_end,
                today,
                backfill_days=settings.backfill_days,
                chunk_days=settings.chunk_days,
                overlap_days=settings.overlap_days,
            )
            log.info("%s : dernière date chargée %s, %d fenêtre(s)", source, last_end, len(windows))
            fetched_before = report.rows_fetched
            all_ok = True
            for window in windows:
                if not _ingest_window(con, client, settings, source, window, report):
                    log.warning("%s : arrêt de ce capteur, reprise au prochain lancement", source)
                    all_ok = False
                    break
                time.sleep(pause_s)
            if all_ok and windows and report.rows_fetched == fetched_before:
                log.warning(
                    "%s : aucune détection sur %s..%s. Normal hors saison sur une petite zone, "
                    "suspect si ça dure : vérifier que le capteur est toujours produit.",
                    source,
                    windows[0].start,
                    windows[-1].end,
                )
        # À part : un nouvel échec ici ne rend pas l'ingestion du jour partielle.
        # « -historique- » : le contrôle du capteur muet ignore ces fenêtres (macro
        # est_ingestion_quotidienne). Sinon, une archive rechargée passerait pour un capteur
        # en panne.
        rattrapage = RunReport(f"{run_id}-historique-reprise")
        for source, window in fenetres_a_rattraper(con, run_id):
            log.info("%s : nouvelle demande de %s..%s", source, window.start, window.end)
            _ingest_window(con, client, settings, source, window, rattrapage)
            time.sleep(pause_s)
        report.rows_fetched += rattrapage.rows_fetched
        report.rows_inserted += rattrapage.rows_inserted
    finally:
        duration = time.monotonic() - t0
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
                round(duration, 2),
                " | ".join(report.errors)[:2000] or None,
                run_id,
            ],
        )
        con.close()
        log.info(
            "Fin %s : statut=%s fenêtres=%d/%d lignes reçues=%d nouvelles=%d durée=%.1fs",
            run_id,
            report.status,
            report.windows_ok,
            report.windows_ok + report.windows_failed,
            report.rows_fetched,
            report.rows_inserted,
            duration,
        )
    return report


def _ingest_window(
    con: duckdb.DuckDBPyConnection,
    client: SourceFirms,
    settings: Settings,
    source: str,
    window: Window,
    report: RunReport,
) -> bool:
    t0 = time.monotonic()
    fetched = inserted = 0
    error = None
    try:
        text = client.fetch_csv(source, settings.bbox_str, window.start, window.days)
        path = landing_path(settings.landing_dir, source, window)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        fetched = storage.count_csv_rows(text)
        inserted = storage.load_window(
            con,
            csv_path=path,
            source=source,
            bbox=settings.bbox_str,
            window_end=window.end,
            run_id=report.run_id,
            now=datetime.now(UTC).replace(tzinfo=None),
        )
    except (FirmsError, FirmsRetryableError, OSError, duckdb.Error) as exc:
        # Le message part dans la base (publiée) : jamais la clé, même dans une URL.
        error = masquer_secrets(
            f"{source} {window.start}..{window.end} : {exc}", (settings.map_key,)
        )
        log.error("Fenêtre en échec : %s", error)
    status = "failed" if error else "success"
    con.execute(
        "insert into meta.ingestion_windows values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            report.run_id,
            source,
            window.start,
            window.end,
            status,
            fetched,
            inserted,
            round(time.monotonic() - t0, 2),
            error,
        ],
    )
    if error:
        report.windows_failed += 1
        report.errors.append(error)
        return False
    report.windows_ok += 1
    report.rows_fetched += fetched
    report.rows_inserted += inserted
    log.info(
        "%s %s..%s : %d ligne(s) reçue(s), %d nouvelle(s)",
        source,
        window.start,
        window.end,
        fetched,
        inserted,
    )
    return True


def setup_logging(log_dir: Path, level: str = "INFO") -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s - %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_dir / "ingest.log")):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # l'URL contient la clé


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingestion incrémentale NASA FIRMS")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    setup_logging(settings.log_dir, args.log_level)
    try:
        report = run(settings)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    return 0 if report.status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
