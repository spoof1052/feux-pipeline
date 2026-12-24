"""Copies de la base dans la release (.github/base.sh), avec un faux `gh` et un faux dossier."""

import gzip
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".github" / "base.sh"
# Sous Windows, `bash` peut désigner WSL : le test ne tourne alors que depuis Git Bash.
BASH = shutil.which("bash") if sys.platform != "win32" or "MSYSTEM" in os.environ else None

pytestmark = pytest.mark.skipif(BASH is None, reason="bash absent")

# Faux `gh` : la release est un dossier, et la liste est déjà triée (le tri est fait par gh).
FAUX_GH = """#!/usr/bin/env bash
case "$2" in
  view) [ -z "${PANNE_LISTE:-}" ] && cat liste.txt ;;
  download) cp "release/$5" "$7/" ;;
  upload) rm -f "release/$4"; [ -z "${PANNE_ENVOI:-}" ] && cp "$4" release/ ;;
esac
"""


@pytest.fixture
def lancer(tmp_path):
    (tmp_path / "bin").mkdir()
    gh = tmp_path / "bin" / "gh"
    gh.write_text(FAUX_GH, encoding="utf-8", newline="\n")
    gh.chmod(0o755)
    (tmp_path / "release").mkdir()
    (tmp_path / "data").mkdir()

    def _lancer(action: str, copies: dict[str, bytes], **env: str) -> int:
        for nom, contenu in copies.items():
            (tmp_path / "release" / nom).write_bytes(contenu)
        (tmp_path / "liste.txt").write_text("".join(f"{n}\n" for n in copies), newline="\n")
        chemin = f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"
        return subprocess.run(
            [str(BASH), str(SCRIPT), action],
            cwd=tmp_path,
            env={**os.environ, "PATH": chemin, "RELEASE_TAG": "donnees", "PAUSE": "0", **env},
            check=False,
        ).returncode

    return _lancer


def test_restaure_la_copie_la_plus_recente(lancer, tmp_path):
    copies = {"feux-2.duckdb.gz": gzip.compress(b"neuf"), "feux.duckdb.gz": gzip.compress(b"vieux")}
    assert lancer("restaurer", copies) == 0
    assert (tmp_path / "data/feux.duckdb").read_bytes() == b"neuf"


def test_restaure_la_precedente_si_la_plus_recente_est_illisible(lancer, tmp_path):
    copies = {"feux-2.duckdb.gz": b"coupe", "feux.duckdb.gz": gzip.compress(b"vieux")}
    assert lancer("restaurer", copies) == 0
    assert (tmp_path / "data/feux.duckdb").read_bytes() == b"vieux"


@pytest.mark.parametrize("env", [{}, {"PANNE_LISTE": "1"}])
def test_restauration_impossible_arrete_tout(lancer, tmp_path, env):
    assert lancer("restaurer", {}, **env) == 1
    assert not (tmp_path / "data/feux.duckdb").exists()


@pytest.mark.parametrize(
    ("presentes", "cible"),
    [
        ([], "feux.duckdb.gz"),
        (["feux.duckdb.gz"], "feux-2.duckdb.gz"),
        (["feux-2.duckdb.gz", "feux.duckdb.gz"], "feux.duckdb.gz"),
    ],
)
def test_sauvegarde_sans_toucher_la_plus_recente(lancer, tmp_path, presentes, cible):
    (tmp_path / "data/feux.duckdb").write_bytes(b"du jour")
    assert lancer("sauvegarder", {nom: gzip.compress(b"avant") for nom in presentes}) == 0
    contenus = {f.name: gzip.decompress(f.read_bytes()) for f in (tmp_path / "release").iterdir()}
    assert contenus == {nom: b"avant" for nom in presentes} | {cible: b"du jour"}


def test_envoi_coupe_laisse_la_copie_la_plus_recente(lancer, tmp_path):
    (tmp_path / "data/feux.duckdb").write_bytes(b"du jour")
    copies = {"feux-2.duckdb.gz": gzip.compress(b"hier"), "feux.duckdb.gz": gzip.compress(b"vieux")}
    assert lancer("sauvegarder", copies, PANNE_ENVOI="1") == 1
    assert [f.name for f in (tmp_path / "release").iterdir()] == ["feux-2.duckdb.gz"]


def test_base_dans_un_autre_dossier(lancer, tmp_path):
    copies = {"feux.duckdb.gz": gzip.compress(b"brut")}
    assert lancer("restaurer", copies, BASE="data/australie/feux.duckdb") == 0
    assert (tmp_path / "data/australie/feux.duckdb").read_bytes() == b"brut"
