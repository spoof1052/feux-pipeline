import pytest

from feux_pipeline.config import (
    ConfigError,
    load_settings,
    masquer_secrets,
    parse_bbox,
    parse_sources,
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
    monkeypatch.setenv("FIRMS_MAP_KEY", "")  # vide : un .env local ne la remplace pas
    with pytest.raises(ConfigError, match="FIRMS_MAP_KEY"):
        load_settings()


def test_defaults_and_bounds(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FIRMS_MAP_KEY", "abc")
    s = load_settings()
    assert s.chunk_days == 5 and s.overlap_days == 1
    assert s.bbox_str == "-5.5,41.2,9.8,51.2"
    monkeypatch.setenv("FIRMS_CHUNK_DAYS", "6")
    with pytest.raises(ConfigError, match="FIRMS_CHUNK_DAYS"):
        load_settings()


def test_masquer_secrets_lit_l_environnement(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "0123456789abcdef")
    url = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/0123456789abcdef/MODIS_NRT/..."
    assert masquer_secrets(f"Échec : {url}") == (
        "Échec : https://firms.modaps.eosdis.nasa.gov/api/area/csv/***/MODIS_NRT/..."
    )


def test_masquer_secrets_valeur_explicite_et_valeurs_trop_courtes(monkeypatch):
    monkeypatch.setenv("FIRMS_MAP_KEY", "ab")  # trop court : le masquer abîmerait le texte
    assert masquer_secrets("clé CLEF-SECRETE, table ab", ("CLEF-SECRETE",)) == "clé ***, table ab"
