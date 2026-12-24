"""Occupation du sol de chaque maille : Corine Land Cover 2018 (CLC), publié par le SDES.

FIRMS voit tous les feux : incendies de forêt, mais aussi brûlages de chaumes et de résidus
agricoles, que la BDIFF (feux de forêt) ne recense pas. CLC dit ce qui couvre le sol à chaque
endroit (44 postes à 3 chiffres, unité minimale de 25 ha) : on peut ainsi séparer les feux
de végétation naturelle des feux agricoles.

Pour chaque maille de 0,01° de métropole (même découpage que `int_detections_localisees`),
on calcule la part de la maille dans cinq grands milieux :

- forêt : postes 311 à 313 ;
- lande : pelouses, landes, maquis et garrigues, forêt en mutation, zones incendiées
  (321 à 324 et 334), qui brûlent comme la forêt et que la BDIFF recense aussi ;
- agricole : postes 2xx (cultures, vignes, vergers, prairies) ;
- artificiel : postes 1xx ;
- autre : roches, plages, zones humides, eau.

Méthode : les polygones (Lambert-93) sont rastérisés à 100 m, puis 5 x 5 points
régulièrement répartis dans chaque maille sont projetés en Lambert-93 et lus dans le raster.
Interroger directement les 275 000 polygones point par point prenait plus de 5 minutes pour
un million de points ; la rastérisation prend une demi-minute pour toute la France.

Données statiques (millésime 2018) : chargées une fois, rechargées seulement avec --force.
Licence Ouverte Etalab 2.0, « SDES, Corine Land Cover 2018 ».
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import httpx
import numpy as np
import py7zr
import pyproj
import shapefile  # type: ignore[import-untyped]  # pyshp : pas d'annotations publiées
from rasterio import features
from rasterio.transform import from_origin

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings
from feux_pipeline.effis import EffisError, telecharger

log = logging.getLogger("feux_pipeline.occupation_sol")

MILIEUX = ("foret", "lande", "agricole", "artificiel", "autre")
NOM_SHAPEFILE = "CLC18_FR_RGF"
RESOLUTION_M = 100.0
TAILLE_MAILLE_DEG = 0.01
POINTS_PAR_COTE = 5
# Environ 650 000 mailles en métropole : en dessous, le fichier est suspect.
MIN_MAILLES = 100_000

Ligne = tuple[str, float, float, float, float, float]


class OccupationSolError(RuntimeError):
    """Archive CLC illisible ou suspecte."""


def milieu(code: int) -> int:
    """Indice dans MILIEUX d'un poste CLC à 3 chiffres ; -1 hors de la couche (mer, étranger)."""
    if code in (311, 312, 313):
        return 0
    if code in (321, 322, 323, 324, 334):
        return 1
    if 200 <= code < 300:
        return 2
    if 100 <= code < 200:
        return 3
    if 300 <= code < 600:
        return 4
    return -1


TABLE_MILIEUX = np.array([milieu(c) for c in range(1000)], dtype=np.int8)


def extraire_shapefile(archive_zip: Path, dossier: Path) -> Path:
    """Le zip du SDES contient un 7z, qui contient le shapefile. Renvoie le chemin du .shp."""
    try:
        with zipfile.ZipFile(archive_zip) as zf:
            zf.extractall(dossier)
    except zipfile.BadZipFile as exc:
        raise OccupationSolError(f"Archive CLC illisible : {exc}") from exc
    for archive_7z in sorted(dossier.rglob("*.7z")):
        with py7zr.SevenZipFile(archive_7z) as sz:
            sz.extractall(dossier)
    trouves = sorted(dossier.rglob(f"{NOM_SHAPEFILE}.shp"))
    if not trouves:
        raise OccupationSolError(f"{NOM_SHAPEFILE}.shp absent de l'archive CLC")
    return trouves[0]


