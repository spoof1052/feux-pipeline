"""Lecture de la publication : manifeste + tables Parquet, interrogeables en SQL."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from feux_pipeline.publish import (
    TABLES,
    TABLES_AUSTRALIE,
    TABLES_HIMAWARI,
    TABLES_OBSERVABILITE,
    TABLES_PREDICTION,
)


class PublicationError(RuntimeError):
    """La publication est absente ou incomplète : le site ne doit pas être généré."""


@dataclass
class Publication:
    dossier: Path
    manifeste: dict[str, Any]
    con: duckdb.DuckDBPyConnection

    def lignes(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        """Exécute une requête et renvoie une liste de dictionnaires."""
        rel = self.con.execute(sql, params or [])
        noms = [c[0] for c in rel.description]
        return [dict(zip(noms, ligne, strict=True)) for ligne in rel.fetchall()]

    def valeur(self, sql: str, params: list[Any] | None = None) -> Any:
        ligne = self.con.execute(sql, params or []).fetchall()
        return ligne[0][0] if ligne else None

    def a_table(self, table: str) -> bool:
        """Les tables facultatives (prédiction) peuvent manquer dans une ancienne publication."""
        return (self.dossier / f"{table}.parquet").exists()

    def fermer(self) -> None:
        self.con.close()


def ouvrir(dossier: Path) -> Publication:
    """Ouvre une publication. Chaque table devient une vue du même nom."""
    manifeste_path = dossier / "manifest.json"
    if not manifeste_path.exists():
        raise PublicationError(f"Pas de manifeste dans {dossier} : rien n'a été publié.")
    manifeste = json.loads(manifeste_path.read_text(encoding="utf-8"))
    toutes = (*TABLES, *TABLES_OBSERVABILITE)
    manquantes = [t for t in toutes if not (dossier / f"{t}.parquet").exists()]
    if manquantes:
        raise PublicationError(f"Tables absentes de la publication : {', '.join(manquantes)}")
    con = duckdb.connect()
    facultatives = (*TABLES_PREDICTION, *(t for _, t in (*TABLES_AUSTRALIE, *TABLES_HIMAWARI)))
    for table in (*toutes, *(t for t in facultatives if (dossier / f"{t}.parquet").exists())):
        chemin = (dossier / f"{table}.parquet").as_posix().replace("'", "''")
        con.execute(f"create view {table} as select * from read_parquet('{chemin}')")
    return Publication(dossier, manifeste, con)
