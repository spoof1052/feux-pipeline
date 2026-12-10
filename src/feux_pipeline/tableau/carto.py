"""Contours des départements allégés pour une carte web.

Les contours publiés ont une précision d'environ 100 m : plusieurs mégaoctets pour la
France entière. Pour une carte affichée à l'échelle du pays, une précision de quelques
centaines de mètres suffit. On applique l'algorithme de Douglas-Peucker à chaque anneau,
puis on arrondit les coordonnées. Pur Python : pas besoin de l'extension spatiale ici.
"""

from __future__ import annotations

import json
from typing import Any

TOLERANCE_DEG = 0.004  # ~400 m en latitude, invisible à l'échelle de la France
DECIMALES = 4


def _distance_segment(p: list[float], a: list[float], b: list[float]) -> float:
    """Distance (en degrés) du point p au segment [a, b]."""
    (px, py), (ax, ay), (bx, by) = p[:2], a[:2], b[:2]
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    cx, cy = ax + t * dx, ay + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def douglas_peucker(points: list[list[float]], tolerance: float) -> list[list[float]]:
    """Version itérative (pas de récursion profonde sur les longues côtes)."""
    if len(points) < 3:
        return list(points)
    garder = [False] * len(points)
    garder[0] = garder[-1] = True
    pile = [(0, len(points) - 1)]
    while pile:
        debut, fin = pile.pop()
        dmax, imax = 0.0, debut
        for i in range(debut + 1, fin):
            d = _distance_segment(points[i], points[debut], points[fin])
            if d > dmax:
                dmax, imax = d, i
        if dmax > tolerance:
            garder[imax] = True
            pile.append((debut, imax))
            pile.append((imax, fin))
    return [p for p, g in zip(points, garder, strict=True) if g]


def _anneau(anneau: list[list[float]], tolerance: float) -> list[list[float]] | None:
    """Simplifie un anneau fermé ; None s'il devient dégénéré (petite île)."""
    simplifie = douglas_peucker(anneau, tolerance)
    arrondi: list[list[float]] = []
    for x, y, *_ in simplifie:
        p = [round(x, DECIMALES), round(y, DECIMALES)]
        if not arrondi or arrondi[-1] != p:
            arrondi.append(p)
    if len(arrondi) < 4:  # un anneau valide a au moins 3 sommets + le point de fermeture
        return None
    if arrondi[0] != arrondi[-1]:
        arrondi.append(arrondi[0])
    return arrondi


def _polygone(polygone: list, tolerance: float) -> list | None:
    exterieur = _anneau(polygone[0], tolerance)
    if exterieur is None:
        return None
    trous = [a for a in (_anneau(r, tolerance) for r in polygone[1:]) if a is not None]
    return [exterieur, *trous]


def simplifier_geometrie(geometrie: dict[str, Any], tolerance: float = TOLERANCE_DEG) -> dict:
    """Simplifie un Polygon ou MultiPolygon GeoJSON.

    Si tous les morceaux disparaissent (département minuscule à cette tolérance), on garde
    le plus grand morceau sans simplification, pour que le département reste sur la carte.
    """
    if geometrie["type"] == "Polygon":
        polygones = [geometrie["coordinates"]]
    elif geometrie["type"] == "MultiPolygon":
        polygones = geometrie["coordinates"]
    else:
        raise ValueError(f"Géométrie non gérée : {geometrie['type']}")
    gardes = [p for p in (_polygone(p, tolerance) for p in polygones) if p is not None]
    if not gardes:
        plus_grand = max(polygones, key=lambda p: len(p[0]))
        gardes = [[[[round(x, DECIMALES), round(y, DECIMALES)] for x, y, *_ in plus_grand[0]]]]
    if len(gardes) == 1:
        return {"type": "Polygon", "coordinates": gardes[0]}
    return {"type": "MultiPolygon", "coordinates": gardes}


def collection_departements(departements: list[dict[str, Any]]) -> dict[str, Any]:
    """FeatureCollection allégée ; l'identifiant de chaque entité est le code département."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": d["code_departement"],
                "properties": {"nom": d["nom_departement"]},
                "geometry": simplifier_geometrie(json.loads(d["geometrie_geojson"])),
            }
            for d in departements
            if d.get("geometrie_geojson")
        ],
    }