def rasteriser(
    chemin_shp: Path, resolution: float = RESOLUTION_M
) -> tuple[np.ndarray, float, float, float]:
    """Raster des postes CLC (0 hors couche). Renvoie (raster, x0, y_haut, résolution)."""
    lecteur = shapefile.Reader(str(chemin_shp))
    try:
        x0, y0, x1, y1 = lecteur.bbox
        largeur = int((x1 - x0) // resolution) + 1
        hauteur = int((y1 - y0) // resolution) + 1
        formes = (
            (sr.shape.__geo_interface__, int(sr.record["CODE_18"]))
            for sr in lecteur.iterShapeRecords()
        )
        raster = features.rasterize(
            formes,
            out_shape=(hauteur, largeur),
            transform=from_origin(x0, y1, resolution, resolution),
            fill=0,
            dtype="uint16",
        )
    finally:
        lecteur.close()
    return raster, x0, y1, resolution


def parts_par_maille(
    raster: np.ndarray,
    x0: float,
    y_haut: float,
    resolution: float,
    *,
    pas: float = TAILLE_MAILLE_DEG,
    n: int = POINTS_PAR_COTE,
) -> Iterator[Ligne]:
    """Une ligne par maille couverte (au moins un point dans la couche CLC)."""
    vers_l93 = pyproj.Transformer.from_crs(4326, 2154, always_xy=True)
    vers_wgs = pyproj.Transformer.from_crs(2154, 4326, always_xy=True)
    hauteur, largeur = raster.shape
    coins_x = [x0, x0 + largeur * resolution]
    coins_y = [y_haut - hauteur * resolution, y_haut]
    lon, lat = vers_wgs.transform(
        [x for x in coins_x for _ in coins_y], [y for _ in coins_x for y in coins_y]
    )
    i_min, i_max = int(np.floor(min(lat) / pas)), int(np.floor(max(lat) / pas))
    j_min, j_max = int(np.floor(min(lon) / pas)), int(np.floor(max(lon) / pas))
    js = np.arange(j_min, j_max + 1)
    decalages = (np.arange(n) + 0.5) / n
    for i in range(i_min, i_max + 1):
        # n x n points par maille, pour toute la rangée de mailles de latitude i.
        lats = np.broadcast_to(((i + decalages) * pas)[None, :, None], (js.size, n, n))
        lons = np.broadcast_to(((js[:, None] + decalages[None, :]) * pas)[:, None, :], lats.shape)
        x, y = vers_l93.transform(lons.ravel(), lats.ravel())
        col = np.floor((np.asarray(x) - x0) / resolution).astype(np.int64)
        lig = np.floor((y_haut - np.asarray(y)) / resolution).astype(np.int64)
        dedans = (col >= 0) & (col < largeur) & (lig >= 0) & (lig < hauteur)
        codes = np.zeros(col.size, dtype=np.int64)
        codes[dedans] = raster[lig[dedans], col[dedans]]
        groupes = TABLE_MILIEUX[codes].reshape(js.size, n * n)
        couvertes = (groupes >= 0).any(axis=1)
        if not couvertes.any():
            continue
        parts = np.stack([(groupes == k).mean(axis=1) for k in range(len(MILIEUX))], axis=1)
        for j, p in zip(js[couvertes], parts[couvertes], strict=True):
            f, la, ag, ar, au = (round(float(v), 4) for v in p)
            yield (f"{i}_{j}", f, la, ag, ar, au)


def charger(
    con: duckdb.DuckDBPyConnection, lignes: list[Ligne], *, source_url: str, now: datetime
) -> int:
    """Remplace toute la table en une transaction."""
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.clc_mailles")
        con.executemany(
            "insert into raw.clc_mailles values (?, ?, ?, ?, ?, ?, ?, ?)",
            [(*ligne, source_url, now) for ligne in lignes],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(lignes)


def calculer(archive_zip: Path) -> list[Ligne]:
    with tempfile.TemporaryDirectory(prefix="clc-") as tmp:
        chemin_shp = extraire_shapefile(archive_zip, Path(tmp))
        log.info("Rastérisation de %s à %.0f m", chemin_shp.name, RESOLUTION_M)
        raster, x0, y_haut, resolution = rasteriser(chemin_shp)
    return list(parts_par_maille(raster, x0, y_haut, resolution))


def run(
    settings: Settings, *, force: bool = False, http: httpx.Client | None = None
) -> dict[str, Any]:
    """Calcule l'occupation du sol des mailles si elle n'est pas encore chargée."""
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    try:
        nb = storage.scalaire(con, "select count(*) from raw.clc_mailles")
        if nb and not force:
            log.info("Occupation du sol déjà chargée (%d mailles) : rien à faire", nb)
            return {"mailles": nb, "telecharge": False}
        with tempfile.TemporaryDirectory(prefix="clc-zip-") as tmp:
            chemin = Path(tmp) / "clc.zip"
            log.info("Téléchargement de Corine Land Cover 2018 : %s", settings.clc_url)
            try:
                taille = telecharger(settings.clc_url, chemin, http=http)
            except EffisError as exc:
                raise OccupationSolError(str(exc)) from exc
            lignes = calculer(chemin)
        if len(lignes) < MIN_MAILLES:
            raise OccupationSolError(
                f"Seulement {len(lignes)} mailles couvertes : fichier suspect, "
                "on garde les données déjà chargées"
            )
        nb = charger(con, lignes, source_url=settings.clc_url, now=now)
        log.info("Occupation du sol de %d mailles chargée (archive de %.0f Mo)", nb, taille / 1e6)
        return {"mailles": nb, "telecharge": True, "taille_mo": round(taille / 1e6)}
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Calcule l'occupation du sol (Corine Land Cover 2018) de chaque maille"
    )
    parser.add_argument("--force", action="store_true", help="recalculer même si déjà chargée")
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
        if settings.pays == "australie":
            from feux_pipeline import occupation_sol_au  # import ici : il importe ce module

            occupation_sol_au.run(settings, force=args.force)
        else:
            run(settings, force=args.force)
    except (OccupationSolError, OSError) as exc:
        log.error("Échec du calcul de l'occupation du sol : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
