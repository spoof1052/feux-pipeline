"""Copie allégée de la base : données brutes, suivi et risques annoncés
(schémas `raw`, `meta` et `prediction`).

Pour l'Australie, la base entière dépasserait la taille permise dans une release GitHub.
Les tables dbt se recalculent à partir de cette copie, qui en est 20 fois plus petite.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import duckdb

from feux_pipeline.config import ConfigError, load_settings

log = logging.getLogger("feux_pipeline.sauvegarde")


def copier_brut(source: Path, cible: Path) -> int:
    """Écrit `cible` (remplacée d'un coup) et renvoie le nombre de tables copiées."""
    if not source.exists():
        raise FileNotFoundError(f"Pas de base à copier : {source}")
    tmp = cible.with_name(f"{cible.name}.tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        chemin = str(source).replace("'", "''")
        con.execute(f"attach '{chemin}' as origine (read_only)")
        tables = con.execute(
            "select schema_name, table_name, sql from duckdb_tables() "
            "where database_name = 'origine' and schema_name in ('raw', 'meta', 'prediction')"
        ).fetchall()
        for schema, table, ddl in tables:
            con.execute(f"create schema if not exists {schema}")
            con.execute(ddl)  # garde les clés primaires, dont dépendent les « on conflict »
            con.execute(f'insert into {schema}."{table}" from origine.{schema}."{table}"')
    finally:
        con.close()
    tmp.replace(cible)
    return len(tables)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("cible", type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        nb = copier_brut(load_settings(require_key=False).duckdb_path, args.cible)
    except (ConfigError, OSError, duckdb.Error) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    log.info("%d tables copiées dans %s", nb, args.cible)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
