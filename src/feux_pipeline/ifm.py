"""Indice forêt-météo (IFM), version française du Fire Weather Index canadien.

Équations de Van Wagner (1987), calculées jour après jour pour un point. Le calcul officiel
prend les valeurs de midi (température, humidité, vent) et la pluie des 24 heures ; on n'a
que des valeurs journalières (ERA5 via Open-Meteo), donc on prend la température maximale,
l'humidité minimale et le vent maximal : l'indice est un peu surestimé, mais il varie dans le
même sens, ce qui suffit au modèle.

Le calcul tourne toute l'année, sans arrêt l'hiver. Un jour sans météo laisse les codes
inchangés.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

# Valeurs de départ standard.
FFMC_0, DMC_0, DC_0 = 85.0, 6.0, 15.0
# Longueur du jour efficace (DMC) et facteur de jour (DC), par mois, latitudes moyennes nord.
LE = (6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0)
LF = (-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6)


def ffmc(prec: float, t: float, h: float, w: float, pluie: float) -> float:
    """Indice d'humidité des combustibles légers (FFMC)."""
    mo = 147.2 * (101.0 - prec) / (59.5 + prec)
    if pluie > 0.5:
        rf = pluie - 0.5
        mo += 42.5 * rf * math.exp(-100.0 / (251.0 - mo)) * (1.0 - math.exp(-6.93 / rf))
        if mo > 150.0:
            mo += 0.0015 * (mo - 150.0) ** 2 * math.sqrt(rf)
        mo = min(mo, 250.0)
    ed = 0.942 * h**0.679 + 11.0 * math.exp((h - 100.0) / 10.0)
    ed += 0.18 * (21.1 - t) * (1.0 - math.exp(-0.115 * h))
    if mo > ed:
        ko = 0.424 * (1.0 - (h / 100.0) ** 1.7) + 0.0694 * math.sqrt(w) * (1.0 - (h / 100.0) ** 8)
        m = ed + (mo - ed) * 10.0 ** (-ko * 0.581 * math.exp(0.0365 * t))
    else:
        ew = 0.618 * h**0.753 + 10.0 * math.exp((h - 100.0) / 10.0)
        ew += 0.18 * (21.1 - t) * (1.0 - math.exp(-0.115 * h))
        if mo < ew:
            s = (100.0 - h) / 100.0
            k1 = 0.424 * (1.0 - s**1.7) + 0.0694 * math.sqrt(w) * (1.0 - s**8)
            m = ew - (ew - mo) * 10.0 ** (-k1 * 0.581 * math.exp(0.0365 * t))
        else:
            m = mo
    return min(max(59.5 * (250.0 - m) / (147.2 + m), 0.0), 101.0)


def dmc(prec: float, t: float, h: float, pluie: float, mois: int) -> float:
    """Indice d'humidité de l'humus (DMC)."""
    if pluie > 1.5:
        re = 0.92 * pluie - 1.27
        mo = 20.0 + math.exp(5.6348 - prec / 43.43)
        if prec <= 33.0:
            b = 100.0 / (0.5 + 0.3 * prec)
        elif prec <= 65.0:
            b = 14.0 - 1.3 * math.log(prec)
        else:
            b = 6.2 * math.log(prec) - 17.2
        mr = mo + 1000.0 * re / (48.77 + b * re)
        prec = max(244.72 - 43.43 * math.log(mr - 20.0), 0.0)
    k = 1.894 * (max(t, -1.1) + 1.1) * (100.0 - h) * LE[mois - 1] * 1e-6
    return max(prec + 100.0 * k, 0.0)


def dc(prec: float, t: float, pluie: float, mois: int) -> float:
    """Indice de sécheresse (DC)."""
    if pluie > 2.8:
        rd = 0.83 * pluie - 1.27
        qr = 800.0 * math.exp(-prec / 400.0) + 3.937 * rd
        prec = max(400.0 * math.log(800.0 / qr), 0.0)
    v = max(0.36 * (max(t, -2.8) + 2.8) + LF[mois - 1], 0.0)
    return max(prec + 0.5 * v, 0.0)


def isi(f: float, w: float) -> float:
    """Indice de propagation initiale (ISI)."""
    fm = 147.2 * (101.0 - f) / (59.5 + f)
    ff = 91.9 * math.exp(-0.1386 * fm) * (1.0 + fm**5.31 / 4.93e7)
    return 0.208 * math.exp(0.05039 * w) * ff


def bui(p: float, d: float) -> float:
    """Indice du combustible disponible (BUI)."""
    if p == 0.0 and d == 0.0:
        return 0.0
    if p <= 0.4 * d:
        u = 0.8 * p * d / (p + 0.4 * d)
    else:
        u = p - (1.0 - 0.8 * d / (p + 0.4 * d)) * (0.92 + (0.0114 * p) ** 1.7)
    return max(u, 0.0)


def fwi(r: float, u: float) -> float:
    """Indice forêt-météo (IFM / FWI)."""
    fd = 0.626 * u**0.809 + 2.0 if u <= 80.0 else 1000.0 / (25.0 + 108.64 * math.exp(-0.023 * u))
    b = 0.1 * r * fd
    return math.exp(2.72 * (0.434 * math.log(b)) ** 0.647) if b > 1.0 else b


def serie(
    jours: Iterable[tuple[int, float | None, float | None, float | None, float | None]],
) -> list[tuple[float, float, float, float] | None]:
    """(mois, temp. max, humidité min, vent max, pluie) jour après jour, jours consécutifs.

    Renvoie pour chaque jour (ifm, dc, dmc, ffmc), ou None si la météo du jour manque.
    """
    f, p, d = FFMC_0, DMC_0, DC_0
    sortie: list[tuple[float, float, float, float] | None] = []
    for mois, t, h, w, pluie in jours:
        if t is None or h is None or w is None or pluie is None:
            sortie.append(None)
            continue
        h = min(max(h, 0.0), 100.0)
        f = ffmc(f, t, h, w, pluie)
        p = dmc(p, t, h, pluie, mois)
        d = dc(d, t, pluie, mois)
        sortie.append((fwi(isi(f, w), bui(p, d)), d, p, f))
    return sortie
