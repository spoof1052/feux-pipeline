"""Tableau de bord : génération du site à partir d'une publication fictive."""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

import duckdb
import pytest

from feux_pipeline.tableau import (
    accueil,
    alertes,
    build,
    carto,
    contexte_ia,
    declares,
    exploration,
    feux,
    graphiques,
    pages,
    risque,
    saisons,
)
from feux_pipeline.tableau.donnees import PublicationError, ouvrir


def carre(x: float, y: float, cote: float = 1.0) -> dict:
    return {
        "type": "Polygon",
        "coordinates": [[[x, y], [x + cote, y], [x + cote, y + cote], [x, y + cote], [x, y]]],
    }


def ecrire_publication(dossier: Path, *, annees_completes: tuple[int, ...] = ()) -> Path:
    """Crée une publication minimale : 3 départements, 2 régions, quelques feux."""
    dossier.mkdir(parents=True)
    con = duckdb.connect()

    def table(nom: str, sql: str) -> None:
        chemin = (dossier / f"{nom}.parquet").as_posix()
        con.execute(f"copy ({sql}) to '{chemin}' (format parquet)")

    deps = [
        ("13", "Bouches-du-Rhône", "93", "Provence-Alpes-Côte d'Azur", True, 5087.0, carre(5, 43)),
        ("83", "Var", "93", "Provence-Alpes-Côte d'Azur", True, 5973.0, carre(6, 43)),
        ("29", "Finistère", "53", "Bretagne", True, 6733.0, carre(-4.5, 48)),
    ]
    valeurs = ", ".join(
        f"('{c}', '{n.replace(chr(39), chr(39) * 2)}', '{r}', '{nr.replace(chr(39), chr(39) * 2)}',"
        f" {m}, {s}, '{json.dumps(g)}')"
        for c, n, r, nr, m, s, g in deps
    )
    table(
        "dim_departements",
        "select * from (values " + valeurs + ") as t(code_departement, nom_departement, "
        "code_region, nom_region, est_metropole, superficie_km2, geometrie_geojson)",
    )
    table(
        "dim_regions",
        "select * from (values ('93', 'Provence-Alpes-Côte d''Azur', 2, true, 11060.0, "
        f"'{json.dumps(carre(5, 43, 2))}'), "
        f"('53', 'Bretagne', 1, true, 6733.0, '{json.dumps(carre(-4.5, 48))}')) "
        "as t(code_region, nom_region, nb_departements, est_metropole, superficie_km2, "
        "geometrie_geojson)",
    )
    table(
        "fct_detections",
        """
        select * from (values
            ('a', date '2026-12-01', '13', '93', 'VIIRS', 'NOAA-20', true, null,
             timestamp '2026-12-01 12:50', 43.5, 5.4, 'nominale', 3.2, 0.39, 0.36),
            ('b', date '2026-12-01', '13', '93', 'VIIRS', 'NOAA-21', true, null,
             timestamp '2026-12-01 13:40', 43.5001, 5.4001, 'haute', 2.3, 0.52, 0.49),
            ('c', date '2026-12-03', '83', '93', 'MODIS', 'Terra', true, null,
             timestamp '2026-12-03 10:30', 43.4, 6.2, 'nominale', 12.0, 1.8, 1.31),
            ('d', date '2026-12-04', '29', '53', 'VIIRS', 'NOAA-20', false, 'confiance faible',
             timestamp '2026-12-04 01:10', 48.2, -4.1, 'faible', null, null, null),
            ('e', date '2026-12-04', '13', '93', 'VIIRS', 'NOAA-20', false, 'site industriel',
             timestamp '2026-12-04 01:20', 43.44, 4.88, 'nominale', 40.0, 0.4, 0.4)
        ) as t(detection_id, date_acquisition, code_departement, code_region, instrument,
               plateforme, est_feu_probable, motif_exclusion, acquis_le_utc, latitude,
               longitude, classe_confiance, frp_mw, taille_pixel_scan_km, taille_pixel_trace_km)
        """,
    )
    # colonne ajoutée à part : elle n'est renseignée que pour les sites industriels
    con.execute(
        f"copy (select *, case when detection_id = 'e' then 'Aciérie' end "
        f"as site_industriel_proche, "
        f"cast(floor(latitude / 0.01) as bigint) || '_' || cast(floor(longitude / 0.01) "
        f"as bigint) as maille_id from '{(dossier / 'fct_detections.parquet').as_posix()}') "
        f"to '{(dossier / 'fct_detections2.parquet').as_posix()}' (format parquet)"
    )
    (dossier / "fct_detections2.parquet").replace(dossier / "fct_detections.parquet")
    table(
        "agg_feux_jour_departement",
        """
        select * from (values
            (date '2026-12-01', '13', '93', 2, 2, 1, 5.5, 3.2),
            (date '2026-12-03', '83', '93', 1, 0, 1, 12.0, 12.0)
        ) as t(date_acquisition, code_departement, code_region, nb_detections,
               nb_detections_viirs, nb_mailles_feu, frp_total_mw, frp_max_mw)
        """,
    )
    lignes_saison = [("93", 2026, 1, 40, False)]
    for annee in annees_completes:
        lignes_saison.append(("93", annee, 5, 153, True))
    valeurs_saison = ", ".join(
        f"('{r}-{a}-VIIRS', '{r}', 'VIIRS', {a}, {m}, 1, make_date({a}, 7, 1),"
        f" make_date({a}, 7, 1), 182,"
        f" make_date({a}, 8, 1), 213, make_date({a}, 7, 15), {j}, 153, {str(c).lower()})"
        for r, a, m, j, c in lignes_saison
    )
    table(
        "agg_saison_region_annee",
        "select * from (values " + valeurs_saison + ") as t(region_annee_id, code_region, "
        "instrument, annee, "
        "nb_mailles_feu, nb_jours_avec_feu, premier_jour_feu, date_debut_saison, "
        "jour_debut_saison, date_fin_saison, jour_fin_saison, date_pic, nb_jours_couverts, "
        "nb_jours_saison, est_saison_complete)",
    )
    table(
        "agg_feux_mois_region",
        """
        select * from (values
            ('93-2026-11', '93', 2026, 11, date '2026-11-01', 3, 4, 2, 30, true),
            ('93-2026-12', '93', 2026, 12, date '2026-12-01', 2, 3, 2, 4, false)
        ) as t(region_mois_id, code_region, annee, numero_mois, mois, nb_mailles_jours,
               nb_detections, nb_jours_avec_feu, nb_jours_couverts, est_mois_complet)
        cross join (select 0 as nb_mailles_jours_ecobuage, 0 as nb_mailles_jours_agricole,
            0 as nb_mailles_jours_brulage_isole)
        """,
    )
    table(
        "fct_mailles_jours",
        """
        select * from (values
            ('2026-12-01_4350_540', '2026-12-01_4350_540', '4350_540', date '2026-12-01',
             '13', '93', 43.50005, 5.40005, 2, 5.5),
            ('2026-12-03_4340_620', '2026-12-03_4340_620', '4340_620', date '2026-12-03',
             '83', '93', 43.4, 6.2, 1, 12.0)
        ) as t(maille_jour_id, episode_id, maille_id, date_acquisition, code_departement,
               code_region, latitude, longitude, nb_detections, frp_total_mw)
        """,
    )
    table(
        "agg_episodes",
        """
        select * from (values
            ('2026-12-01_4350_540', date '2026-12-01', date '2026-12-01', 1, 1, 6, 2, 5.5,
             43.50005, 5.40005, '13', 'Bouches-du-Rhône', '93',
             'Bouches-du-Rhône, décembre 2026', 0.1, 0.8, 'agricole', 1),
            ('2026-12-03_4340_620', date '2026-12-03', date '2026-12-03', 1, 1, 1, 1, 12.0,
             43.4, 6.2, '83', 'Var', '93', 'Var, décembre 2026', 0.9, 0.0,
             'végétation naturelle', 2)
        ) as t(episode_id, date_debut, date_fin, nb_jours, nb_mailles, nb_mailles_jours,
               nb_detections, frp_total_mw, latitude, longitude, code_departement,
               nom_departement, code_region, libelle, part_vegetation_naturelle,
               part_agricole, type_feu, rang)
        """,
    )
    table(
        "dim_communes",
        """
        select * from (values
            ('13001', 'Aix-en-Provence', '13', 'Bouches-du-Rhône', 43.53, 5.44,
             '{"type":"Polygon","coordinates":[[[5.4,43.5],[5.5,43.5],[5.5,43.6],[5.4,43.5]]]}'),
            ('83001', 'Saint-Étienne-du-Var', '83', 'Var', 43.41, 6.21,
             '{"type":"Polygon","coordinates":[[[6.2,43.4],[6.3,43.4],[6.3,43.5],[6.2,43.4]]]}'),
            ('83002', 'Le Luc', '83', 'Var', 43.39, 6.31, null)
        ) as t(code_commune, nom_commune, code_departement, nom_departement, latitude,
               longitude, contour_carte)
        """,
    )
    table(
        "fct_meteo_departement_jour",
        """
        select '13-2026-07-01' as departement_jour_id, '13' as code_departement,
            date '2026-07-01' as jour, 7 as mois, 31.0 as temperature_max_c,
            0.0 as precipitation_mm, 12 as jours_sans_pluie, 0 as nb_mailles_jours,
            false as est_depart_grand_feu
        """,
    )
    table(
        "agg_meteo_grands_feux",
        """
        select * from (values
            ('saison-1', true, 1, 'pluie le jour même', 4000, 2, 0.5),
            ('saison-6', true, 6, 'plus de 30 jours', 1000, 10, 10.0),
            ('hors_saison-1', false, 1, 'pluie le jour même', 9000, 1, 0.111)
        ) as t(classe_id, est_saison, ordre_classe, classe_jours_sans_pluie,
               nb_departements_jours, nb_departs_grands_feux, departs_pour_1000_jours)
        """,
    )
    # Observabilité : la veille publiée, avant-hier bloquée, et l'exécution courante, encore
    # « incomplete » au moment où dbt a construit la table.
    table(
        "obs_executions",
        """
        select * from (values
            ('run-08', timestamp '2026-12-08 05:17', timestamp '2026-12-08 05:18', 60.0,
             'bloquee', false, 'build', 'Contrôles dbt en échec', 4, 12, 70, 0, 1,
             timestamp '2026-12-08 02:00', 3.3),
            ('run-09', timestamp '2026-12-09 05:17', timestamp '2026-12-09 05:18', 55.0,
             'publiee', true, null, null, 6, 20, 72, 1, 0, timestamp '2026-12-09 01:00', 4.3),
            ('run-10', timestamp '2026-12-10 05:17', timestamp '2026-12-10 05:17:30', 30.0,
             'incomplete', false, null, null, 4, 7, null, null, null,
             timestamp '2026-12-10 01:30', 3.8)
        ) as t(run_id, debut, fin, duree_s, statut, avec_avertissement, etapes_en_echec,
               erreur, nb_etapes, nouvelles_detections, controles_reussis,
               controles_en_alerte, controles_en_echec, derniere_detection_utc, age_donnees_h)
        """,
    )
    table(
        "obs_capteurs_jour",
        """
        select * from (values
            (date '2026-12-09', 'VIIRS_NOAA20_NRT', 4, 3, true),
            (date '2026-12-10', 'VIIRS_NOAA20_NRT', 5, 5, true),
            (date '2026-12-09', 'MODIS_NRT', 0, 0, true),
            (date '2026-12-10', 'MODIS_NRT', 1, 1, true),
            (date '2026-12-10', 'VIIRS_SNPP_NRT', 0, 0, false)
        ) as t(jour, produit_firms, nb_detections, nb_detections_fiables, est_capteur_actif)
        """,
    )
    # Feux déclarés (BDIFF) : 30 petits feux dont 3 vus, 25 grands feux dont 20 vus, 1 feu
    # d'une commune disparue (non localisé).
    table(
        "fct_incendies_declares",
        """
        select
            '2025-83-' || i as incendie_id, 2025 as annee, i as numero, '83' as code_departement,
            case when i <= 10 then '83001' else '83002' end as code_insee,
            'Commune ' || i as nom_commune, date '2025-07-01' + cast(i as integer) as date_alerte,
            case when i <= 30 then 0.5 else 150.0 end as surface_ha,
            i <> 56 as commune_trouvee,
            true as est_metropole,
            (i <= 3) or (i > 30 and i <= 50) as est_vu,
            case when (i <= 3) or (i > 30 and i <= 50) then 2 else 0 end as nb_detections,
            case when (i <= 3) or (i > 30 and i <= 50) then i % 3 - 1 end
                as delai_detection_jours,
            -- Grands feux : 31 à 49 vus par FIRMS, 50 par EFFIS seulement, 49 et 50 par EFFIS.
            (i <= 3) or (i > 30 and i < 50) as est_vu_firms,
            i in (49, 50) as est_vu_effis,
            true as effis_disponible,
            case when i in (49, 50) then 140.0 end as surface_effis_max_ha
        from range(1, 57) as t(i)
        """,
    )
    table(
        "agg_bdiff_detection",
        """
        select * from (values
            ('2025-1', 2025, 'moins de 1 ha', 1, 30, 3, 1, 3, 30, 15.0, 1.5, 0),
            ('2025-4', 2025, '100 ha et plus', 4, 25, 20, 18, 20, 25, 3750.0, 3000.0, 1)
        ) as t(annee_classe_id, annee, classe_surface, ordre_classe_surface, nb_feux, nb_vus,
               nb_vus_modis, nb_vus_viirs, nb_feux_periode_viirs, surface_ha, surface_vue_ha,
               nb_vus_effis_seul)
        """,
    )
    table(
        "obs_controles",
        """
        select * from (values
            ('test.feux.capteur_muet_alerte', 'capteur_muet_alerte', 'test', 2, 1, 1, 0,
             'pass', timestamp '2026-12-09 05:17', timestamp '2026-12-08 05:17', 0.2),
            ('test.feux.unique_x.h', 'unique_x', 'test', 2, 2, 0, 0, 'pass',
             timestamp '2026-12-09 05:17', null, 0.1)
        ) as t(unique_id, nom, type_noeud, nb_executions, nb_reussites, nb_alertes,
               nb_echecs, dernier_statut, derniere_execution, dernier_probleme_le,
               duree_moyenne_s)
        """,
    )
    con.close()
    manifeste = {
        "publie_le": "2026-12-10T05:17:00+00:00",
        "run_id": "run-10",
        "controles": {"fraicheur": {"pass": 1}, "build": {"pass": 72}},
        "alertes": 0,
        "lignes": {
            "dim_departements": 3,
            "dim_regions": 2,
            "fct_detections": 4,
            "agg_feux_jour_departement": 2,
            "agg_saison_region_annee": 1,
            "agg_feux_mois_region": 2,
            "fct_mailles_jours": 2,
            "agg_episodes": 2,
            "fct_incendies_declares": 56,
            "agg_bdiff_detection": 2,
            "dim_communes": 3,
            "fct_meteo_departement_jour": 1,
            "agg_meteo_grands_feux": 3,
            "obs_executions": 3,
            "obs_capteurs_jour": 5,
            "obs_controles": 2,
        },
    }
    (dossier / "manifest.json").write_text(json.dumps(manifeste), encoding="utf-8")
    return dossier


