from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from feux_pipeline.config import Settings

# Extraits au format publié par FIRMS (valeurs fictives).
VIIRS_HEADER = (
    "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_ti5,frp,daynight"
)
MODIS_HEADER = (
    "latitude,longitude,brightness,scan,track,acq_date,acq_time,satellite,"
    "instrument,confidence,version,bright_t31,frp,daynight"
)


def viirs_csv(*rows: tuple[str, str, str, str]) -> str:
    """rows = (lat, lon, acq_date, acq_time)"""
    lines = [VIIRS_HEADER]
    for lat, lon, d, t in rows:
        lines.append(f"{lat},{lon},330.1,0.4,0.37,{d},{t},N,VIIRS,n,2.0NRT,290.5,3.2,D")
    return "\n".join(lines) + "\n"


def modis_csv(*rows: tuple[str, str, str, str]) -> str:
    lines = [MODIS_HEADER]
    for lat, lon, d, t in rows:
        lines.append(f"{lat},{lon},320.4,1.1,1.0,{d},{t},Terra,MODIS,72,6.1NRT,295.2,12.7,D")
    return "\n".join(lines) + "\n"


class FakeClient:
    """Remplace FirmsClient : renvoie des réponses prédéfinies ou lève une erreur."""

    def __init__(self, responses):
        # responses : dict[(source, start_date)] -> str | Exception
        self.responses = responses
        self.calls: list[tuple[str, date, int]] = []
        self.requests_made = 0

    def fetch_csv(self, source, bbox, start, day_range):
        self.calls.append((source, start, day_range))
        self.requests_made += 1
        result = self.responses.get((source, start), VIIRS_HEADER + "\n")
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        map_key="TESTKEY",
        sources=("VIIRS_NOAA20_NRT",),
        bbox=(-5.5, 41.2, 9.8, 51.2),
        backfill_days=4,
        chunk_days=2,
        overlap_days=1,
        duckdb_path=tmp_path / "feux.duckdb",
        landing_dir=tmp_path / "landing",
        log_dir=tmp_path / "logs",
    )
