import gzip
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import duckdb
import httpx
import pytest
import respx

from feux_pipeline import bdiff
from feux_pipeline.bdiff import (
    BdiffError,
    contours_communes,
    lire_dossier,
    lire_export,
    lire_geojson,
)
from feux_pipeline.reference import ReferentielError

from .geo import collection, rectangle

ROOT = Path(__file__).resolve().parents[1]
URL = "https://example.test/communes.geojson"

ENTETE = (
    'Année;Numéro;Département;"Code INSEE";"Nom de la commune";"Date de première alerte";'
    '"Surface parcourue (m2)";"Surface forêt (m2)";"Surface maquis garrigues (m2)";'
    '"Précision des surfaces";Nature'
)


def export(*lignes: str, infos: int = 2) -> str:
    tete = ['"Nombre d\'incendies suivant les critères de sélection : 2"']
    tete += ['"Critères de sélection =>";"France entière"'] * (infos - 1)
    return "\r\n".join([*tete, ENTETE, *lignes]) + "\r\n"


FEU_1 = (
    '2025;694;"56";"56179";"Pont-Scorff";"2025-01-01 01:08:00";1;1;;"Estimées";'
    '"Involontaire (particulier)"'
)
FEU_2 = (
    '2025;8949;"83";"83126";"La Seyne-sur-Mer";"2025-07-01 14:46:00";200000;0;200000;"Mesurées";'
)


def commune(code: str, nom: str, dep: str, geom: dict) -> dict:
    return {
        "type": "Feature",
        "properties": {"code": code, "nom": nom, "departement": dep},
        "geometry": geom,
    }


def test_lit_un_export_national():
    feux = lire_export(export(FEU_1, FEU_2), fichier="x.csv")
    assert [f.code_insee for f in feux] == ["56179", "83126"]
    f = feux[1]
    assert f.cle == (2025, 8949, "83")
    assert f.alerte_le == datetime(2025, 7, 1, 14, 46)
    assert f.surface_m2 == 200000 and f.surface_foret_m2 == 0
    assert f.precision_surfaces == "Mesurées" and f.nature is None
    assert f.fichier_source == "x.csv"


def test_trouve_l_entete_d_un_export_departemental():
    # Un export départemental a trois lignes d'information au lieu de deux.
    assert len(lire_export(export(FEU_1, infos=3), fichier="x.csv")) == 1


@pytest.mark.parametrize(
    "texte",
    [
        "pas un export\r\n1;2;3\r\n",
        export(FEU_1).replace('"Code INSEE";', ""),  # colonne manquante
        export('2025;1;"56"'),  # ligne tronquée
        export(FEU_1.replace("2025-01-01 01:08:00", "hier")),  # date illisible
    ],
)
def test_rejette_un_export_invalide(texte):
    with pytest.raises(BdiffError):
        lire_export(texte, fichier="x.csv")


def test_le_vrai_export_versionne_se_lit():
    feux = lire_dossier(ROOT / "data" / "bdiff")
    assert len(feux) >= 52811
    assert len({f.cle for f in feux}) == len(feux)


def test_un_feu_present_dans_deux_exports_n_est_garde_qu_une_fois(tmp_path):
    (tmp_path / "a.csv").write_text(export(FEU_1, FEU_2), encoding="utf-8")
    (tmp_path / "b.csv").write_text(export(FEU_2), encoding="utf-8")
    assert len(lire_dossier(tmp_path)) == 2


def test_dossier_vide(tmp_path):
    with pytest.raises(BdiffError):
        lire_dossier(tmp_path)


def test_contours_communes_ne_garde_que_les_communes_citees():
    texte = json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                commune("56179", "Pont-Scorff", "56", rectangle(-3.5, 47.8, -3.3, 47.9)),
                commune("75056", "Paris", "75", rectangle(2.2, 48.8, 2.5, 48.9)),
            ],
        }
    )
    lignes = contours_communes(lire_geojson(texte), {"56179", "83126"})
    assert [(code, nom, dep) for code, nom, dep, _ in lignes] == [("56179", "Pont-Scorff", "56")]