@pytest.fixture
def publication(tmp_path: Path) -> Path:
    return ecrire_publication(tmp_path / "publication")


# --- formatage --------------------------------------------------------------------------


def test_nombre_typographie_francaise():
    assert build.nombre(1234567) == "1\u202f234\u202f567"
    assert build.nombre(1234.5, 1) == "1\u202f234,5"
    assert build.nombre(None) == "\N{EN DASH}"


def test_date_fr():
    assert build.date_fr(date(2026, 12, 1)) == "1er décembre 2026"
    assert build.date_fr("2026-07-14T05:17:00+00:00") == "14 juillet 2026"


# --- carto ------------------------------------------------------------------------------


def test_douglas_peucker_supprime_les_points_alignes():
    ligne = [[0, 0], [1, 0.0001], [2, 0], [3, 0]]
    assert carto.douglas_peucker(ligne, 0.01) == [[0, 0], [3, 0]]


def test_douglas_peucker_garde_les_angles():
    ligne = [[0, 0], [1, 1], [2, 0]]
    assert carto.douglas_peucker(ligne, 0.01) == ligne


def test_simplification_garde_un_anneau_ferme():
    # un carré dont chaque côté a 50 points intermédiaires alignés
    cote = [[i / 50, 0] for i in range(50)] + [[1, i / 50] for i in range(50)]
    cote += [[1 - i / 50, 1] for i in range(50)] + [[0, 1 - i / 50] for i in range(50)]
    geom = {"type": "Polygon", "coordinates": [[*cote, [0, 0]]]}
    simple = carto.simplifier_geometrie(geom)
    anneau = simple["coordinates"][0]
    assert anneau[0] == anneau[-1]
    assert len(anneau) == 5


