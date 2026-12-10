"""Référentiel des sites industriels (IREP) : lecture tolérante, conversion, chargement."""

from __future__ import annotations

import io
import math
import zipfile
from datetime import datetime

import httpx
import pytest
import respx

from feux_pipeline import industriels, storage
from feux_pipeline.reference import ReferentielError

URL = "https://example.test/irep.zip"


def vers_lambert93(lat: float, lon: float) -> tuple[float, float]:
    """Formule directe (IGN), pour vérifier la conversion inverse par aller-retour."""
    e, n, c = industriels._E, industriels._N, industriels._C
    phi = math.radians(lat)
    lat_iso = math.log(
        math.tan(math.pi / 4 + phi / 2)
        * ((1 - e * math.sin(phi)) / (1 + e * math.sin(phi))) ** (e / 2)
    )
    r = c * math.exp(-n * lat_iso)
    gamma = n * (math.radians(lon) - industriels._LAMBDA0)
    return industriels._XS + r * math.sin(gamma), industriels._YS - r * math.cos(gamma)


def csv_irep(nb: int = 1200, *, sep: str = ";", entete: str | None = None) -> str:
    entete = entete or sep.join(
        [
            "Identifiant",
            "Nom_Etablissement",
            "Coordonnees_X",
            "Coordonnees_Y",
            "Code_Epsg",
            "Libelle_EPRTR",
        ]
    )
    lignes = [entete]
    for i in range(nb):
        lat, lon = 43.0 + (i % 80) / 10, -1.0 + (i % 90) / 10
        x, y = vers_lambert93(lat, lon)
        virgule = "," if sep != "," else "."  # décimale à la française sauf si « , » sépare
        lignes.append(
            sep.join(
                [
                    f"E{i:05d}",
                    f"Usine n°{i}",
                    f"{x:.2f}".replace(".", virgule),
                    f"{y:.2f}".replace(".", virgule),
                    "2154",
                    "Sidérurgie",
                ]
            )
        )
    # outre-mer (autre projection), sans coordonnées, hors métropole
    lignes.append(sep.join(["DOM1", "Usine DOM", "350000", "1800000", "5490", ""]))
    lignes.append(sep.join(["VIDE", "Sans coordonnées", "", "", "2154", ""]))
    lignes.append(sep.join(["LOIN", "Lointaine", "2.0", "60.0", "4326", ""]))
    return "\n".join(lignes) + "\n"


def zip_irep(fichiers: dict[str, str], encodage: str = "cp1252") -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        for nom, texte in fichiers.items():
            z.writestr(nom, texte.encode(encodage))
    return tampon.getvalue()


# --- conversion -------------------------------------------------------------------------


def test_origine_lambert93():
    lat, lon = industriels.lambert93_vers_wgs84(700000, 6600000)
    assert lat == pytest.approx(46.5, abs=1e-9)
    assert lon == pytest.approx(3.0, abs=1e-9)


@pytest.mark.parametrize("lat, lon", [(43.44, 4.88), (51.0, 2.3), (42.5, 9.4), (48.4, -4.5)])
def test_aller_retour_lambert93(lat, lon):
    x, y = vers_lambert93(lat, lon)
    lat2, lon2 = industriels.lambert93_vers_wgs84(x, y)
    assert lat2 == pytest.approx(lat, abs=1e-8)
    assert lon2 == pytest.approx(lon, abs=1e-8)


# --- lecture ----------------------------------------------------------------------------


def test_normaliser():
    assert industriels.normaliser("Coordonnées X") == "coordonnees_x"
    assert industriels.normaliser("  Nom_Établissement ") == "nom_etablissement"


def test_choisir_le_fichier_le_plus_recent():
    contenu = zip_irep(
        {
            "2022/etablissements.csv": "a",
            "2024/Etablissements.csv": "b",
            "2024/emissions.csv": "c",
            "lisezmoi.txt": "d",
        }
    )
    with zipfile.ZipFile(io.BytesIO(contenu)) as z:
        assert industriels.choisir_fichier(z) == "2024/Etablissements.csv"


