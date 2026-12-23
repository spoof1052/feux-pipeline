import io
import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
import shapefile

from feux_pipeline import effis, storage
from feux_pipeline.effis import EffisError

URL = "https://example.test/effis_layer.zip"
CHAMPS = [
    "id",
    "FIREDATE",
    "FINALDATE",
    "LASTUPDATE",
    "COUNTRY",
    "PROVINCE",
    "COMMUNE",
    "AREA_HA",
    "CLASS",
]


def archive(contours, *, champs=CHAMPS) -> bytes:
    """Un zip comme celui d'EFFIS : dossier effis_layer/, nom de fichier avec des points."""
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as w:
        for champ in champs:
            w.field(champ, "C", size=80)
        for valeurs, anneau in contours:
            w.poly([anneau])
            w.record(*[valeurs.get(c, "") for c in champs])
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as zf:
        for ext, f in (("shp", shp), ("shx", shx), ("dbf", dbf)):
            zf.writestr(f"effis_layer/modis.ba.poly.{ext}", f.getvalue())
        zf.writestr("effis_layer/readme.txt", "EFFIS")
    return tampon.getvalue()


def carre(x: float, y: float, cote: float = 0.01):
    return [[x, y], [x, y + cote], [x + cote, y + cote], [x + cote, y], [x, y]]


def contour(ident: str, pays: str = "FR", debut: str = "2022-08-09 12:25:00", **autres):
    valeurs = {
        "id": ident,
        "FIREDATE": debut,
        "FINALDATE": "2022-08-11 13:29:00",
        "LASTUPDATE": "2022-09-12 07:13:51.549443",
        "COUNTRY": pays,
        "PROVINCE": "Gironde",
        "COMMUNE": "Belin-Béliet",
        "AREA_HA": "7566",
        "CLASS": "FireSeason",
    }
    valeurs.update(autres)
    return valeurs, carre(-0.71234567, 44.5)


def test_lit_les_contours_francais(tmp_path):
    chemin = tmp_path / "effis.zip"
    chemin.write_bytes(archive([contour("1"), contour("2", pays="PT"), contour("3", FINALDATE="")]))
    contours = effis.lire_archive(chemin)
    assert [c[0] for c in contours] == ["1", "3"]
    _id, debut, fin, maj, province, commune, surface, classe, geojson = contours[0]
    assert (debut, fin) == (datetime(2022, 8, 9, 12, 25), datetime(2022, 8, 11, 13, 29))
    assert maj == datetime(2022, 9, 12, 7, 13, 51, 549443)
    assert (province, commune, surface, classe) == ("Gironde", "Belin-Béliet", 7566.0, "FireSeason")
    geo = json.loads(geojson)
    assert geo["type"] == "Polygon"
    # Coordonnées arrondies à 5 décimales (environ 1 m).
    assert geo["coordinates"][0][0] == [-0.71235, 44.5]
    # Pas de date de fin : None, la couche nettoyée la remplace par la date de début.
    assert contours[1][2] is None


def test_rejette_un_fichier_sans_les_bons_champs(tmp_path):
    chemin = tmp_path / "effis.zip"
    chemin.write_bytes(archive([contour("1")], champs=["id", "COUNTRY"]))
    with pytest.raises(EffisError, match="Champs manquants"):
        effis.lire_archive(chemin)


def test_rejette_une_archive_illisible(tmp_path):
    chemin = tmp_path / "effis.zip"
    chemin.write_text("<html>301 Moved Permanently</html>")
    with pytest.raises(EffisError, match="illisible"):
        effis.lire_archive(chemin)


def test_rejette_une_date_illisible(tmp_path):
    chemin = tmp_path / "effis.zip"
    chemin.write_bytes(archive([contour("1", debut="hier")]))
    with pytest.raises(EffisError, match="Date illisible"):
        effis.lire_archive(chemin)


def declarer_un_feu(con, charge_le):
    con.execute(
        "insert into raw.bdiff_incendies by name select 2025 as annee, 1 as numero, "
        "'33' as code_departement, '33001' as code_insee, timestamp '2025-08-01' as alerte_le, "
        "? as loaded_at",
        [charge_le],
    )


@pytest.fixture
def petit_seuil(monkeypatch):
    monkeypatch.setattr(effis, "MIN_CONTOURS", 2)


@respx.mock
def test_run_charge_puis_attend_de_nouveaux_feux_declares(settings, petit_seuil):
    s = replace(settings, effis_url=URL)
    route = respx.get(URL).mock(
        return_value=httpx.Response(200, content=archive([contour("1"), contour("2")]))
    )
    assert effis.run(s) == {"contours": 2, "telecharge": True, "taille_mo": 0}
    # Feux déclarés inchangés : pas de nouveau téléchargement.
    assert effis.run(s) == {"contours": 2, "telecharge": False}
    assert route.call_count == 1
    # Nouveaux exports BDIFF, ou --force : on recharge.
    con = storage.connect(s.duckdb_path)
    declarer_un_feu(con, datetime.now(UTC).replace(tzinfo=None))
    con.close()
    assert effis.run(s)["telecharge"] is True
    assert effis.run(s, force=True)["telecharge"] is True
    assert route.call_count == 3


@respx.mock
def test_run_garde_l_ancien_fichier_si_le_nouveau_est_suspect(settings, petit_seuil):
    s = replace(settings, effis_url=URL)
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(200, content=archive([contour("1"), contour("2")])),
            httpx.Response(200, content=archive([contour("3")])),
        ]
    )
    effis.run(s)
    with pytest.raises(EffisError, match="suspect"):
        effis.run(s, force=True)
    con = storage.connect(s.duckdb_path)
    assert con.execute("select id from raw.effis_surfaces_brulees order by id").fetchall() == [
        ("1",),
        ("2",),
    ]
    con.close()


@respx.mock
def test_telechargement_refuse(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(EffisError, match="refusé"):
        effis.telecharger(URL, tmp_path / "x.zip")


@respx.mock
def test_telechargement_reessaie_apres_une_erreur_serveur(tmp_path):
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, content=b"abc")]
    )
    assert effis.telecharger(URL, tmp_path / "x.zip", sleep=lambda _: None) == 3
    assert route.call_count == 2
    assert (tmp_path / "x.zip").read_bytes() == b"abc"


def test_a_recharger(settings):
    con = storage.connect(settings.duckdb_path)
    now = datetime(2026, 12, 12)
    assert effis.a_recharger(con)
    effis.charger(con, [("1", now, None, None, "", "", 1.0, "", "{}")], source_url="t", now=now)
    assert not effis.a_recharger(con)  # aucun feu déclaré
    declarer_un_feu(con, now - timedelta(days=1))
    assert not effis.a_recharger(con)
    con.execute("delete from raw.bdiff_incendies")
    declarer_un_feu(con, now + timedelta(days=1))
    assert effis.a_recharger(con)
    con.close()


def test_main_sans_reseau(monkeypatch, tmp_path):
    monkeypatch.setenv("DUCKDB_PATH", str(tmp_path / "x.duckdb"))
    monkeypatch.setattr(
        effis, "run", lambda settings, force=False: (_ for _ in ()).throw(EffisError("boom"))
    )
    assert effis.main([]) == 1