def test_simplification_supprime_les_ilots_mais_jamais_tout():
    ilot = [[[0, 0], [0.001, 0], [0.001, 0.001], [0, 0]]]
    gros = carre(1, 1)["coordinates"]
    multi = {"type": "MultiPolygon", "coordinates": [gros, ilot]}
    assert carto.simplifier_geometrie(multi)["type"] == "Polygon"
    seul = carto.simplifier_geometrie({"type": "Polygon", "coordinates": ilot})
    assert len(seul["coordinates"][0]) == 4  # gardé tel quel plutôt que perdu


def test_simplification_refuse_les_autres_geometries():
    with pytest.raises(ValueError):
        carto.simplifier_geometrie({"type": "Point", "coordinates": [0, 0]})


# --- données ----------------------------------------------------------------------------


def test_publication_absente(tmp_path: Path):
    with pytest.raises(PublicationError, match="manifeste"):
        ouvrir(tmp_path)


def test_publication_incomplete(publication: Path):
    (publication / "dim_regions.parquet").unlink()
    with pytest.raises(PublicationError, match="dim_regions"):
        ouvrir(publication)


# --- pages ------------------------------------------------------------------------------


def test_vue_ensemble(publication: Path):
    pub = ouvrir(publication)
    ctx = accueil.vue_ensemble(pub)
    pub.fermer()
    assert ctx["periode"]["nb_feux_probables"] == 3
    assert ctx["periode"]["nb_jours"] == 4
    assert ctx["nb_departements_touches"] == 2
    assert ctx["nb_mailles_jours"] == 2


def _remplacer(publication: Path, table: str, sql: str) -> None:
    """Réécrit une table de la publication (cas particuliers d'un test)."""
    chemin = (publication / f"{table}.parquet").as_posix()
    con = duckdb.connect()
    con.execute(f"create table t as select * from read_parquet('{chemin}')")
    con.execute(sql)
    con.execute(f"copy t to '{chemin}' (format parquet)")
    con.close()


def test_departements_touches_sur_la_metropole_seulement(publication: Path):
    # Le référentiel contient aussi l'outre-mer, hors de la zone interrogée : il ne doit pas
    # grossir le dénominateur (« 18 départements touchés sur 101 » au lieu de 96).
    _remplacer(
        publication,
        "dim_departements",
        "insert into t values ('974', 'La Réunion', '04', 'La Réunion', false, null, null)",
    )
    pub = ouvrir(publication)
    ctx = accueil.vue_ensemble(pub)
    pub.fermer()
    assert ctx["nb_departements"] == 3


def test_carte_annonce_les_jours_reellement_montres(publication: Path):
    pub = ouvrir(publication)
    ctx = feux.carte(pub)
    pub.fermer()
    assert ctx["jours_carte"] == 4  # 4 jours de données, pas « 30 derniers jours »


def test_totaux_nationaux_en_mailles_distinctes(publication: Path):
    # Une maille à cheval sur le Var et le Finistère (deux régions) : elle compte dans chacun,
    # mais une seule fois dans les totaux nationaux.
    _remplacer(
        publication,
        "agg_feux_jour_departement",
        "insert into t values (date '2026-12-03', '29', '53', 1, 0, 1, 1.0, 1.0)",
    )
    _remplacer(
        publication,
        "agg_feux_mois_region",
        "insert into t values "
        "('53-2026-12', '53', 2026, 12, date '2026-12-01', 1, 1, 1, 4, false, 0, 0, 0)",
    )
    pub = ouvrir(publication)
    vue = accueil.vue_ensemble(pub)
    regions = accueil.regions(pub)
    traces = _traces(saisons.saison(pub)["chaleur"])
    contexte = contexte_ia.resume(pub)
    pub.fermer()
    assert vue["nb_mailles_jours"] == 2
    assert "Total France métropolitaine : 2 mailles-jours" in contexte
    # Sans brûlages (l'épisode du 1er décembre est agricole), puis tous les feux.
    assert [t["z"][0][11] for t in traces if t["y"] == ["France entière"]] == [1, 2]
    # Régions et départements : inchangés, leur somme fait 3.
    assert [r["mailles"] for r in regions["regions"]] == [2, 1]
    assert [d["mailles"] for d in regions["top_departements"]] == [1, 1, 1]
    assert [ligne[11] for ligne in traces[3]["z"]] == [2, 1]


def _traces(fragment: str) -> list[dict]:
    apres = fragment.split("Plotly.newPlot(", 1)[1]
    traces, _ = json.JSONDecoder().raw_decode(apres[apres.index("[") :])
    return traces


def test_chaleur_mois_sans_collecte_reste_vide(publication: Path):
    # Feux en septembre, rien en octobre : octobre n'a pas été collecté, sa case est vide
    # (None), alors qu'un mois collecté sans feu vaut 0.
    _remplacer(
        publication,
        "agg_feux_mois_region",
        "insert into t values "
        "('93-2026-09', '93', 2026, 9, date '2026-09-01', 1, 1, 1, 30, true, 0, 0, 0)",
    )
    _remplacer(
        publication,
        "fct_mailles_jours",
        "insert into t values ('2026-09-05_4340_620', '2026-09-05_4340_620', '4340_620', "
        "date '2026-09-05', '83', '93', 43.4, 6.2, 1, 12.0)",
    )
    pub = ouvrir(publication)
    ctx = saisons.saison(pub)
    pub.fermer()
    traces = _traces(ctx["chaleur"])
    assert [t["meta"] for t in traces] == [["2026", "defaut"]] * 2 + [["2026", "tous"]] * 2
    assert traces[0]["y"] == ["France entière"]
    assert traces[0]["z"][0][8] == 1
    ligne = traces[1]["z"][0]
    assert ligne[8] is not None and ligne[9] is None  # septembre collecté, octobre non
    assert ligne[:8] == [None] * 8
    assert traces[1]["customdata"][0][11] == "<br>collecté 4 jours sur 31"
    assert ctx["annees_chaleur"] == [{"valeur": "2026", "libelle": "2026"}]


def test_chaleur_sans_ecobuages_ni_agricoles_par_defaut(publication: Path):
    # Novembre : 3 mailles-jours dont 1 d'écobuage et 1 agricole. La figure affichée n'en
    # garde qu'une ; la seconde trace, masquée, porte tous les feux.
    _remplacer(
        publication,
        "agg_feux_mois_region",
        "update t set nb_mailles_jours_ecobuage = 1, nb_mailles_jours_agricole = 1 "
        "where numero_mois = 11",
    )
    pub = ouvrir(publication)
    ctx = saisons.saison(pub)
    pub.fermer()
    traces = _traces(ctx["chaleur"])
    assert [t["visible"] for t in traces] == [True, True, False, False]
    assert [t["meta"][1] for t in traces] == ["defaut", "defaut", "tous", "tous"]
    assert traces[1]["z"][0][10:] == [1, 2] and traces[3]["z"][0][10:] == [3, 2]


def test_regions_volume_et_densite(publication: Path):
    pub = ouvrir(publication)
    ctx = accueil.regions(pub)
    pub.fermer()
    noms = [r["nom_region"] for r in ctx["regions"]]
    assert noms == ["Provence-Alpes-Côte d'Azur", "Bretagne"]
    assert ctx["regions"][1]["mailles"] == 0  # une région sans feu reste listée
    assert ctx["regions"][0]["densite"] == round(2 * 10000 / 11060.0, 2)
    assert [d["code_departement"] for d in ctx["top_departements"]] == ["13", "83"]


def test_secheresse_et_grands_feux(publication: Path):
    ctx = saisons.saison(ouvrir(publication))
    sec = ctx["secheresse"]
    assert sec["rapport"] == 20
    assert sec["classe_seche"] == "plus de 30 jours"
    assert (sec["nb_departements_jours"], sec["nb_departs"]) == (14000, 13)
    assert sec["barres"]


def test_secheresse_sans_meteo(publication: Path):
    _remplacer(publication, "agg_meteo_grands_feux", "delete from t")
    assert saisons.saison(ouvrir(publication))["secheresse"] is None


