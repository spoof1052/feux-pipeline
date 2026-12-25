"""Feux de forêt déclarés (BDIFF) et contours des communes où ils ont eu lieu.

La Base de données sur les incendies de forêts en France (BDIFF, https://bdiff.agriculture.gouv.fr)
recense chaque feu de forêt déclaré depuis 2006 : commune, date et heure de la première
alerte, surface parcourue. Elle répond à la question 3 du projet : quelle part des feux
déclarés les satellites détectent-ils ?

La BDIFF n'a pas d'API. Les exports CSV se font à la main sur le site (une fois par an
suffit : la base est validée par campagne) et sont versés tels quels dans `data/bdiff/`.
Source : ministère de l'Agriculture et IGN. La licence annoncée par data.gouv.fr est la Licence
Ouverte 2.0, à confirmer auprès de l'IGN. Les feux vont de 2006 à 2025, exportés le 11 décembre
2026. Les CSV sont conservés sans modification ; les tables croisées avec les détections sont
une version transformée par l'auteur de ce projet.

Un export commence par deux lignes d'information (nombre d'incendies, critères), puis
l'en-tête. Le chargement cherche l'en-tête au lieu de supposer sa position : un export
départemental en a trois.

La BDIFF ne donne pas de coordonnées, seulement la commune (code INSEE). On charge donc
aussi les contours des communes citées, pour l'appariement spatial fait dans dbt.

Le même fichier donne le centre de toutes les communes de métropole (environ 35 000), gardé
sans les contours : c'est l'index de la recherche par commune du site.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import itertools
import json
import logging
import sys
from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import httpx

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings, pays_courant
from feux_pipeline.reference import ReferentielError, download
from feux_pipeline.tableau.carto import simplifier_geometrie

log = logging.getLogger("feux_pipeline.bdiff")

URL_BDIFF = "https://bdiff.agriculture.gouv.fr"
URL_DATA_GOUV_BDIFF = (
    "https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff"
)
LICENCE_BDIFF = (
    "Licence Ouverte 2.0 selon data.gouv.fr, usage non commercial selon les mentions légales de la "
    "BDIFF : confirmation demandée à l'IGN"
)
DATE_EXPORT_BDIFF = "11 décembre 2026"
SOURCE_BDIFF = (
    f"BDIFF, {URL_BDIFF} (ministère de l'Agriculture et IGN) ; "
    f"fiche data.gouv.fr : {URL_DATA_GOUV_BDIFF} ; {LICENCE_BDIFF} ; "
    "feux de 2006 à 2025, exportés le " + DATE_EXPORT_BDIFF + "."
)

# Colonnes de l'export utilisées, et leur nom dans raw.bdiff_incendies.
COLONNES = {
    "Année": "annee",
    "Numéro": "numero",
    "Département": "code_departement",
    "Code INSEE": "code_insee",
    "Nom de la commune": "nom_commune",
    "Date de première alerte": "alerte_le",
    "Surface parcourue (m2)": "surface_m2",
    "Surface forêt (m2)": "surface_foret_m2",
    "Précision des surfaces": "precision_surfaces",
    "Nature": "nature",
}
# Première cellule de la ligne d'en-tête.
DEBUT_ENTETE = "Année"
# Au-delà de quelques lignes, ce n'est pas un export BDIFF.
MAX_LIGNES_AVANT_ENTETE = 10
# En dessous, l'appariement manquerait trop de communes : le fichier est suspect.
MIN_PART_COMMUNES_TROUVEES = 0.9

# Contour des communes pour la carte du site : ~60 m près, assez pour une commune affichée
# sur quelques centaines de pixels, et le fichier d'un département reste léger.
TOLERANCE_CONTOUR_COMMUNE = 0.0006


class BdiffError(RuntimeError):
    """Export BDIFF introuvable ou illisible."""


@dataclass(frozen=True)
class Incendie:
    annee: int
    numero: int
    code_departement: str
    code_insee: str
    nom_commune: str
    alerte_le: datetime
    surface_m2: float | None
    surface_foret_m2: float | None
    precision_surfaces: str | None
    nature: str | None
    fichier_source: str

    @property
    def cle(self) -> tuple[int, int, str]:
        return (self.annee, self.numero, self.code_departement)


def _nombre(texte: str) -> float | None:
    texte = texte.strip().replace(",", ".")
    return float(texte) if texte else None


def lire_export(texte: str, *, fichier: str) -> list[Incendie]:
    """Lit un export CSV de la BDIFF (séparateur « ; », UTF-8)."""
    lignes = list(csv.reader(io.StringIO(texte.lstrip("﻿"), newline=""), delimiter=";"))
    entete_idx = next(
        (
            i
            for i, ligne in enumerate(lignes[:MAX_LIGNES_AVANT_ENTETE])
            if ligne and ligne[0].strip() == DEBUT_ENTETE
        ),
        None,
    )
    if entete_idx is None:
        raise BdiffError(f"{fichier} : en-tête introuvable (ligne commençant par « Année »)")
    entete = [c.strip() for c in lignes[entete_idx]]
    manquantes = sorted(set(COLONNES) - set(entete))
    if manquantes:
        raise BdiffError(f"{fichier} : colonnes manquantes {manquantes} (trouvées : {entete})")
    pos = {nom: entete.index(nom) for nom in COLONNES}

    incendies = []
    for num, ligne in enumerate(lignes[entete_idx + 1 :], start=entete_idx + 2):
        if not any(c.strip() for c in ligne):
            continue
        if len(ligne) != len(entete):
            raise BdiffError(
                f"{fichier}, ligne {num} : {len(ligne)} champs au lieu de {len(entete)}"
            )
        val = {col: ligne[i].strip() for col, i in pos.items()}
        try:
            incendies.append(
                Incendie(
                    annee=int(val["Année"]),
                    numero=int(val["Numéro"]),
                    code_departement=val["Département"],
                    code_insee=val["Code INSEE"],
                    nom_commune=val["Nom de la commune"],
                    alerte_le=datetime.fromisoformat(val["Date de première alerte"]),
                    surface_m2=_nombre(val["Surface parcourue (m2)"]),
                    surface_foret_m2=_nombre(val["Surface forêt (m2)"]),
                    precision_surfaces=val["Précision des surfaces"] or None,
                    nature=val["Nature"] or None,
                    fichier_source=fichier,
                )
            )
        except ValueError as exc:
            raise BdiffError(f"{fichier}, ligne {num} : valeur illisible ({exc})") from exc
    return incendies


def lire_dossier(dossier: Path) -> list[Incendie]:
    """Lit tous les exports d'un dossier. Un feu présent dans deux exports est gardé une fois."""
    fichiers = sorted(dossier.glob("*.csv"))
    if not fichiers:
        raise BdiffError(f"Aucun export BDIFF (*.csv) dans {dossier}")
    par_cle: dict[tuple[int, int, str], Incendie] = {}
    for chemin in fichiers:
        for incendie in lire_export(chemin.read_text(encoding="utf-8"), fichier=chemin.name):
            par_cle.setdefault(incendie.cle, incendie)
    return list(par_cle.values())


