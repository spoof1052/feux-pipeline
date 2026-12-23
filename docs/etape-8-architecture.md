# Étape 8 : l'architecture, le README et la fiche portfolio

Le pipeline est complet. Cette dernière étape le rend **lisible** par quelqu'un qui ne l'a pas construit : un recruteur qui a deux minutes, ou une développeuse qui veut le relancer.

Plan :

0. Le but de l'étape
1. Un schéma pour deux minutes de lecture
2. Le chemin d'une détection, de la NASA au site
3. Le graphe dbt complet
4. Pourquoi ces outils
5. Un README qui répond à cinq questions
6. La fiche portfolio : chiffres réels uniquement
7. Ce qui reste à faire

---

## 0. Le but de l'étape

- **Un schéma d'architecture** en Mermaid : GitHub le dessine directement dans le README, et il se modifie comme du texte, dans le même commit que le code.
- **Un README bilingue** qui répond, dans l'ordre : quel problème, quelle architecture, comment lancer, quels résultats, quelles limites.
- **Une fiche portfolio** en français et en anglais, avec **seulement des chiffres mesurés**.

---

## 1. Un schéma pour deux minutes de lecture

Le schéma du README ne montre pas tout. Il montre ce qu'il faut comprendre en premier :

- **d'où viennent les données** : sept sources ouvertes ;
- **où tout tourne** : sur GitHub Actions, chaque jour, dans un job Dagster. Rien ne tourne sur une machine personnelle ;
- **où les données vivent** : une base DuckDB en couches (données brutes, nettoyées, métier, observabilité, prédiction), restaurée depuis une release GitHub au début et sauvegardée à la fin ;
- **la porte de qualité** : la seule bifurcation du schéma. D'un côté le site est publié, de l'autre une alerte s'ouvre.

Règle suivie : un nœud par **décision d'architecture**, pas par fichier. Le détail des modèles dbt est dans la section 3.

---

## 2. Le chemin d'une détection, de la NASA au site

Suivre une seule détection aide à relier toutes les étapes :

1. **En début d'après-midi**, vers 13:00 UTC, le satellite NOAA-20 passe au-dessus de l'Aude et voit un pixel anormalement chaud. Quelques heures plus tard, FIRMS publie la détection.
2. **Le lendemain**, GitHub Actions démarre. Le départ est prévu à 05:17 UTC, mais GitHub le retarde souvent de plusieurs heures. La base de la veille est restaurée depuis la release `donnees`.
3. **Ingestion** (étape 2) : le pipeline redemande toujours le dernier jour déjà chargé, car des données arrivent en retard. La détection est écrite telle quelle, en texte, dans `raw.firms_detections`. Si elle y était déjà, la clé primaire l'ignore. Les autres sources sont mises à jour si besoin ; la météo l'est chaque jour.
4. **Nettoyage** (étape 3) : `stg_firms__detections` type et harmonise les colonnes de VIIRS et de MODIS. `int_detections_localisees` rattache la détection à l'Aude (point dans polygone) et à une maille d'environ 1 km. `int_detections_retenues` évite de la compter deux fois quand l'archive de la NASA remplace le temps réel (étape 9).
5. **Qualification** : `int_sites_persistants` vérifie que la maille n'est ni près d'une usine connue, ni chaude depuis des semaines. `fct_detections` la marque `est_feu_probable`.
6. **Agrégats** : elle compte pour une maille-jour dans `agg_feux_jour_departement` et rejoint un épisode dans `fct_mailles_jours`. `agg_episodes` donne à cet épisode un type de feu, d'après l'occupation du sol (étape 14).
7. **Contrôles** (étape 4) : 160 tests de données et 12 tests unitaires dbt au 23 décembre 2026. Un seul échec bloquant arrête tout ici ; une alerte laisse passer.
8. **Risque** (étape 17, dans le journal) : le modèle applique la météo du jour et les prévisions à chaque département. Cette étape n'est pas bloquante.
9. **Publication** : la fraîcheur et la non-régression des chiffres clés sont vérifiées (étape 16), puis les tables sont exportées en Parquet avec un manifeste. Le site (étape 6), le flux RSS (étape 15) et les données ouvertes (étape 16) en sont tirés, puis mis en ligne sur GitHub Pages.
10. **Observabilité** (étape 7) : chaque étape a été enregistrée, et le rapport s'affiche sur la page du run. La base est sauvegardée même si la publication a été bloquée.

---

## 3. Le graphe dbt complet

30 modèles, un seed et 12 des 13 sources déclarées, d'après le manifeste dbt du 23 décembre 2026. La version toujours à jour est dans la [documentation dbt en ligne](https://spoof1052.github.io/feux-pipeline/dbt/).

