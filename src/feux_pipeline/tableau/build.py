"""Génère le site statique du tableau de bord : `feux-site`.

Entrée : le dossier de publication (Parquet + manifest.json), produit par la porte de
qualité. Sortie : un dossier HTML autonome, prêt pour GitHub Pages (aucune ressource
externe, aucun traceur, aucun cookie).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import sys
from datetime import date, datetime
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from plotly.offline import get_plotlyjs

from feux_pipeline.bdiff import (
    DATE_EXPORT_BDIFF,
    LICENCE_BDIFF,
    URL_BDIFF,
    URL_DATA_GOUV_BDIFF,
)
from feux_pipeline.config import load_settings
from feux_pipeline.publish import TABLES, TABLES_PREDICTION
from feux_pipeline.tableau import alertes, contexte_ia, exploration
from feux_pipeline.tableau.donnees import Publication, PublicationError, ouvrir
from feux_pipeline.tableau.graphiques import FOND_CARTE_VIDE
from feux_pipeline.tableau.pages import PAGES_PAR_PAYS, liens_pays
from feux_pipeline.tableau.pays import courant

log = logging.getLogger("feux_pipeline.tableau")

ESPACE_FINE = "\u202f"  # séparateur de milliers en français
MOIS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


# Noms lisibles des tables publiées, pour le pied de page (le nom technique reste en infobulle).
LIBELLES_TABLES = {
    "fct_detections": "détections",
    "fct_mailles_jours": "mailles en feu par jour",
    "agg_feux_jour_departement": "feux par jour et département",
    "agg_feux_mois_region": "feux par mois et région",
    "agg_saison_region_annee": "saisons par région",
    "agg_episodes": "épisodes",
    "fct_incendies_declares": "feux déclarés (BDIFF)",
    "agg_bdiff_detection": "taux de détection",
    "dim_communes": "communes",
    "fct_meteo_departement_jour": "météo par département et jour",
    "agg_meteo_grands_feux": "sécheresse et grands feux",
    "dim_departements": "départements",
    "dim_regions": "régions",
    "obs_executions": "exécutions",
    "obs_capteurs_jour": "capteurs par jour",
    "obs_controles": "contrôles",
    "risque_jour": "risque du jour par département",
}
LIBELLES_AUSTRALIE = {
    "dim_departements": "régions NRM",
    "dim_regions": "États et territoires",
    "agg_feux_jour_departement": "feux par jour et région",
    "agg_feux_mois_region": "feux par mois et État",
    "agg_episodes": "épisodes",
    "dim_communes": "localités",
    "fct_feux_declares_au": "feux déclarés",
    "himawari_suivi": "suivi horaire Himawari-9",
}


def nombre(valeur: Any, decimales: int = 0) -> str:
    """1234567.8 -> « 1 234 567,8 » (typographie française)."""
    if valeur is None:
        return "\N{EN DASH}"
    texte = f"{valeur:,.{decimales}f}"
    return texte.replace(",", ESPACE_FINE).replace(".", ",")


def date_fr(valeur: date | datetime | str | None) -> str:
    """2026-12-10 -> « 10 décembre 2026 »."""
    if valeur is None:
        return "\N{EN DASH}"
    if isinstance(valeur, str):
        valeur = datetime.fromisoformat(valeur)
    jour = "1er" if valeur.day == 1 else str(valeur.day)
    return f"{jour} {MOIS[valeur.month - 1]} {valeur.year}"


# --- Politique de sécurité du contenu (CSP) -----------------------------------------------
# GitHub Pages ne permet pas d'envoyer d'en-têtes HTTP : la politique est posée dans une
# balise <meta>. Chaque script écrit dans la page (figures Plotly, étiquettes de la carte)
# est autorisé par son empreinte SHA-256, calculée après génération : un script injecté,
# dont l'empreinte n'est pas dans la liste, ne s'exécuterait pas.
HOTE_TUILES = "https://data.geopf.fr"  # fond IGN de « Ma commune », seule ressource externe
SCRIPT_EN_LIGNE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL)
BALISE_CSP = "<!-- csp -->"
BALISE_PLOTLY = "<!-- plotly -->"
SCRIPT_PLOTLY = '<script src="plotly.min.js"></script>'


def charger_plotly(html: str) -> str:
    """Charge Plotly (1,4 Mo compressé) dans les seules pages qui ont un graphique."""
    return html.replace(BALISE_PLOTLY, SCRIPT_PLOTLY if "Plotly.newPlot" in html else "")


def empreintes_scripts(html: str) -> list[str]:
    """Empreintes CSP (« 'sha256-...' ») des scripts écrits dans la page, sans doublon."""
    vues: dict[str, None] = {}
    for contenu in SCRIPT_EN_LIGNE.findall(html):
        brut = hashlib.sha256(contenu.encode("utf-8")).digest()
        vues[f"'sha256-{base64.b64encode(brut).decode()}'"] = None
    return list(vues)


def politique_csp(html: str, chat_url: str | None = None) -> str:
    """Politique de la page : tout est interdit, sauf ce dont le site a besoin."""
    directives = {
        "default-src": ["'none'"],
        "script-src": ["'self'", *empreintes_scripts(html)],
        # Plotly pose des styles calculés sur ses éléments (attributs style) : impossible
        # de les lister par empreinte. Un style ne peut pas exécuter de code.
        "style-src": ["'self'", "'unsafe-inline'"],
        "img-src": ["'self'", "data:", "blob:", origine(courant().tuiles or HOTE_TUILES)],
        # Le proxy du chat, s'il est configuré, est la seule autre adresse joignable.
        "connect-src": [
            "'self'",
            origine(courant().tuiles or HOTE_TUILES),
            *([origine(chat_url)] if chat_url else []),
        ],
        "font-src": ["'self'", "data:"],
        # MapLibre (la carte des feux) découpe son travail dans un « worker » créé en mémoire.
        "worker-src": ["blob:"],
        "child-src": ["blob:"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "object-src": ["'none'"],
    }
    return "; ".join(f"{nom} {' '.join(valeurs)}" for nom, valeurs in directives.items())


def securiser(html: str, chat_url: str | None = None) -> str:
    """Remplace le repère du gabarit par la balise CSP propre à cette page."""
    if html.count(BALISE_CSP) != 1:
        raise ValueError("Le gabarit doit contenir le repère CSP une seule fois.")
    balise = (
        f'<meta http-equiv="Content-Security-Policy" content="{politique_csp(html, chat_url)}">'
    )
    return html.replace(BALISE_CSP, balise)


def versionne(fichier: str) -> str:
    """Adresse d'un fichier de statique/ suivie de l'empreinte de son contenu (« ?v=… ») :
    après une mise à jour, le navigateur ne réutilise pas l'ancienne version en cache avec
    les nouvelles pages."""
    contenu = (resources.files("feux_pipeline.tableau") / "statique" / fichier).read_bytes()
    return f"{fichier}?v={hashlib.sha256(contenu).hexdigest()[:10]}"


def environnement() -> Environment:
    env = Environment(
        loader=PackageLoader("feux_pipeline.tableau", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,  # une variable oubliée fait échouer la génération
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["nombre"] = nombre
    env.filters["date_fr"] = date_fr
    env.filters["versionne"] = versionne
    env.globals.update(
        url_bdiff=URL_BDIFF,
        url_data_gouv_bdiff=URL_DATA_GOUV_BDIFF,
        licence_bdiff=LICENCE_BDIFF,
        date_export_bdiff=DATE_EXPORT_BDIFF,
    )
    return env


def url_depot() -> str | None:
    """Lien vers le dépôt, déduit de GitHub Actions ou de SITE_DEPOT_URL."""
    if url := os.environ.get("SITE_DEPOT_URL"):
        return url
    if repo := os.environ.get("GITHUB_REPOSITORY"):
        return f"https://github.com/{repo}"
    return None


def url_chat() -> str | None:
    """Adresse du proxy du chat (SITE_CHAT_URL). Sans elle, le site n'a pas de chat."""
    url = os.environ.get("SITE_CHAT_URL", "").strip()
    if not url:
        return None
    if urlsplit(url).scheme != "https" or not urlsplit(url).netloc:
        raise ValueError(f"SITE_CHAT_URL doit être une adresse https : {url!r}")
    return url


