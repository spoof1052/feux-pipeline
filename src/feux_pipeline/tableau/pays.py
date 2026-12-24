"""Ce qui change d'un pays à l'autre sur le site : mots, cadrage des cartes, seuils.

Le pays est celui de FEUX_PAYS, comme pour le reste du pipeline. En Australie, les régions de
gestion des ressources naturelles (NRM) tiennent la place des départements, et les États celle
des régions : les noms de colonnes et de fichiers restent les mêmes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from feux_pipeline.config import AUSTRALIE_BBOX, pays_courant


def _titres(mot: str) -> list[str]:
    """« Région », « Régions les plus touchées »."""
    accord = "touchées" if mot == "région" else "touchés"
    return [mot[0].upper() + mot[1:], f"{mot[0].upper()}{mot[1:]}s les plus {accord}"]


@dataclass(frozen=True)
class Pays:
    code: str  # valeur de FEUX_PAYS
    nom: str
    en: str  # « en France »
    entier: str  # « France entière »
    dep: str  # le petit découpage : « département »
    reg: str  # le grand découpage : « région »
    seuil: int  # mailles-jours d'un « grand feu » affiché
    parallelles: tuple[float, float]  # projection conique conforme
    centre: tuple[float, float]  # (longitude, latitude)
    cadre_lon: tuple[float, float]
    cadre_lat: tuple[float, float]
    prefixe: str  # dossier du site, depuis la racine
    # Carte des feux : un fichier par période au lieu de tuiles, années passées en cases de N°.
    maille_annees: float | None = None
    # Contours gardés (ouest, sud, est, nord) : sans cela, les îles éloignées rattachées à une
    # région (Lord Howe, Macquarie) rétréciraient la carte. Aucune détection n'y est demandée.
    emprise: tuple[float, float, float, float] | None = None
    fuseaux: dict[str, str] = field(default_factory=dict)  # par code de région

    @property
    def deps(self) -> str:
        return self.dep + "s"

    @property
    def regs(self) -> str:
        return self.reg + "s"

    @property
    def rotation(self) -> float:
        return self.centre[0] if self.code == "australie" else 3

    @property
    def carte(self) -> dict[str, Any]:
        """Réglages lus par carte.js."""
        return {
            "nom": self.nom,
            "centre": self.centre,
            "paralleles": self.parallelles,
            "rotation": self.rotation,
            "parPeriode": self.maille_annees is not None,
            "niveaux": {
                "region": _titres(self.reg),
                "departement": _titres(self.dep),
            },
        }


FRANCE = Pays(
    code="france",
    nom="France",
    en="en France",
    entier="France entière",
    dep="département",
    reg="région",
    seuil=5,
    parallelles=(44, 49),
    centre=(2.4, 46.3),
    cadre_lon=(-4.9, 9.6),
    cadre_lat=(41.3, 51.15),
    prefixe="",
)
AUSTRALIE = Pays(
    code="australie",
    nom="Australie",
    en="en Australie",
    entier="Australie entière",
    dep="région",
    reg="État",
    # Provisoire (lot 3) : à 5, on compterait 267 feux « en cours » un jour d'octobre 2023.
    seuil=20,
    parallelles=(-18, -36),
    centre=(133.5, -27),
    cadre_lon=(113, 154),
    cadre_lat=(-43.8, -10),
    prefixe="australie/",
    maille_annees=0.05,
    emprise=AUSTRALIE_BBOX,
    fuseaux={
        "ACT": "Australia/Sydney",
        "NSW": "Australia/Sydney",
        "NT": "Australia/Darwin",
        "QLD": "Australia/Brisbane",
        "SA": "Australia/Adelaide",
        "TAS": "Australia/Hobart",
        "VIC": "Australia/Melbourne",
        "WA": "Australia/Perth",
    },
)
PAYS = {p.code: p for p in (FRANCE, AUSTRALIE)}


def courant() -> Pays:
    return PAYS[pays_courant()]
