"""Données ouvertes : tables principales en GeoParquet et documentation dbt en ligne.

`feux-donnees-ouvertes` complète le site généré par `feux-site` :
- `donnees/geo/*.parquet` : les tables principales au format GeoParquet (géométrie en WKB,
  coordonnées WGS 84), lisibles directement par QGIS, GeoPandas, DuckDB ou GDAL ;
- `donnees/index.html` : le catalogue (fichiers, lignes, colonnes, licences, exemples) ;
- `dbt/index.html` : la documentation dbt (modèles, colonnes, tests, schéma de lignée), en
  un seul fichier statique.

Les GeoParquet sont fabriqués à partir de la publication, jamais de la base de travail :
ils n'existent que si la porte de qualité a laissé passer les données. La géométrie est
construite avec le type GEOMETRY du cœur de DuckDB, sans l'extension spatiale.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from feux_pipeline import transform
from feux_pipeline.bdiff import (
    DATE_EXPORT_BDIFF,
    LICENCE_BDIFF,
    SOURCE_BDIFF,
    URL_BDIFF,
    URL_DATA_GOUV_BDIFF,
)

log = logging.getLogger("feux_pipeline.donnees_ouvertes")

POINT = "st_setcrs(('POINT(' || {lon} || ' ' || {lat} || ')')::geometry, 'OGC:CRS84')"


@dataclass(frozen=True)
class CoucheGeo:
    table: str
    description: str
    sql: str  # requête sur les vues de la publication ; la géométrie s'appelle `geometry`


def _point(alias: str = "") -> str:
    p = f"{alias}." if alias else ""
    return POINT.format(lon=f"{p}longitude", lat=f"{p}latitude")


COUCHES = (
    CoucheGeo(
        "fct_detections",
        "Chaque détection FIRMS en France, qualifiée (feu probable ou motif d'exclusion).",
        f"select *, {_point()} as geometry from fct_detections",
    ),
    CoucheGeo(
        "fct_mailles_jours",
        "Mailles d'environ 1 km en feu, une ligne par maille et par jour (centre des détections).",
        f"select *, {_point()} as geometry from fct_mailles_jours",
    ),
    CoucheGeo(
        "agg_episodes",
        "Épisodes de feu (mailles-jours voisines et consécutives), au centre de l'épisode.",
        f"select *, {_point()} as geometry from agg_episodes",
    ),
    CoucheGeo(
        "fct_incendies_declares",
        "Version transformée par l'auteur de ce projet : feux BDIFF croisés avec les "
        "détections satellite, au centre de leur commune. "
        f"Source : {URL_BDIFF} ; {LICENCE_BDIFF} ; export du {DATE_EXPORT_BDIFF}.",
        f"""
        select i.*, case when c.longitude is not null then {_point("c")} end as geometry
        from fct_incendies_declares as i
        left join dim_communes as c on c.code_commune = i.code_insee
        """,
    ),
    CoucheGeo(
        "dim_departements",
        "Contours des départements de métropole (data.gouv.fr, ODbL), avec leur région.",
        """
        select * exclude (geometrie_geojson),
            st_setcrs(st_geomfromgeojson(geometrie_geojson), 'OGC:CRS84') as geometry
        from dim_departements
        """,
    ),
)

LICENCES = (
    "Détections : NASA FIRMS (données libres, citer la source). "
    f"Feux déclarés : {SOURCE_BDIFF} Lire les mentions légales BDIFF avant toute réutilisation. "
    "Les CSV d'origine dans data/bdiff/ sont conservés sans modification. "
    "Contours des départements : data.gouv.fr, ODbL (partage à l'identique). "
    "Surfaces brûlées : EFFIS, Copernicus. Occupation du sol : Corine Land Cover, SDES."
)


def exporter_geoparquet(publication: Path, dossier: Path) -> list[dict[str, Any]]:
    """Écrit une couche GeoParquet par table principale ; renvoie le catalogue."""
    dossier.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    catalogue = []
    try:
        tables = {c.table for c in COUCHES} | {"dim_communes"}
        for table in tables:
            chemin = (publication / f"{table}.parquet").as_posix()
            con.execute(f"create view {table} as select * from read_parquet('{chemin}')")
        for couche in COUCHES:
            sortie = dossier / f"{couche.table}.parquet"
            con.execute(
                f"copy ({couche.sql}) to '{sortie.as_posix()}' "
                "(format parquet, compression zstd, row_group_size 100000)"
            )
            lignes = con.execute(f"select count(*) from '{sortie.as_posix()}'").fetchone()[0]  # type: ignore[index]
            colonnes = [
                r[0]
                for r in con.execute(f"describe select * from '{sortie.as_posix()}'").fetchall()
            ]
            catalogue.append(
                {
                    "table": couche.table,
                    "fichier": f"geo/{couche.table}.parquet",
                    "description": couche.description,
                    "lignes": lignes,
                    "octets": sortie.stat().st_size,
                    "colonnes": colonnes,
                }
            )
            log.info(
                "GeoParquet %s : %d lignes, %d Ko",
                couche.table,
                lignes,
                sortie.stat().st_size // 1024,
            )
    finally:
        con.close()
    return catalogue


def _nombre(n: int) -> str:
    return f"{n:,}".replace(",", "\u202f")


def _taille(octets: int) -> str:
    return f"{octets / 1_048_576:.1f} Mo" if octets >= 1_048_576 else f"{octets // 1024} Ko"


def page_catalogue(
    catalogue: list[dict[str, Any]], manifeste: dict[str, Any], doc_dbt: bool
) -> str:
    """Page `donnees/index.html` : ce qui est téléchargeable, et comment le lire."""
    e = html.escape
    lignes = "\n".join(
        f'<tr><td><a href="{e(c["fichier"])}" download><code>{e(c["table"])}</code></a></td>'
        f"<td>{e(c['description'])}</td>"
        f'<td class="n">{_nombre(c["lignes"])}</td>'
        f'<td class="n">{_taille(c["octets"])}</td>'
        f"<td><small>{e(', '.join(c['colonnes']))}</small></td></tr>"
        for c in catalogue
    )
    lien_dbt = (
        "<p>Documentation des modèles (colonnes, tests, schéma de lignée) : "
        '<a href="../dbt/index.html">documentation dbt</a>.</p>'
        if doc_dbt
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; \
style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self'; base-uri 'none'; \
form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Données ouvertes · Feux en France</title>
<link rel="stylesheet" href="../style.css">
<style>
table{{border-collapse:collapse;width:100%}}
td,th{{padding:.4em .6em;border-bottom:1px solid #8884;vertical-align:top;text-align:left}}
.n{{text-align:right;white-space:nowrap}} pre{{overflow-x:auto}}
</style>
</head>
<body>
<main>
<p><a href="../index.html">← Tableau de bord</a></p>
<h1>Données ouvertes</h1>
<p>Publication du {e(str(manifeste.get("publie_le", "?")))}, après tous les contrôles de qualité.
Les tables principales sont au format <a href="https://geoparquet.org/">GeoParquet</a>
(géométrie WKB, coordonnées WGS 84). Les autres tables publiées, sans géométrie, sont dans
le dossier <code>donnees/</code> (voir le <a href="manifest.json">manifeste</a>).</p>
{lien_dbt}
<table>
<thead><tr><th>Fichier</th><th>Contenu</th><th class="n">Lignes</th>
<th class="n">Taille</th><th>Colonnes</th></tr></thead>
<tbody>
{lignes}
</tbody>
</table>
<h2>Lire les fichiers</h2>
<pre><code># Python (GeoPandas)
import geopandas
feux = geopandas.read_parquet("fct_mailles_jours.parquet")

-- DuckDB, sans rien télécharger
select * from 'https://spoof1052.github.io/feux-pipeline/donnees/geo/agg_episodes.parquet'
order by nb_mailles_jours desc limit 10;</code></pre>
<p>QGIS 3.32 et plus, et GDAL 3.8 et plus, ouvrent aussi ces fichiers directement.</p>
<h2>Licences</h2>
<p><a href="{URL_BDIFF}">BDIFF, {URL_BDIFF}</a> (ministère de l'Agriculture et IGN) ;
<a href="{URL_DATA_GOUV_BDIFF}">fiche data.gouv.fr</a> ;
<a href="{URL_BDIFF}/mentions-legales">mentions légales</a>. Version transformée par l'auteur du
projet : feux déclarés croisés avec les détections satellite.</p>
<p>{e(LICENCES)}</p>
</main>
</body>
</html>
"""