```mermaid
flowchart LR
    subgraph brut["Sources (raw, meta) et seed"]
        meta_ingestion_windows[meta.ingestion_windows]
        meta_pipeline_etapes[meta.pipeline_etapes]
        meta_resultats_dbt[meta.resultats_dbt]
        raw_bdiff_incendies[raw.bdiff_incendies]
        raw_clc_mailles[raw.clc_mailles]
        raw_effis_surfaces_brulees[raw.effis_surfaces_brulees]
        raw_firms_detections[raw.firms_detections]
        raw_meteo_jour[raw.meteo_jour]
        raw_ref_communes[raw.ref_communes]
        raw_ref_communes_centres[raw.ref_communes_centres]
        raw_ref_departements[raw.ref_departements]
        raw_ref_sites_industriels[raw.ref_sites_industriels]
        seed_regions[seed regions]
    end
    subgraph nettoye
        int_detections_localisees
        int_detections_retenues
        int_sites_persistants
        stg_bdiff__incendies
        stg_clc__mailles
        stg_effis__surfaces_brulees
        stg_firms__detections
        stg_meteo__jour
        stg_ref__communes
        stg_ref__departements
        stg_ref__sites_industriels
    end
    subgraph metier
        agg_bdiff_detection
        agg_episodes
        agg_feux_jour_departement
        agg_feux_mois_region
        agg_meteo_grands_feux
        agg_saison_region_annee
        dim_communes
        dim_departements
        dim_regions
        fct_detections
        fct_incendies_declares
        fct_mailles_jours
        fct_meteo_departement_jour
        int_detections_bdiff
        int_mailles_jours
        int_mailles_jours_voisines
    end
    subgraph observabilite
        obs_capteurs_jour
        obs_controles
        obs_executions
    end

    meta_ingestion_windows --> agg_feux_mois_region & agg_saison_region_annee & int_detections_retenues & obs_capteurs_jour
    meta_pipeline_etapes --> obs_executions
    meta_resultats_dbt --> obs_controles & obs_executions
    raw_bdiff_incendies --> stg_bdiff__incendies
    raw_clc_mailles --> stg_clc__mailles
    raw_effis_surfaces_brulees --> stg_effis__surfaces_brulees
    raw_firms_detections --> stg_firms__detections
    raw_meteo_jour --> stg_meteo__jour
    raw_ref_communes --> stg_ref__communes
    raw_ref_communes_centres --> dim_communes
    raw_ref_departements --> stg_ref__departements
    raw_ref_sites_industriels --> stg_ref__sites_industriels
    seed_regions --> dim_departements & dim_regions
    int_detections_localisees --> int_detections_retenues
    int_detections_retenues --> fct_detections & int_sites_persistants
    int_sites_persistants --> fct_detections
    stg_bdiff__incendies --> fct_incendies_declares
    stg_clc__mailles --> agg_episodes
    stg_effis__surfaces_brulees --> fct_incendies_declares
    stg_firms__detections --> int_detections_localisees & obs_capteurs_jour & obs_executions
    stg_meteo__jour --> fct_meteo_departement_jour
    stg_ref__communes --> fct_incendies_declares
    stg_ref__departements --> dim_departements & dim_regions & int_detections_localisees
    stg_ref__sites_industriels --> int_sites_persistants
    agg_episodes --> agg_feux_mois_region & fct_meteo_departement_jour
    agg_feux_jour_departement --> agg_feux_mois_region
    dim_departements --> agg_episodes & dim_communes & fct_incendies_declares & fct_meteo_departement_jour
    fct_detections --> agg_episodes & agg_feux_jour_departement & agg_saison_region_annee & int_detections_bdiff & int_mailles_jours
    fct_incendies_declares --> agg_bdiff_detection
    fct_mailles_jours --> agg_episodes & agg_feux_mois_region & fct_meteo_departement_jour
    fct_meteo_departement_jour --> agg_meteo_grands_feux
    int_detections_bdiff --> fct_incendies_declares
    int_mailles_jours --> fct_mailles_jours & int_mailles_jours_voisines
    int_mailles_jours_voisines --> fct_mailles_jours
```

`meta.ingestion_runs`, la treizième source, n'alimente aucun modèle : la fraîcheur dbt la surveille (`dbt source freshness`).

---

## 4. Pourquoi ces outils

| Besoin | Outil | Pourquoi lui | Alternative écartée |
|---|---|---|---|
| Stockage | DuckDB | Un fichier, aucun serveur, du SQL rapide et une extension spatiale | PostgreSQL : un serveur à héberger |
| Transformation | dbt | Le SQL versionné, testé, documenté et avec sa lignée | Des scripts SQL à la main |
| Orchestration | Dagster | Les modèles et les tests dbt deviennent des assets et des contrôles, avec une interface locale | Airflow : lourd pour un job par jour |
| Exécution planifiée | GitHub Actions | Gratuit pour un dépôt public, rien à héberger | Un cron sur un serveur personnel, interdit par les règles du projet |
| Persistance | Release GitHub | Deux copies d'environ 200 Mo, écrites à tour de rôle | Committer la base : l'historique git exploserait |
| Site | Générateur Python + GitHub Pages | Mêmes outils que le reste, aucun serveur | Evidence.dev ou Observable : un écosystème Node en plus |
| Alerte | Issue GitHub | Gratuit, notifie par e-mail, garde l'historique | Un service de supervision : un compte et un secret de plus |