def test_saison_sans_historique_ne_trace_rien(publication: Path):
    pub = ouvrir(publication)
    ctx = saisons.saison(pub)
    pub.fermer()
    assert ctx["debut"] is None
    assert ctx["saisons_completes"] == []
    # carte de chaleur : une seule année, pas d'année type ; décembre collecté en partie
    traces = _traces(ctx["chaleur"])
    # France entière, puis les régions ; sans les brûlages, puis (masquées) avec
    assert len(traces) == 4
    assert traces[1]["customdata"][0][10:] == ["", "<br>collecté 4 jours sur 31"]


def test_saison_avec_historique_trace_les_bandes(tmp_path: Path):
    dossier = ecrire_publication(tmp_path / "p", annees_completes=(2023, 2025))
    # 10 mailles par été : 1 le premier jour, 8 le deuxième, 1 le dernier. 2024 : MODIS,
    # saison non complète, ignorée ; mars 2023 : hors saison estivale, ignoré.
    feux = [
        ("2023-06-10", 1, "VIIRS"),
        ("2023-07-20", 8, "VIIRS"),
        ("2023-09-30", 1, "VIIRS"),
        ("2025-06-02", 1, "VIIRS"),
        ("2025-07-01", 8, "VIIRS"),
        ("2025-10-31", 1, "VIIRS"),
        ("2024-07-01", 5, "MODIS"),
        ("2023-03-01", 50, "VIIRS"),
        ("2025-08-15", 50, "VIIRS"),  # brûlage agricole (épisode ci-dessous) : ignoré
    ]
    lignes = ", ".join(
        f"('{j}-{i}-{k}', date '{j}', '93', '{i}', true, '{j}_{k}')"
        for j, n, i in feux
        for k in range(n)
    )
    _remplacer(
        dossier,
        "fct_detections",
        "insert into t by name select * from (values " + lignes + ") as v(detection_id, "
        "date_acquisition, code_region, instrument, est_feu_probable, maille_id)",
    )
    _remplacer(
        dossier,
        "fct_mailles_jours",
        "insert into t by name select 'agri' as episode_id, date '2025-08-15' as "
        "date_acquisition, '2025-08-15_' || k as maille_id from range(50) as r(k)",
    )
    _remplacer(
        dossier,
        "agg_episodes",
        "insert into t by name select 'agri' as episode_id, 'agricole' as type_feu",
    )
    pub = ouvrir(dossier)
    ctx = saisons.saison(pub)
    bandes = saisons.saisons_france(pub, {("VIIRS", 2023), ("VIIRS", 2025)})
    pub.fermer()
    assert bandes == {
        "instrument": "VIIRS",
        "annees": [2023, 2025],
        "debut": [161, 153],
        "milieu": [201, 182],
        "fin": [201, 182],
        "total": [10, 10],
    }
    assert ctx["debut"]["instrument"] == "VIIRS"
    assert ctx["debut"]["resume"] == (
        "En France métropolitaine, la saison démarrait d'habitude vers le 10 juin en "
        "2023, vers le 2 juin en 2025 : 8 jours plus tôt. Saisons les plus intenses, à "
        "égalité : 2023 et 2025."
    )
    barres, points = _traces(ctx["debut"]["html"])
    assert barres["base"] == [161, 153] and barres["x"] == [40, 29]
    assert barres["marker"]["color"] == [10, 10] and barres["text"] == ["10", "10"]
    assert points["customdata"] == [
        "4 jours plus tard que d'habitude",
        "4 jours plus tôt que d'habitude",
    ]


def test_saison_sans_saison_complete_ne_trace_pas_de_bandes(publication: Path):
    pub = ouvrir(publication)
    assert saisons.saisons_france(pub, set()) is None
    pub.fermer()


def test_resume_bandes_saison_la_plus_intense():
    bandes = {"annees": [2003, 2004, 2026], "debut": [190, 190, 190], "total": [1208, 284, 1199]}
    assert saisons.resume_bandes(bandes).endswith(" à égalité : 2003 et 2026.")
    bandes["total"] = [1208, 284, 1000]
    assert saisons.resume_bandes(bandes).endswith(" Saison la plus intense : 2003.")


def test_resume_bandes_meme_date():
    bandes = {"annees": [2001, 2002, 2003, 2004], "debut": [190, 192, 191, 191]}
    assert saisons.resume_bandes(bandes) == (
        "En France métropolitaine, la saison démarrait d'habitude vers le 10 juil. en "
        "2001-2002, vers le 10 juil. en 2003-2004."
    )


def test_ecart_lisible():
    assert graphiques.ecart_lisible(-6.4) == "6 jours plus tôt"
    assert graphiques.ecart_lisible(1) == "1 jour plus tard"
    assert graphiques.ecart_lisible(0.3) == "à la même date"


def test_graduations_en_dates_lisibles():
    positions, textes = graphiques.graduations_jours(150, 250)
    assert textes[0] == "1er juin" and positions[0] == 152
    # plage courte : le 15 du mois aussi
    _, textes = graphiques.graduations_jours(170, 200)
    assert "15 juil." in textes


def test_profil_saisonnier_moyenne_sur_les_mois_complets():
    d = date
    par_mois = [
        {
            "mois": d(2024, 8, 1),
            "nom_region": "Corse",
            "nb_mailles_jours": 10,
            "nb_mailles_jours_vegetation": 10,
            "est_mois_complet": True,
        },
        {
            "mois": d(2025, 8, 1),
            "nom_region": "Corse",
            "nb_mailles_jours": 30,
            "nb_mailles_jours_vegetation": 30,
            "est_mois_complet": True,
        },
        # incomplet : ignoré dans la moyenne
        {
            "mois": d(2026, 8, 1),
            "nom_region": "Corse",
            "nb_mailles_jours": 99,
            "nb_mailles_jours_vegetation": 99,
            "est_mois_complet": False,
        },
        {
            "mois": d(2025, 3, 1),
            "nom_region": "Bretagne",
            "nb_mailles_jours": 4,
            "nb_mailles_jours_vegetation": 4,
            "est_mois_complet": True,
        },
    ]
    couverts = {r["mois"]: 31 for r in par_mois}
    vues = saisons._vues_chaleur(par_mois, ["Corse", "Bretagne"], couverts)
    assert [v["nom"] for v in vues] == ["moyenne", "2026", "2025", "2024"]
    moyenne = vues[0]
    assert moyenne["titre"] == "Année type (2024-2025)"
    assert moyenne["z"][0][7] == 20.0  # Corse, août : (10 + 30) / 2, 2026 incomplet ignoré
    assert moyenne["z"][0][0] is None  # janvier jamais collecté en entier
    assert moyenne["notes"][0][7] == "<br>moyenne sur 2 ans"
    # 2025 : août et mars collectés, le reste non
    assert vues[2]["z"][0][7] == 30 and vues[2]["z"][1][2] == 4 and vues[2]["z"][0][0] is None
    # une seule année par mois : pas d'année type
    seules = par_mois[:1] + par_mois[3:]
    vues = saisons._vues_chaleur(seules, ["Corse"], couverts)
    assert "moyenne" not in [v["nom"] for v in vues]


def test_accueil_une_ligne_par_instrument(publication: Path):
    pub = ouvrir(publication)
    ctx = accueil.vue_ensemble(pub)
    pub.fermer()
    # décembre 2026 : VIIRS voit 1 maille-jour (a et b, même maille, même jour), MODIS 1
    assert ctx["annees_serie"] == [{"annee": 2026, "MODIS": 1, "VIIRS": 1}]
    assert "serie-annuelle" in ctx["serie"]


def test_accueil_chiffres_parlants(publication: Path):
    pub = ouvrir(publication)
    ctx = accueil.vue_ensemble(pub)
    pub.fermer()
    # départements touchés sur la fenêtre récente, pas sur tout l'historique
    assert ctx["nb_departements_recents"] == 2
    assert ctx["jours_recents"] == 4
    # le département en tête et sa part hors saison estivale (feux de décembre : 100 %)
    assert ctx["premier_departement"]["part_hors_ete"] == 100
    # la réponse BDIFF est donnée sur l'accueil
    assert ctx["bdiff"]["taux"] == round(100 * 23 / 55, 1)