def origine(url: str) -> str:
    """https://a.b/c?d -> https://a.b (forme attendue par la CSP)."""
    morceaux = urlsplit(url)
    return f"{morceaux.scheme}://{morceaux.netloc}"


def url_site() -> str:
    """Adresse publique du site (liens absolus du flux RSS), déduite de GitHub Actions ou de
    SITE_URL. Vide en local : le flux garde alors des liens relatifs."""
    if url := os.environ.get("SITE_URL"):
        return url
    if repo := os.environ.get("GITHUB_REPOSITORY"):
        proprietaire, nom = repo.split("/", 1)
        return f"https://{proprietaire.lower()}.github.io/{nom}/"
    return ""


# Australie : les détections et les mailles-jours sont trop lourdes pour le site (30 Mo par an
# pour ces dernières) ; elles restent dans la release « donnees-australie » et chez FIRMS.
TABLES_A_TELECHARGER_AUSTRALIE = (
    "dim_departements",
    "dim_regions",
    "agg_feux_jour_departement",
    "agg_feux_mois_region",
    "agg_episodes",
    "dim_communes",
)


def tables_a_telecharger(pub: Publication) -> list[str]:
    if courant().code == "france":
        return [*TABLES, *(t for t in TABLES_PREDICTION if pub.a_table(t))]
    return [
        *TABLES_A_TELECHARGER_AUSTRALIE,
        *(t for t in ("fct_feux_declares_au", "himawari_suivi") if pub.a_table(t)),
    ]


