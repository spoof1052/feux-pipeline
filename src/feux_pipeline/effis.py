"""Surfaces brûlées cartographiées par EFFIS (European Forest Fire Information System).

EFFIS, le service feux de forêt de Copernicus, trace chaque jour le contour des surfaces
brûlées en Europe à partir des images satellites (MODIS à 250 m, complétées par VIIRS et
Sentinel-2). Il vise les feux d'environ 30 ha et plus. Pour la France, la couche commence
en 2016.

Une seconde source pour la question 3 : un feu déclaré passé entre deux survols FIRMS peut
laisser une cicatrice qu'EFFIS cartographie après coup.

Le fichier est un shapefile zippé pour toute l'Europe (environ 260 Mo). Il est téléchargé sur
disque, pas en mémoire, et seuls les contours français sont gardés. Comme il ne sert qu'aux
feux déclarés, il n'est rechargé que quand les exports BDIFF changent (une fois par an).

Licence : CC BY 4.0, « © European Union, 1995-2026 », source EFFIS.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import httpx
import shapefile  # type: ignore[import-untyped]  # pyshp : pas d'annotations publiées

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.effis")

PAYS = "FR"
# En dessous, le fichier est suspect (tronqué, ou format changé) : on garde l'ancien.
MIN_CONTOURS = 1000
DECIMALES = 5  # environ 1 m : bien plus fin que les 250 m de MODIS

Contour = tuple[str, datetime, datetime | None, datetime | None, str, str, float | None, str, str]


class EffisError(RuntimeError):
    """Fichier EFFIS illisible ou suspect."""


def telecharger(
    url: str,
    destination: Path,
    *,
    http: httpx.Client | None = None,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Télécharge le fichier sur disque, par morceaux. Renvoie sa taille en octets."""
    client = http or httpx.Client(timeout=httpx.Timeout(600.0, connect=15.0))
    try:
        for attempt in range(1, attempts + 1):
            try:
                with client.stream("GET", url, follow_redirects=True) as resp:
                    if resp.status_code < 500:
                        resp.raise_for_status()
                        taille = 0
                        with destination.open("wb") as f:
                            for morceau in resp.iter_bytes(1 << 20):
                                f.write(morceau)
                                taille += len(morceau)
                        return taille
                    error: Exception = EffisError(f"HTTP {resp.status_code}")
            except httpx.TransportError as exc:
                error = exc
            except httpx.HTTPStatusError as exc:
                raise EffisError(f"Téléchargement refusé : {exc}") from exc
            if attempt < attempts:
                log.warning("Essai %d/%d échoué (%s), nouvel essai", attempt, attempts, error)
                sleep(10.0 * attempt)
        raise EffisError(f"Échec du téléchargement après {attempts} essais : {error}")
    finally:
        if http is None:
            client.close()


def _date(texte: str) -> datetime | None:
    """« 2022-08-09 12:25:00 » ou « 2022-01-26 11:57:54.973474 » ; None si vide."""
    texte = (texte or "").strip()
    if not texte:
        return None
    try:
        return datetime.fromisoformat(texte)
    except ValueError as exc:
        raise EffisError(f"Date illisible : {texte!r}") from exc


def _nombre(texte: str) -> float | None:
    try:
        return float(texte)
    except (TypeError, ValueError):
        return None


def _arrondir(coordonnees: Any) -> Any:
    if isinstance(coordonnees, (list, tuple)):
        if coordonnees and isinstance(coordonnees[0], (int, float)):
            return [round(float(c), DECIMALES) for c in coordonnees]
        return [_arrondir(c) for c in coordonnees]
    return coordonnees