def test_bornes_classes_par_quantiles():
    # un département très au-dessus des autres ne fait pas une classe à lui seul
    valeurs = [0, 12, 230, 320, 540, 950, 1900, 13711, 400, 700]
    bornes = graphiques.bornes_classes(valeurs)
    assert bornes == sorted(bornes) and len(bornes) == 4
    assert bornes[-1] < 13711
    assert graphiques.bornes_classes([0, 0]) == []
    assert graphiques._arrondi_lisible(1234) == 1200


def test_detection_des_feux_declares(publication: Path):
    ctx = declares.detection(ouvrir(publication))
    assert ctx["total"]["nb_feux"] == 56 and ctx["total"]["nb_localises"] == 55
    assert ctx["taux_global"] == round(100 * 23 / 55, 1)
    assert [(c["classe_surface"], c["taux"]) for c in ctx["classes"]] == [
        ("moins de 1 ha", 10.0),
        ("100 ha et plus", 80.0),
    ]
    assert ctx["annees"][0]["taux_grands"] == 80.0
    assert ctx["grands_feux"][0]["surface_ha"] == 150.0
    attendu = {(True, False): "FIRMS", (True, True): "FIRMS et EFFIS", (False, True): "EFFIS"}
    for f in ctx["grands_feux"]:
        assert f["vu_par"] == attendu.get((f["est_vu_firms"], f["est_vu_effis"]), "")
    # Apport d'EFFIS sur les 25 feux de 100 ha et plus (un sans commune localisée) : 19 vus par
    # FIRMS, 1 de plus par EFFIS.
    assert ctx["effis"] == {
        "nb_feux": 25,
        "nb_vus_firms": 19,
        "nb_vus_effis": 2,
        "nb_vus": 20,
        "taux_firms": 76.0,
        "taux_effis": 8.0,
        "taux": 80.0,
        "seuil_ha": 100,
    }
    assert ctx["total"]["nb_vus_effis_seul"] == 1
    assert ctx["barres_classes"]
    assert ctx["courbe_annees"]


def test_plus_grands_feux_sans_outre_mer(publication: Path):
    # Un grand feu de La Réunion, hors de la zone interrogée, serait affiché « non vu ».
    _remplacer(
        publication,
        "fct_incendies_declares",
        "insert into t select * replace ('2025-974-1' as incendie_id, '974' as code_departement,"
        " 999.0 as surface_ha, false as est_metropole, false as est_vu)"
        " from t where numero = 40",
    )
    ctx = declares.detection(ouvrir(publication))
    assert ctx["grands_feux"][0]["surface_ha"] == 150.0
    assert all(f["code_departement"] != "974" for f in ctx["grands_feux"])


def test_detection_sans_bdiff(publication: Path):
    _remplacer(publication, "fct_incendies_declares", "delete from t")
    ctx = declares.detection(ouvrir(publication))
    assert ctx["classes"] == [] and not ctx["total"]["nb_localises"]


def test_carte_des_points(publication: Path):
    pub = ouvrir(publication)
    ctx = feux.carte(pub)
    pub.fermer()
    assert ctx["nb_points"] == 5
    assert ctx["nb_probables"] == 3
    # La carte est dessinée dans le navigateur (carte.js) : la page n'en porte que les données.
    assert ctx["carte"] is True
    # Ensembles : le plus grand prend la première couleur et son nom est écrit sur la carte.
    assert [e["nom_court"] for e in ctx["episodes"]] == ["Bouches-du-Rhône, 1 déc.", "Var, 3 déc."]
    assert ctx["episodes"][0]["couleur"] == graphiques.COULEURS_EPISODES[0]
    assert [e["nom"] for e in ctx["etiquettes"]] == ["Bouches-du-Rhône, 1 déc.", "Var, 3 déc."]
    assert ctx["nb_episodes"] == 2
    assert ctx["filtres_carte"]["departements"]["83"] == "Var"


def test_nom_court_episode():
    e = {"nom_departement": "Lozère", "date_debut": date(2026, 12, 7)}
    assert feux.nom_court_episode({**e, "date_fin": date(2026, 12, 8)}) == (
        "Lozère, 7\N{EN DASH}8 déc."
    )
    assert feux.nom_court_episode({**e, "date_fin": date(2027, 1, 2)}) == (
        "Lozère, 7 déc. \N{EN DASH} 2 janv."
    )


def _episode(rang, nom, debut, fin, mj, lat, lon):
    return dict(rang=rang, nom=nom, debut=debut, fin=fin, mj=mj, n=mj * 3, lat=lat, lon=lon)


def test_regrouper_les_feux_qui_vont_ensemble():
    j = date(2026, 7, 1)
    episodes = [
        _episode(1, "Gironde", j, j + timedelta(5), 50, 44.5, -0.8),
        # À 11 km et 3 jours après la fin du premier : même ensemble.
        _episode(4, "Landes", j + timedelta(8), j + timedelta(9), 8, 44.4, -0.8),
        # Et de proche en proche : à 11 km du deuxième, 22 km du premier.
        _episode(6, "Landes", j + timedelta(10), j + timedelta(10), 6, 44.3, -0.8),
        # Même endroit, mais 3 semaines plus tard : un autre ensemble.
        _episode(2, "Gironde", j + timedelta(30), j + timedelta(31), 20, 44.5, -0.8),
        # Même date, mais à 45 km : un autre ensemble.
        _episode(3, "Gironde", j, j + timedelta(1), 10, 44.9, -0.8),
        # Loin de tous : la première couleur reste libre.
        _episode(5, "Var", j, j, 7, 43.4, 6.3),
    ]
    groupes = exploration.regrouper(episodes)
    assert [g["rangs"] for g in groupes] == [[1, 4, 6], [2], [3], [5]]
    premier = groupes[0]
    assert premier["nom"] == "Gironde et Landes"
    assert (premier["debut"], premier["fin"], premier["mj"], premier["nb"]) == (
        j,
        j + timedelta(10),
        64,
        3,
    )
    assert (premier["lat"], premier["lon"]) == (44.5, -0.8)  # son plus grand feu
    # Couleurs : 4 ensembles, 4 teintes, le plus grand prend la première.
    assert [g["couleur"] for g in groupes] == list(graphiques.COULEURS_EPISODES)
    # Au-delà de 4, un ensemble loin de tous reprend une teinte déjà prise.
    loin = _episode(7, "Nord", j, j, 5, 50.6, 3.0)
    assert exploration.regrouper([*episodes, loin])[-1]["couleur"] in graphiques.COULEURS_EPISODES
    # Trois voisins proches (à 22 km ou moins) ont trois teintes différentes.
    voisins = exploration.regrouper(
        [
            _episode(
                r,
                "Gironde",
                j + timedelta(20 * r),
                j + timedelta(20 * r),
                9 - r,
                44.5 + r / 10,
                -0.8,
            )
            for r in (1, 2, 3)
        ]
    )
    assert len({g["couleur"] for g in voisins}) == 3


def test_a_nommer_grands_feux_et_quatre_plus_grands():
    petit = {"mj": exploration.SEUIL_GRAND_FEU - 1}
    assert exploration.a_nommer(petit, 4)
    assert not exploration.a_nommer(petit, 5)
    assert exploration.a_nommer({"mj": exploration.SEUIL_GRAND_FEU}, 50)


def test_sante_du_pipeline(publication: Path):
    pub = ouvrir(publication)
    ctx = pages.sante(pub)
    pub.fermer()
    # L'exécution qui a produit la publication est reconnue grâce au manifeste.
    assert [(e["run_id"], e["statut"]) for e in ctx["executions"]] == [
        ("run-10", "publiee"),
        ("run-09", "publiee"),
        ("run-08", "bloquee"),
    ]
    assert ctx["courante"]["run_id"] == "run-10"
    assert ctx["nb_publiees"] == 2
    assert ctx["controles_reussis"] == 72
    # Seuls les contrôles qui ont déjà alerté ou échoué sont listés.
    assert [c["nom"] for c in ctx["controles_a_surveiller"]] == ["capteur_muet_alerte"]
    # Un capteur retiré n'apparaît pas sur le graphique.
    assert "VIIRS_NOAA20_NRT" in ctx["capteurs"] and "MODIS_NRT" in ctx["capteurs"]
    assert "VIIRS_SNPP_NRT" not in ctx["capteurs"]


