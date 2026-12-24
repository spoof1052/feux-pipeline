"""Référentiel des sites industriels : écarter les sources de chaleur qui ne sont pas des feux.

Une aciérie, une raffinerie ou une torchère est vue « chaude » par les satellites presque
tous les jours. La règle statistique de l'étape 3 (une maille vue au moins 4 jours répartis
sur 30 jours ou plus) finit par les repérer, mais il lui faut un mois d'historique. On croise
donc aussi les détections avec un registre public : le Registre français des émissions
polluantes (IREP, Géorisques / INERIS, Licence Ouverte), qui liste les établissements
industriels avec leurs coordonnées.

Le fichier est une archive zip. Son contenu exact (dossiers par année, séparateur, encodage,
noms de colonnes) n'est pas documenté de façon stable : le chargement le détecte au lieu de
le supposer, et s'arrête avec un message clair (colonnes trouvées) si quelque chose manque.

Les coordonnées sont en général en Lambert-93 (EPSG:2154). On les convertit en latitude et
longitude (WGS 84) en Python, avec les formules de l'IGN : pas besoin de l'extension spatiale.
"""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import time
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import duckdb
import httpx

from feux_pipeline import storage
from feux_pipeline.config import Settings
from feux_pipeline.reference import ReferentielError

log = logging.getLogger("feux_pipeline.industriels")

# En dessous, le fichier est suspect (l'IREP compte plusieurs milliers d'établissements).
MIN_SITES = 1000
# Emprise de la France métropolitaine, Corse comprise, pour valider les coordonnées converties.
BBOX_METROPOLE = (-5.5, 41.2, 9.8, 51.2)

# Noms de colonnes acceptés (après normalisation : minuscules, sans accents, « _ »).
COLONNES = {
    "identifiant": ("identifiant", "id", "code_etablissement", "code_s3ic", "id_etablissement"),
    "nom": ("nom_etablissement", "nom", "raison_sociale", "nom_etab"),
    "x": ("coordonnees_x", "coordonnee_x", "coord_x", "x", "longitude"),
    "y": ("coordonnees_y", "coordonnee_y", "coord_y", "y", "latitude"),
    "epsg": ("code_epsg", "epsg", "systeme_coordonnees"),
    "activite": ("libelle_eprtr", "libelle_activite", "libelle_ape", "activite", "libelle_naf"),
}
OBLIGATOIRES = ("identifiant", "x", "y")


@dataclass(frozen=True)
class Site:
    identifiant: str
    nom: str | None
    activite: str | None
    latitude: float
    longitude: float
    epsg_source: int


# --- Conversion Lambert-93 -> WGS 84 --------------------------------------------------------
# Projection conique conforme de Lambert, constantes officielles de l'IGN pour Lambert-93
# (ellipsoïde GRS 80, origine 46°30' N, 3° E). Précision : bien meilleure que le mètre,
# largement suffisante face à des pixels satellite de 375 m.
_N = 0.7256077650532670
_C = 11754255.4261
_XS = 700000.0
_YS = 12655612.0499
_E = 0.0818191910428158
_LAMBDA0 = math.radians(3.0)


def lambert93_vers_wgs84(x: float, y: float) -> tuple[float, float]:
    """(x, y) en mètres Lambert-93 -> (latitude, longitude) en degrés."""
    dx, dy = x - _XS, _YS - y
    r = math.hypot(dx, dy)
    gamma = math.atan2(dx, dy)
    longitude = _LAMBDA0 + gamma / _N
    latitude_iso = -math.log(r / _C) / _N
    phi = 2 * math.atan(math.exp(latitude_iso)) - math.pi / 2
    for _ in range(20):  # converge en 5 ou 6 itérations
        sin_phi = _E * math.sin(phi)
        suivant = (
            2 * math.atan(((1 + sin_phi) / (1 - sin_phi)) ** (_E / 2) * math.exp(latitude_iso))
            - math.pi / 2
        )
        if abs(suivant - phi) < 1e-12:
            phi = suivant
            break
        phi = suivant
    return math.degrees(phi), math.degrees(longitude)


# --- Lecture du fichier ---------------------------------------------------------------------


def normaliser(nom: str) -> str:
    """« Coordonnées X » -> « coordonnees_x »."""
    sans_accents = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", sans_accents.lower()).strip("_")


