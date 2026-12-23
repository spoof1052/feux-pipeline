# Étape 5 : orchestrer le pipeline et le faire tourner chaque jour

Jusqu'ici, on lançait quatre commandes à la main, dans le bon ordre : `feux-ingest`, `feux-ref`, `feux-transform`, `feux-publish`. Cette étape les relie en un seul pipeline, visible et rejouable en local (Dagster), et le fait tourner chaque matin sans intervention (GitHub Actions).

Plan :

0. Le but de l'étape
1. Pourquoi Dagster et pas Airflow
2. Penser en « assets » plutôt qu'en tâches
3. Le graphe du pipeline
4. dbt dans Dagster : un asset par modèle, un contrôle par test
5. Un seul écrivain : l'exécution dans un processus
6. La planification locale
7. L'exécution quotidienne sur GitHub Actions
8. Garder la base entre deux exécutions : la release « donnees »
9. Les secrets
10. Tester l'orchestration
11. Ce qu'il reste à régler

---

## 0. Le but de l'étape

Trois besoins :

- **Un ordre garanti** : la publication ne doit jamais partir avant les contrôles, ni les contrôles avant l'ingestion.
- **De la visibilité** : savoir ce qui a tourné, quand, avec quel résultat, sans fouiller des journaux.
- **De l'autonomie** : le pipeline doit tourner tous les jours, même ordinateur éteint, sans rien exposer depuis un serveur personnel.

---

## 1. Pourquoi Dagster et pas Airflow

Les deux sont des orchestrateurs open source reconnus. Le choix s'est fait sur trois critères concrets :

| Critère | Dagster | Airflow |
|---|---|---|
| **Windows** | S'installe comme un paquet Python, tourne nativement. | La documentation officielle (Airflow 3.4) ne prend en charge que les systèmes POSIX : sous Windows, il faut WSL2 ou des conteneurs. |
| **Base de métadonnées** | Aucune à installer : une instance locale dans un dossier suffit. | Une base dédiée (SQLite seulement pour le développement, PostgreSQL ou MySQL sinon), un ordonnanceur et un serveur web à faire tourner. |
| **dbt** | `dagster-dbt` transforme chaque modèle dbt en asset et chaque test en contrôle, avec la lignée complète. | Possible (par exemple avec Cosmos), mais dbt reste vu comme une suite de tâches. |

Airflow reste l'outil le plus répandu en entreprise, et les concepts se transposent (un job Dagster ressemble à un DAG Airflow). Mais pour un projet léger, sur un poste Windows, Dagster demande beaucoup moins d'infrastructure.

---

## 2. Penser en « assets » plutôt qu'en tâches

Un orchestrateur classique décrit des **tâches** : « lancer l'ingestion, puis lancer dbt ». Dagster décrit des **assets** : les données que le pipeline produit (« la table des détections », « la table de faits », « le dossier publié ») et de quoi chacune dépend.

Ce que ça change :