def charger_incendies(
    con: duckdb.DuckDBPyConnection, incendies: Sequence[Incendie], *, now: datetime
) -> int:
    """Remplace toute la table en une transaction : les exports sont la seule vérité.

    Si la table contient déjà exactement ces feux, rien n'est écrit : `loaded_at` reste la date
    du dernier vrai changement (EFFIS s'en sert pour savoir quand se recharger).
    """
    lignes = [astuple(i) for i in incendies]
    colonnes = ", ".join(f.name for f in fields(Incendie))
    deja = con.execute(f"select {colonnes} from raw.bdiff_incendies").fetchall()
    if len(deja) == len(lignes) and set(deja) == set(lignes):
        log.info("Exports BDIFF inchangés : rien à recharger")
        return len(incendies)
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.bdiff_incendies")
        con.executemany(
            f"insert into raw.bdiff_incendies ({colonnes}, loaded_at) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(*ligne, now) for ligne in lignes],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(incendies)


def lire_geojson(texte: str) -> dict[str, Any]:
    """Lit le fichier des communes et vérifie que c'est une FeatureCollection."""
    try:
        data = json.loads(texte)
    except json.JSONDecodeError as exc:
        raise ReferentielError(f"GeoJSON des communes illisible : {exc}") from exc
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise ReferentielError("Le fichier des communes n'est pas une FeatureCollection GeoJSON")
    return data


def _aire_et_centre(anneau: list[list[float]]) -> tuple[float, float, float]:
    """Aire signée et centre de gravité d'un anneau (formule du lacet, en degrés).

    En degrés, l'aire est déformée par la latitude ; à l'échelle d'une commune, le centre
    reste juste à quelques mètres près.
    """
    aire = cx = cy = 0.0
    for (x0, y0), (x1, y1) in itertools.pairwise(anneau):
        produit = x0 * y1 - x1 * y0
        aire += produit
        cx += (x0 + x1) * produit
        cy += (y0 + y1) * produit
    aire /= 2
    if aire == 0:
        n = len(anneau)
        return 0.0, sum(p[0] for p in anneau) / n, sum(p[1] for p in anneau) / n
    return aire, cx / (6 * aire), cy / (6 * aire)


def centre_geometrie(geometrie: dict[str, Any]) -> tuple[float, float]:
    """Centre (lon, lat) du plus grand polygone d'une commune.

    Pour une commune en plusieurs morceaux (îles), le centre de l'ensemble peut tomber en
    mer : on prend celui de la partie principale.
    """
    polygones = (
        [geometrie["coordinates"]] if geometrie["type"] == "Polygon" else geometrie["coordinates"]
    )
    centres = [_aire_et_centre(p[0]) for p in polygones if p and len(p[0]) >= 3]
    if not centres:
        raise ReferentielError("Géométrie de commune vide")
    _, lon, lat = max(centres, key=lambda c: abs(c[0]))
    return lon, lat


def est_metropole(code_departement: str | None) -> bool:
    """Comme stg_ref__departements : en Australie, toutes les régions comptent."""
    return code_departement is not None and (
        pays_courant() == "australie" or len(code_departement) == 2
    )


def centres_communes(
    data: dict[str, Any],
) -> list[tuple[str, str, str, float, float, str]]:
    """(code, nom, département, longitude, latitude, contour allégé) de chaque commune de
    métropole. Le contour (GeoJSON) sert à la carte des feux, zoomée sur un département."""
    centres: dict[str, tuple[str, str, str, float, float, str]] = {}
    for feature in data.get("features", []):
        props = feature.get("properties") or {}
        code, dep, geometrie = props.get("code"), props.get("departement"), feature.get("geometry")
        if not code or not est_metropole(dep) or not geometrie:
            continue
        if geometrie.get("type") not in {"Polygon", "MultiPolygon"}:
            continue
        lon, lat = centre_geometrie(geometrie)
        contour = json.dumps(
            simplifier_geometrie(geometrie, TOLERANCE_CONTOUR_COMMUNE), separators=(",", ":")
        )
        centres[code] = (str(code), str(props.get("nom") or ""), str(dep), lon, lat, contour)
    return list(centres.values())


def contours_communes(
    data: dict[str, Any], codes: Iterable[str]
) -> list[tuple[str, str, str | None, str]]:
    """Extrait (code, nom, département, géométrie GeoJSON) des communes demandées."""
    voulus = set(codes)
    lignes: dict[str, tuple[str, str, str | None, str]] = {}
    for feature in data.get("features", []):
        props = feature.get("properties") or {}
        code, geometrie = props.get("code"), feature.get("geometry")
        if code not in voulus or not geometrie:
            continue
        if geometrie.get("type") not in {"Polygon", "MultiPolygon"}:
            raise ReferentielError(f"Géométrie inattendue pour {code} : {geometrie.get('type')}")
        lignes[code] = (
            str(code),
            str(props.get("nom") or ""),
            props.get("departement"),
            json.dumps(geometrie),
        )
    return list(lignes.values())


def charger_communes(
    con: duckdb.DuckDBPyConnection,
    lignes: Sequence[tuple[str, str, str | None, str]],
    demandees: Iterable[str],
    *,
    centres: Sequence[tuple[str, str, str, float, float, str]] = (),
    source_url: str,
    now: datetime,
) -> int:
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.ref_communes_centres")
        con.executemany(
            "insert into raw.ref_communes_centres (code, nom, code_departement, longitude, "
            "latitude, contour_carte, source_url, loaded_at) values (?, ?, ?, ?, ?, ?, ?, ?)",
            [(*c, source_url, now) for c in centres],
        )
        con.execute("delete from raw.ref_communes")
        con.executemany(
            "insert into raw.ref_communes values (?, ?, ?, ?, ?, ?)",
            [(*ligne, source_url, now) for ligne in lignes],
        )
        con.execute("delete from raw.ref_communes_demandees")
        con.executemany(
            "insert into raw.ref_communes_demandees values (?)", [(c,) for c in sorted(demandees)]
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(lignes)


def _telecharger_communes(url: str, http: httpx.Client | None) -> str:
    if not url.endswith(".gz"):
        return download(url, http=http)
    client = http or httpx.Client(timeout=httpx.Timeout(300.0, connect=15.0))
    try:
        resp = client.get(url, follow_redirects=True)
        resp.raise_for_status()
        return gzip.decompress(resp.content).decode("utf-8")
    except httpx.HTTPError as exc:
        raise ReferentielError(f"Téléchargement des communes refusé : {exc}") from exc
    finally:
        if http is None:
            client.close()


def run(
    settings: Settings, *, force: bool = False, http: httpx.Client | None = None
) -> dict[str, int]:
    """Charge les exports BDIFF, puis les contours des communes qu'ils citent."""
    incendies = lire_dossier(settings.bdiff_dir)
    now = datetime.now(UTC).replace(tzinfo=None)
    con = storage.connect(settings.duckdb_path)
    try:
        nb = charger_incendies(con, incendies, now=now)
        log.info("%d feux déclarés dans raw.bdiff_incendies", nb)

        # On ne retélécharge les contours que si un export cite une commune jamais demandée :
        # les codes Insee disparus depuis (communes fusionnées) ne seront jamais trouvés, et
        # ne doivent pas provoquer un téléchargement à chaque exécution.
        codes = {i.code_insee for i in incendies}
        demandes = {
            r[0] for r in con.execute("select code from raw.ref_communes_demandees").fetchall()
        }
        # Les centres et contours de toutes les communes (recherche et carte du site) :
        # téléchargés une fois, ou de nouveau s'il manque des contours (base plus ancienne).
        sans_centres = not storage.scalaire(
            con,
            "select count(*) > 0 and count(*) = count(contour_carte) from raw.ref_communes_centres",
        )
        if codes - demandes or force or sans_centres:
            log.info("Téléchargement des contours des communes : %s", settings.ref_communes_url)
            data = lire_geojson(_telecharger_communes(settings.ref_communes_url, http))
            lignes = contours_communes(data, codes)
            centres = centres_communes(data)
            del data  # plusieurs centaines de Mo en mémoire
            part = len(lignes) / len(codes) if codes else 1.0
            if part < MIN_PART_COMMUNES_TROUVEES:
                raise ReferentielError(
                    f"Seulement {len(lignes)} communes trouvées sur {len(codes)} citées "
                    f"({part:.0%})"
                )
            charger_communes(
                con, lignes, codes, centres=centres, source_url=settings.ref_communes_url, now=now
            )
        trouvees = storage.scalaire(
            con,
            "select count(*) from raw.ref_communes where code in "
            "(select distinct code_insee from raw.bdiff_incendies)",
        )
        log.info(
            "%d communes citées, %d avec contour (les autres : codes Insee disparus)",
            len(codes),
            trouvees,
        )
        nb_centres = storage.scalaire(con, "select count(*) from raw.ref_communes_centres")
        return {
            "incendies": nb,
            "communes_citees": len(codes),
            "communes_trouvees": trouvees,
            "communes_index": nb_centres,
        }
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Charge les feux déclarés (exports BDIFF) et les contours de leurs communes"
    )
    parser.add_argument("--force", action="store_true", help="retélécharger les communes")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        run(settings, force=args.force)
    except (BdiffError, ReferentielError, OSError) as exc:
        log.error("Échec du chargement de la BDIFF : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
