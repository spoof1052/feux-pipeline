import zipfile
from datetime import datetime

import py7zr
import pyproj
import pytest
import shapefile

from feux_pipeline import occupation_sol as o
from feux_pipeline import storage
from feux_pipeline.config import load_settings

# Centre de la maille 4450_-91 (Gironde), en Lambert-93.
X, Y = pyproj.Transformer.from_crs(4326, 2154, always_xy=True).transform(-0.905, 44.505)


def carre(cx, cy, demi):
    return [
        [cx - demi, cy - demi],
        [cx - demi, cy + demi],
        [cx + demi, cy + demi],
        [cx + demi, cy - demi],
        [cx - demi, cy - demi],
    ]


def ecrire_shapefile(dossier):
    """Forêt (311) autour de la maille, cultures (211) 10 km à l'est."""
    with shapefile.Writer(str(dossier / o.NOM_SHAPEFILE), shapeType=shapefile.POLYGON) as w:
        w.field("ID", "C", size=18)
        w.field("CODE_18", "C", size=3)
        w.poly([carre(X, Y, 3000)])
        w.record("1", "311")
        w.poly([carre(X + 10_000, Y, 3000)])
        w.record("2", "211")


def test_milieux():
    assert [o.milieu(c) for c in (0, 112, 211, 231, 311, 323, 334, 331, 512)] == [
        -1,
        3,
        2,
        2,
        0,
        1,
        1,
        4,
        4,
    ]


def test_rasterisation_et_parts(tmp_path):
    ecrire_shapefile(tmp_path)
    raster, x0, y_haut, res = o.rasteriser(tmp_path / f"{o.NOM_SHAPEFILE}.shp")
    lignes = {m: p for m, *p in o.parts_par_maille(raster, x0, y_haut, res)}
    assert lignes["4450_-91"] == [1.0, 0.0, 0.0, 0.0, 0.0]
    # Une maille des cultures, 10 km à l'est : environ 0,127° de longitude.
    agricoles = [m for m, p in lignes.items() if p[2] == 1.0]
    assert agricoles and all(m.startswith(("444", "445")) for m in agricoles)
    # Entre les deux carrés, rien : aucune ligne.
    assert all(sum(p) > 0 for p in lignes.values())


def test_archive_zip_contenant_un_7z(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    ecrire_shapefile(source)
    archive_7z = tmp_path / "clc.7z"
    with py7zr.SevenZipFile(archive_7z, "w") as sz:
        for f in source.iterdir():
            sz.write(f, f"clc/{f.name}")
    archive_zip = tmp_path / "clc.zip"
    with zipfile.ZipFile(archive_zip, "w") as zf:
        zf.write(archive_7z, "clc_18_metropole_rgf.7z")
    lignes = o.calculer(archive_zip)
    assert ("4450_-91", 1.0, 0.0, 0.0, 0.0, 0.0) in lignes


def test_archive_illisible(tmp_path):
    chemin = tmp_path / "clc.zip"
    chemin.write_bytes(b"<html>")
    with pytest.raises(o.OccupationSolError):
        o.calculer(chemin)


def test_deja_chargee_rien_a_faire(tmp_path, monkeypatch):
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "feux.duckdb"))
    settings = load_settings(require_key=False)
    con = storage.connect(settings.duckdb_path)
    o.charger(con, [("1_1", 1.0, 0, 0, 0, 0)], source_url="test", now=datetime(2026, 1, 1))
    con.close()
    # Pas de client HTTP : un téléchargement échouerait.
    assert o.run(settings) == {"mailles": 1, "telecharge": False}
