"""Site australien (lot 2) : pages, suivi Himawari, page de secours, copie de la base."""

import json
import math
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from feux_pipeline import himawari, publish, sauvegarde, storage
from feux_pipeline.config import load_settings
from feux_pipeline.tableau import (
    alertes,
    build,
    commun,
    declares,
    exploration,
    feux,
    graphiques,
    pages,
    saisons,
)
from feux_pipeline.tableau.donnees import PublicationError, ouvrir
from tests.test_tableau import _remplacer, ecrire_publication


@pytest.fixture
def australie(monkeypatch):
    monkeypatch.setenv("FEUX_PAYS", "australie")


def publication(tmp_path, *, himawari_le: datetime | None = None):
    """La publication française des tests, marquée australienne : seule la forme compte ici."""
    pub = ecrire_publication(tmp_path / "pub")
    manifeste = json.loads((pub / "manifest.json").read_text(encoding="utf-8"))
    manifeste["pays"] = "australie"
    (pub / "manifest.json").write_text(json.dumps(manifeste), encoding="utf-8")
    if himawari_le:
        con = duckdb.connect()
        t = f"timestamp '{himawari_le:%Y-%m-%d %H:%M:%S}'"
        for nom, sql in {
            "himawari_etat": f"select {t} as derniere_observation",
            "himawari_signaux": f"""select {t}::date as jour, -20.0 as latitude, 140.0 as longitude,
                4 as observations, {t} as premiere_vue, {t} as derniere_vue,
                'Desert Channels' as nom_departement, 'QLD' as code_region""",
        }.items():
            con.execute(f"copy ({sql}) to '{(pub / nom).as_posix()}.parquet' (format parquet)")
    return pub, datetime.fromisoformat(manifeste["publie_le"]).replace(tzinfo=None)


def test_site_australien(tmp_path, australie):
    pub, publie = publication(tmp_path)
    publication_fraiche = tmp_path / "b"
    publication_fraiche.mkdir()
    pub, _ = publication(publication_fraiche, himawari_le=publie)
    sortie = tmp_path / "site"
    ecrites = build.generer(pub, sortie)
    assert {p.name for p in ecrites} == {
        "index.html", "carte.html", "en-cours.html", "recherche.html", "regions.html",
        "saison.html", "detection.html", "prediction.html", "methode.html", "sante.html"
    }  # fmt: skip
    for page in ecrites:
        html = page.read_text(encoding="utf-8")
        assert "CC BY 4.0" in html and "CC BY 3.0 AU" in html
        assert "en France" not in html and "département" not in html.lower(), page.name
    en_cours = (sortie / "en-cours.html").read_text(encoding="utf-8")
    assert "Desert Channels" in en_cours and "le 000" in en_cours
    assert "indisponible" not in en_cours
    # L'avertissement d'urgence passe avant la carte et les tableaux.
    assert en_cours.index("le 000") < en_cours.index("<figure") < en_cours.index("<table")
    # Ni table brute, ni résumé pour le chat.
    assert not (sortie / "donnees" / "fct_detections.parquet").exists()
    assert not (sortie / "donnees" / "fct_mailles_jours.parquet").exists()
    # Une publication d'avant le lot 5 n'a pas les feux déclarés : la page le dit.
    assert "pas encore chargés" in (sortie / "detection.html").read_text(encoding="utf-8")
    # Seuls les feux déclarés français manquent à la recherche ; ses tuiles sont là.
    assert (sortie / "donnees" / "explorer" / "mailles" / "index.json").exists()
    assert not (sortie / "donnees" / "explorer" / "bdiff").exists()
    recherche = (sortie / "recherche.html").read_text(encoding="utf-8")
    assert "https://services.ga.gov.au" in recherche and "geopf" not in recherche
    assert "commune" not in recherche.split("</form>")[0].split("<h2>")[1].replace("-commune", "")