def generer_doc_dbt(sortie: Path, invoke: transform.Invocateur = transform.invoke) -> bool:
    """`dbt docs generate --static`, copié dans `sortie/index.html`. Faux en cas d'échec."""
    resultat = invoke(["docs", "generate", "--static"])
    projet = Path(os.environ.get("DBT_PROJECT_DIR", transform.DEFAULT_PROJECT_DIR))
    page = projet / "target" / "static_index.html"
    if not resultat.success or not page.exists():
        log.warning("Documentation dbt non générée : %s", getattr(resultat, "exception", None))
        return False
    sortie.mkdir(parents=True, exist_ok=True)
    shutil.copy2(page, sortie / "index.html")
    log.info("Documentation dbt : %d Ko", (sortie / "index.html").stat().st_size // 1024)
    return True


def construire(
    publication: Path,
    site: Path,
    *,
    doc_dbt: bool = True,
    invoke: transform.Invocateur = transform.invoke,
) -> list[dict[str, Any]]:
    manifeste = json.loads((publication / "manifest.json").read_text(encoding="utf-8"))
    catalogue = exporter_geoparquet(publication, site / "donnees" / "geo")
    # La documentation est un plus : son échec ne doit pas empêcher la mise en ligne du site.
    avec_doc = doc_dbt and generer_doc_dbt(site / "dbt", invoke)
    (site / "donnees" / "index.html").write_text(
        page_catalogue(catalogue, manifeste, avec_doc), encoding="utf-8"
    )
    (site / "donnees" / "geo" / "catalogue.json").write_text(
        json.dumps(
            {"publie_le": manifeste.get("publie_le"), "licences": LICENCES, "couches": catalogue},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return catalogue


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ajoute au site les tables en GeoParquet et la documentation dbt"
    )
    parser.add_argument("--publication", type=Path, default=Path("data/publication"))
    parser.add_argument("--sortie", type=Path, default=Path("site"))
    parser.add_argument(
        "--sans-doc-dbt", action="store_true", help="ne pas générer la documentation dbt"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    if not (args.publication / "manifest.json").exists():
        print(f"Aucune publication dans {args.publication}", file=sys.stderr)
        return 2
    construire(args.publication, args.sortie, doc_dbt=not args.sans_doc_dbt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