def choisir_fichier(archive: zipfile.ZipFile) -> str:
    """Le CSV des établissements ; s'il y en a un par année, celui de l'année la plus récente."""
    candidats = [
        n
        for n in archive.namelist()
        if n.lower().endswith((".csv", ".txt")) and "etablissement" in normaliser(n)
    ]
    if not candidats:
        raise ReferentielError(
            "Aucun fichier d'établissements dans l'archive. Contenu : "
            + ", ".join(archive.namelist()[:30])
        )

    def annee(nom: str) -> int:
        annees = [int(a) for a in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", nom)]
        return max(annees, default=0)

    return max(candidats, key=lambda n: (annee(n), n))


def decoder(contenu: bytes) -> str:
    for encodage in ("utf-8-sig", "cp1252"):
        try:
            return contenu.decode(encodage)
        except UnicodeDecodeError:
            continue
    return contenu.decode("latin-1")


def _nombre(texte: str | None) -> float | None:
    if texte is None or not texte.strip():
        return None
    try:
        return float(texte.strip().replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def parse_sites(texte: str) -> tuple[list[Site], dict[str, int]]:
    """Lit le CSV des établissements. Renvoie les sites et le compte des lignes ignorées."""
    echantillon = texte[:20000]
    try:
        dialecte = csv.Sniffer().sniff(echantillon, delimiters=";,\t|")
    except csv.Error as exc:
        raise ReferentielError("Séparateur du fichier d'établissements introuvable") from exc
    lecteur = csv.reader(io.StringIO(texte), dialecte)
    try:
        entete = [normaliser(c) for c in next(lecteur)]
    except StopIteration as exc:
        raise ReferentielError("Fichier d'établissements vide") from exc

    index: dict[str, int] = {}
    for role, noms in COLONNES.items():
        for nom in noms:
            if nom in entete:
                index[role] = entete.index(nom)
                break
    manquantes = [r for r in OBLIGATOIRES if r not in index]
    if manquantes:
        raise ReferentielError(
            f"Colonnes introuvables ({', '.join(manquantes)}). Colonnes du fichier : "
            + ", ".join(entete)
        )

    def cellule(ligne: list[str], role: str) -> str | None:
        i = index.get(role)
        return ligne[i].strip() if i is not None and i < len(ligne) and ligne[i].strip() else None

    sites: dict[str, Site] = {}
    ignores = {"sans_coordonnees": 0, "projection_inconnue": 0, "hors_metropole": 0}
    ouest, sud, est, nord = BBOX_METROPOLE
    for ligne in lecteur:
        identifiant = cellule(ligne, "identifiant")
        x, y = _nombre(cellule(ligne, "x")), _nombre(cellule(ligne, "y"))
        if not identifiant or x is None or y is None:
            ignores["sans_coordonnees"] += 1
            continue
        epsg_texte = cellule(ligne, "epsg")
        epsg = int(_nombre(epsg_texte) or 0) if epsg_texte else 0
        if not epsg:  # pas de colonne EPSG : on devine d'après l'ordre de grandeur
            epsg = 4326 if abs(x) <= 180 and abs(y) <= 90 else 2154
        if epsg == 2154:
            latitude, longitude = lambert93_vers_wgs84(x, y)
        elif epsg == 4326:
            latitude, longitude = y, x
        else:  # outre-mer (autres projections) : hors de la zone étudiée pour l'instant
            ignores["projection_inconnue"] += 1
            continue
        if not (ouest <= longitude <= est and sud <= latitude <= nord):
            ignores["hors_metropole"] += 1
            continue
        sites[identifiant] = Site(
            identifiant,
            cellule(ligne, "nom"),
            cellule(ligne, "activite"),
            round(latitude, 6),
            round(longitude, 6),
            epsg,
        )
    if len(sites) < MIN_SITES:
        raise ReferentielError(
            f"Seulement {len(sites)} sites industriels en métropole (au moins {MIN_SITES}). "
            f"Lignes ignorées : {ignores}"
        )
    return list(sites.values()), ignores


def lire_archive(contenu: bytes) -> tuple[list[Site], dict[str, int], str]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(contenu))
    except zipfile.BadZipFile as exc:
        raise ReferentielError("Le fichier IREP téléchargé n'est pas une archive zip") from exc
    with archive:
        nom = choisir_fichier(archive)
        sites, ignores = parse_sites(decoder(archive.read(nom)))
    return sites, ignores, nom


# --- Téléchargement et chargement -----------------------------------------------------------


def telecharger(
    url: str,
    *,
    http: httpx.Client | None = None,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> bytes:
    client = http or httpx.Client(timeout=httpx.Timeout(180.0, connect=15.0))
    try:
        for attempt in range(1, attempts + 1):
            try:
                resp = client.get(url, follow_redirects=True)
                if resp.status_code < 500:
                    resp.raise_for_status()
                    return resp.content
                error: Exception = ReferentielError(f"HTTP {resp.status_code}")
            except httpx.TransportError as exc:
                error = exc
            except httpx.HTTPStatusError as exc:
                raise ReferentielError(f"Téléchargement refusé : {exc}") from exc
            if attempt < attempts:
                log.warning("Essai %d/%d échoué (%s), nouvel essai", attempt, attempts, error)
                sleep(5.0 * attempt)
        raise ReferentielError(f"Échec du téléchargement après {attempts} essais : {error}")
    finally:
        if http is None:
            client.close()


def charger(
    con: duckdb.DuckDBPyConnection, sites: list[Site], *, source_url: str, now: datetime
) -> int:
    """Remplace tout le référentiel en une transaction (tout ou rien)."""
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.ref_sites_industriels")
        con.executemany(
            "insert into raw.ref_sites_industriels values (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    s.identifiant,
                    s.nom,
                    s.activite,
                    s.latitude,
                    s.longitude,
                    s.epsg_source,
                    source_url,
                    now,
                )
                for s in sites
            ],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(sites)


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    """Charge le registre s'il est absent (ou si `force`). Renvoie le nombre de sites."""
    if settings.pays == "australie":
        from feux_pipeline import npi  # import ici : npi importe ce module

        return npi.run(settings, force=force, http=http)
    con = storage.connect(settings.duckdb_path)
    try:
        current = storage.scalaire(con, "select count(*) from raw.ref_sites_industriels")
        if current and not force:
            log.info("Sites industriels déjà chargés (%d), rien à faire", current)
            return current
        log.info("Téléchargement du registre IREP : %s", settings.ref_industriels_url)
        contenu = telecharger(settings.ref_industriels_url, http=http)
        chemin = settings.landing_dir / "reference" / "irep.zip"
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_bytes(contenu)
        sites, ignores, fichier = lire_archive(contenu)
        charges = charger(
            con,
            sites,
            source_url=settings.ref_industriels_url,
            now=datetime.now(UTC).replace(tzinfo=None),
        )
        log.info(
            "%d sites industriels chargés depuis %s (lignes ignorées : %s)",
            charges,
            fichier,
            ignores,
        )
        return charges
    finally:
        con.close()