Tout est **gratuit** et **rien n'est exposé** depuis une machine personnelle.

---

## 5. Un README qui répond à cinq questions

Le README est organisé dans l'ordre où un lecteur se pose les questions :

1. **Le problème** : trois questions et deux difficultés (un point chaud n'est pas un feu ; le nombre de satellites change).
2. **L'architecture** : le schéma, un tableau couche par couche, et les deux choix de fond (qualifier plutôt que supprimer ; compter des mailles-jours).
3. **Comment lancer** : les commandes, dans l'ordre, puis l'option Dagster et les réglages pour un fork.
4. **Les résultats chiffrés** : seulement des mesures, chacune vérifiable dans la base de production, le journal ou l'historique GitHub Actions.
5. **Les limites** : ce que le projet ne sait pas encore dire, et pourquoi.

La version anglaise suit le même plan. Le journal et les explications détaillées restent en français, et le README le signale.

---

## 6. La fiche portfolio : chiffres réels uniquement

Les deux fiches sont dans [docs/portfolio/](portfolio/). Chaque chiffre vient d'une mesure :

| Chiffre | Source |
|---|---|
| 412 681 détections en France, 248 767 sur des sites industriels, 147 180 feux probables, 51 971 épisodes | Base de production du 23 décembre 2026 (release `donnees`) |
| 88 959 mailles-jours au total | Même base, `fct_mailles_jours` : mailles distinctes |
| Mailles-jours par région | Même base, `agg_feux_jour_departement`, comme sur le site. Une maille à cheval sur deux départements compte dans chacun : la somme donne 89 084 |
| Provence-Alpes-Côte d'Azur passe de 43 356 à 8 910 mailles-jours, les Hauts-de-France de 35 814 à 2 916 | Même base, avec et sans les filtres de sites |
| Début de saison : 1er juillet, puis 30 juin | Page « Saison » du site |
| 50 946 feux déclarés localisés, 10,7 % vus, 74,3 % de la surface | Même base, `agg_bdiff_detection` |
| Taux de hasard et sensibilité de l'appariement | Journal, étapes 10 à 12 |
| Scores du modèle (70 départs testés) | `meta.modele_risque`, modèle du 20 décembre 2026 |
| Probabilités hautes deux fois trop fortes : 58 départs attendus, 28 observés | [Audit](audit/audit.md), 3.3 |
| 9 526 établissements IREP, 52 811 feux BDIFF, 746 604 mailles Corine | Lignes des tables `raw` |
| 8 requêtes et 12,2 s, puis 3 requêtes et 0 doublon | Journal, étape 2 bis |
| 3 343 fenêtres, 794 772 lignes, 1 h 22 | Journal, étape 9 (run 48783613704) |
| Exécution en 4 min 24 s | Job `pipeline` du run 51456023760, le 23 décembre 2026. L'ensemble du run, mise en ligne comprise, a pris 4 min 50 s |
| Sauvegarde de 200 Mo | Copie la plus récente dans la release le 23 décembre 2026 : 199 507 912 octets, avec 1 Mo = 1 million d'octets. L'autre copie, écrite le même jour à midi, pèse 212 Mo |
| 274 tests pytest, 160 tests de données et 12 tests unitaires dbt | `pytest --collect-only` et `dbt ls`, le 23 décembre 2026 |

Ce qui n'y figure **pas** : un nombre de visiteurs, car le site n'a aucun traceur, ni une surface brûlée déduite des satellites, car les mailles-jours n'en sont pas une.

---

## 7. Ce qui reste à faire

État au 23 décembre 2026. L'archive FIRMS (étape 9), la BDIFF (étape 10) et la carte des feux par épisode sont faites.

- **Une vue réseau des épisodes**, à la façon de Nicolas Bouchaid : relier les épisodes entre eux, ce que la carte ne fait pas. L'historique nécessaire est maintenant chargé.
- **Passer au monde** en élargissant l'emprise. L'ingestion le permet déjà, mais le reste est pensé pour la France : contours, registre industriel, BDIFF, occupation du sol, météo par département, modèle de risque.
- **Rendre la mesure « km² en feu » plus claire.** Son nom évoque encore une surface brûlée, et les classements cumulent des années aux satellites différents ([audit](audit/audit.md), 3.2).
- **Recalibrer les probabilités du modèle de risque**, environ deux fois trop fortes dans les niveaux hauts. Le site le dit, mais ne les corrige pas (audit, 3.3).
- **Obtenir la confirmation de l'IGN** sur la licence de la BDIFF (audit, 4.4).
