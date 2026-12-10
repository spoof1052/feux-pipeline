"""Outils de test : faux départements (rectangles) au format GeoJSON de data.gouv.fr."""

from __future__ import annotations

import json


def rectangle(west: float, south: float, east: float, north: float) -> dict:
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return {"type": "Polygon", "coordinates": [ring]}


def feature(code: str, nom: str, region: str, geometry: dict) -> dict:
    return {
        "type": "Feature",
        "properties": {"code": code, "nom": nom, "region": region},
        "geometry": geometry,
    }


def collection(features: list[dict]) -> str:
    return json.dumps({"type": "FeatureCollection", "features": features})


def fake_france(n: int = 96) -> str:
    """n petits départements fictifs, alignés en mer au large de l'Afrique (hors des tests)."""
    return collection(
        [feature(f"{i:02d}", f"Dep {i}", "11", rectangle(i, -10, i + 0.5, -9.5)) for i in range(n)]
    )