def test_archive_sans_etablissements():
    with pytest.raises(ReferentielError, match=r"emissions\.csv"):
        industriels.lire_archive(zip_irep({"emissions.csv": "x"}))


def test_pas_une_archive():
    with pytest.raises(ReferentielError, match="zip"):
        industriels.lire_archive(b"<html>erreur</html>")


@pytest.mark.parametrize("sep", [";", ",", "\t"])
def test_parse_sites(sep):
    sites, ignores = industriels.parse_sites(csv_irep(sep=sep))
    assert len(sites) == 1200
    assert ignores == {"sans_coordonnees": 1, "projection_inconnue": 1, "hors_metropole": 1}
    premier = next(s for s in sites if s.identifiant == "E00000")
    assert premier.latitude == pytest.approx(43.0, abs=1e-5)
    assert premier.longitude == pytest.approx(-1.0, abs=1e-5)
    assert premier.nom == "Usine n°0"
    assert premier.activite == "Sidérurgie"


def test_parse_sites_sans_colonne_epsg_devine_la_projection():
    entete = ";".join(["Identifiant", "Nom", "X", "Y", "Inutile", "Activite"])
    sites, _ = industriels.parse_sites(csv_irep(entete=entete))
    assert len(sites) == 1200  # le DOM et la ligne en degrés tombent hors de la métropole
    assert {s.epsg_source for s in sites} == {2154}


def test_colonnes_manquantes_listees():
    with pytest.raises(ReferentielError, match="colonne_a, colonne_b"):
        industriels.parse_sites("colonne_a;colonne_b\n1;2\n")


def test_trop_peu_de_sites():
    with pytest.raises(ReferentielError, match="Seulement 10"):
        industriels.parse_sites(csv_irep(10))


def test_lire_archive_latin1():
    sites, _, nom = industriels.lire_archive(zip_irep({"2025/etablissements.csv": csv_irep()}))
    assert nom == "2025/etablissements.csv"
    assert any(s.activite == "Sidérurgie" for s in sites)


# --- chargement -------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path):
    from feux_pipeline.config import Settings

    return Settings(
        map_key="",
        sources=("VIIRS_NOAA20_NRT",),
        bbox=(-5.5, 41.2, 9.8, 51.2),
        backfill_days=10,
        chunk_days=5,
        overlap_days=1,
        duckdb_path=tmp_path / "feux.duckdb",
        landing_dir=tmp_path / "landing",
        log_dir=tmp_path / "logs",
        ref_industriels_url=URL,
    )


@respx.mock
def test_run_charge_puis_ne_retelecharge_pas(settings):
    route = respx.get(URL).mock(
        return_value=httpx.Response(200, content=zip_irep({"etablissements.csv": csv_irep()}))
    )
    assert industriels.run(settings) == 1200
    assert industriels.run(settings) == 1200
    assert route.call_count == 1
    assert (settings.landing_dir / "reference" / "irep.zip").exists()
    con = storage.connect(settings.duckdb_path)
    assert con.execute("select count(*) from raw.ref_sites_industriels").fetchall() == [(1200,)]
    con.close()


@respx.mock
def test_run_refus_http(settings):
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(ReferentielError, match="refusé"):
        industriels.run(settings)


@respx.mock
def test_telecharger_reessaie_sur_erreur_serveur():
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, content=b"ok")])
    assert industriels.telecharger(URL, sleep=lambda _: None) == b"ok"


def test_charger_tout_ou_rien(settings):
    con = storage.connect(settings.duckdb_path)
    site = industriels.Site("A", "x", None, 45.0, 2.0, 2154)
    industriels.charger(con, [site], source_url="t", now=datetime(2026, 1, 1))
    with pytest.raises(Exception):  # noqa: B017 - doublon de clé primaire
        industriels.charger(con, [site, site], source_url="t", now=datetime(2026, 1, 1))
    assert con.execute("select count(*) from raw.ref_sites_industriels").fetchall() == [(1,)]
    con.close()