def test_flux_rss_mene_au_site_australien(tmp_path, australie):
    p = ouvrir(publication(tmp_path)[0])
    try:
        xml = alertes.flux_rss(p, "https://exemple.github.io/feux/", None)
    finally:
        p.fermer()
    adresses = re.findall(r'(?:<link>|href=")(https://exemple[^<"]*)', xml)
    assert len(adresses) >= 2  # la page « En cours » et le flux lui-même
    assert all(a.startswith("https://exemple.github.io/feux/australie/") for a in adresses)


@pytest.mark.parametrize("retard", [None, timedelta(days=3)])
def test_himawari_absent_ou_perime_est_dit(tmp_path, australie, retard):
    pub, publie = publication(tmp_path)
    if retard:
        (tmp_path / "b").mkdir()
        pub, _ = publication(tmp_path / "b", himawari_le=publie - retard)
    p = ouvrir(pub)
    try:
        feu = {"episode_id": "x", "code_region": "QLD"}
        assert feux.suivi_himawari(p, [feu]) == {"derniere": None, "signaux": []}
        assert feu["himawari"] is None  # lu par le gabarit, qui refuse une clé absente
    finally:
        p.fermer()
    build.generer(pub, tmp_path / "site")
    html = (tmp_path / "site" / "en-cours.html").read_text(encoding="utf-8")
    assert "Himawari-9 est indisponible" in html and "Desert Channels" not in html


def test_carte_par_periode_garde_tous_les_km2(tmp_path, australie):
    p = ouvrir(publication(tmp_path)[0])
    try:
        fichiers = exploration.carte_par_periode(p, 0.05)
        for r in p.lignes(
            "select year(m.date_acquisition) as a, count(*) as n from fct_mailles_jours as m "
            "join agg_episodes as e using (episode_id) where e.nb_mailles_jours >= 20 group by all"
        ):
            assert sum(fichiers[str(r["a"])]["p"]) == r["n"]
    finally:
        p.fermer()
    assert sum(fichiers["recent"]["p"]) > 0


def test_tuiles_de_la_recherche(tmp_path, australie):
    """Tuiles de 0,5° : chaque maille-jour y est une fois, dans la tuile que cherche la page."""
    p = ouvrir(publication(tmp_path)[0])
    try:
        tuiles = list(exploration.tuiles_mailles(p))
        assert sum(len(t["j"]) for _, t in tuiles) == p.valeur(
            "select count(*) from fct_mailles_jours"
        )
    finally:
        p.fermer()
    assert len({nom for nom, _ in tuiles}) == len(tuiles)
    for nom, t in tuiles:
        assert {
            f"{math.floor(a / 0.5)}_{math.floor(o / 0.5)}"
            for a, o in zip(t["lat"], t["lon"], strict=True)
        } == {nom}
        assert "ep" not in t and len(t["g"]) == len(t["j"])


def _publier(dossier, **tables):
    con = duckdb.connect()
    for nom, sql in tables.items():
        con.execute(f"copy ({sql}) to '{(dossier / nom).as_posix()}.parquet' (format parquet)")
    con.close()


def test_saisons_des_deux_zones(tmp_path, australie):
    pub, _ = publication(tmp_path)
    # Deux ans collectés, juillet 2019 à juin 2021 : une saison du nord, deux du sud.
    _publier(
        pub,
        agg_feux_mois_region="""
            select 'NSW' as code_region, mois::date as mois, true as est_mois_complet
            from range(date '2019-07-01', date '2021-07-01', interval 1 month) as t(mois)""",
        agg_episodes="""select unnest(['n', 's', 'champ']) as episode_id,
            unnest(['végétation naturelle', 'végétation naturelle', 'agricole']) as type_feu""",
        fct_mailles_jours="""
            select * from (values
                ('n', '7010', date '2020-05-01'), ('n', '7010', date '2020-10-01'),
                ('s', '2020', date '2019-12-31'), ('s', '2020', date '2020-01-01'),
                ('s', '2020', date '2020-06-01'), -- hors saison
                ('champ', '2020', date '2020-02-01'), -- agricole
                ('s', '2020', date '2020-11-01')
            ) as t(episode_id, code_departement, date_acquisition)""",
    )
    p = ouvrir(pub)
    try:
        nord, sud = saisons.saisons_zone(p, "nord"), saisons.saisons_zone(p, "sud")
    finally:
        p.fermer()
    assert nord is not None and sud is not None
    assert (nord["noms"], nord["total"]) == (["2020"], [2])
    assert (sud["noms"], sud["total"]) == (["2019-20", "2020-21"], [2, 1])
    assert (sud["debut"][0], sud["fin"][0]) == (365, 366)  # 31 décembre, puis 1er janvier
    assert graphiques.jour_lisible(366) == "1er janv."
    assert graphiques.graduations_jours(330, 400)[1][-1] == "1er févr."


