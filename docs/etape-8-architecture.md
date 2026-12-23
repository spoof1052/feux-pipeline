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
2. **Le lendemain à 05:17 UTC**, GitHub Actions démarre. La base de la veille est restaurée depuis la release `donnees`.
3. **Ingestion** (étape 2) : le pipeline redemande toujours le dernier jour déjà chargé, car des données arrivent en retard. La détection est écrite telle quelle, en texte, dans `raw.firms_detections`. Si elle y était déjà, la clé primaire l'ignore.
4. **Nettoyage** (étape 3) : `stg_firms__detections` type et harmonise les colonnes de VIIRS et de MODIS. `int_detections_localisees` rattache la détection à l'Aude (point dans polygone) et à une maille d'environ 1 km.
5. **Qualification** : `int_sites_persistants` vérifie que la maille n'est pas près d'une usine connue ni chaude depuis des semaines. `fct_detections` la marque `est_feu_probable`.
6. **Agrégats** : elle compte pour une maille-jour dans `agg_feux_jour_departement` et rejoint un épisode dans `fct_mailles_jours`.
7. **Contrôles** (étape 4) : 94 tests de données et 5 tests unitaires. Un seul échec bloquant arrête tout ici.
8. **Publication** : les tables sont exportées en Parquet avec un manifeste, puis le site est généré (étape 6) et mis en ligne sur GitHub Pages.
9. **Observabilité** (étape 7) : chaque étape a été enregistrée, et le rapport s'affiche sur la page du run.

---

## 3. Le graphe dbt complet

```mermaid
flowchart LR
    subgraph brut["Sources (raw, meta)"]
        RF[raw.firms_detections]
        RD[raw.ref_departements]
        RS[raw.ref_sites_industriels]
        MW[meta.ingestion_windows]
        MR[meta.ingestion_runs]
        ME[meta.pipeline_etapes]
        MD[meta.resultats_dbt]
    end
    subgraph nettoye["nettoye"]
        SF[stg_firms__detections]
        SD[stg_ref__departements]
        SS[stg_ref__sites_industriels]
        IL[int_detections_localisees]
        IP[int_sites_persistants]
    end
    subgraph metier["metier"]
        DD[dim_departements]
        DR[dim_regions]
        FD[fct_detections]
        AJ[agg_feux_jour_departement]
        AM[agg_feux_mois_region]
        AS[agg_saison_region_annee]
        IM[int_mailles_jours]
        IV[int_mailles_jours_voisines]
        FM[fct_mailles_jours]
        AE[agg_episodes]
    end
    subgraph obs["observabilite"]
        OE[obs_executions]
        OC[obs_capteurs_jour]
        OT[obs_controles]
    end
    SEED[seed regions]

    RF --> SF --> IL
    RD --> SD --> IL
    RS --> SS --> IP
    IL --> IP --> FD
    IL --> FD
    SD --> DD
    SEED --> DD
    SEED --> DR
    SD --> DR
    FD --> AJ --> AM
    FD --> AS
    MW --> AS
    MW --> AM
    FD --> IM --> IV --> FM --> AE
    IM --> FM
    DD --> AE
    ME --> OE
    MD --> OE
    SF --> OE
    MW --> OC
    SF --> OC
    MD --> OT
```

`meta.ingestion_runs` n'alimente aucun modèle : la fraîcheur dbt la surveille (`dbt source freshness`).

---

## 4. Pourquoi ces outils

| Besoin | Outil | Pourquoi lui | Alternative écartée |
|---|---|---|---|
| Stockage | DuckDB | Un fichier, aucun serveur, du SQL rapide et une extension spatiale | PostgreSQL : un serveur à héberger |
| Transformation | dbt | Le SQL versionné, testé, documenté et avec sa lignée | Des scripts SQL à la main |
| Orchestration | Dagster | Les modèles et les tests dbt deviennent des assets et des contrôles, avec une interface locale | Airflow : lourd pour un job par jour |
| Exécution planifiée | GitHub Actions | Gratuit pour un dépôt public, rien à héberger | Un cron sur un serveur personnel, interdit par les règles du projet |
| Persistance | Release GitHub | Un fichier de quelques Mo remplacé chaque jour | Committer la base : l'historique git exploserait |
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
| 335 détections, 222 en France, 143 sites industriels, 77 feux probables, 56 mailles-jours, 35 épisodes, 18 départements | Base de production (release `donnees`, 11 décembre 2026) |
| Provence-Alpes-Côte d'Azur passe de 63 à 7 mailles-jours | Journal, étape 6, section sur les sites industriels |
| 9 526 établissements IREP | Sortie de `feux-ref` chez Titouan, puis base de production |
| 8 requêtes et 12,2 s, puis 3 requêtes, 0 doublon et 5,1 s | Journal, étape 2 bis |
| Job quotidien de 31 à 55 s, mise en ligne de 12 à 18 s | Historique GitHub Actions (runs 48670481151, 48672648241, 48681360855) |
| 127 tests pytest, 94 tests de données et 5 tests unitaires dbt, 16 modèles | `pytest --collect-only` et `dbt ls` |

Ce qui n'y figure **pas** : une tendance de saison, un taux de détection des feux déclarés, un nombre de visiteurs. Ces chiffres n'existent pas encore.

---

## 7. Ce qui reste à faire

État au 23 décembre 2026. L'archive FIRMS (étape 9), la BDIFF (étape 10) et la carte des feux par épisode sont faites.

- **Une vue réseau des épisodes**, à la façon de Nicolas Bouchaid : relier les épisodes entre eux, ce que la carte ne fait pas. L'historique nécessaire est maintenant chargé.
- **Passer au monde** en élargissant l'emprise. L'ingestion le permet déjà, mais le reste est pensé pour la France : contours, registre industriel, BDIFF, occupation du sol, météo par département, modèle de risque.
- **Rendre la mesure « km² en feu » plus claire.** Son nom évoque encore une surface brûlée, et les classements cumulent des années aux satellites différents ([audit](audit/audit.md), 3.2).
- **Recalibrer les probabilités du modèle de risque**, environ deux fois trop fortes dans les niveaux hauts. Le site le dit, mais ne les corrige pas (audit, 3.3).
- **Obtenir la confirmation de l'IGN** sur la licence de la BDIFF (audit, 4.4).