def test_donnees_des_filtres_grands_feux_et_tous(publication: Path):
    pub = ouvrir(publication)
    f = exploration.donnees_filtres(pub)
    pub.fermer()
    assert f["seuil"] == exploration.SEUIL_GRAND_FEU
    # le JavaScript des filtres recolore la carte avec les classes du thème, pas les siennes
    assert f["couleurs"] == list(graphiques.COULEURS_CARTE)
    lignes = dict(zip(f["dep"], zip(f["m"], f["g"], f["ete"], strict=True), strict=True))
    # l'épisode des Bouches-du-Rhône compte 6 mailles-jours : un grand feu ; celui du Var, 1
    assert lignes == {"13": (1, 1, 0), "83": (1, 0, 0)}
    assert f["annees"] == [2026]
    assert f["departements"]["83"]["region"] == "Provence-Alpes-Côte d'Azur"


def test_fichiers_de_l_exploration(publication: Path, tmp_path: Path):
    pub = ouvrir(publication)
    tailles = exploration.ecrire(pub, tmp_path / "explorer")
    pub.fermer()
    dossier = tmp_path / "explorer"
    # une tuile de 1° par case contenant des mailles en feu
    assert json.loads((dossier / "mailles" / "index.json").read_text(encoding="utf-8")) == [
        "43_5",
        "43_6",
    ]
    tuile = json.loads((dossier / "mailles" / "43_5.json").read_text(encoding="utf-8"))
    assert tuile["e"] == [6] and tuile["j"] == [(date(2026, 12, 1) - date(2000, 1, 1)).days]
    # rang de l'épisode (pour le nommer) et brûlage agricole (pour le filtre)
    assert tuile["ep"] == [1] and tuile["a"] == [1]
    assert json.loads((dossier / "mailles" / "43_6.json").read_text(encoding="utf-8"))["a"] == [0]
    communes = json.loads((dossier / "communes.json").read_text(encoding="utf-8"))
    assert communes["nom"][0] == "Aix-en-Provence" and len(communes["code"]) == 3
    bdiff_var = json.loads((dossier / "bdiff" / "83.json").read_text(encoding="utf-8"))
    assert len(bdiff_var["commune"]) == 56 and set(bdiff_var["commune"]) == {"83001", "83002"}
    episodes = json.loads((dossier / "episodes.json").read_text(encoding="utf-8"))
    assert [e["nom"] for e in episodes["2026-tout"]] == ["Bouches-du-Rhône", "Var"]
    assert episodes["2026-hors_ete"] == episodes["2026-tout"] and "2026-ete" not in episodes
    # Contours de la carte des feux : régions, départements (avec leur région), communes
    # par département (celles sans contour sont omises).
    regions = json.loads((dossier / "fonds" / "regions.json").read_text(encoding="utf-8"))
    assert [f["id"] for f in regions["features"]] == ["53", "93"]
    deps = json.loads((dossier / "fonds" / "departements.json").read_text(encoding="utf-8"))
    assert {f["id"]: f["properties"]["region"] for f in deps["features"]} == {
        "13": "93",
        "29": "53",
        "83": "93",
    }
    var = json.loads((dossier / "fonds" / "communes" / "83.json").read_text(encoding="utf-8"))
    assert [(f["id"], f["properties"]["nom"]) for f in var["features"]] == [
        ("83001", "Saint-Étienne-du-Var")
    ]
    assert var["features"][0]["geometry"]["type"] == "Polygon"
    assert all(t > 0 for t in tailles.values())


def test_coordonnee_reste_dans_sa_maille():
    # un arrondi simple ferait passer 43,0799 dans la maille 4308
    assert exploration.dans_la_maille(43.0799) == 43.079
    assert exploration.dans_la_maille(43.50005) == 43.501
    assert exploration.dans_la_maille(43.4567) == 43.457
    assert exploration.dans_la_maille(-1.0355) == -1.036  # longitude négative : maille -104
    for v in (43.0799, 43.50005, -1.0355, -0.0001, 5.999999):
        assert math.floor(exploration.dans_la_maille(v) * 100 + 1e-6) == math.floor(v * 100)


def test_nom_de_tuile():
    assert exploration.nom_tuile(44.5, -0.9) == "44_-1"
    assert exploration.nom_tuile(43.0, 5.99) == "43_5"


def test_page_de_recherche(publication: Path):
    pub = ouvrir(publication)
    ctx = pages.recherche(pub)
    pub.fermer()
    assert ctx["nb_communes"] == 3
    assert ctx["parametres"]["seuil"] == exploration.SEUIL_GRAND_FEU
    assert "carte-recherche" in ctx["carte"] and "recherche-annees" in ctx["barres"]


def test_page_de_recherche_sans_index(publication: Path, tmp_path: Path):
    _remplacer(publication, "dim_communes", "delete from t")
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    html = (sortie / "recherche.html").read_text(encoding="utf-8")
    assert "Pas encore disponible" in html and "recherche.js" not in html


# --- site complet -----------------------------------------------------------------------


def test_generer_le_site(publication: Path, tmp_path: Path):
    sortie = tmp_path / "site"
    ecrites = build.generer(publication, sortie)
    assert [p.name for p in ecrites] == [p.fichier for p in pages.PAGES]
    for nom in (
        "index.html",
        "carte.html",
        "regions.html",
        "saison.html",
        "sante.html",
        "methode.html",
        "recherche.html",
        "en-cours.html",
        "alertes.xml",
        "filtres.js",
        "carte.js",
        "recherche.js",
        "donnees/explorer/communes.json",
        "donnees/explorer/mailles/index.json",
        "donnees/explorer/episodes.json",
        "style.css",
        "plotly.min.js",
        "world_110m.json",
        "donnees/manifest.json",
        "donnees/fct_detections.parquet",
    ):
        assert (sortie / nom).exists(), nom
    index = (sortie / "index.html").read_text(encoding="utf-8")
    assert "1er décembre 2026" in index
    assert 'aria-current="page"' in index
    assert "Plotly.newPlot" in index
    # aucune ressource chargée depuis un autre site
    for page in pages.PAGES:
        html = (sortie / page.fichier).read_text(encoding="utf-8")
        assert 'src="http' not in html and "cdn." not in html, page.fichier
        # seule ressource externe : les tuiles de l'IGN, sur la carte des feux
        hotes = set(re.findall(r"https://([a-z0-9.-]+)/[^\"' ]*(?:tiles|wmts)", html))
        assert hotes <= {"data.geopf.fr"}, page.fichier