def test_centres_de_toutes_les_communes_de_metropole():
    data = {
        "type": "FeatureCollection",
        "features": [
            commune("56179", "Pont-Scorff", "56", rectangle(-3.5, 47.8, -3.3, 47.9)),
            # outre-mer : hors de la zone interrogée, pas dans l'index
            commune("97411", "Saint-Denis", "974", rectangle(55.4, -20.9, 55.5, -20.8)),
        ],
    }
    [(code, nom, dep, lon, lat, contour)] = bdiff.centres_communes(data)
    assert (code, nom, dep) == ("56179", "Pont-Scorff", "56")
    assert lon == pytest.approx(-3.4) and lat == pytest.approx(47.85)
    # Contour allégé, gardé pour la carte du site
    assert json.loads(contour)["type"] == "Polygon"


def test_centre_d_une_commune_en_plusieurs_morceaux():
    # Une grande partie continentale et une petite île : le centre reste sur le continent.
    continent = rectangle(0.0, 0.0, 1.0, 1.0)["coordinates"]
    ile = rectangle(5.0, 5.0, 5.1, 5.1)["coordinates"]
    lon, lat = bdiff.centre_geometrie({"type": "MultiPolygon", "coordinates": [ile, continent]})
    assert (lon, lat) == (pytest.approx(0.5), pytest.approx(0.5))


def test_lire_geojson_rejette_un_fichier_invalide():
    with pytest.raises(ReferentielError):
        lire_geojson("pas du json")
    with pytest.raises(ReferentielError):
        lire_geojson(collection([]).replace("FeatureCollection", "Feature"))


def _settings(settings, tmp_path, url=URL):
    dossier = tmp_path / "bdiff"
    dossier.mkdir()
    (dossier / "bdiff-2025.csv").write_text(export(FEU_1, FEU_2), encoding="utf-8")
    return replace(settings, bdiff_dir=dossier, ref_communes_url=url)


def _communes(*codes: str) -> str:
    return json.dumps(
        {
            "type": "FeatureCollection",
            "features": [commune(c, c, c[:2], rectangle(0, 0, 1, 1)) for c in codes],
        }
    )


@respx.mock
def test_run_charge_les_feux_et_leurs_communes(settings, tmp_path):
    s = _settings(settings, tmp_path)
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=_communes("56179", "83126")))
    assert bdiff.run(s) == {
        "incendies": 2,
        "communes_citees": 2,
        "communes_trouvees": 2,
        "communes_index": 2,
    }
    # Second lancement : les communes sont déjà là, pas de nouveau téléchargement.
    bdiff.run(s)
    assert route.call_count == 1
    # Base plus ancienne, sans contours : un nouveau téléchargement les ajoute.
    con = duckdb.connect(str(s.duckdb_path))
    con.execute("update raw.ref_communes_centres set contour_carte = null")
    con.close()
    bdiff.run(s)
    assert route.call_count == 2
    con = duckdb.connect(str(s.duckdb_path))
    assert con.execute("select count(*) from raw.bdiff_incendies").fetchone() == (2,)
    con.close()


@respx.mock
def test_run_ne_recharge_que_si_les_exports_changent(settings, tmp_path):
    s = _settings(settings, tmp_path)
    respx.get(URL).mock(return_value=httpx.Response(200, text=_communes("56179", "83126")))

    def feux_et_date():
        bdiff.run(s)
        con = duckdb.connect(str(s.duckdb_path))
        try:
            return con.execute(
                "select count(*), max(loaded_at) from raw.bdiff_incendies"
            ).fetchone()
        finally:
            con.close()

    premier = feux_et_date()
    assert feux_et_date() == premier
    # Même nombre de feux, mais une surface corrigée : la table est réécrite.
    chemin = s.bdiff_dir / "bdiff-2025.csv"
    texte = chemin.read_text(encoding="utf-8")
    chemin.write_text(texte.replace(FEU_1, FEU_1.replace("Estimées", "Mesurées")), encoding="utf-8")
    corrige = feux_et_date()
    assert corrige[0] == premier[0] and corrige[1] > premier[1]


@respx.mock
def test_run_accepte_un_fichier_compresse(settings, tmp_path):
    s = _settings(settings, tmp_path, url=URL + ".gz")
    contenu = gzip.compress(_communes("56179", "83126").encode())
    respx.get(URL + ".gz").mock(return_value=httpx.Response(200, content=contenu))
    assert bdiff.run(s)["communes_trouvees"] == 2


@respx.mock
def test_run_s_arrete_si_trop_de_communes_manquent(settings, tmp_path):
    s = _settings(settings, tmp_path)
    respx.get(URL).mock(return_value=httpx.Response(200, text=_communes("56179")))
    with pytest.raises(ReferentielError, match="1 communes trouvées sur 2"):
        bdiff.run(s)
