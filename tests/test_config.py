from pathlib import Path

import duckdb
import pytest

from feux_pipeline import storage
from feux_pipeline.config import (
    ConfigError,
    load_settings,
    masquer_secrets,
    parse_bbox,
    parse_sources,
    pays_courant,
)


def test_parse_bbox_ok():
    assert parse_bbox("-5.5,41.2,9.8,51.2") == (-5.5, 41.2, 9.8, 51.2)


@pytest.mark.parametrize("raw", ["1,2,3", "a,b,c,d", "10,41,5,51", "-200,0,10,10"])
def test_parse_bbox_invalid(raw):
    with pytest.raises(ConfigError):
        parse_bbox(raw)


def test_parse_sources_normalises():
    assert parse_sources(" viirs_snpp_nrt, MODIS_NRT ") == ("VIIRS_SNPP_NRT", "MODIS_NRT")


@pytest.mark.parametrize("raw", ["", "FOO_NRT"])
def test_parse_sources_invalid(raw):
    with pytest.raises(ConfigError):
        parse_sources(raw)


def test_missing_key_is_explicit(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # aucun .env lu
    monkeypatch.delenv("FEUX_PAYS", raising=False)
    monkeypatch.setenv("FIRMS_MAP_KEY", "")  # vide : un .env local ne la remplace pas
    with pytest.raises(ConfigError, match="FIRMS_MAP_KEY"):
        load_settings()


def test_defaults_and_bounds(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FEUX_PAYS", raising=False)
    monkeypatch.setenv("FIRMS_MAP_KEY", "abc")
    s = load_settings()
    assert s.chunk_days == 5 and s.overlap_days == 1
    assert s.bbox_str == "-5.5,41.2,9.8,51.2"
    monkeypatch.setenv("FIRMS_CHUNK_DAYS", "6")
    with pytest.raises(ConfigError, match="FIRMS_CHUNK_DAYS"):
        load_settings()


def test_australie_ignore_les_variables_francaises(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FEUX_PAYS", " Australie ")
    monkeypatch.setenv("FIRMS_BBOX", "invalide")
    monkeypatch.setenv("FIRMS_SOURCES", "invalide")
    monkeypatch.setenv("DUCKDB_PATH", "france.duckdb")
    monkeypatch.setenv("LANDING_DIR", "france-landing")
    monkeypatch.setenv("PUBLICATION_DIR", "france-publication")
    monkeypatch.setenv("REF_DEPARTEMENTS_URL", "https://example.test/france")
    settings = load_settings(require_key=False)
    assert settings.pays == "australie"
    assert settings.bbox == (112.0, -44.0, 154.0, -9.0)
    assert settings.sources == ("VIIRS_NOAA20_NRT",)
    assert settings.duckdb_path == Path("data/australie/feux.duckdb")
    assert settings.landing_dir == Path("data/australie/landing")
    assert settings.publication_dir == Path("data/australie/publication")
    assert "NRM_regions2023" in settings.ref_departements_url


def test_france_par_defaut_garde_les_variables_generiques(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FEUX_PAYS", raising=False)
    monkeypatch.setenv("FIRMS_MAP_KEY", "")
    monkeypatch.setenv("FIRMS_BBOX", "1,2,3,4")
    monkeypatch.setenv("FIRMS_SOURCES", "MODIS_NRT")
    monkeypatch.setenv("DUCKDB_PATH", "base-test.duckdb")
    monkeypatch.setenv("LANDING_DIR", "depot-test")
    monkeypatch.setenv("PUBLICATION_DIR", "publication-test")
    monkeypatch.setenv("REF_DEPARTEMENTS_URL", "https://example.test/contours")
    settings = load_settings(require_key=False)
    assert settings.pays == "france"
    assert settings.bbox == (1.0, 2.0, 3.0, 4.0)
    assert settings.sources == ("MODIS_NRT",)
    assert settings.duckdb_path == Path("base-test.duckdb")
    assert settings.landing_dir == Path("depot-test")
    assert settings.publication_dir == Path("publication-test")
    assert settings.ref_departements_url == "https://example.test/contours"


def test_pays_inconnu_refuse(monkeypatch):
    monkeypatch.setenv("FEUX_PAYS", "canada")
    with pytest.raises(ConfigError, match="FEUX_PAYS"):
        pays_courant()


def test_base_neuve_marquee_et_base_etrangere_refusee_sans_modification(monkeypatch, tmp_path):
    path = tmp_path / "base.duckdb"
    monkeypatch.setenv("FEUX_PAYS", "france")
    con = storage.connect(path)
    assert con.execute("select pays from meta.pays").fetchall() == [("france",)]
    con.close()
    monkeypatch.setenv("FEUX_PAYS", "australie")
    with pytest.raises(ConfigError, match="france"):
        storage.connect(path)
    con = duckdb.connect(str(path), read_only=True)
    assert con.execute("select pays from meta.pays").fetchall() == [("france",)]
    con.close()


def test_base_ancienne_sans_marque(monkeypatch, tmp_path):
    path = tmp_path / "ancienne.duckdb"
    con = duckdb.connect(str(path))
    con.execute("create schema raw; create table raw.ancienne (id integer)")
    con.close()
    monkeypatch.setenv("FEUX_PAYS", "france")
    con = storage.connect(path)
    assert con.execute("select pays from meta.pays").fetchall() == [("france",)]
    con.close()
    other = tmp_path / "ancienne-australie.duckdb"
    con = duckdb.connect(str(other))
    con.execute("create table legacy (id integer)")
    con.close()
    monkeypatch.setenv("FEUX_PAYS", "australie")
    with pytest.raises(ConfigError, match="pays france"):
        storage.connect(other)
    con = duckdb.connect(str(other), read_only=True)
    assert not con.execute(
        "select 1 from information_schema.tables where table_schema='meta' and table_name='pays'"
    ).fetchall()
    con.close()


def test_masquer_secrets_lit_l_environnement(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "0123456789abcdef")
    url = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/0123456789abcdef/MODIS_NRT/..."
    assert masquer_secrets(f"Échec : {url}") == (
        "Échec : https://firms.modaps.eosdis.nasa.gov/api/area/csv/***/MODIS_NRT/..."
    )


def test_masquer_secrets_valeur_explicite_et_valeurs_trop_courtes(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "ab")  # trop court : le masquer abîmerait le texte
    assert masquer_secrets("clé CLEF-SECRETE, table ab", ("CLEF-SECRETE",)) == "clé ***, table ab"


def test_la_cle_n_apparait_jamais_dans_une_trace(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "cle-secrete")
    settings = load_settings()
    assert settings.map_key == "cle-secrete" and "cle-secrete" not in repr(settings)