- l'ordre d'exécution se **déduit** des dépendances, on ne l'écrit pas ;
- l'interface montre le graphe des **données**, du point d'entrée (l'API FIRMS) au point de sortie (la publication), avec la date de la dernière mise à jour de chacune ;
- chaque matérialisation garde ses **métadonnées** : lignes reçues et nouvelles pour l'ingestion, nombre de lignes publiées par table, nombre d'alertes. C'est un premier pas vers l'observabilité (étape 7).

---

## 3. Le graphe du pipeline

Tout est dans `src/feux_pipeline/orchestration.py`.

```mermaid
flowchart LR
    I[ingestion_firms] --> D[detections_firms]
    I --> H[historique_ingestion]
    I --> W[fenetres_ingestion]
    R[referentiel_departements]
    D --> S[nettoye/stg_firms__detections]
    R --> T[nettoye/stg_ref__departements]
    S --> L[nettoye/int_detections_localisees]
    T --> L
    L --> P[nettoye/int_sites_persistants]
    L --> F[metier/fct_detections]
    P --> F
    F --> A1[metier/agg_feux_jour_departement]
    F --> A2[metier/agg_saison_region_annee]
    W --> A2
    T --> DD[metier/dim_departements]
    T --> DR[metier/dim_regions]
    F --> PUB[publication]
    A1 --> PUB
    A2 --> PUB
    DD --> PUB
    DR --> PUB
```

| Asset | Code appelé | Particularité |
|---|---|---|
| `ingestion_firms` (produit 3 assets) | `ingest.run` | Échec total : le pipeline s'arrête. Échec partiel : simple avertissement, les contrôles décideront (fraîcheur, capteur muet). |
| `referentiel_departements` | `reference.run` | Ne télécharge que si la table est vide. |
| modèles dbt | `dbt build` | Voir la section suivante. |
| `publication` | `publish.controler` + `publish.publier` | Fraîcheur, puis export Parquet. N'est jamais exécuté si dbt a échoué. |

L'ingestion produit trois assets (`detections_firms`, `historique_ingestion`, `fenetres_ingestion`) parce qu'elle écrit trois tables, et que dbt lit les trois : sans ça, Dagster ne saurait pas que `agg_saison_region_annee` dépend de l'historique des fenêtres.

Le lien entre les sources dbt et ces assets se fait dans `_sources.yml` :

```yaml
- name: firms_detections
  config:
    meta:
      dagster:
        asset_key: ["detections_firms"]
```

Le code métier n'a pas bougé : Dagster appelle les mêmes fonctions que les commandes `feux-*`. On peut toujours lancer une étape seule à la main.

---

## 4. dbt dans Dagster : un asset par modèle, un contrôle par test

`dagster-dbt` lit le manifeste de dbt (`transform/target/manifest.json`) et crée :

- un **asset par modèle et par seed**, rangé par couche dans l'interface (`nettoye`, `metier`, `referentiel`) ;
- un **asset check par test dbt** : 54 contrôles, chacun visible avec son statut sur l'asset qu'il protège.

L'asset dbt lance `dbt build`, transmet chaque événement à Dagster, puis enregistre un résumé (`data/qualite/dernier_build.json` : nombre de modèles et de tests par statut). Si un test bloquant échoue, l'asset échoue, et **Dagster n'exécute pas la publication** : on retrouve la porte de qualité de l'étape 4, cette fois garantie par le graphe.

Un piège : `dagster-dbt` lance dbt depuis le dossier `transform/`. Le chemin relatif `data/feux.duckdb` y désignerait une **autre** base (vide). Le module d'orchestration convertit donc `DUCKDB_PATH` en chemin absolu au démarrage.

---

## 5. Un seul écrivain : l'exécution dans un processus

Par défaut, Dagster lance chaque étape dans un processus séparé, et en parallèle quand elles sont indépendantes. Or l'ingestion et le référentiel sont indépendants... et écrivent tous les deux dans le même fichier DuckDB, qui n'accepte **qu'un seul processus écrivain** à la fois.

Le job utilise donc `in_process_executor` : les étapes s'exécutent l'une après l'autre, dans le même processus. Pour un pipeline qui dure moins d'une minute, le parallélisme n'apporterait rien.

---

## 6. La planification locale

```bash
uv run dagster dev -m feux_pipeline.orchestration
```

ouvre l'interface sur http://127.0.0.1:3000 (adresse locale : rien n'est exposé sur le réseau). On y voit le graphe, on lance le job, on suit les journaux et les contrôles.

Une planification quotidienne (`planification_quotidienne`, 7 h, heure de Paris) existe, mais **désactivée par défaut** : l'exécution de référence est celle de GitHub Actions. On peut l'activer dans l'interface pour faire tourner le pipeline sur son poste (il faut alors laisser `dagster dev` ouvert).

---

## 7. L'exécution quotidienne sur GitHub Actions

`.github/workflows/quotidien.yml` lance chaque matin, à 05:17 UTC, la **même commande** qu'en local :

```bash
uv run dagster job execute -m feux_pipeline.orchestration -j pipeline_quotidien
```

Le même code est donc testé, lancé à la main et planifié. Étapes du workflow :