def test_page_des_feux_declares(tmp_path, australie):
    pub, _ = publication(tmp_path)
    _publier(
        pub,
        fct_feux_declares_au="""
            select 'NSW-' || i as feu_id, 'NSW' as code_region, 'Feu ' || i as nom,
                date '2023-10-01' as date_depart, 2023 as annee, 20.0 + i as surface_ha,
                1 as ordre_classe_surface, i < 20 as est_releve_terrain, 3 as nb_detections,
                i % 2 = 0 as est_vu, 0 as delai_detection_jours, i = 0 as est_vu_hasard
            from range(40) as t(i)""",
    )
    p = ouvrir(pub)
    try:
        contexte = declares.detection_australie(p)
    finally:
        p.fermer()
    assert [contexte["total"][k] for k in ("nb", "taux", "taux_terrain", "taux_hasard")] == [
        40, 50.0, 50.0, 2.5
    ]  # fmt: skip
    build.generer(pub, tmp_path / "site")
    html = (tmp_path / "site" / "detection.html").read_text(encoding="utf-8")
    assert "non comparable à celui de la France" in html and "Feu 39" in html


def test_detections_publiees_sans_leur_detail_ancien(tmp_path, australie):
    base = tmp_path / "au.duckdb"
    con = storage.connect(base)
    con.execute("create schema metier; create schema observabilite; create schema nettoye")
    for schema, table in publish.tables_publiees():
        if schema != "prediction" and table != "fct_detections":
            con.execute(f"create table {schema}.{table} as select 1 as x")
    con.execute("""create table metier.fct_detections as select d::date as date_acquisition,
        'NOAA-20' as plateforme, 'VIIRS' as instrument, true as est_feu_probable,
        null::varchar as motif_exclusion, 'm' as maille_id, d::timestamp as acquis_le_utc
        from range(date '2026-01-01', date '2026-04-11', interval 1 day) as t(d)""")
    con.close()
    publish.export_tables(base, tmp_path / "pub", {})
    assert duckdb.execute(
        "select count(*), count(maille_id), count(acquis_le_utc), max(date_acquisition) "
        f"from read_parquet('{(tmp_path / 'pub').as_posix()}/fct_detections.parquet')"
    ).fetchall() == [(100, 45, 45, date(2026, 4, 10))]


def test_publication_d_un_autre_pays_refusee(tmp_path, monkeypatch):
    pub, _ = publication(tmp_path)
    with pytest.raises(PublicationError, match="pays france"):
        build.generer(pub, tmp_path / "site")
    assert not (tmp_path / "site").exists()


def test_page_de_secours(tmp_path, australie):
    sortie = tmp_path / "site" / "australie"
    args = ["--publication", str(tmp_path / "absente"), "--sortie", str(sortie)]
    assert build.main(args) == 2
    assert build.main([*args, "--secours"]) == 0
    html = (sortie / "index.html").read_text(encoding="utf-8")
    assert "indisponibles" in html and "../index.html" in html


def test_menu_pays(monkeypatch):
    def liens(fichier):
        return [lien["lien"] for lien in pages.liens_pays(fichier)]

    assert liens("carte.html") == ["carte.html", "australie/carte.html"]
    assert liens("regions.html") == ["regions.html", "australie/regions.html"]
    assert liens("saison.html") == ["saison.html", "australie/saison.html"]
    assert liens("prediction.html") == ["prediction.html", "australie/prediction.html"]
    monkeypatch.setenv("FEUX_PAYS", "australie")
    assert liens("carte.html") == ["../carte.html", "../australie/carte.html"]


