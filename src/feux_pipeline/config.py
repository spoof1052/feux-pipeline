"""Configuration lue depuis l'environnement (et un éventuel fichier .env).

Aucun secret n'est écrit dans le code : la clé FIRMS vient de FIRMS_MAP_KEY.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Sources « quasi temps réel » proposées par l'API area de FIRMS.
KNOWN_SOURCES = frozenset(
    {
        "MODIS_NRT",
        "MODIS_SP",
        "VIIRS_SNPP_NRT",
        "VIIRS_SNPP_SP",
        "VIIRS_NOAA20_NRT",
        "VIIRS_NOAA20_SP",
        "VIIRS_NOAA21_NRT",
        "LANDSAT_NRT",
    }
)

# VIIRS_SNPP_NRT n'est plus produit depuis le 2026-11-02 (fin de Suomi NPP dans FIRMS).
DEFAULT_SOURCES = ("VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT")
AUSTRALIE_SOURCES = ("VIIRS_NOAA20_NRT",)
# France métropolitaine + Corse (ouest, sud, est, nord). Le filtrage fin se fera en aval.
DEFAULT_BBOX = (-5.5, 41.2, 9.8, 51.2)
AUSTRALIE_BBOX = (112.0, -44.0, 154.0, -9.0)
AUSTRALIE_REF_URL = (
    "https://services1.arcgis.com/gtRkYQyUQLMTM1uS/arcgis/rest/services/NRM_regions2023/"
    "FeatureServer/0/query?where=1%3D1&outFields=NRM_ID,NRM_REGION,STATE&outSR=4326&"
    "f=geojson&maxAllowableOffset=0.005&geometryPrecision=4"
)
# Limite de l'API area. La documentation dit 10 jours, mais l'API répond maintenant
# « Invalid day range. Expects [1..5]. » (constaté le 2026-12-11, voir JOURNAL.md).
MAX_DAY_RANGE = 5
# Contours des départements (data.gouv.fr « Contours administratifs », millésime 2026,
# simplifiés à 100 m, licence ODbL). Sert à rattacher chaque détection à un département.
# Registre français des émissions polluantes (IREP, Géorisques / INERIS), Licence Ouverte.
# Archive zip qui contient, entre autres, la liste des établissements et leurs coordonnées.
DEFAULT_REF_INDUSTRIELS_URL = (
    "https://www.data.gouv.fr/api/1/datasets/r/9af639b9-e2b6-4d7d-8c5f-0c4953c48663"
)
DEFAULT_REF_DEPARTEMENTS_URL = (
    "https://contours-administratifs.s3.rbx.io.cloud.ovh.net/2026/geojson/departements-100m.geojson"
)

# Contours des communes (même source et millésime que les départements). Ne sert qu'à situer
# les feux déclarés de la BDIFF, qui ne donnent que la commune.
DEFAULT_REF_COMMUNES_URL = (
    "https://contours-administratifs.s3.rbx.io.cloud.ovh.net/2026/geojson/communes-100m.geojson"
)


# Surfaces brûlées EFFIS (Copernicus) : un seul fichier pour l'Europe, mis à jour chaque jour.
DEFAULT_EFFIS_URL = (
    "https://forest-fire.emergency.copernicus.eu/downloads/data.request.form/effis_layer.zip"
)


# Corine Land Cover 2018, métropole, publié par le SDES (Licence Ouverte) : zip contenant un 7z.
DEFAULT_CLC_URL = (
    "https://www.statistiques.developpement-durable.gouv.fr/media/9687/download?inline"
)


# Météo quotidienne historique (Open-Meteo, réanalyse ERA5, CC BY 4.0).
DEFAULT_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"


class ConfigError(ValueError):
    """Configuration absente ou invalide."""


def pays_courant() -> str:
    pays = os.environ.get("FEUX_PAYS", "").strip().lower() or "france"
    if pays not in {"france", "australie"}:
        raise ConfigError(f"FEUX_PAYS invalide : {pays!r} (valeurs possibles : france, australie).")
    return pays


# Variables d'environnement secrètes : leur valeur ne doit jamais sortir du runner (journaux,
# base sauvegardée dans la release publique, page Santé du site, issue d'alerte).
SECRETS = ("FIRMS_MAP_KEY",)
MASQUE = "***"


def masquer_secrets(texte: str, secrets: tuple[str, ...] = ()) -> str:
    """Remplace toute valeur secrète connue par `***` dans un texte destiné à être publié.

    Les secrets viennent de l'environnement (SECRETS) et de `secrets` (valeur déjà lue,
    par exemple la clé d'un client). Une valeur de moins de 4 caractères est ignorée :
    la masquer abîmerait le texte sans rien protéger.
    """
    valeurs = {os.environ.get(nom, "").strip() for nom in SECRETS} | set(secrets)
    for valeur in sorted((v for v in valeurs if len(v) >= 4), key=len, reverse=True):
        texte = texte.replace(valeur, MASQUE)
    return texte


@dataclass(frozen=True)
class Settings:
    map_key: str = field(repr=False)  # jamais affichée, même dans une trace d'erreur
    sources: tuple[str, ...]
    bbox: tuple[float, float, float, float]
    backfill_days: int
    chunk_days: int
    overlap_days: int
    duckdb_path: Path
    landing_dir: Path
    log_dir: Path
    ref_departements_url: str = DEFAULT_REF_DEPARTEMENTS_URL
    ref_industriels_url: str = DEFAULT_REF_INDUSTRIELS_URL
    publication_dir: Path = Path("data/publication")
    ref_communes_url: str = DEFAULT_REF_COMMUNES_URL
    bdiff_dir: Path = Path("data/bdiff")
    effis_url: str = DEFAULT_EFFIS_URL
    meteo_url: str = DEFAULT_METEO_URL
    clc_url: str = DEFAULT_CLC_URL
    pays: str = "france"

    @property
    def bbox_str(self) -> str:
        return ",".join(f"{v:g}" for v in self.bbox)


def parse_bbox(raw: str) -> tuple[float, float, float, float]:
    try:
        west, south, east, north = (float(v) for v in raw.split(","))
    except ValueError as exc:
        raise ConfigError(f"FIRMS_BBOX doit valoir 'ouest,sud,est,nord', reçu {raw!r}") from exc
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ConfigError(f"FIRMS_BBOX hors bornes ou inversée : {raw!r}")
    return west, south, east, north


def parse_sources(raw: str) -> tuple[str, ...]:
    sources = tuple(s.strip().upper() for s in raw.split(",") if s.strip())
    unknown = sorted(set(sources) - KNOWN_SOURCES)
    if not sources or unknown:
        raise ConfigError(f"FIRMS_SOURCES invalide (inconnues : {unknown or 'liste vide'})")
    return sources


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} doit être un entier, reçu {raw!r}") from exc
    if not low <= value <= high:
        raise ConfigError(f"{name} doit être entre {low} et {high}, reçu {value}")
    return value


def load_settings(*, require_key: bool = True) -> Settings:
    load_dotenv(override=False)
    pays = pays_courant()
    australie = pays == "australie"
    map_key = os.environ.get("FIRMS_MAP_KEY", "").strip()
    if require_key and not map_key:
        raise ConfigError(
            "FIRMS_MAP_KEY manquante : copiez .env.example en .env et renseignez votre clé."
        )
    return Settings(
        map_key=map_key,
        sources=(
            AUSTRALIE_SOURCES
            if australie
            else parse_sources(os.environ.get("FIRMS_SOURCES", ",".join(DEFAULT_SOURCES)))
        ),
        bbox=(
            AUSTRALIE_BBOX
            if australie
            else parse_bbox(os.environ.get("FIRMS_BBOX", ",".join(map(str, DEFAULT_BBOX))))
        ),
        backfill_days=_int_env("FIRMS_BACKFILL_DAYS", 10, 1, 366),
        chunk_days=_int_env("FIRMS_CHUNK_DAYS", 5, 1, MAX_DAY_RANGE),
        overlap_days=_int_env("FIRMS_OVERLAP_DAYS", 1, 0, 5),
        duckdb_path=Path(
            "data/australie/feux.duckdb"
            if australie
            else os.environ.get("DUCKDB_PATH", "data/feux.duckdb")
        ),
        landing_dir=Path(
            "data/australie/landing" if australie else os.environ.get("LANDING_DIR", "data/landing")
        ),
        log_dir=Path(os.environ.get("LOG_DIR", "logs")),
        ref_departements_url=(
            AUSTRALIE_REF_URL
            if australie
            else os.environ.get("REF_DEPARTEMENTS_URL", "").strip() or DEFAULT_REF_DEPARTEMENTS_URL
        ),
        ref_industriels_url=os.environ.get("REF_INDUSTRIELS_URL", "").strip()
        or DEFAULT_REF_INDUSTRIELS_URL,
        publication_dir=Path(
            "data/australie/publication"
            if australie
            else os.environ.get("PUBLICATION_DIR", "data/publication")
        ),
        ref_communes_url=os.environ.get("REF_COMMUNES_URL", "").strip() or DEFAULT_REF_COMMUNES_URL,
        bdiff_dir=Path(os.environ.get("BDIFF_DIR", "data/bdiff")),
        effis_url=os.environ.get("EFFIS_URL", "").strip() or DEFAULT_EFFIS_URL,
        meteo_url=os.environ.get("METEO_URL", "").strip() or DEFAULT_METEO_URL,
        clc_url=os.environ.get("CLC_URL", "").strip() or DEFAULT_CLC_URL,
        pays=pays,
    )