1. installer les dépendances (`uv sync --locked`, donc exactement les versions du verrou) ;
2. **restaurer** la base de la veille depuis la release `donnees` ;
3. lancer le job Dagster ;
4. **sauvegarder** la base dans la release, même si un contrôle a bloqué la publication (les nouvelles données brutes sont bonnes, et l'historique des échecs sert à l'observabilité), mais jamais si la restauration a échoué (on écraserait l'historique par une base vide) ;
5. garder les tables publiées comme artefact (30 jours) ; le tableau de bord de l'étape 6 les reprendra ;
6. écrire un résumé (le manifeste publié) sur la page de l'exécution.

Si une étape échoue, l'exécution est rouge et **GitHub envoie un courriel** : c'est l'alerte minimale.

Détails :

- **05:17 et pas 05:00** : GitHub retarde souvent les tâches planifiées à l'heure pile, où tout le monde planifie.
- **`concurrency`** : deux exécutions simultanées (une planifiée, une manuelle) écraseraient la même sauvegarde ; la seconde attend.
- **`timeout-minutes: 30`** : un blocage (API qui ne répond plus) ne consomme pas 6 heures de minutes Actions.

---

## 8. Garder la base entre deux exécutions : la release « donnees »

Chaque exécution GitHub Actions démarre sur une machine neuve : sans sauvegarde, le pipeline repartirait de zéro chaque jour. Et l'API FIRMS NRT ne remonte que sur une période limitée : perdre la base, c'est perdre l'historique.

Options comparées (choix fait le 2026-12-10, voir JOURNAL.md) :

| Option | Pour | Contre |
|---|---|---|
| **Release GitHub** (retenue) | Gratuit, sans date d'expiration, jusqu'à 2 Go par fichier, le dépôt git reste léger. | La base est publique (comme les données FIRMS, aucune donnée personnelle). On ne garde que les deux dernières versions. |
| Artefact Actions | Simple. | Expire après 90 jours au plus. |
| Cache Actions | Rapide. | Peut être effacé à tout moment, pas fait pour ça. |
| Branche de données | Historique complet. | Un fichier binaire commité chaque jour fait grossir le dépôt pour toujours. |

La base est compressée (`gzip`) avant l'envoi et envoyée chaque jour. La release est créée automatiquement au premier lancement.

Remplacer un fichier de release (`--clobber`), c'est le supprimer puis envoyer le nouveau : un envoi coupé au mauvais moment laisserait la release sans base. Il y a donc **deux copies**, `feux.duckdb.gz` et `feux-2.duckdb.gz`, écrites à tour de rôle. La restauration prend la plus récente, et l'autre si le fichier est illisible (`.github/base.sh`).

---

## 9. Les secrets

La clé FIRMS est un **secret du dépôt** (`FIRMS_MAP_KEY`, dans Settings > Secrets and variables > Actions). GitHub la masque dans les journaux, et le code la masque déjà lui-même (étape 2). Elle n'est transmise qu'à l'étape qui en a besoin (le job Dagster), pas au reste du workflow.

Le jeton qui écrit la release est le `GITHUB_TOKEN` fourni par GitHub pour la durée de l'exécution, limité par `permissions: contents: write`.

---

## 10. Tester l'orchestration

| Test | Vérifie |
|---|---|
| `tests/test_orchestration.py` | Le graphe : les sources dbt sont reliées à l'ingestion et au référentiel, la publication attend les 5 tables métier, les tests dbt deviennent des contrôles, le job tourne dans un seul processus, la planification est à 7 h heure de Paris. |
| `tests/test_dbt_models.py` (2 scénarios Dagster) | Le job complet sur une base fabriquée, avec une ingestion simulée (pas d'appel à l'API) : il publie quand tout est vert, et quand une latitude impossible arrive, il échoue **sans exécuter la publication**. |

Le workflow quotidien, lui, ne peut être testé qu'une fois fusionné dans `main` (GitHub n'exécute les workflows planifiés et manuels que depuis la branche par défaut), et avec la vraie clé : c'est le premier lancement manuel.

---

## 11. Ce qu'il reste à régler

- **Inactivité** : sur un dépôt public, GitHub désactive les workflows planifiés après 60 jours sans activité sur le dépôt. Il prévient par courriel ; il suffit de les réactiver d'un clic. À surveiller une fois le projet terminé.
- **Deux jours de recul seulement** : une erreur dans les données elles-mêmes, vue après deux exécutions, est déjà dans les deux copies. Piste : garder aussi une copie hebdomadaire datée.
- **Heure d'été** : la planification GitHub est en UTC ; l'exécution passe de 06:17 à 07:17 heure de Paris en été. Sans conséquence ici.
