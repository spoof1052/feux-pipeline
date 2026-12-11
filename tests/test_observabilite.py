"""Observabilité : enregistrement des étapes, résultats dbt et rapport Markdown."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from feux_pipeline import observabilite, storage


def etapes(db: Path, run_id: str = "r1") -> list[tuple]:
    con = duckdb.connect(str(db))
    try:
        return con.execute(
            "select etape, statut, fin is not null, details from meta.pipeline_etapes "
            "where run_id = ? order by debut",
            [run_id],
        ).fetchall()
    finally:
        con.close()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "feux.duckdb"
    storage.connect(path).close()
    return path


def test_etape_reussie(db: Path):
    with observabilite.etape(db, "r1", "ingestion") as suivi:
        # Pendant l'étape, elle est visible « en cours » (utile si la machine s'arrête net).
        assert etapes(db) == [("ingestion", "en cours", False, None)]
        suivi.details = {"lignes_nouvelles": 39}
    assert etapes(db) == [("ingestion", "succes", True, '{"lignes_nouvelles": 39}')]


def test_etape_en_erreur_est_enregistree_puis_relancee(db: Path):
    with pytest.raises(RuntimeError, match="réseau"), observabilite.etape(db, "r1", "ingestion"):
        raise RuntimeError("réseau coupé")
    [(nom, statut, finie, details)] = etapes(db)
    assert (nom, statut, finie) == ("ingestion", "echec", True)
    assert "réseau coupé" in details


def test_etape_en_erreur_ne_publie_jamais_la_cle(db: Path, monkeypatch):
    # Le détail des étapes part dans la release publique et sur la page Santé du site.
    monkeypatch.setenv("FIRMS_MAP_KEY", "CLE-FIRMS-SECRETE")
    with pytest.raises(RuntimeError), observabilite.etape(db, "r1", "ingestion"):
        raise RuntimeError("GET https://firms/api/area/csv/CLE-FIRMS-SECRETE/MODIS_NRT : 500")
    [(_, _, _, details)] = etapes(db)
    assert "CLE-FIRMS-SECRETE" not in details
    assert "/csv/***/MODIS_NRT" in details


def test_blocage_garde_son_statut(db: Path):
    with pytest.raises(ValueError), observabilite.etape(db, "r1", "build") as suivi:
        suivi.statut = observabilite.BLOQUE
        raise ValueError("test en échec")
    assert etapes(db)[0][1] == "bloque"


def test_statut_inconnu_refuse(db: Path):
    with pytest.raises(ValueError, match="inconnu"):
        observabilite.enregistrer_etape(
            db, "r1", "x", debut=observabilite._maintenant(), statut="ok"
        )


RUN_RESULTS = {
    "metadata": {"generated_at": "2026-12-11T05:17:40.123456Z"},
    "results": [
        {"unique_id": "model.feux.fct_detections", "status": "success", "execution_time": 0.4},
        {
            "unique_id": "test.feux.not_null_fct_detections_latitude.abc123",
            "status": "pass",
            "failures": 0,
            "execution_time": 0.05,
        },
        {
            "unique_id": "test.feux.capteur_muet_alerte",
            "status": "warn",
            "failures": 1,
            "message": "Got 1 result, configured to warn if != 0",
        },
        {
            "unique_id": "unit_test.feux.fct_mailles_jours.test_episodes_de_feu",
            "status": "fail",
            "failures": 1,
        },
    ],
}


def test_resultats_dbt_et_rapport(db: Path):
    debut = observabilite._maintenant()
    observabilite.enregistrer_etape(db, "r1", "ingestion", debut=debut, fin=debut, statut="succes")
    observabilite.enregistrer_etape(db, "r1", "build", debut=debut, fin=debut, statut="bloque")
    assert observabilite.enregistrer_resultats_dbt(db, "r1", RUN_RESULTS) == 4
    # Réenregistrer le même run remplace ses lignes au lieu de les dupliquer.
    assert observabilite.enregistrer_resultats_dbt(db, "r1", RUN_RESULTS) == 4

    con = duckdb.connect(str(db))
    lignes = con.execute(
        "select type_noeud, nom, statut from meta.resultats_dbt order by unique_id"
    ).fetchall()
    con.close()
    assert lignes == [
        ("model", "fct_detections", "success"),
        ("test", "capteur_muet_alerte", "warn"),
        ("test", "not_null_fct_detections_latitude", "pass"),
        ("unit_test", "test_episodes_de_feu", "fail"),
    ]

    texte = observabilite.rapport(db)
    assert "**Exécution `r1`** : ⛔ bloquée par un contrôle" in texte
    assert "| build | ⛔ bloquée par un contrôle |" in texte
    assert "**Contrôles dbt** : 1 fail, 1 pass, 1 warn." in texte
    assert "| `capteur_muet_alerte` | warn | 1 | Got 1 result" in texte
    assert "Détection la plus récente" not in texte  # aucune détection dans cette base


def test_rapport_sans_execution(db: Path):
    assert "Aucune exécution enregistrée" in observabilite.rapport(db)


def test_main_ecrit_le_rapport(db: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DUCKDB_PATH", str(db))
    observabilite.enregistrer_etape(
        db, "r1", "publication", debut=observabilite._maintenant(), statut="en cours"
    )
    sortie = tmp_path / "rapport.md"
    assert observabilite.main(["--sortie", str(sortie)]) == 0
    assert "⏳ en cours (interrompue ?)" in sortie.read_text(encoding="utf-8")


def test_main_sans_base(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "absente.duckdb"))
    assert observabilite.main([]) == 0
    assert "le pipeline n'a pas démarré" in capsys.readouterr().out
