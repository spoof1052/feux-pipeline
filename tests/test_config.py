import pytest

from feux_pipeline.config import ConfigError, load_settings, parse_bbox, parse_sources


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
    monkeypatch.delenv("FIRMS_MAP_KEY", raising=False)
    with pytest.raises(ConfigError, match="FIRMS_MAP_KEY"):
        load_settings()


def test_defaults_and_bounds(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FIRMS_MAP_KEY", "abc")
    s = load_settings()
    assert s.chunk_days == 5 and s.overlap_days == 1
    assert s.bbox_str == "-5.5,41.2,9.8,51.2"
    monkeypatch.setenv("FIRMS_CHUNK_DAYS", "11")
    with pytest.raises(ConfigError, match="FIRMS_CHUNK_DAYS"):
        load_settings()