def lire_shapefile(dossier: Path, *, pays: str = PAYS) -> Iterator[Contour]:
    """Les contours d'un pays, depuis le shapefile EFFIS extrait dans `dossier`."""
    shp = sorted(dossier.rglob("*.shp"))
    if not shp:
        raise EffisError("Aucun fichier .shp dans l'archive EFFIS")
    base = shp[0].with_suffix("")
    # Le nom contient des points (modis.ba.poly) : on ouvre les trois fichiers nous-mêmes,
    # sinon pyshp coupe le nom au premier point.
    with (
        open(f"{base}.shp", "rb") as f_shp,
        open(f"{base}.shx", "rb") as f_shx,
        open(f"{base}.dbf", "rb") as f_dbf,
    ):
        lecteur = shapefile.Reader(shp=f_shp, shx=f_shx, dbf=f_dbf, encoding="utf-8")
        champs = {f[0] for f in lecteur.fields[1:]}
        manquants = {"id", "FIREDATE", "FINALDATE", "COUNTRY", "AREA_HA"} - champs
        if manquants:
            raise EffisError(f"Champs manquants dans le fichier EFFIS : {sorted(manquants)}")
        for i, enregistrement in enumerate(lecteur.iterRecords()):
            rec = enregistrement.as_dict()
            if rec["COUNTRY"] != pays:
                continue
            debut = _date(rec["FIREDATE"])
            if debut is None:
                continue
            geometrie = lecteur.shape(i).__geo_interface__
            geojson = {
                "type": geometrie["type"],
                "coordinates": _arrondir(geometrie["coordinates"]),
            }
            yield (
                str(rec["id"]),
                debut,
                _date(rec["FINALDATE"]),
                _date(rec.get("LASTUPDATE", "")),
                rec.get("PROVINCE", "") or "",
                rec.get("COMMUNE", "") or "",
                _nombre(rec["AREA_HA"]),
                rec.get("CLASS", "") or "",
                json.dumps(geojson, separators=(",", ":")),
            )


def lire_archive(chemin: Path, *, pays: str = PAYS) -> list[Contour]:
    """Extrait l'archive dans un dossier temporaire et en lit les contours d'un pays."""
    with tempfile.TemporaryDirectory(prefix="effis-") as tmp:
        try:
            with zipfile.ZipFile(chemin) as zf:
                zf.extractall(tmp)
        except zipfile.BadZipFile as exc:
            raise EffisError(f"Archive EFFIS illisible : {exc}") from exc
        return list(lire_shapefile(Path(tmp), pays=pays))


def charger(
    con: duckdb.DuckDBPyConnection, contours: list[Contour], *, source_url: str, now: datetime
) -> int:
    """Remplace tous les contours en une transaction (le fichier est la seule vérité)."""
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.effis_surfaces_brulees")
        con.executemany(
            "insert into raw.effis_surfaces_brulees values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*c, source_url, now) for c in contours],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(contours)


def a_recharger(con: duckdb.DuckDBPyConnection) -> bool:
    """Vrai si rien n'est chargé, ou si les feux déclarés ont changé depuis."""
    dernier = storage.scalaire(con, "select max(loaded_at) from raw.effis_surfaces_brulees")
    bdiff = storage.scalaire(con, "select max(loaded_at) from raw.bdiff_incendies")
    return dernier is None or (bdiff is not None and bdiff > dernier)


def run(
    settings: Settings, *, force: bool = False, http: httpx.Client | None = None
) -> dict[str, Any]:
    """Recharge les surfaces brûlées françaises si les feux déclarés ont changé."""
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    try:
        if not force and not a_recharger(con):
            nb = storage.scalaire(con, "select count(*) from raw.effis_surfaces_brulees")
            log.info("Feux déclarés inchangés depuis le dernier chargement EFFIS : rien à faire")
            return {"contours": nb, "telecharge": False}
        with tempfile.TemporaryDirectory(prefix="effis-zip-") as tmp:
            chemin = Path(tmp) / "effis_layer.zip"
            log.info("Téléchargement des surfaces brûlées EFFIS : %s", settings.effis_url)
            taille = telecharger(settings.effis_url, chemin, http=http)
            contours = lire_archive(chemin)
        if len(contours) < MIN_CONTOURS:
            raise EffisError(
                f"Seulement {len(contours)} contours pour la France : fichier suspect, "
                "on garde les données déjà chargées"
            )
        nb = charger(con, contours, source_url=settings.effis_url, now=now)
        log.info("%d contours EFFIS chargés (archive de %.0f Mo)", nb, taille / 1e6)
        return {"contours": nb, "telecharge": True, "taille_mo": round(taille / 1e6)}
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Charge les surfaces brûlées en France cartographiées par EFFIS"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="retélécharger même si les feux déclarés n'ont pas changé",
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
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        run(settings, force=args.force)
    except (EffisError, OSError) as exc:
        log.error("Échec du chargement EFFIS : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