@pytest.fixture
def base(tmp_path, australie):
    """Un grand feu vu par NOAA-20, et une région NRM carrée autour."""
    settings = replace(load_settings(require_key=False), duckdb_path=tmp_path / "au.duckdb")
    con = storage.connect(settings.duckdb_path)
    try:
        con.execute("install spatial; load spatial")
    except duckdb.Error:
        pytest.skip("extension spatiale absente")
    con.execute(himawari.DDL)
    con.execute("""
        create schema metier; create schema nettoye;
        create table metier.agg_episodes as select 'grand' as episode_id,
            current_date - 1 as date_debut, current_date - 1 as date_fin, 25 as nb_mailles_jours;
        create table metier.fct_mailles_jours as
            select 'grand' as episode_id, -20.0 as latitude, 140.0 as longitude;
        create table nettoye.int_detections_retenues as select -20.0 as latitude,
            140.0 as longitude, (current_date - 1)::timestamp + interval 4 hour as acquis_le_utc,
            current_date - 1 as date_acquisition;
        create table nettoye.stg_ref__departements as select 'Desert Channels' as nom_departement,
            'QLD' as code_region, ST_MakeEnvelope(138, -24, 142, -18) as geometrie;
    """)
    yield settings, con
    con.close()


def observer(con, lat, lon, heures):
    hier = date.today() - timedelta(days=1)
    for h in heures:
        t = datetime(hier.year, hier.month, hier.day, h)
        con.execute(
            "insert into raw.himawari_detections values (?, ?, ?, ?, 50, '80', 'QLD', ?, ?, ?)",
            [f"{lat}{h}", lat, lon, t, t, hier, t],
        )


def test_himawari_suit_les_grands_feux_et_signale_le_reste(base):
    settings, con = base
    observer(con, -20.0, 140.0, [2, 3, 4])  # le grand feu
    observer(con, -22.0, 141.0, [2, 3, 4])  # inconnu de NOAA-20 : à confirmer
    observer(con, -23.0, 139.0, [3])  # observation isolée : jamais montrée
    observer(con, -10.0, 130.0, [2, 3, 4])  # hors de toute région
    con.execute("create table metier.temoin as select * from metier.agg_episodes")
    con.close()
    assert himawari.calculer(settings, grand="e.nb_mailles_jours >= 20") == {
        "feux_suivis": 1,
        "signaux": 1,
    }
    himawari.calculer(settings, grand="e.nb_mailles_jours >= 20")  # relancer ne double rien
    con = storage.connect(settings.duckdb_path)
    try:
        assert con.execute(
            "select round(latitude, 2), nom_departement from himawari.himawari_signaux"
        ).fetchall() == [(-21.99, "Desert Channels")]  # centre de la cellule
        assert con.execute(
            "select episode_id, heures_actives from raw.himawari_suivi"
        ).fetchall() == [("grand", 3)]
        # Aucune table de statistiques n'est touchée.
        assert not con.execute("from metier.temoin except from metier.agg_episodes").fetchall()
    finally:
        con.close()


def test_himawari_absent_de_toutes_les_statistiques():
    """Retirer Himawari ne peut rien changer : aucun modèle dbt ne le lit, et ses tables ne
    sont pas dans la liste contrôlée et comparée d'un jour à l'autre."""
    racine = Path(publish.transform.DEFAULT_PROJECT_DIR)
    for dossier in ("models", "seeds", "macros", "tests"):
        for f in (racine / dossier).rglob("*.*"):
            assert "himawari" not in f.read_text(encoding="utf-8").lower(), f
    assert not set(publish.TABLES_HIMAWARI) & set(publish.tables_publiees())