def page_indisponible(sortie: Path) -> None:
    """Remplace le site australien quand sa publication manque : la France sort quand même."""
    if sortie.exists():
        shutil.rmtree(sortie)
    sortie.mkdir(parents=True)
    (sortie / "index.html").write_text(
        environnement().get_template("indisponible.html.j2").render(), encoding="utf-8"
    )


def generer(publication: Path, sortie: Path) -> list[Path]:
    """Génère le site complet. Renvoie la liste des pages écrites."""
    pub = ouvrir(publication)
    pays = courant()
    if pub.manifeste.get("pays", "france") != pays.code:
        pub.fermer()
        raise PublicationError(f"La publication {publication} n'est pas celle du pays {pays.code}.")
    pages_du_pays = PAGES_PAR_PAYS[pays.code]
    try:
        env = environnement()
        tmp = sortie.with_name(f"{sortie.name}.tmp")
        if tmp.exists():
            shutil.rmtree(tmp)
        (tmp / "donnees").mkdir(parents=True)
        # Le chat ne connaît que les données françaises.
        chat_url = url_chat() if pays.code == "france" else None
        commun = {
            "pages": pages_du_pays,
            "pays": pays,
            "manifeste": pub.manifeste,
            "depot": url_depot(),
            "libelles_tables": LIBELLES_TABLES if pays.code == "france" else LIBELLES_AUSTRALIE,
            "tables": tables_a_telecharger(pub),
            "chat_url": chat_url,
        }
        ecrites = []
        for page in pages_du_pays:
            contexte = page.contexte(pub)
            html = env.get_template(page.gabarit).render(
                {**commun, **contexte, "page": page, "liens_pays": liens_pays(page.fichier)}
            )
            html = securiser(charger_plotly(html), chat_url)
            (tmp / page.fichier).write_text(html, encoding="utf-8")
            ecrites.append(sortie / page.fichier)
            log.info("Page %s générée (%d Ko)", page.fichier, len(html.encode()) // 1024)

        (tmp / alertes.FICHIER_FLUX).write_text(
            alertes.flux_rss(pub, url_site(), pub.manifeste.get("publie_le")), encoding="utf-8"
        )
        # Résumé des données lu par le proxy du chat (publié même sans chat : il est court).
        if pays.code == "france":
            # GitHub Pages sert ce fichier pour toute adresse inconnue, à n'importe quelle
            # profondeur : ses liens partent donc de la racine du site.
            racine = urlsplit(url_site()).path or "/"
            (tmp / "404.html").write_text(
                env.get_template("404.html.j2").render(racine=racine), encoding="utf-8"
            )
            (tmp / "donnees" / contexte_ia.FICHIER).write_text(
                contexte_ia.resume(pub), encoding="utf-8"
            )
        tailles = exploration.ecrire(pub, tmp / "donnees" / "explorer")
        log.info(
            "Données de l'exploration : %d fichiers, %d Ko",
            len(tailles),
            sum(tailles.values()) // 1024,
        )
        statique = resources.files("feux_pipeline.tableau") / "statique"
        for fichier in statique.iterdir():
            if fichier.is_file():
                (tmp / fichier.name).write_bytes(fichier.read_bytes())
        (tmp / "plotly.min.js").write_text(get_plotlyjs(), encoding="utf-8")
        (tmp / "world_110m.json").write_text(json.dumps(FOND_CARTE_VIDE), encoding="utf-8")
        # Les données publiées sont téléchargeables telles quelles, avec leur manifeste.
        for table in tables_a_telecharger(pub):
            shutil.copy2(publication / f"{table}.parquet", tmp / "donnees" / f"{table}.parquet")
        shutil.copy2(publication / "manifest.json", tmp / "donnees" / "manifest.json")

        if sortie.exists():
            shutil.rmtree(sortie)
        tmp.rename(sortie)
    except Exception:
        shutil.rmtree(sortie.with_name(f"{sortie.name}.tmp"), ignore_errors=True)
        raise
    finally:
        pub.fermer()
    return ecrites


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Génère le tableau de bord statique")
    parser.add_argument(
        "--publication",
        type=Path,
        default=load_settings(require_key=False).publication_dir,
        help="dossier de la publication (Parquet + manifest.json)",
    )
    parser.add_argument(
        "--sortie",
        type=Path,
        default=Path(os.environ.get("SITE_DIR", "site")),
        help="dossier du site généré",
    )
    parser.add_argument(
        "--secours",
        action="store_true",
        help="en cas d'échec, écrire une page « données indisponibles » et finir sans erreur",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    if args.secours:
        try:
            generer(args.publication, args.sortie)
        except Exception:
            log.exception("Site non généré : page « données indisponibles » à la place")
            page_indisponible(args.sortie)
        return 0
    try:
        pages = generer(args.publication, args.sortie)
    except PublicationError as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    log.info("Site généré dans %s (%d pages)", args.sortie, len(pages))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
