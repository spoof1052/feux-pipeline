"""Ce qui change d'un pays à l'autre sur le site : mots, cadrage des cartes, seuils.

Le pays est celui de FEUX_PAYS, comme pour le reste du pipeline. En Australie, les régions de
gestion des ressources naturelles (NRM) tiennent la place des départements, et les États celle
des régions : les noms de colonnes et de fichiers restent les mêmes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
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
    # Zone à seuil plus haut (codes de région), et fond de la carte de recherche.
    seuil_nord: int = 0
    nord: frozenset[str] = frozenset()
    tuiles: str | None = None
    taille_tuile: float = 1.0  # degrés, données de la recherche
    fuseaux: dict[str, str] = field(default_factory=dict)  # par code de région
    # Premier jour de météo utile : celui des données FIRMS.
    debut_meteo: date = date(2000, 11, 1)
    # Jours notés après aujourd'hui : Open-Meteo en couvre 16, aujourd'hui compris.
    horizon_risque: int = 15
    # Ramener les probabilités du modèle au nombre de départs observés les années précédentes.
    # Mesuré en décembre 2026 : en France, l'excès des niveaux hauts passe de 2 à 1,3 ; en
    # Australie, elles sont déjà justes à quelques % près, et corriger les dégrade.
    corriger_risque: bool = True
    # Niveaux : (probabilité minimale d'un départ dans la journée, libellé), du plus haut au plus
    # bas. En France, 0,5 % des départements-jours sont au moins « Élevé ».
    niveaux_risque: tuple[tuple[float, str], ...] = (
        (0.02, "Très élevé"),  # 1 chance sur 50
        (0.005, "Élevé"),  # 1 sur 200
        (0.001, "Modéré"),  # 1 sur 1 000
        (0.0, "Faible"),
    )

    def grand(self) -> str:
        """Condition SQL « grand feu » sur l'épisode `e`."""
        return f"e.nb_mailles_jours >= {self.seuil_sql()}"

    def seuil_sql(self) -> str:
        if not self.nord:
            return str(self.seuil)
        codes = ", ".join(f"'{c}'" for c in sorted(self.nord))
        return (
            f"case when e.code_departement in ({codes}) then {self.seuil_nord} "
            f"else {self.seuil} end"
        )

    def seuil_de(self, code_departement: str | None) -> int:
        return self.seuil_nord if code_departement in self.nord else self.seuil

    @property
    def deps(self) -> str:
        return self.dep + "s"

    @property
    def regs(self) -> str:
        return self.reg + "s"

    @property
    def titre_reg(self) -> str:
        return self.reg[0].upper() + self.reg[1:]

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
    # Mesuré sur juillet 2023 - juin 2024 : à 20 partout, le nord aurait 77 feux actifs par
    # jour en moyenne. Avec 100 au nord, il en a 34, et le sud 7.
    seuil=20,
    seuil_nord=100,
    # Régions dont le centre est au nord de 26° sud : savanes et prairies tropicales.
    nord=frozenset(
        {
            "3010",
            "3020",
            "3040",
            "3050",
            "3060",
            "3070",
            "3080",
            "3100",
            "3130",
            "3140",
            "3150",
            "5040",
            "7010",
        }
    ),
    tuiles="https://services.ga.gov.au/gis/rest/services/Topographic_Base_Map/MapServer/tile/{z}/{y}/{x}",
    parallelles=(-18, -36),
    centre=(133.5, -27),
    cadre_lon=(113, 154),
    cadre_lat=(-43.8, -10),
    prefixe="australie/",
    maille_annees=0.05,
    taille_tuile=0.5,  # huit fois plus de feux par degré qu'en France
    emprise=AUSTRALIE_BBOX,
    # NOAA-20 commence le 1er avril 2018 ; un mois de plus pour les cumuls sur 30 jours.
    debut_meteo=date(2018, 3, 1),
    # Le modèle s'appuie sur les feux des 7 derniers jours, inconnus à l'avance. À trois jours,
    # il bat encore la moyenne historique dans les deux zones (cahier des charges, § 9 sexies) ;
    # au-delà, ce n'est pas mesuré.
    horizon_risque=3,
    corriger_risque=False,
    # Les départs y sont cent fois plus fréquents. Avec les seuils français, les savanes du nord
    # seraient « Très élevé » presque chaque jour.
    niveaux_risque=((0.3, "Très élevé"), (0.1, "Élevé"), (0.02, "Modéré"), (0.0, "Faible")),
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