def test_copie_brute(tmp_path, australie):
    source, cible = tmp_path / "feux.duckdb", tmp_path / "brut.duckdb"
    con = storage.connect(source)
    con.execute("insert into raw.ref_communes_demandees values ('1')")
    con.execute("create schema metier; create table metier.gros as select 1 as a")
    con.close()
    assert sauvegarde.copier_brut(source, cible) > 10
    con = storage.connect(cible)  # reconnue comme la base australienne
    try:
        assert storage.scalaire(con, "select count(*) from raw.ref_communes_demandees") == 1
        with pytest.raises(duckdb.ConstraintException):  # clés primaires conservées
            con.execute("insert into raw.ref_communes_demandees values ('1')")
        assert not con.execute("from duckdb_tables() where schema_name = 'metier'").fetchall()
    finally:
        con.close()


def test_jours_sans_satellite_retires_de_la_periode(tmp_path, australie):
    """Un jour où NOAA-20 n'a rien vu dans tout le pays est une panne, pas un jour sans feu."""
    pub, _ = publication(tmp_path)
    p = ouvrir(pub)
    avant = commun.periode(p)["nb_jours"]
    assert commun.jours_absents(p) == []  # publication d'avant cette table
    p.fermer()
    chemin = (pub / "int_jours_sans_satellite.parquet").as_posix()
    duckdb.sql(f"copy (select date '2023-07-19' as jour) to '{chemin}' (format parquet)")
    p = ouvrir(pub)
    try:
        assert commun.jours_absents(p) == [date(2023, 7, 19)]
        assert commun.periode(p)["nb_jours"] == avant - 1
    finally:
        p.fermer()


def test_localites_homonymes_distinctes(australie):
    def lieu(nom, region, lat):
        return {"nom_commune": nom, "code_region": "VIC", "nom_departement": region,
                "latitude": lat, "longitude": 145.0}  # fmt: skip

    lignes = [lieu("Hill", "Nord (VIC)", -36), lieu("Hill", "Sud (VIC)", -38)]
    assert exploration._precisions([*lignes, lieu("Seul", "Sud (VIC)", -38)]) == [
        "VIC, Nord", "VIC, Sud", "VIC"
    ]  # fmt: skip
    precisions = exploration._precisions([lignes[0], lieu("Hill", "Nord (VIC)", -37)])
    assert precisions[0] == "VIC, Nord, 36,00° S 145,00° E" and len(set(precisions)) == 2


def test_noms_des_feux_selon_la_region_et_les_annees(tmp_path, australie):
    """Le seuil d'un grand feu dépend de la région ; un feu à cheval est nommé deux fois."""
    pub, _ = publication(tmp_path)
    _remplacer(
        pub, "agg_episodes",
        "update t set date_debut = '2019-12-20', date_fin = '2020-01-10', nb_mailles_jours = 50",
    )  # fmt: skip
    p = ouvrir(pub)
    try:
        noms = exploration.grands_episodes(p)
        assert {"2019-tout", "2020-tout"} <= set(noms)
        # 50 km² : un grand feu dans le sud, pas dans les savanes du nord (seuil de 100).
        assert exploration.a_nommer({"mj": 50, "dep": "1040"}, 9)
        assert not exploration.a_nommer({"mj": 50, "dep": "7010"}, 9)
    finally:
        p.fermer()


def test_carte_nomme_selon_le_seuil_de_la_region(tmp_path, australie, monkeypatch):
    """La page passe bien la région à `a_nommer` : sans elle, le nord aurait le seuil du sud."""
    pub, _ = publication(tmp_path)
    _remplacer(pub, "agg_episodes", "update t set nb_mailles_jours = 50")
    vus = []
    monkeypatch.setattr(exploration, "a_nommer", lambda f, i: vus.append((f["dep"], f["mj"])))
    p = ouvrir(pub)
    try:
        feux.carte(p)
        attendus = p.lignes("select code_departement as d from agg_episodes")
    finally:
        p.fermer()
    assert vus and all(mj == 50 for _, mj in vus)
    assert {d for d, _ in vus} <= {a["d"] for a in attendus} - {None}