def test_chaque_page_a_une_csp_qui_couvre_ses_scripts(publication: Path, tmp_path: Path):
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    for page in pages.PAGES:
        html = (sortie / page.fichier).read_text(encoding="utf-8")
        [csp] = re.findall(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
        directives = dict(d.strip().split(" ", 1) for d in csp.split(";"))
        assert directives["default-src"] == "'none'"
        script_src = directives["script-src"]
        assert "unsafe-inline" not in script_src and "unsafe-eval" not in script_src
        scripts = build.SCRIPT_EN_LIGNE.findall(html)
        assert scripts, page.fichier  # au moins le script de redimensionnement
        for empreinte in build.empreintes_scripts(html):
            assert empreinte in script_src, page.fichier
        assert "<!-- csp -->" not in html


def test_un_script_injecte_n_est_pas_couvert_par_la_csp():
    page = "<head><!-- csp --></head><script>ok()</script>"
    politique = build.politique_csp(build.securiser(page))
    injecte = build.empreintes_scripts("<script>alert(1)</script>")[0]
    assert build.empreintes_scripts(page)[0] in politique
    assert injecte not in politique


def test_securiser_exige_un_seul_repere():
    with pytest.raises(ValueError, match="repère CSP"):
        build.securiser("<head></head>")


def test_generer_remplace_le_site_precedent(publication: Path, tmp_path: Path):
    sortie = tmp_path / "site"
    sortie.mkdir()
    (sortie / "ancien.html").write_text("x", encoding="utf-8")
    build.generer(publication, sortie)
    assert not (sortie / "ancien.html").exists()
    assert not (tmp_path / "site.tmp").exists()


def test_main_sans_publication(tmp_path: Path, capsys):
    code = build.main(["--publication", str(tmp_path / "rien"), "--sortie", str(tmp_path / "s")])
    assert code == 2
    assert "rien n'a été publié" in capsys.readouterr().err


def test_main_genere(publication: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "exemple/depot")
    sortie = tmp_path / "s"
    assert build.main(["--publication", str(publication), "--sortie", str(sortie)]) == 0
    assert "https://github.com/exemple/depot" in (sortie / "methode.html").read_text("utf-8")


# --- alertes (étape 15) -----------------------------------------------------------------


def _scenario_alertes(publication: Path) -> None:
    """Quatre épisodes vus du 1er au 3 décembre : un seul franchit son seuil sur la période
    récente en végétation naturelle, un agricole n'alerte jamais, un mixte reste petit, un
    sans occupation du sol connue alerte au seuil de taille."""
    _remplacer(
        publication,
        "fct_mailles_jours",
        """
        delete from t;
        insert into t (maille_jour_id, episode_id, maille_id, date_acquisition, code_departement,
                       latitude, longitude, nb_detections, frp_total_mw)
        select j || '_' || m, e, m, cast(j as date), d, 43.4, 6.2, 1, 1.0 from (values
            ('vn', '2026-12-01', 'a1', '83'), ('vn', '2026-12-02', 'a1', '83'),
            ('vn', '2026-12-03', 'a2', '83'),
            ('agr', '2026-12-03', 'b1', '13'), ('agr', '2026-12-03', 'b2', '13'),
            ('agr', '2026-12-03', 'b3', '13'), ('agr', '2026-12-03', 'b4', '13'),
            ('agr', '2026-12-03', 'b5', '13'), ('agr', '2026-12-03', 'b6', '13'),
            ('mix', '2026-12-02', 'c1', '30'), ('mix', '2026-12-02', 'c2', '30'),
            ('mix', '2026-12-02', 'c3', '30'), ('mix', '2026-12-02', 'c4', '30'),
            ('dom', '2026-11-20', 'd1', '971'), ('dom', '2026-11-20', 'd2', '971'),
            ('dom', '2026-11-21', 'd3', '971'), ('dom', '2026-11-21', 'd4', '971'),
            ('dom', '2026-11-21', 'd5', '971')
        ) as v(e, j, m, d)
        """,
    )
    _remplacer(
        publication,
        "agg_episodes",
        """
        delete from t;
        insert into t (episode_id, date_debut, date_fin, nb_jours, nb_mailles, nb_mailles_jours,
                       nb_detections, latitude, longitude, code_departement, nom_departement,
                       part_vegetation_naturelle, type_feu)
        values
            ('vn', '2026-12-01', '2026-12-03', 3, 2, 3, 9, 43.4, 6.2, '83', 'Var', 0.9,
             'végétation naturelle'),
            ('agr', '2026-12-03', '2026-12-03', 1, 6, 6, 12, 43.5, 5.4, '13',
             'Bouches-du-Rhône', 0.0, 'agricole'),
            ('mix', '2026-12-02', '2026-12-02', 1, 4, 4, 5, 44.0, 4.3, '30', 'Gard', 0.4,
             'mixte ou autre'),
            ('dom', '2026-11-20', '2026-11-21', 2, 5, 5, 8, 4.2, 1.5, '971', 'Guadeloupe',
             null, null)
        """,
    )


def test_regle_d_alerte(publication: Path):
    _scenario_alertes(publication)
    pub = ouvrir(publication)
    try:
        trouves = alertes.episodes_alerte(pub, date(2026, 11, 1))
        contexte = alertes.en_cours(pub)
    finally:
        pub.fermer()
    # Le feu de végétation alerte le jour où il atteint 3 mailles-jours, pas avant.
    assert [(e["episode_id"], e["date_alerte"]) for e in trouves] == [
        ("vn", date(2026, 12, 3)),
        ("dom", date(2026, 11, 21)),
    ]
    assert contexte["fin"] == date(2026, 12, 3)
    assert [e["episode_id"] for e in contexte["en_cours"]] == ["vn"]
    assert contexte["autres"] == {"agricoles": 1, "petits": 1}


def test_flux_rss(publication: Path):
    _scenario_alertes(publication)
    pub = ouvrir(publication)
    try:
        xml = alertes.flux_rss(pub, "https://exemple.github.io/feux", "2026-12-04T05:30:00+00:00")
    finally:
        pub.fermer()
    racine = ElementTree.fromstring(xml)
    items = racine.findall("channel/item")
    assert [i.findtext("guid") for i in items] == ["feux-pipeline:vn", "feux-pipeline:dom"]
    assert items[0].findtext("title") == "Feu de végétation : Var (3 km² en feu)"
    assert items[0].findtext("link") == "https://exemple.github.io/feux/carte.html#dep=83"
    assert items[0].findtext("pubDate") == "Thu, 03 Dec 2026 12:00:00 +0000"
    assert "90 % de forêt ou de lande" in items[0].findtext("description")
    assert racine.findtext("channel/lastBuildDate") == "Fri, 04 Dec 2026 05:30:00 +0000"


def test_flux_rss_nomme_les_ecobuages(publication: Path):
    _scenario_alertes(publication)
    _remplacer(
        publication, "agg_episodes", "update t set type_feu = 'écobuage' where episode_id = 'dom'"
    )
    pub = ouvrir(publication)
    try:
        xml = alertes.flux_rss(pub, "", "2026-12-04T05:30:00+00:00")
    finally:
        pub.fermer()
    titres = [i.findtext("title") for i in ElementTree.fromstring(xml).findall("channel/item")]
    assert titres == [
        "Feu de végétation : Var (3 km² en feu)",
        "Écobuage probable : Guadeloupe (5 km² en feu)",
    ]


def test_site_sans_chat_par_defaut(publication: Path, tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SITE_CHAT_URL", raising=False)
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    html = (sortie / "index.html").read_text(encoding="utf-8")
    assert 'id="chat"' not in html and "chat.js" not in html
    # Le résumé lu par le proxy est publié quand même.
    contexte = (sortie / "donnees" / "contexte-ia.md").read_text(encoding="utf-8")
    assert "Bouches-du-Rhône, décembre 2026" in contexte
    assert "| 2025 | 55 | 23 | 41.8 |" in contexte


def test_site_avec_chat(publication: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SITE_CHAT_URL", "https://feux-chat.exemple.workers.dev/")
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    for page in pages.PAGES:
        html = (sortie / page.fichier).read_text(encoding="utf-8")
        assert 'data-url="https://feux-chat.exemple.workers.dev/"' in html, page.fichier
        [csp] = re.findall(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
        connect = dict(d.strip().split(" ", 1) for d in csp.split(";"))["connect-src"]
        assert "https://feux-chat.exemple.workers.dev" in connect.split(), page.fichier
    assert (sortie / "chat.js").exists()


def test_url_chat_refuse_http(monkeypatch):
    monkeypatch.setenv("SITE_CHAT_URL", "http://feux-chat.exemple/")
    with pytest.raises(ValueError, match="https"):
        build.url_chat()
    monkeypatch.setenv("SITE_CHAT_URL", " ")
    assert build.url_chat() is None


def test_url_site(monkeypatch):
    monkeypatch.delenv("SITE_URL", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "Spoof/feux-pipeline")
    assert build.url_site() == "https://spoof.github.io/feux-pipeline/"
    monkeypatch.delenv("GITHUB_REPOSITORY")
    assert build.url_site() == ""


def test_page_en_cours(publication: Path, tmp_path: Path):
    _scenario_alertes(publication)
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    html = (sortie / "en-cours.html").read_text(encoding="utf-8")
    assert "Var" in html and 'href="carte.html#dep=83"' in html
    assert "1 feu(x) agricole(s)" in html
    assert 'type="application/rss+xml"' in html
    assert 'id="carte-alertes"' in html and "carte-sombre" in html


def test_carte_alertes_trace_un_feu_en_cours_une_seule_fois():
    contour = {
        "type": "Polygon",
        "coordinates": [[[5.0, 43.0], [6.0, 43.0], [6.0, 44.0], [5.0, 44.0], [5.0, 43.0]]],
    }
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "83", "properties": {"nom": "Var"}, "geometry": contour}
        ],
    }

    def episode(ident: str, km2: int) -> dict:
        return {
            "episode_id": ident,
            "latitude": 43.5,
            "longitude": 5.5,
            "nom_departement": "Var",
            "date_debut": date(2026, 7, 1),
            "date_fin": date(2026, 7, 3),
            "nb_mailles_jours": km2,
        }

    actif, ancien = episode("a", 12), episode("b", 400)
    fig = graphiques.carte_alertes(geojson, [actif], [actif, ancien], 30)
    _, alertes_, en_cours_ = fig.data
    assert len(alertes_.lat) == 1 and len(en_cours_.lat) == 1
    assert alertes_.name == "Alerte des 30 derniers jours"
    assert max(alertes_.marker.size) <= 34  # taille bornée pour un très grand feu


def test_statiques_versionnes_par_empreinte():
    adresse = build.versionne("style.css")
    assert re.fullmatch(r"style\.css\?v=[0-9a-f]{10}", adresse)
    assert adresse == build.versionne("style.css")
    assert build.versionne("chat.js") != adresse.replace("style.css", "chat.js")


def test_tuiles_codent_les_ecobuages(publication: Path, tmp_path: Path):
    # Le feu du Var devient un écobuage : code 2 dans sa tuile (1 reste l'agricole).
    _remplacer(
        publication,
        "agg_episodes",
        "update t set type_feu = 'écobuage' where code_departement = '83'",
    )
    pub = ouvrir(publication)
    exploration.ecrire(pub, tmp_path / "explorer")
    pub.fermer()
    mailles = tmp_path / "explorer" / "mailles"
    assert json.loads((mailles / "43_6.json").read_text())["a"] == [2]
    assert json.loads((mailles / "43_5.json").read_text())["a"] == [1]


def test_prediction_sans_table_de_risque(publication: Path):
    pub = ouvrir(publication)
    ctx = risque.prevision(pub)
    pub.fermer()
    assert ctx["jour"] is None


def test_prediction_dernier_jour_par_risque_decroissant(publication: Path, tmp_path: Path):
    con = duckdb.connect()
    con.execute(
        f"""
        copy (select *, 30.0 as temperature_max_c, 40.0 as vent_max_kmh,
            20.0 as humidite_min_pct, 5.0 as pluie_30j_mm, 12 as jours_sans_pluie,
            timestamp '2026-11-01 08:00' as modele_entraine_le,
            timestamp '2026-12-16 05:30' as calcule_le
        from (values
            (date '2026-12-15', '13', 0.5, 0.99, 'Très élevé', true),
            (date '2026-12-16', '13', 0.0021, 0.97, 'Très élevé', true),
            (date '2026-12-16', '29', 0.00001, 0.2, 'Faible', true),
            (date '2026-12-16', '83', 0.0005, 0.8, 'Modéré', true),
            (date '2026-12-20', '13', 0.0001, 0.5, 'Faible', true)
        ) as t(jour, code_departement, probabilite, rang_centile, niveau, meteo_prevue))
        to '{(publication / "risque_jour.parquet").as_posix()}' (format parquet)
        """
    )
    con.close()
    pub = ouvrir(publication)
    ctx = risque.prevision(pub)
    pub.fermer()
    assert str(ctx["jour"]) == "2026-12-16"  # jour du dernier calcul, pas le dernier noté
    assert [ligne["code_departement"] for ligne in ctx["lignes"]] == ["13", "83", "29"]
    assert str(ctx["dernier_jour"]) == "2026-12-20" and ctx["statut"] == "annonce"
    jours = ctx["donnees_risque"]["jours"]
    assert list(jours) == ["2026-12-15", "2026-12-16", "2026-12-20"]
    assert [jours[j]["statut"] for j in jours] == ["recalcule", "annonce", "prevision"]
    assert jours["2026-12-16"]["d"][0] == ["13", 3, 0.0021, 30.0, 40.0, 20.0, 5.0, 12]
    assert ctx["lignes"][0]["chance"] == "1 sur 480"
    assert ctx["comptes"] == {"Faible": 1, "Modéré": 1, "Élevé": 0, "Très élevé": 1}
    assert ctx["meteo_prevue"] and "Plotly.newPlot" in ctx["carte"]
    sortie = tmp_path / "site"
    build.generer(publication, sortie)
    assert (sortie / "donnees" / "risque_jour.parquet").exists()
    html = (sortie / "prediction.html").read_text(encoding="utf-8")
    assert "Bouches-du-Rhône (13)" in html and 'id="choix-jour"' in html
    assert (sortie / "prediction.js").exists()


def test_une_chance_sur():
    assert risque._une_chance_sur(0.5) == "1 sur 2"
    assert risque._une_chance_sur(0.9) == "presque certain"
    assert risque._une_chance_sur(0.000123) == "1 sur 8\N{NARROW NO-BREAK SPACE}100"
    assert risque._une_chance_sur(0) == "moins de 1 sur 1 000 000"


def test_contours_orientes_pour_d3():
    # GeoJSON (RFC 7946) : extérieur dans le sens inverse des aiguilles d'une montre.
    # d3-geo attend l'inverse, sinon la zone désigne tout le globe sauf elle.
    exterieur = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    trou = [[0.2, 0.2], [0.2, 0.8], [0.8, 0.8], [0.8, 0.2], [0.2, 0.2]]
    g = carto.orienter_pour_d3({"type": "Polygon", "coordinates": [exterieur, trou]})
    assert g["coordinates"][0] == exterieur[::-1]  # retourné : sens horaire
    assert g["coordinates"][1] == trou[::-1]  # trou retourné : sens anti-horaire
    # Déjà dans le bon sens : inchangé (et MultiPolygon traité morceau par morceau).
    multi = carto.orienter_pour_d3({"type": "MultiPolygon", "coordinates": [[exterieur[::-1]]]})
    assert multi["coordinates"] == [[exterieur[::-1]]]


def test_source_bdiff_sur_toutes_les_pages(publication: Path, tmp_path: Path):
    sortie = tmp_path / "site-bdiff"
    build.generer(publication, sortie)
    for page in pages.PAGES:
        html = (sortie / page.fichier).read_text(encoding="utf-8")
        assert "BDIFF, https://bdiff.agriculture.gouv.fr</a>" in html
        assert "base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff" in html
        assert "Licence Ouverte 2.0" in html
        assert "11 décembre 2026" in html
        assert "http:" + "//bdiff" not in html
    for nom in ("detection.html", "recherche.html", "methode.html"):
        html = (sortie / nom).read_text(encoding="utf-8")
        assert "version transformée par l'auteur de ce projet" in html
    contexte = (sortie / "donnees" / "contexte-ia.md").read_text(encoding="utf-8")
    assert "est « vu » si un satellite (FIRMS) ou un contour EFFIS le recoupe" in contexte
    assert "Source BDIFF" in contexte
    assert "https://bdiff.agriculture.gouv.fr" in contexte
    assert "version transformée par l'auteur de ce projet" in contexte


def test_plotly_seulement_ou_il_y_a_un_graphique(publication: Path, tmp_path: Path):
    sortie = tmp_path / "site"
    ecrites = build.generer(publication, sortie)
    for page in ecrites:
        html = page.read_text(encoding="utf-8")
        assert ('src="plotly.min.js"' in html) == ("Plotly.newPlot" in html), page.name
        assert build.BALISE_PLOTLY not in html
        assert 'href="#contenu"' in html and 'id="contenu"' in html
    assert "plotly.min.js" not in (sortie / "methode.html").read_text(encoding="utf-8")


def test_page_introuvable_liens_depuis_la_racine(publication: Path, tmp_path: Path, monkeypatch):
    """GitHub Pages la sert à n'importe quelle profondeur : aucun lien relatif."""
    monkeypatch.setenv("SITE_URL", "https://exemple.github.io/feux/")
    build.generer(publication, tmp_path / "site")
    html = (tmp_path / "site" / "404.html").read_text(encoding="utf-8")
    assert 'href="/feux/style.css"' in html and 'href="/feux/australie/index.html"' in html


def test_fiabilite_calculee_depuis_le_manifeste(publication: Path):
    pub = ouvrir(publication)
    assert risque.fiabilite(pub) is None  # publication d'avant cette mesure
    niveaux = [("Faible", 1000, 1.0, 3), ("Modéré", 100, 1.0, 1), ("Élevé", 50, 8.0, 4),
               ("Très élevé", 10, 8.0, 4)]  # fmt: skip
    pub.manifeste["modele"] = {
        "annees_test": [2016, 2026],
        "calibration": [
            {"niveau": n, "jours": j, "attendus": a, "observes": o} for n, j, a, o in niveaux
        ],
    }
    f = risque.fiabilite(pub)
    pub.fermer()
    assert f["exces"] == 2 and f["part_faible"] == 25  # 16 attendus pour 8 vus ; 3 départs sur 12
    assert f["calibration"][3]["frequence"] == "1 sur 2"
