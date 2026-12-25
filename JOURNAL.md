# Journal de bord

Chaque décision, chaque problème et sa résolution. Le plus récent en bas.

## Étape 1 : choix de la source (2026-12-10)

**Décision : NASA FIRMS comme source quotidienne, BDIFF en enrichissement annuel.**

- Idée de départ : les départs d'incendie en France, puis dans le monde.
- La BDIFF (base officielle des incendies de forêt) est consolidée une fois par an : très bien pour l'historique, inadaptée à un pipeline quotidien.
- NASA FIRMS publie les points chauds MODIS / VIIRS quelques heures après le passage du satellite, pour le monde entier, gratuitement avec une clé (MAP_KEY). Passer de la France au monde revient à élargir l'emprise géographique, sans changer l'architecture.
- **Limite connue, à traiter dans la couche nettoyée :** un point chaud n'est pas forcément un feu de forêt (sites industriels, torchères, brûlages agricoles). Il faudra filtrer (confiance, détections persistantes au même endroit, occupation du sol).
- Questions retenues : quelles régions brûlent le plus ; la saison commence-t-elle plus tôt ; quelle part des feux déclarés (BDIFF) les satellites détectent-ils.
- Pour plus tard : une couche d'analyse exploratoire et cartographique. Le modèle de données doit rester ouvert (coordonnées et dates gardées brutes, pas d'agrégation précoce).

## Étape 2 : ingestion incrémentale (2026-12-10)

**Ce que dit la documentation FIRMS (vérifiée le 2026-12-10)**

- Point d'accès utilisé : `/api/area/csv/{MAP_KEY}/{SOURCE}/{ouest,sud,est,nord}/{DAY_RANGE}/{DATE}`. La réponse couvre `DATE` à `DATE + DAY_RANGE - 1`, `DAY_RANGE` entre 1 et 10.
- Quota : 5 000 transactions par tranche de 10 minutes et par clé ; une requête sur plusieurs jours peut compter pour plusieurs transactions.
- Le point d'accès `country` était signalé indisponible sur la page de l'API. **Décision :** utiliser `area` avec une emprise (bbox). Ça a aussi l'avantage de rendre le passage au monde trivial (`-180,-90,180,90`).
- Hypothèse prudente, à confirmer au premier appel réel : les erreurs (clé invalide, quota dépassé) peuvent revenir en texte brut avec un statut HTTP 200. **Décision :** valider que la première ligne de la réponse est bien l'en-tête CSV (`latitude,...`) avant de l'accepter.

**Décisions de conception**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Incrémental | Un état par (capteur, emprise) dans `meta.ingestion_state` : dernière date chargée | Ne redemander que ce qui manque. Changer d'emprise (France → monde) démarre un nouvel état propre. |
| Données tardives | On redemande toujours le dernier jour chargé (`FIRMS_OVERLAP_DAYS=1`) | Les données NRT d'une journée continuent d'arriver après coup. |
| Doublons | Clé primaire (capteur, lat, lon, date, heure, satellite) + `on conflict do nothing` | Relancer est sans danger (idempotent), ce qui rend la reprise simple. |
| Taille des fenêtres | 5 jours par requête (`FIRMS_CHUNK_DAYS`, max 10) | Reste sous la limite de l'API et limite ce qu'on perd en cas d'échec. |
| Reprise sur erreur | Jusqu'à 5 essais, attente exponentielle (2, 4, 8, 16 s) ; 120 s si quota dépassé ; aucun nouvel essai si la clé est invalide | Distinguer erreurs transitoires et définitives évite de griller le quota pour rien. |
| Atomicité | Chargement d'une fenêtre + avancée de l'état dans **une seule transaction** DuckDB | Si ça casse au milieu, l'état ne bouge pas et la prochaine exécution reprend au même endroit. |
| Échec d'une fenêtre | On arrête ce capteur (pas de trou dans les dates), on continue les autres, code de sortie 1 | Un échec doit être visible (CI rouge) sans bloquer les autres capteurs. |
| Zone de dépôt | Chaque réponse est écrite telle quelle dans `data/landing/firms/{capteur}/` avant chargement | Permet de rejouer un chargement sans reconsommer le quota, et de déboguer. |
| Couche brute | Tout en texte (`varchar`), colonnes MODIS et VIIRS réunies dans une seule table | Ne rien perdre ni interpréter à l'ingestion ; le typage et le nettoyage iront dans dbt (étape 3). |
| Observabilité | `meta.ingestion_runs` (une ligne par exécution : statut, durée, requêtes, lignes reçues / nouvelles) et `meta.ingestion_windows` (détail par fenêtre) | Prépare l'étape 7 dès maintenant. |
| Secrets | `FIRMS_MAP_KEY` lue dans l'environnement ou `.env` (ignoré par git) ; la clé est masquée dans les journaux et les logs de `httpx` sont coupés (ils affichent l'URL, donc la clé) | Le dépôt est public. |
| Outillage | `uv` (environnement + verrou), `ruff`, `pytest`, `respx` pour simuler l'API | Léger, rapide, reproductible en CI. |
| Capteurs | VIIRS NOAA-20, NOAA-21 et MODIS (NRT). S-NPP retiré après le premier lancement réel (voir plus bas) | VIIRS a une meilleure résolution (375 m) ; MODIS garde la série la plus longue. |

**Problèmes rencontrés**

- *Impossible d'appeler l'API FIRMS depuis l'environnement de développement* (réseau sortant restreint). Résolution : toute la logique est testée avec une API simulée (`respx`) et un faux client ; le premier appel réel est fait en local avec une vraie clé.
- *MODIS et VIIRS n'ont pas les mêmes colonnes* (`brightness`/`bright_t31` contre `bright_ti4`/`bright_ti5`, confiance numérique contre `l/n/h`). Résolution : table brute avec l'union des colonnes, insertion par nom, valeurs absentes à NULL. Harmonisation prévue dans dbt.

**Questions ouvertes pour les étapes suivantes**

- Persistance entre deux exécutions planifiées GitHub Actions (le runner repart de zéro) : options à comparer à l'étape 5 (fichiers Parquet publiés en *release*, branche de données, cache).
- Combien de jours d'historique les données NRT gardent-elles via l'API ? Pour un historique long, il faudra les produits « SP » (standard) ou l'archive téléchargeable.
- BDIFF : accès par export depuis https://bdiff.agriculture.gouv.fr/ , mise à jour annuelle. Licence et format exacts à vérifier au moment de l'intégrer.

## Étape 2 bis : premier lancement réel (2026-12-10)

Lancement sous Windows avec une vraie clé : 40 tests verts, ingestion `success`, 8 fenêtres sur 8, **335 détections** sur la France du 2026-12-01 au 2026-12-10, en 12,2 s.

| Capteur | Détections |
|---|---|
| VIIRS NOAA-20 | 173 |
| VIIRS NOAA-21 | 160 |
| MODIS | 2 |
| VIIRS S-NPP | 0 |

**Problème : VIIRS S-NPP renvoie 0 ligne.**
- Hypothèse 1, hors saison sur une petite zone : peu probable, puisque NOAA-20 et NOAA-21, qui ont le même type de capteur, voient environ 170 points chacun sur la même période.
- Vérification : la NASA a annoncé l'arrêt de la production FIRMS pour Suomi NPP le **2026-11-02 à 13:00 UTC** ([annonce Earthdata du 2026-10-27](https://www.earthdata.nasa.gov/news/blog/transitioning-from-suomi-npp-viirs-omps-what-firms-users-need-know)). Les remplaçants recommandés sont NOAA-20 et NOAA-21.
- **Résolution :** `VIIRS_SNPP_NRT` est retiré des capteurs par défaut. Il reste accepté dans la configuration, car son historique (produit SP) peut servir plus tard pour les séries longues.
- **Leçon :** un capteur peut s'arrêter sans que l'API renvoie d'erreur. J'ai ajouté un avertissement dans les logs quand un capteur ne renvoie aucune détection sur toute la période demandée, et ce sera un contrôle de fraîcheur par capteur à l'étape 4.
- À surveiller : la NASA conseille aussi de ne plus s'appuyer sur MODIS (satellites Terra et Aqua vieillissants) pour le suivi courant. On le garde pour la profondeur historique, mais l'analyse s'appuiera d'abord sur VIIRS.

**Observation : DuckDB et OneDrive.** Le projet est dans un dossier synchronisé par OneDrive. La synchronisation peut verrouiller ou copier le fichier `.duckdb` pendant une écriture. Conseil : travailler hors OneDrive (par exemple `C:\dev\feux-pipeline`) ou exclure `data/` de la synchronisation.

**Preuve de l'incrémental : deuxième lancement, une heure plus tard (2026-12-10)**

Projet déplacé hors de OneDrive (`C:\Users\titou\Projets\feux-pipeline`), S-NPP retiré du `.env`, puis relance :

| Exécution | Statut | Fenêtres | Requêtes HTTP | Lignes reçues | Lignes nouvelles | Durée |
|---|---|---|---|---|---|---|
| 1er lancement (rattrapage sur 10 jours, 4 capteurs) | success | 8 | 8 | 335 | 335 | 12,2 s |
| 2e lancement (incrémental, 3 capteurs) | success | 3 | 3 | 39 | 0 | 5,1 s |

- Le second lancement ne redemande que la dernière journée (1 fenêtre par capteur au lieu de 2), soit 3 requêtes au lieu de 8.
- Les 39 lignes de la journée du 10 sont toutes reconnues comme déjà présentes : 0 doublon inséré. L'idempotence fonctionne sur des données réelles.
- L'avertissement « aucune détection » s'est déclenché pour MODIS sur cette seule journée : c'est attendu sur une journée isolée. À l'étape 4, le contrôle devra porter sur plusieurs jours consécutifs pour ne pas créer de fausses alertes.

## Étape 3 : stockage et transformation avec dbt (2026-12-10)

Explication détaillée : [docs/etape-3-transformation.md](docs/etape-3-transformation.md).

**Décisions**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Base | DuckDB (fichier unique), pas Postgres | Un seul écrivain, requêtes analytiques, rien à administrer ni à exposer. |
| Outil | dbt Core 1.11 + `dbt-duckdb`, pas dbt v2 | La v2 (moteur Rust, sortie en septembre 2026) est proposée par défaut à l'installation, mais la 1.x reste supportée, s'installe comme un paquet Python verrouillé par `uv`, et sa licence est Apache 2.0 sans ambiguïté. Projet écrit pour rester compatible v2 (`--select`, YAML strict). |
| Couches | `raw`/`meta` (Python) → `nettoye` → `metier`, plus `referentiel` (seeds) | Une raison de changer par couche ; la donnée brute n'est jamais altérée. Macro `generate_schema_name` pour des noms de schémas lisibles. |
| Nommage | Préfixes dbt (`stg_`, `int_`, `fct_`, `dim_`, `agg_`), colonnes dérivées en français, booléens en `est_` | Convention reconnue par tout data engineer, lisible pour un public français. |
| Lancement | `uv run feux-transform` (lit `.env`, passe les bons dossiers à dbt, coupe les statistiques d'usage) | `profiles.yml` est versionné car il ne contient aucun secret, seulement `env_var('DUCKDB_PATH')`. |
| Localisation | Extension `spatial` de DuckDB, jointure point dans polygone sur les contours des départements | Reste dans dbt et en SQL ; prépare la cartographie. |
| Référentiel géographique | « Contours administratifs » data.gouv.fr, millésime 2026, 100 m, ODbL, chargé par `feux-ref` dans `raw.ref_departements` | Source officielle. Fichier lourd et sous ODbL : téléchargé, pas versionné. Validé avant chargement, remplacé en une transaction, retéléchargé seulement si absent ou `--force`. |
| Régions | Seed `regions.csv` (18 codes Insee) | Petit, stable : versionné. |
| Harmonisation | Confiance en 3 classes (MODIS : seuils 30 / 80 du guide FIRMS), plateforme déduite du produit, `try_cast` partout | Une valeur illisible devient NULL au lieu de bloquer le pipeline ; l'étape 4 la signalera. |
| Faux feux | Maille de 0,01° ; site persistant si ≥ 4 jours distincts étalés sur ≥ 30 jours (paramètres dbt) | Les produits NRT n'ont pas la colonne `type` des archives. Deux seuils pour ne pas confondre un grand feu de plusieurs jours avec une usine. |
| Qualification | Signaler (`est_feu_probable`, `motif_exclusion`), ne pas supprimer | Filtrage vérifiable, règles modifiables, analyses futures libres. |
| Mesure | `nb_mailles_feu` (mailles touchées par jour, tous satellites) en plus de `nb_detections` | Le nombre de détections dépend du nombre de satellites en service ; les mailles permettent de comparer les années. |
| Saison | Début = 10 % du cumul annuel de mailles (VIIRS seul), fin = 90 %, année marquée complète d'après `meta.ingestion_windows` | Le « premier feu » est trop sensible à un événement isolé. |
| Incrémental | `int_detections_localisees` en incrémental sur `ingere_le` (`unique_key` = identifiant md5) ; le reste en vue / table complète | La jointure spatiale est le seul calcul coûteux. Le reste est instantané à l'échelle de la France et plus simple à raisonner en complet. |
| Tests | Tests unitaires dbt (harmonisation, sites persistants, saison), tests de données de base, test pytest de bout en bout sur une base fabriquée (2 départements rectangulaires), y compris l'incrémental | Trois niveaux : logique, données, enchaînement. |

**Problèmes rencontrés**

- *L'extension spatiale de DuckDB ne peut pas être téléchargée depuis l'environnement de développement* (réseau sortant restreint). Résolution : la logique non spatiale est testée localement ; le test de bout en bout s'exécute en CI, où la variable `FEUX_EXIGER_DBT=1` interdit de l'ignorer. Il est passé du premier coup en CI (57 tests).
- *Descriptions YAML refusées par dbt* : en français, « MODIS : Terra / Aqua » contient « deux-points + espace », que YAML lit comme une nouvelle clé. Résolution : mettre entre guillemets les descriptions qui en contiennent.
- *Le site persistant ne peut rien filtrer au début* : avec 10 jours d'historique, aucune maille n'atteint 30 jours d'étendue. Assumé et documenté : la règle devient efficace après un mois de collecte.

**Pour la suite**

- Après un changement du référentiel des départements : `uv run feux-transform build --full-refresh`.
- Étape 4 : fraîcheur des sources (par capteur, sur plusieurs jours), bornes (latitude, FRP), valeurs manquantes, et blocage de la publication.
- Brûlages agricoles et BDIFF : croisement avec l'occupation du sol et avec les feux déclarés.

**Problème : `uv sync` échoue sous Windows avec dbt Core 1.12 (2026-12-10)**

- Symptôme : `Failed to build dbt-core-experimental-parser==2.0.15`, `SSL: CERTIFICATE_VERIFY_FAILED ... unable to get issuer certificate` en téléchargeant `dbt_core_experimental_parser-2.0.15-py3-none-win_amd64.whl` depuis les *releases* GitHub de dbt-labs.
- Cause : dbt Core 1.12 dépend de `dbt-core-experimental-parser` (l'analyseur de la v2), publié sur PyPI **uniquement en sources**. Son script de construction télécharge le vrai binaire avec `urllib`, qui n'utilise pas le même magasin de certificats que `uv` ; sous Windows, la chaîne de certificats n'a pas pu être vérifiée. `uv`, lui, avait bien téléchargé tout le reste depuis PyPI. L'erreur était intermittente : le 4e lancement a réussi à construire le paquet.
- Deux solutions possibles, puisque relancer jusqu'à ce que ça passe n'en est pas une (la CI quotidienne échouerait au hasard) : contourner sur le poste (pointer `SSL_CERT_FILE` vers un magasin de certificats complet), ou ne pas dépendre de ce paquet.
- **Résolution :** `dbt-core>=1.10,<1.12`, soit dbt Core 1.11.17. On n'utilise aucune fonction propre à la 1.12. Raison de fond : un paquet qui télécharge un binaire pendant sa construction échappe au verrou `uv.lock` (l'empreinte du binaire n'est pas vérifiée), ce qui n'est pas acceptable pour un pipeline reproductible. Vérifié : plus aucun paquet du verrou n'est publié seulement en sources.
- Leçon : regarder ce que tire une mise à jour mineure. Un `uv lock` qui ajoute une dépendance inconnue mérite un coup d'œil.

**Premier lancement réel de dbt (2026-12-10, encore sous dbt 1.12)**

- `feux-ref` : **109** entités chargées en 1,1 s, et non 101. Le fichier des contours inclut les 8 collectivités d'outre-mer (codes 975, 977, 978, 984, 986 à 989).
- `feux-transform` : PASS=35, ERROR=1, SKIP=8. Le test `relationships` « chaque département a une région connue » a échoué sur ces 8 lignes, et dbt a sauté `dim_departements`, `dim_regions` et leurs tests au lieu de publier des dimensions incohérentes. Le test a fait son travail.
- Deuxième défaut trouvé au passage : `est_metropole` reposait sur « le code ne commence pas par 97 », ce qui aurait classé la Polynésie (987) en métropole et calculé sa surface en Lambert-93.
- **Résolution :** `stg_ref__departements` ne garde que les 96 départements métropolitains (codes à 2 caractères, 2A et 2B compris) et les 5 départements d'outre-mer ; `est_metropole` = code à 2 caractères. Le test de bout en bout contient désormais une collectivité d'outre-mer fictive, pour que ce cas reste couvert.
- `fct_detections` : **222** détections en France, dont **220** feux probables et **2** de confiance faible ; **0** site persistant, comme prévu avec 10 jours d'historique.

**Relance après correction, sous dbt 1.11.17**

- `feux-transform` : **PASS=44, ERROR=0, SKIP=0**, en 6 s environ.
- Rattachement spatial vérifié : sur les **335** détections ingérées, **222** tombent dans un département français et **113** hors de France (mer et pays voisins couverts par l'emprise rectangulaire). Elles restent dans `int_detections_localisees` avec `est_en_france = faux` et ne vont pas dans la couche métier. Un tiers de l'emprise est donc hors sujet pour la France : c'est le prix d'une emprise rectangulaire, mais c'est aussi ce qui rendra le passage au monde trivial.

## Étape 4 : qualité des données, bloquante (2026-12-10)

Explication détaillée : [docs/etape-4-qualite.md](docs/etape-4-qualite.md).

**Décisions**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Politique | **Bloquant** si la donnée est fausse ou le pipeline cassé ; **alerte** si elle est seulement suspecte | Un contrôle trop sévère bloque pour rien et finit ignoré. |
| Outils | 59 tests de données dbt (dont 5 en alerte) + 3 tests unitaires + 1 contrôle de fraîcheur. Génériques fournis, 6 génériques sur mesure (`transform/tests/generic/`), 3 singuliers | Pas de `dbt_utils` : six macros lisibles plutôt qu'un `dbt deps` qui télécharge à chaque environnement neuf. |
| Valeurs manquantes | `not_null` bloquant sur position, date, heure, instrument, plateforme, confiance, température ; FRP toléré jusqu'à 1 % de NULL (alerte) | Le `try_cast` de l'étape 3 transforme l'illisible en NULL : ces tests le rattrapent. |
| Doublons | Unicité de (plateforme, instant, latitude, longitude) | La clé brute n'empêche pas le même pixel d'arriver par deux produits (NRT puis archive). |
| Bornes | Physiques, pas statistiques (coordonnées, dates depuis 2000-11-01 et pas dans le futur, 150-800 K, 0-100 000 MW, pixel 0-10 km) | On cherche l'impossible, pas le rare. |
| Garde-fou | Au moins 30 % des détections de l'emprise en France (alerte) | Attrape une inversion latitude / longitude que rien d'autre ne verrait. À mettre à 0 pour le monde. |
| Cohérence | Faits = détections localisées en France ; somme de l'agrégat = feux probables | Une jointure qui perd ou duplique des lignes passe tous les tests par table. |
| Fraîcheur | Sur `meta.ingestion_runs` (pas sur les détections) : alerte après 30 h, blocage après 54 h | En hiver, une journée sans feu est normale ; une journée sans exécution ne l'est pas. |
| Capteur muet | Interrogé sans aucune détection pendant 7 jours alors que les autres en ont ≥ 50 : alerte ; 15 jours et ≥ 500 : blocage | Transforme l'avertissement de l'étape 2 (cas S-NPP) en contrôle, sans bloquer quand MODIS se tait en hiver. |
| Publication | `feux-publish` : fraîcheur, puis `dbt build`, puis export Parquet dans un dossier temporaire et bascule ; en cas d'échec, l'ancienne publication reste | `dbt build` remplace une table *avant* de la tester : le tableau de bord ne doit lire que l'export validé. |
| Manifeste | `manifest.json` publié avec les données : date, contrôles par statut, alertes, lignes par table | Le tableau de bord pourra afficher l'âge et l'état de ses données (prépare l'étape 7). |

**Problèmes rencontrés**

- *Le capteur muet bloquait à tort sur des données de test* : avec un seul seuil d'activité (50) pour les deux niveaux, la fenêtre de 15 jours accumule plus de détections chez les autres capteurs que celle de 7 jours, et le niveau bloquant se déclenchait avant l'alerte. Surtout, MODIS ne voit que 2 points en 10 jours sur la France en décembre : un blocage à 15 jours aurait arrêté la publication en plein hiver sans panne. Résolution : seuils d'activité séparés, 50 pour l'alerte, 500 pour le blocage.
- *Le nouveau contrôle a trouvé un défaut… dans mes propres données de test* : le test de bout en bout insérait des détections sans température de brillance, et le `not_null` sur `temperature_brillance_k` a fait échouer la CI. Le contrôle fonctionne : ce sont les données fictives qui ont été complétées.
- *API DuckDB 2.0* : `duckdb.sql(...).fetchone()` n'existe plus sur une relation ; il faut `fetchall()`. Rencontré dans un test.

**Premier lancement réel de la porte de qualité (2026-12-10)**

- Ingestion juste avant : 3 fenêtres, 39 lignes reçues, 0 nouvelle (journée déjà chargée), 5,4 s.
- `feux-publish` : fraîcheur **PASS** ; `dbt build` **PASS=71, WARN=1, ERROR=0** en 6,4 s.
- Une alerte `capteur_muet_alerte`, sans blocage (le niveau bloquant passe).
- **Problème : fausse alerte.** J'attendais MODIS, mais depuis le 2026-12-03 la base contient MODIS 2, NOAA-20 137, NOAA-21 111 détections. Le capteur en cause était **VIIRS S-NPP** : interrogé au premier lancement (fenêtres jusqu'au 10 décembre), puis retiré de la configuration. Le test considérait « interrogé » tout capteur ayant une fenêtre réussie dans la période, même s'il n'est plus demandé.
- **Résolution :** le test ne regarde plus que les capteurs interrogés lors de la **dernière ingestion terminée**. Deux tests de bout en bout couvrent les deux cas : capteur retiré (pas d'alerte) et capteur toujours interrogé mais muet (alerte).
- Leçon : un contrôle sur l'historique doit tenir compte des changements de configuration ; sinon il alerte sur une décision volontaire.
- Publié dans `data/publication/` : 101 départements, 18 régions, 222 détections, 40 lignes jour × département, 7 lignes région × année.
- Avertissement de `uv sync` : `build_system.requires = ["uv-build>=0.8,<0.12"]` n'incluait pas la version de `uv` installée sur le poste (plus récente). Borne relevée à `<0.14` (dernière version : 0.13.14). La borne haute reste utile : elle évite qu'une future version majeure du constructeur casse l'installation sans prévenir.
- Relance après correction : **PASS=72, WARN=0, ERROR=0** en 7,9 s ; publication identique (101 départements, 18 régions, 222 détections, 40 lignes jour × département, 7 lignes région × année).

## Étape 5 : orchestration et exécution quotidienne (2026-12-10)

Explication détaillée : [docs/etape-5-orchestration.md](docs/etape-5-orchestration.md).

**Décisions**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Orchestrateur | Dagster 1.13 + `dagster-dbt` | Natif sous Windows (Airflow 3.4 ne prend en charge que les systèmes POSIX : WSL2 ou conteneurs sous Windows), aucune base de métadonnées à installer, chaque modèle dbt devient un asset et chaque test un contrôle. |
| Modèle | Assets (données) plutôt que tâches | L'ordre se déduit des dépendances ; l'interface montre la lignée de l'API au dossier publié. |
| Ingestion | Un `multi_asset` qui produit 3 assets (détections, historique des exécutions, fenêtres) | dbt lit les trois tables ; Dagster interdit que deux sources dbt pointent vers le même asset. |
| Échec d'ingestion | Total : arrêt du job. Partiel : avertissement, la suite décide | La fraîcheur et le capteur muet (étape 4) sont faits pour juger un échec partiel. |
| Exécution | `in_process_executor` | DuckDB n'accepte qu'un processus écrivain ; l'ingestion et le référentiel écriraient en parallèle. |
| Chemin de la base | `DUCKDB_PATH` converti en absolu au chargement | `dagster-dbt` lance dbt depuis `transform/` : un chemin relatif y désignerait une autre base. |
| Planification locale | 7 h heure de Paris, **désactivée par défaut** | L'exécution de référence est sur GitHub Actions ; éviter deux pipelines concurrents sans le vouloir. |
| Exécution quotidienne | Workflow GitHub Actions à 05:17 UTC + lancement manuel, même commande qu'en local (`dagster job execute`) | Rien ne tourne depuis un poste personnel ; un seul code testé, lancé et planifié. Minute « impaire » pour éviter les retards de l'heure pile. |
| Persistance | **Release GitHub `donnees`** (choix de Titouan parmi release, artefact, branche de données) : base compressée, remplacée à chaque exécution | Gratuit, sans expiration, dépôt léger. Les artefacts expirent après 90 jours, une branche de données grossirait le dépôt à chaque commit. |
| Sauvegarde | Toujours, même si un contrôle bloque ; jamais si la restauration a échoué | Les données brutes nouvelles sont bonnes ; ne jamais écraser l'historique par une base vide. |
| Secret | `FIRMS_MAP_KEY` en secret du dépôt, transmis à la seule étape qui l'utilise | Dépôt public. |
| Garde-fous | `concurrency` (pas deux exécutions en même temps), `timeout-minutes: 30` | Une exécution manuelle pendant la planifiée écraserait la même sauvegarde. |

**Problèmes rencontrés**

- *`from __future__ import annotations` casse Dagster* : avec les annotations différées, Dagster ne reconnaît plus le type `AssetExecutionContext` du paramètre `context` et refuse la définition. Retiré de ce module uniquement.
- *Deux sources dbt vers le même asset* : la première version reliait `firms_detections` et `ingestion_windows` au même asset Dagster, ce que `dagster-dbt` refuse. Résolution : l'ingestion produit trois assets distincts.
- *Clés d'assets dbt préfixées par le schéma* (`metier/fct_detections`) : les dépendances de la publication ont été corrigées en conséquence, et un test vérifie qu'elle attend bien les 5 tables métier.
- *Vérification du code de sortie* : sans clé FIRMS, `dagster job execute` renvoie bien 1, ce qui rend l'exécution GitHub Actions rouge.
- *Avertissements en CI* : 6 `DeprecationWarning` viennent de `dagster-dbt` lui-même (`AssetExecutionContext.op`), pas de notre code. À revoir lors d'une mise à jour de `dagster-dbt`.
- *Limite connue* : sur un dépôt public, GitHub désactive les workflows planifiés après 60 jours sans activité (il prévient par courriel).

**Premier lancement local du job Dagster (2026-12-11, 00:01 heure de Paris)**

- `uv run dagster dev`, puis « Materialize all » sur `pipeline_quotidien` : statut **Success**, en **48 s**, pour l'ensemble de la chaîne (ingestion, référentiel, modèles et contrôles dbt, publication).

**Premier lancement sur GitHub Actions : échec (2026-12-10, exécution 48669375272)**

- Symptôme : l'étape Dagster échoue en 44 s. `dbt build` : PASS=59, ERROR=1, SKIP=12 ; erreur `IO Error: No files found that match the pattern "transform/seeds/regions.csv"`. La publication n'a pas été exécutée (porte de qualité respectée), la base a quand même été sauvegardée (voulu : l'ingestion avait réussi).
- Cause : sur une machine neuve, il n'y a pas encore de manifeste dbt ; le module d'orchestration le génère au chargement avec `--project-dir transform`, un chemin **relatif**. dbt l'enregistre tel quel dans le manifeste (`root_path: transform`). Ensuite, `dagster-dbt` relance dbt depuis le dossier `transform/` lui-même : le seed est cherché dans `transform/transform/seeds/`. En local et dans les tests, le manifeste existait déjà avec un chemin absolu (généré par `dagster dev`), d'où un échec visible seulement sur une machine neuve.
- **Résolution :** `feux-transform` passe toujours des chemins **absolus** à dbt. Test de régression : le manifeste doit contenir un chemin absolu.
- Au passage : avertissement « Node.js 20 obsolète » sur les actions. Mise à jour vers `actions/checkout@v6`, `astral-sh/setup-uv@v8.0.0` (la v8 ne publie plus d'étiquette `v8` flottante, d'où la version complète) et `actions/upload-artifact@v7`.
- La sauvegarde après un échec est sans risque pour l'historique : elle n'a lieu que si la restauration a réussi (ou au tout premier lancement), et le contenu sauvegardé est la base restaurée plus les nouvelles données brutes. Ce premier lancement a donc créé la release `donnees` avec 10 jours de données.
- Leçon : tester « depuis une machine neuve ». Un environnement de développement garde des fichiers générés (ici le manifeste) qui masquent ce genre de problème.

**Après le correctif : succès sur GitHub Actions (2026-12-10, exécution 48670481151)**

- Une deuxième exécution lancée avant le merge du correctif (48670237074, commit `e88f5d2`) a échoué de la même façon. C'est attendu, puisqu'elle tournait encore sur l'ancien code.
- Après le merge, l'exécution 48670481151 réussit, avec un job de **31 s**, dont 18 s pour l'étape Dagster. La base est restaurée depuis la release, l'ingestion prend 3,9 s, `dbt build` donne **PASS=72 WARN=0 ERROR=0** en 2,7 s, la fraîcheur passe, et la publication prend 0,5 s.
- Sauvegarde : `feux.duckdb.gz` fait **3,4 Mo** dans la release `donnees`. L'artefact `publication` fait 0,9 Mo et il est conservé 30 jours.
- Le run quotidien planifié (05:17 UTC) prend le relais à partir de maintenant.

## Étape 6 : tableau de bord statique sur GitHub Pages (2026-12-10)

Explication détaillée : [docs/etape-6-tableau-de-bord.md](docs/etape-6-tableau-de-bord.md).

**Décisions**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Outil | **Générateur Python** (Jinja2 + Plotly), choisi par Titouan parmi Evidence.dev, Observable Framework et Python | Evidence classique n'a plus de version depuis février 2026 et son successeur (Evidence Core, août 2026) vise Docker et les requêtes en direct. Observable Framework ajoute Node.js et n'a publié qu'une version en 2026. En Python, on garde le même langage, pytest et ruff. |
| Source des données | Uniquement `data/publication/` (Parquet + manifeste), ouvert dans un DuckDB en mémoire | Le site n'affiche que des données qui ont passé la porte de qualité. Les pages écrivent du SQL, comme dans Evidence. |
| Séparation | Les fonctions de page calculent, les gabarits affichent | Tous les calculs sont testables sans lire de HTML. |
| Gabarits | `autoescape` + `StrictUndefined` | Pas d'injection par un nom, et une variable oubliée fait échouer la génération au lieu d'afficher un vide. |
| Mesure | Mailles-jours en feu (feux probables) | Indépendante du nombre de satellites (décision de l'étape 3). |
| Questions sans réponse | Affichées comme telles (saison : il faut 2 années complètes ; BDIFF : pas encore intégrée) | Un graphique tracé sur 10 jours aurait l'air d'une réponse et serait trompeur. |
| Carte | Contours simplifiés en Python (Douglas-Peucker, 0,004°) | Page d'accueil de 468 Ko avec la carte. Pas besoin de l'extension spatiale pour générer le site. |
| Ressources | Plotly copié dans le site, aucun CDN, aucun cookie, aucun traceur | Dépôt public et aucune donnée personnelle : les visiteurs ne sont exposés à aucun tiers. |
| Mise en ligne | GitHub Pages par `upload-pages-artifact@v5` + `deploy-pages@v5`, dans un job séparé qui ne démarre que si le pipeline a réussi | Seul ce job reçoit les droits Pages. Si un contrôle bloque, le site de la veille reste en ligne. |
| Données téléchargeables | Les 5 Parquet + le manifeste sont copiés dans `donnees/` | Ouverture des données, et base pour de futures analyses. |
| Thème | Clair uniquement | Plotly fige les couleurs dans chaque figure. Un thème sombre propre demanderait de redessiner les graphiques en JavaScript. Écarté pour l'instant. |

**Problèmes rencontrés**

- *`group by all` refusé par DuckDB* : une expression mélangeait un agrégat et une colonne non agrégée (`sum(...) * 10000 / superficie_km2`). Résolution : un `group by` explicite.
- *Clé `manifeste` en double* : elle était passée à la fois par le contexte commun et par la page « Méthode ». Résolution : un seul endroit (le contexte commun).
- *Requête cachée vers le CDN de Plotly*, trouvée en ouvrant le site dans un navigateur headless sans accès à Internet : même avec un fond invisible, une carte Plotly télécharge `world_110m.json`. Résolution : un fichier local vide, servi avec le site (`topojsonURL: "./"`).
- *Graphique qui déborde de sa colonne* : Plotly dessine la figure pendant le chargement, avant que la grille CSS ait fixé la largeur des colonnes. Résolution : `min-width: 0` sur les colonnes, et un redimensionnement des graphiques à l'événement `load`.
- *Étiquettes des barres en format anglais (19.8) et coupées* : le texte était formaté en Python, sans les séparateurs français de Plotly. Résolution : `texttemplate` (qui respecte `separators=", "`) et 18 % de marge à droite de l'axe.
- *Vérification sur les vraies données* : la base du run quotidien (release `donnees`) a été téléchargée, ses tables métier exportées, puis le site généré. 4 pages ; 220 feux probables, 112 mailles-jours, 18 départements touchés sur 101, du 1er au 10 décembre 2026. En tête : Provence-Alpes-Côte d'Azur (63 mailles-jours, 19,89 pour 10 000 km²), portée par les Bouches-du-Rhône (57).

**Tests** : 17 nouveaux tests (`tests/test_tableau.py`). Suite complète en local : 85 réussis et 9 ignorés (les tests spatiaux, qui tournent en CI).

**Première mise en ligne (2026-12-10, exécution 48672648241)**

- Après le merge et l'activation de GitHub Pages (Source : GitHub Actions), le run quotidien a réussi. Le job `pipeline` a pris 43 s (génération du site comprise) et le job `deploiement` 18 s.
- Le tableau de bord est en ligne sur https://spoof1052.github.io/feux-pipeline/

## Étape 6 bis : correctifs après la première mise en ligne (2026-12-10)

Retours de Titouan sur le site en ligne, et choix faits sur les cartes de décision.

**Décisions**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Saison des feux | **Profil mois par mois + début de saison mesuré sur la saison estivale (juin à octobre)**, choisi par Titouan parmi : profil + été, profil seul, garder et expliquer | En France, les feux ont lieu toute l'année (écobuage en fin d'hiver, incendies en été). Un seuil sur l'année civile mélange deux pics. |
| Nouveau modèle | `agg_feux_mois_region` (région × mois, avec jours collectés et `est_mois_complet`) | Base de la carte de chaleur, et réutilisable pour des analyses futures. |
| Couverture | Macro `jours_couverts()` partagée par les deux modèles | La même logique ne doit pas être copiée deux fois. |
| Carte des points | Chaque détection des 30 derniers jours, dessinée comme son **pixel au sol** (taille fournie par FIRMS), avec une info-bulle | Le feu est quelque part dans le pixel : un point seul donnerait une fausse impression de précision. |
| Fond de carte | **IGN Géoplateforme** (plan IGN + photos aériennes), choisi par Titouan parmi IGN, OpenFreeMap et aucun fond externe | Service public, gratuit, sans clé ni cookie. Les photos aériennes montrent ce qui brûle. Contrepartie : c'est la seule ressource externe du site. |
| Taille des pixels | `taille_pixel_scan_km` et `taille_pixel_trace_km` ajoutés à `fct_detections`, avec un test de bornes (0,1 à 6 km) | Ils étaient déjà dans la couche nettoyée ; la carte en a besoin. |

**Problèmes rencontrés**

- *Les nombres des fichiers Parquet de test arrivent en `DECIMAL`* : le calcul de l'empreinte du pixel échouait (`Decimal - float`). Résolution : conversion explicite en `float` dans la page de la carte.
- *La carte MapLibre lève une erreur quand les tuiles ne se chargent pas* (navigateur de test sans accès à l'IGN). Ce n'est pas un défaut du site, mais le script de capture d'écran doit l'ignorer pour vérifier le dessin des pixels.
- *Découverte grâce à la carte* : 81 des 144 détections des Bouches-du-Rhône tombent sur trois mailles de Fos-sur-Mer (zone industrielle), vues presque chaque jour depuis le 1er décembre. La règle « site persistant » (4 jours sur au moins 30 jours) ne peut pas les écarter avec 10 jours d'historique. Provence-Alpes-Côte d'Azur est donc en tête du classement à cause d'une aciérie. Question posée à Titouan : comment écarter plus vite ces sites.

**Vérifications** : les modèles modifiés ont été reconstruits sur une copie de la vraie base (PASS=29 de `fct_detections` jusqu'aux agrégats). Site régénéré : la saison estivale est vide (aucune donnée de juin à octobre), la carte de chaleur a une seule colonne (décembre 2026, incomplet), et la carte montre 222 détections. Suite de tests en local : tous réussis, sauf les tests spatiaux, ignorés ici et exécutés en CI.

**Sites industriels : registre IREP (2026-12-10)**

| Sujet | Choix | Pourquoi |
|---|---|---|
| Méthode | **Croiser avec un registre public de sites industriels**, choisi par Titouan parmi : seuil de 6 jours, registre, attendre 30 jours | Plus juste qu'un seuil : on sait ce qu'est le site. |
| Source | Registre français des émissions polluantes (IREP, Géorisques / INERIS, Licence Ouverte), archive mise à jour en septembre 2026 | Liste les gros émetteurs industriels avec leurs coordonnées. La base ICPE a été écartée : fichier géographique de 2021, et des milliers de petites installations sans source de chaleur. |
| Lecture | Détection du fichier, du séparateur, de l'encodage et des noms de colonnes ; arrêt avec la liste des colonnes trouvées si une colonne manque | Le format de l'archive n'est pas documenté de façon stable. |
| Coordonnées | Lambert-93 converti en WGS 84 en Python (formules IGN) | Pas besoin de l'extension spatiale. Vérifié par l'origine de la projection et des allers-retours. |
| Règle | Maille à moins de 2 km d'un établissement **et** vue chaude au moins 3 jours | Un feu isolé près d'une usine reste compté. |
| Échec de chargement | Non bloquant (avertissement Dagster + test dbt « warn » si le registre est vide) | La règle statistique reste active ; ne pas bloquer la publication pour une source secondaire. |

**Problèmes rencontrés**

- *Impossible d'ouvrir l'archive IREP depuis l'environnement de développement* (data.gouv.fr y est bloqué). Je n'ai pas pu lancer une sonde temporaire en CI pour lire sa structure : l'action a été refusée. D'où un chargement tolérant, testé sur des archives fabriquées (3 séparateurs, Windows-1252, dossiers par année, colonne EPSG absente). La structure réelle sera confirmée au premier `feux-ref` de Titouan.
- *Simulation sur la vraie base* : avec un seul établissement fictif placé à Fos-sur-Mer (43,44 ; 4,88), 130 des 222 détections passent en « site industriel », et Provence-Alpes-Côte d'Azur tombe de 63 à 14 mailles-jours. L'Occitanie passe en tête (30). Ces chiffres sont **simulés**. Les vrais chiffres viendront du registre complet.
- *Manifeste dbt périmé* : un test d'orchestration échouait (clé inconnue) parce que le manifeste datait d'avant le nouveau modèle. Il se régénère au `dbt parse`, et la CI part toujours d'une machine neuve.

**Sites industriels : premier chargement réel et correctif (2026-12-11)**

- `feux-ref` chez Titouan : **9 526 sites industriels** chargés depuis `2019/etablissements.csv`. Ont été ignorées 77 lignes dans une autre projection (outre-mer) et 151 lignes hors de la métropole. `feux-publish` : PASS=89 WARN=0 ERROR=0.
- *L'archive ne contient que 2019.* J'ai lu l'archive directement, avec l'accord de Titouan (accès en lecture à son dossier) : 8 fichiers, tous dans `2019/`. Les colonnes sont `identifiant ; nom_etablissement ; … ; coordonnees_x ; coordonnees_y ; code_epsg ; … ; libelle_eprtr`, en Windows-1252, avec des coordonnées déjà en EPSG:4326 pour 9 333 sites (193 en Lambert-93). Le chargement tolérant les a reconnues sans modification. Limite notée dans la doc : liste de 2019.
- *Comptage maille par maille insuffisant* : avec la première version de la règle (3 jours dans la même maille), 135 détections étaient écartées, mais la chaleur d'une grande usine se déplace d'une maille à l'autre selon les jours. Résolution : compter les jours d'activité autour de l'établissement, toutes mailles à moins de 2 km confondues. Résultat : **143 des 222 détections** écartées (4 établissements, tous autour de Fos et de l'étang de Berre). Occitanie en tête (30 mailles-jours), puis Hauts-de-France (8) et PACA (7, contre 63 avant).
- La zone industrielle de Dunkerque n'est pas écartée : elle n'a été vue chaude que 2 jours sur 10, ce qui ne la distingue pas d'un feu. La règle statistique la rattrapera si elle continue.

## Étape 6 ter : direction artistique « nuit » (2026-12-11)

| Sujet | Choix | Pourquoi |
|---|---|---|
| Portée | **Thème nuit sur tout le site**, choisi par Titouan. Les autres options étaient : ajouter une vue réseau, ou ne restyler que la carte | Donne l'effet visuel de la carte de Bouchaid sans inventer de liens. Une vue réseau aura plus de sens avec l'historique FIRMS. |
| Communautés | **Épisodes de feu** : composantes connexes des mailles-jours voisines (2 mailles, 1 jour), calculées dans dbt par une requête récursive | C'est l'équivalent honnête des communautés de Bouchaid pour des données géographiques. Testé (test unitaire, test de conservation). |
| Couleurs | 4 couleurs d'épisodes au plus, les autres en gris clair | Vérifié avec un outil de contrôle des couleurs : au-delà de 4, deux épisodes deviennent indiscernables pour un daltonien. |
| Noms sur la carte | Posés en HTML et recalés à chaque déplacement | Le texte MapLibre demande des polices hébergées ailleurs, soit une ressource externe de plus. |
| Fond de carte | Plan IGN en niveaux de gris, à la luminosité inversée, plus les contours des départements | L'IGN n'a pas de plan sombre en tuiles images. |

**Problèmes rencontrés**

- *Texte sur la carte refusé par MapLibre* (« text-field requires a style glyphs property »). Résolution : des noms en HTML au-dessus de la carte, plutôt qu'un serveur de polices externe.
- *Le bouton actif du menu Plotly reste blanc, et son texte devient illisible sur le thème sombre.* L'option `activecolor` n'existe pas pour ces menus. Résolution : un menu déroulant, dont l'en-tête affiche le fond choisi, et une règle CSS qui garde les boutons sombres.
- *Palette* : un premier essai à 6 couleurs très lumineuses échouait sur 3 contrôles (luminosité trop forte, jaune et orange confondus pour un daltonien, vert et jaune trop proches même sans daltonisme). Résolution : 4 couleurs ramenées dans la bande de luminosité conseillée.

**Vérifications** : modèles reconstruits sur une copie de la vraie base (PASS=49). Résultat : 77 feux probables, 56 mailles-jours, 35 épisodes. Site régénéré et vérifié en captures d'écran (sans les tuiles IGN, inaccessibles depuis l'environnement de développement). Tests et ruff au vert ; les tests spatiaux tournent en CI.

## Étape 7 : observabilité (2026-12-11)

| Sujet | Choix | Pourquoi |
|---|---|---|
| Où enregistrer | Deux tables dans la base DuckDB : `meta.pipeline_etapes` (une ligne par étape) et `meta.resultats_dbt` (copie de `run_results.json`) | La base est déjà sauvegardée chaque jour dans la release : l'historique survit aux machines jetables de GitHub Actions et s'interroge en SQL. |
| Comment | Un gestionnaire de contexte `observabilite.etape(...)` : il écrit « en cours » à l'entrée, puis le statut final, ou « echec » sur exception (relancée) | Une étape coupée net reste visible ; l'observabilité ne masque jamais une erreur. Le même code sert dans Dagster et dans `feux-publish`. |
| Deux statuts d'échec | `bloque` (un contrôle a arrêté la publication exprès), `echec` (erreur inattendue) | Ce ne sont pas les mêmes problèmes : l'un est le système qui fonctionne, l'autre le système qui casse. |
| Raconter | 3 modèles dbt (schéma `observabilite`) : exécutions, détections par capteur et par jour, historique des contrôles ; publiés et affichés sur une page « Santé du pipeline » | Même chaîne que les données : testés, documentés, publiés. |
| Fraîcheur réelle | Âge de la détection la plus récente à la fin de chaque ingestion, et un contrôle non bloquant « aucune publication depuis 48 h » | Le pipeline peut réussir avec des données qui vieillissent. |
| Prévenir | Rapport Markdown (`feux-rapport`) sur la page du run, et une issue `alerte-pipeline` ouverte au premier échec, commentée ensuite, fermée au retour à la normale | Gratuit, sans service tiers ni secret supplémentaire, avec un historique des pannes. |
| Écartés | Grafana / Prometheus, service de supervision externe, démon Dagster, journaux JSON | Serveur à exposer, ou compte et secret de plus, pour une exécution par jour. |

**Problèmes rencontrés**

- *Les modèles d'observabilité sont construits pendant l'exécution qu'ils décrivent* : l'exécution en cours y est forcément « incomplete », et ses contrôles ne sont pas encore enregistrés. Résolution : le manifeste publié reprend le `run_id`. Le site reconnaît ainsi l'exécution courante, l'affiche « publiée », et lit ses contrôles dans le manifeste.
- *Un capteur retiré (VIIRS S-NPP) apparaissait comme un capteur à zéro* sur le graphique, comme s'il était en panne : la première ingestion l'avait interrogé sur toute la période. Résolution : colonne `est_capteur_actif`, vraie pour les capteurs demandés lors de la dernière ingestion.
- *Nom des tests dans `run_results.json`* : l'identifiant d'un test générique se termine par une empreinte (`test.feux.not_null_x.6a5c...`). Prendre le dernier segment donnait l'empreinte au lieu du nom. Résolution : le nom est le 3e segment, sauf pour les tests unitaires (`unit_test.feux.<modèle>.<nom>`).
- *Test unitaire dbt refusé* (« Set operations can only apply to expressions with the same number of result columns ») : les lignes attendues n'avaient pas toutes les mêmes colonnes. Résolution : mêmes colonnes sur chaque ligne attendue, `null` compris.
- *Le menu du site passait sur deux lignes* avec six pages. Résolution : un libellé de menu court (« Santé », « Méthode »), le titre complet restant celui de la page.

**Vérifications** : la chaîne a été simulée sur une copie de la vraie base, avec trois exécutions de `feux-publish` (les modèles spatiaux sont exclus, car l'extension n'est pas disponible dans l'environnement de développement). Les trois étapes sont enregistrées, 89 contrôles réussis, et le rapport Markdown et la page « Santé du pipeline » sont générés. Tests et ruff au vert en local. Les tests spatiaux et le job Dagster complet tournent en CI.

## Étape 8 : architecture, README et fiche portfolio (2026-12-11)

| Sujet | Choix | Pourquoi |
|---|---|---|
| Schéma | Mermaid dans le README : un nœud par décision d'architecture, et une seule bifurcation, la porte de qualité. Le graphe dbt complet est dans `docs/etape-8-architecture.md` | GitHub le dessine directement, et il se modifie dans le même commit que le code. |
| README | Réorganisé en cinq questions (problème, architecture, lancement, résultats chiffrés, limites), en français puis en anglais | C'est l'ordre dans lequel un lecteur se les pose. |
| Chiffres | Seulement des mesures : base de production (release `donnees` du 11/12), historique GitHub Actions, journal, `pytest --collect-only`, `dbt ls` | Règle du projet. La tendance de saison et le taux de détection BDIFF n'existent pas encore : ils n'apparaissent pas. |
| Fiche portfolio | `docs/portfolio/feux-pipeline.fr.md` et `.en.md`, avec le frontmatter demandé ; `order: 1` à ajuster selon le portfolio | Mêmes chiffres que le README, chacun avec sa source dans la doc de l'étape. |

**Vérifications**

- Le schéma Mermaid a été rendu avec Mermaid 11 avant le commit. Une première version faisait se croiser les libellés « restaurée » et « sauvegardée » : je les ai réunis en un seul lien à double sens.
- Les chiffres ont été recomptés sur la base de production téléchargée depuis la release. Résultat : 335 détections brutes, 222 en France, 143 écartées comme sites industriels, 2 pour confiance faible, 77 feux probables, 56 mailles-jours, 35 épisodes, 18 départements, et 9 526 établissements IREP.
- Durées GitHub Actions :

  | Run | Job du pipeline | Mise en ligne |
  |---|---|---|
  | 48670481151 | 31 s | |
  | 48672648241 | 43 s | 18 s |
  | 48681360855 | 55 s | 12 s |

  La base compressée fait 4 398 970 octets.

**Schéma d'architecture redessiné (2026-12-11)** : à la demande de Titouan, le schéma Mermaid reprend la direction artistique « nuit » du site. Il a un fond bleu nuit, une couleur par rôle (sources, transformations, stockage, publication, alerte), des icônes et une porte de qualité en hexagone orange. Il a été rendu avec Mermaid 11 sur fond clair et sur fond sombre, car GitHub affiche le README dans les deux thèmes. Deux problèmes corrigés au rendu :
- les libellés des flèches étaient illisibles, écrits en sombre sur un fond sombre : la couleur du texte est maintenant fixée lien par lien ;
- sur le thème clair de GitHub, une partie du schéma apparaissait sur fond blanc : tout le schéma est maintenant placé dans un cadre sombre.

## Audit complet et corrections (2026-12-11)

Audit de tout le projet (sécurité, normes de code, justesse de ce qu'affiche le site), avec une grille de 100 points fixée avant de noter. Rapport, grille et notes : [`docs/audit/audit.md`](docs/audit/audit.md). Note initiale : **66 / 100**.

| Problème trouvé | Correction | Pourquoi |
|---|---|---|
| Le 1er « épisode de feu » de la carte était la zone des hauts-fourneaux de Dunkerque (6 détections de nuit, à 1,4 km de sites IREP), vue chaude 2 jours sur 10 : sous le seuil de 3 jours de la règle industrielle | `site_industriel_min_jours` passe de 3 à 2 | Simulé d'abord sur la base de production : seules les 11 détections de Dunkerque basculent, aucun autre feu. Les Hauts-de-France passent de 8 à 1 maille-jour. |
| « 18 départements touchés sur 101 » : le dénominateur comptait l'outre-mer, hors de la zone interrogée | Dénominateur limité à la métropole (96) | |
| La carte annonçait « les 30 derniers jours » avec 10 jours de données ; la carte de chaleur affichait 0 pour un mois non collecté | Jours réellement montrés ; case vide si aucune collecte | « Pas de données » n'est pas « pas de feu ». |
| La page Méthode présentait comme actives des règles qui ont besoin de recul (30 jours pour les sites persistants) | Encadré « Ces deux règles ont besoin de recul » | Limite dite honnêtement. |
| Un message d'erreur était publié tel quel (page Santé, release publique, issue) : une URL de l'API y aurait exposé la clé FIRMS | `masquer_secrets()` avant tout enregistrement | Défense en profondeur. |
| Jeton GitHub en écriture visible de toutes les étapes, actions épinglées par étiquette, pas de CSP | `GH_TOKEN` par étape, `persist-credentials: false`, actions épinglées par SHA, Dependabot, CSP par empreinte de script | Moindre privilège ; une étiquette peut être déplacée par son auteur ; un script injecté ne s'exécuterait pas. |
| Porte de qualité écrite deux fois, celle de Dagster non testée ; types non vérifiés | Une seule implémentation (`verifier_fraicheur`, `publier`), testée via Dagster ; `mypy` en CI ; pre-commit | L'exigence « un échec bloque la publication » est maintenant testée là où elle tourne. |

**Problèmes rencontrés**
- *L'extension spatiale de DuckDB ne se télécharge pas dans l'environnement de l'audit* : les modèles dbt n'ont pas pu être reconstruits localement. Résolution : effets du nouveau seuil simulés en SQL sur la base de production, et tests dbt de bout en bout laissés à la CI (`FEUX_EXIGER_DBT=1`).
- *La CSP doit laisser passer la carte* (MapLibre crée un worker en mémoire) : `worker-src blob:` ; vérifié dans Chromium, aucune violation sur les six pages et un script injecté bloqué.

## Étape 9 : remonter l'historique aussi loin que possible (2026-12-11)

Demande de Titouan : récupérer les 3 dernières années, puis « remonte le plus loin possible ». L'archive FIRMS couvre la France depuis novembre 2000 (MODIS) et 2012 (VIIRS). Détails : [`docs/etape-9-historique.md`](docs/etape-9-historique.md).

| Décision | Choix | Pourquoi |
|---|---|---|
| Source de l'historique | Archive SP de chaque satellite, puis NRT après sa dernière date. Dates lues dans l'API `data_availability` au lancement | L'archive est retraitée et définitive. Le NRT ne couvre que les mois récents. Les dates bougent chaque mois : rien en dur. |
| Satellites | MODIS (Terra/Aqua), VIIRS S-NPP, NOAA-20, NOAA-21 | « Le plus loin possible » : S-NPP est le seul VIIRS avant 2018, même s'il n'est plus produit. |
| Quota | Une transaction comptée par jour demandé, 4 000 par 10 minutes glissantes | La doc dit seulement qu'une requête de plusieurs jours « peut compter pour plusieurs ». Mieux vaut attendre que se faire couper. |
| Reprise | Une fenêtre déjà chargée n'est jamais redemandée ; une fenêtre en échec n'arrête pas le rattrapage | ~1 800 requêtes : une coupure est probable. On relance la même commande. |
| Doublons NRT / archive | Vue `int_detections_retenues` : par satellite et par jour, l'archive remplace tout le NRT si elle est chargée | Les deux versions ne sont pas identiques au pixel près : impossible de les apparier ligne à ligne. Une vue, pour que la règle s'applique aussi quand l'archive arrive après le NRT. |
| Sites persistants | Règles statistique et IREP comptées par année civile | Sur 25 ans, une parcelle écobuée chaque hiver dépassait « 4 jours sur 30 jours » et toutes ses détections étaient écartées. |
| Début de saison | Calculé séparément pour MODIS et VIIRS, pente en jours par décennie à partir de 10 saisons | Additionner les deux ferait apparaître une fausse hausse en 2012, à l'arrivée de VIIRS. Deux séries homogènes qui concordent, c'est un constat solide. |
| Épisodes | Propagation d'étiquettes (`with recursive ... using key`) au lieu de suivre tous les chemins | L'ancienne requête coûtait le carré de la taille d'un épisode. |
| Lancement | Champ « historique_depuis » sur le workflow quotidien (lancement manuel), délai porté à 5 h 30 dans ce cas | La base de production est dans la release et la clé est un secret du dépôt : rien à faire tourner chez soi. |

**Problèmes rencontrés**
- *La première version de l'algorithme d'épisodes ne passe pas à l'échelle.* J'ai mesuré sur 227 000 mailles-jours synthétiques (150 000 feux isolés, et 40 épisodes d'environ 1 800 mailles-jours). La propagation d'étiquettes prend 2 secondes. J'ai vérifié sur la base de production que les épisodes sont identiques à ceux de l'ancienne version, sur les 49 mailles-jours, un par un.
- *L'API FIRMS n'est pas joignable depuis l'environnement de développement.* Aucune vraie date de disponibilité ni aucun volume n'a donc pu être mesuré avant le lancement. Résolution :
  - le code lit les dates au moment du lancement ;
  - `feux-historique --simulation` affiche le vrai plan sans rien télécharger ;
  - les chiffres du README seront mis à jour après le rattrapage, avec les mesures réelles.
- *Un rattrapage aurait faussé les contrôles « dernière ingestion ».* Sans précaution :
  - l'archive SP, sans détection récente, passait pour un capteur muet ;
  - un rattrapage récent masquait une ingestion quotidienne arrêtée.

  Résolution : le run_id du rattrapage contient `-historique-`. La macro `est_ingestion_quotidienne()` l'exclut de la fraîcheur, du test « capteur muet », de « dernière ingestion réussie » et des capteurs actifs de la page Santé.

**Dependabot et dbt Core 1.12 (2026-12-11)** : la PR Dependabot #13 remontait dbt-core à 1.12.8, et ramenait donc `dbt-core-experimental-parser`, publié seulement en sources (problème du 2026-12-10). Sa CI était verte, parce que le téléchargement réussit sous Linux. Mais il échappe toujours au verrou. Correction : `.github/dependabot.yml` ignore maintenant dbt-core 1.12 et plus, et #13 est à fermer. Dependabot reproposera Plotly 7 et mypy 2 sans dbt.

**Étape 9 : premier rattrapage en échec (2026-12-11)**
- Symptôme : le run 48691574211 a échoué après 44 minutes. 1 917 fenêtres sur 1 919 ont été refusées, toutes avec `HTTP 400 : Invalid day range. Expects [1..5].` L'issue d'alerte #17 a été ouverte automatiquement.
- Cause : la documentation de l'API area annonce 1 à 10 jours par requête, mais l'API n'en accepte que 5. L'ingestion quotidienne n'était pas touchée, car elle demande 5 jours par défaut. Le rattrapage demandait 10 jours, la limite documentée.
- Résolution :
  - `MAX_DAY_RANGE = 5` ;
  - arrêt du rattrapage après 10 refus d'affilée. Sinon, une erreur systématique dépense le quota et des heures pour rien.

  Fenêtres de 5 jours : environ 3 840 requêtes au lieu de 1 920, pour le même nombre de jours.
- Leçon : je m'étais fié à la documentation pour une limite que je ne pouvais pas tester (l'API est bloquée dans mon environnement). Un premier essai sur une petite période (`--depuis ... --jusqu-a ...`) l'aurait révélée en une minute. Il faut le faire avant tout lancement long.

**Étape 9 : deuxième rattrapage arrêté par le quota (2026-12-11)**
- Symptôme : le run 48768868586 a chargé 489 fenêtres, soit 33 543 détections, en 6 minutes. Ensuite, 10 refus d'affilée `HTTP 400 : Exceeding allowed transaction limit.` ont arrêté le rattrapage, comme prévu par le correctif précédent.
- Causes :
  - FIRMS compte plus d'une transaction par jour demandé : environ 2 450 jours ont suffi à dépasser 5 000 transactions, en comptant aussi les essais locaux ;
  - le quota dépassé arrive en HTTP 400, que le client prenait pour une erreur définitive.
- Résolution :
  - budget ramené à 2 000 jours par 10 minutes ;
  - « Exceeding » reconnu dans une réponse 4xx comme un dépassement de quota ;
  - le rattrapage attend alors 10 minutes avant de réessayer, jusqu'à 4 fois.

  Les fenêtres déjà chargées sont gardées.

**Étape 9 : troisième rattrapage réussi, et premiers résultats sur 26 ans (2026-12-11)**
- Résultat : le run 48783613704 a chargé 3 343 fenêtres sans aucun échec, soit 794 772 lignes nouvelles, et sauté les 495 fenêtres déjà présentes. Il a duré 1 h 22, dont environ 40 minutes de pauses imposées par le quota. Le pipeline a ensuite tourné en 76 s (dbt : 123 contrôles passés), et la base pèse 185 Mo (103 Mo compressée).
- Volume : 829 177 détections du 1er novembre 2000 au 11 décembre 2026, dont 412 406 en France. 147 454 sont des feux probables, soit 89 196 mailles-jours en 52 153 épisodes.
- Décision sur le filtre industriel : pendant les feux de Gironde du 12 au 25 juillet 2022, environ 490 détections sur 5 670 (9 %) sont écartées près d'un site IREP. J'ai simulé une règle plus stricte (au moins 3 jours chauds sur au moins 30 jours, dans l'année ou la précédente). Elle n'en récupère qu'une centaine (489 → 393) et ne change presque rien ailleurs (248 201 → 242 706 détections écartées). Je garde la règle actuelle et je note la limite dans le README.
- Décision sur la saison : les pentes de début de saison sont calculées par instrument, sur les saisons complètes (MODIS 2001-2026, VIIRS 2012-2026). Les deux séries ont le même signe dans 11 régions sur 13. Je les présente comme une description, sans test statistique.
- Leçon : la simulation (`--simulation`) et l'arrêt après 10 échecs ont rendu les deux premiers échecs peu coûteux. La reprise a fait le reste : le troisième run n'a pas redemandé les fenêtres déjà chargées.

## Étape 10 : feux déclarés (BDIFF) et question 3 (2026-12-11)

**Décision : exports manuels versés tels quels dans le dépôt.**
- Constat : la BDIFF n'a pas d'API. data.gouv.fr ne publie qu'un agrégat par commune (2006-2022), et le site n'est pas joignable depuis mon environnement de développement.
- Décision : Titouan exporte le CSV depuis le site. L'export est limité à 30 000 lignes, il en a fait quatre (2006-2011, 2012-2017, 2018-2024, 2025), soit 52 811 feux et 246 449 ha. Le total correspond à celui que le site affiche.
- Licence : les mentions légales autorisent la reproduction non commerciale, sans modification et en citant la source. Les fichiers sont donc versés sans aucune modification dans `data/bdiff/`, avec la source et la mention des droits. Titouan a validé ce choix.
- Pas de scraper : la base n'est validée qu'une fois par an, donc un export par an suffit, et le robot serait plus fragile et plus discutable que la voie officielle.

**Problème : un format d'export qui change.**
- Symptôme : l'export de 2025 a 2 lignes d'information avant l'en-tête, ceux qui contiennent d'anciennes fiches en ont 3. DuckDB refuse aussi de deviner le format (fins de ligne CRLF et LF mélangées).
- Résolution : lecture avec le module `csv` de Python, qui cherche la ligne d'en-tête au lieu de supposer sa position, et vérifie les colonnes utilisées.

**Décision : la méthode d'appariement.**
- La BDIFF ne donne que la commune. Un feu déclaré est « vu » si un feu probable tombe dans sa commune ou à moins de 2 km de sa limite, entre la veille de l'alerte et 3 jours après. Les trois paramètres sont des variables dbt.
- Les contours des communes ne sont chargés que pour les 9 675 communes citées. Ils ne sont retéléchargés que si une commune jamais demandée apparaît. Sinon, les codes Insee disparus (communes fusionnées) déclencheraient un téléchargement chaque matin.

**Problème : `date + bigint` refusé par DuckDB 2.0.**
- Symptôme : une fixture de test qui ajoutait un `bigint` à une date échouait (« No function matches '+(DATE, BIGINT)' »).
- Résolution : DuckDB accepte `date + integer` ; la fixture convertit en `integer`. Dans dbt, les variables sont rendues comme des entiers littéraux, donc le modèle n'est pas touché.

**Étape 10 : premiers résultats, et les feux d'outre-mer (2026-12-11)**
- Run 48877515957 : l'étape BDIFF a chargé 52 811 feux et trouvé le contour de 9 478 des 9 675 communes citées (98 %). Le téléchargement des communes a pris 37 s, une seule fois. dbt : 21 modèles, 117 tests de données et 6 tests unitaires passés.
- Problème : 1 378 feux de la BDIFF sont outre-mer (971, 972, 974, 976). Ils comptaient comme « manqués » alors que la zone interrogée chez FIRMS est la métropole. Correction : colonne `est_metropole`, et les taux ne portent que sur la métropole.
- Résultat sur les 50 946 feux de métropole localisés : 9,1 % vus, mais 71 % de la surface brûlée. 4,4 % des feux de moins de 1 ha, 16,3 % de 1 à 10 ha, 51,6 % de 10 à 100 ha, 82,3 % de 100 ha et plus. Pour les feux de 10 ha et plus, 40,0 % avant 2012 (MODIS seul), 61,2 % depuis (VIIRS).
- Vérification des grands feux manqués (3 sur 31 de plus de 1 000 ha) :
  - Landiras, août 2022 : la BDIFF date l'alerte du 12 août, mais le feu a repris le 9. Le 12, il brûlait à 4 km de la commune.
  - Rognac, 2016 : les détections proches de la commune sont écartées comme industrielles (zone de l'étang de Berre), et les autres sont à plus de 3 km, là où le feu s'est propagé.
- Décision : rayon fixe de 2 km. J'ai simulé hors de dbt (shapely, projection approchée) un rayon de 2 km plus le rayon du disque de même surface que le feu. Il ne récupère que 4 feux de 100 ha et plus sur 282 (232 → 236). Le gain ne justifie pas une règle plus compliquée.
- Sensibilité, pour les feux de 10 ha et plus : 50,4 % vus à 0 km, 55,5 % à 2 km, 58,0 % à 5 km. Fenêtre de dates : 52,9 % (0 / +1 jour), 55,5 % (−1 / +3), 56,8 % (−2 / +7). Le résultat ne dépend pas d'un réglage fin.
- Taux de hasard : avec les dates décalées d'un an (même commune, même fenêtre), 1,8 % des feux seraient « vus » (3 % des feux de 10 ha et plus). Le 9,1 % mesuré n'est donc pas une coïncidence.
- La base sauvegardée passe de 103 à 135 Mo compressée, à cause des contours des communes.

## Corrections du site après l'audit (2026-12-11)

**Contexte.** Avant l'étape suivante, j'ai audité le site sur ordinateur (1 366 px) et sur iPhone 13 (390 px), à partir de la base de production. J'ai corrigé tout ce qui ne demandait pas de nouvelle fonctionnalité. Les options plus lourdes (filtres de période, recherche par commune, alertes) attendent une décision.

**Problème : la page débordait sur mobile.**
- Symptôme : 4 pages sur 7 défilaient de côté (jusqu'à 656 px de large pour un écran de 390 px).
- Cause : ce n'étaient pas les graphiques, mais les tableaux larges. Je l'ai trouvé en listant avec Playwright les éléments qui dépassent l'écran.
- Résolution : sur petit écran, un tableau défile dans son cadre. Le menu tient sur une ligne qui défile au doigt, les tuiles passent en 2 × 2 et la barre d'outils Plotly est masquée. Plus aucune page ne déborde.

**Décision : des classes de quantiles pour la carte d'accueil.**
- Les Pyrénées-Atlantiques (13 711 mailles-jours, contre 537 pour le département médian) écrasaient l'échelle linéaire, et presque toute la France avait la même teinte.
- J'ai d'abord essayé une échelle logarithmique. Elle ne suffisait pas, car la plupart des départements tiennent entre 200 et 2 000 et restaient dans la même teinte.
- J'ai retenu 5 classes de quantiles, chacune avec à peu près autant de départements, et des bornes arrondies (moins de 300, 300 à 449, etc.). L'info-bulle donne toujours la valeur exacte.

**Décision : dire pourquoi les Pyrénées-Atlantiques sont en tête.**
- 98 % de leurs mailles-jours en feu tombent hors de juin à octobre : ce sont des écobuages d'hiver, pas des incendies de forêt.
- L'accueil le dit sous la carte, en calculant la part à partir des données. La page régions ajoute une colonne « Part en été » aux 15 départements les plus touchés.

**Autres corrections.**
- Les chiffres :
  - la tuile « 96 départements touchés sur 96 » est remplacée par les départements touchés ces 30 derniers jours ;
  - l'accueil donne la réponse BDIFF (9,1 % des feux, 71 % de la surface brûlée) au lieu de « prévu dans une étape suivante ».
- Les graphiques :
  - la courbe mensuelle de l'accueil (300 points sur 26 ans) devient une courbe annuelle ;
  - le taux de détection par année devient un graphique, dont la taille des points suit le nombre de feux. Un taux calculé sur peu de feux se voit tout de suite.
- La page Saison passe de 6 100 à 4 400 px de haut sur ordinateur :
  - les 13 petits graphiques partagent la même échelle et la même période ;
  - l'axe affiche des dates (« 1er juil. ») au lieu de numéros de jour ;
  - une droite de tendance en tirets est tracée à partir de 10 saisons ;
  - le tableau des pentes devient un graphique à points, avec MODIS et VIIRS sur la même ligne pour chaque région.
- Les feux d'outre-mer sont retirés du tableau des 15 plus grands feux déclarés. Le correctif précédent n'avait filtré que les taux.
- Les textes de la page Méthode :
  - elle décrit les 5 satellites et l'archive depuis 2000 ;
  - elle ne parle plus du « début de la collecte » ;
  - elle précise que son tableau compte les détections avant tri.
- Divers :
  - le pied de page affiche des noms lisibles au lieu des noms de tables ;
  - sur la carte, les noms d'épisodes restent dans le cadre et la légende passe sous la carte sur mobile ;
  - la page Santé dit ce que mesure la durée et depuis quand l'historique existe.

**Faux positif de l'audit.** La ligne « ⏳ Incomplète » de la page Santé venait de ma reconstruction locale, qui n'avait pas le bon identifiant d'exécution. En production, l'exécution courante est bien reconnue.

## Étape 11 : filtres, recherche par commune et grands feux (2026-12-12)

**Décision : des fichiers JSON précalculés plutôt qu'une base dans le navigateur.**
- Le site reste statique. `feux-site` écrit dans `donnees/explorer/` les mailles-jours découpées en tuiles de 1°, les centres des communes, les feux déclarés par département et les plus grands épisodes par année (5,9 Mo en tout sur ma base locale).
- DuckDB-Wasm aurait permis du SQL dans la page, mais il pèse plusieurs Mo, il faut l'autoriser dans la CSP, et toutes les questions du site sont connues à l'avance.
- Une recherche ne charge que les tuiles qui touchent le cercle et le fichier BDIFF d'un département.

**Décision : le centre de la commune plutôt que son contour.**
- Pour chercher « autour de chez moi », un cercle autour du centre suffit, et il se calcule vite dans le navigateur.
- Les contours de toutes les communes pèseraient des dizaines de Mo. Les centres de toutes les communes de métropole pèsent 1,5 Mo.
- Le centre est celui du plus grand polygone, calculé avec la formule du lacet, sans l'extension spatiale. Il est rangé dans `raw.ref_communes_centres`, puis exposé par le modèle dbt `dim_communes`.

**Décision : un grand feu est un épisode d'au moins 5 mailles-jours.**
- Seuil choisi par Titouan parmi plusieurs propositions. Sur 26 ans : 1 646 épisodes et 20 819 mailles-jours, sur 89 196.
- C'est l'affichage par défaut de l'accueil, des régions, de la carte et de la recherche. Chaque page garde l'option « tous les feux ».
- Quand une période n'a aucun grand feu (décembre, par exemple), la carte passe d'elle-même sur tous les feux et le dit, au lieu d'afficher une carte vide.

**Décision : appariement BDIFF, modification 1.**
- J'ai simulé plusieurs assouplissements sur les 282 feux déclarés de 100 ha et plus, en mesurant le hasard (dates décalées d'un an) :
  - règle de l'étape 10 : 232 vus (82,3 %), hasard 2,0 % ;
  - avec les détections écartées comme site industriel ou source persistante : 240 vus (85,1 %), hasard 3,4 % ;
  - fenêtre de ±7 jours : 240, hasard 5,9 % ; rayon de 10 km : 240, hasard 7,6 % ; tout combiné : 256, hasard 22 %.
- Seule la première gagne des feux sans trop de hasard. Elle est retenue, et retrouve notamment Rognac (2016, 2 663 ha) et Les Pennes-Mirabeau (2025, 616 ha), écartés jusqu'ici par le filtre industriel.
- Les détections de confiance faible restent exclues. La colonne `nb_detections_ecartees` dit quels feux ne sont vus que grâce aux détections écartées.
- 26 grands feux n'ont aucune détection à moins de 10 km et 7 jours (13 avant 2012). D'autres sources (EFFIS, Meteosat) seront essayées dans une étape suivante.

**Problème : la politique de sécurité bloquait le formulaire.**
- Symptôme : la recherche ne partait pas, et la console signalait une violation de CSP.
- Cause : un `onsubmit` écrit dans le HTML est un script en ligne, interdit par la CSP du site.
- Résolution : tout le comportement est dans les fichiers `.js`, et le script de la carte est sorti de sa page.

**Problème : `Decimal` n'est pas sérialisable en JSON.**
- DuckDB rend les surfaces des départements en `Decimal`, que le module `json` refuse. Elles sont converties en `float`.

**Problème : la carte de recherche restait sur la France entière quand on ouvrait un lien partagé.**
- Symptôme : avec `recherche.html#commune=33225&rayon=10`, les chiffres s'affichaient mais la carte ne montrait ni le cercle ni les points. Une seconde recherche marchait.
- Cause : la carte avait été dessinée dans la section de résultat encore cachée, donc de taille nulle. Ensuite, la promesse de `Plots.resize` ne se résolvait jamais, et MapLibre ignorait le recadrage.
- Résolution : la carte est reconstruite (`Plotly.newPlot`) à chaque recherche, avec son centre et son zoom dans la mise en page. Vérifié avec Playwright : zoom 9,6 sur Landiras à l'ouverture du lien, puis bon recadrage sur une deuxième commune.

**Problème : débordement sur mobile.**
- Les libellés longs des listes déroulantes élargissaient la page de la carte à 401 px pour un écran de 390. Les listes ont maintenant une largeur maximale, et le lien de partage peut se couper n'importe où. Toutes les pages tiennent dans 390 px.

## Étape 12 : une seconde source, les surfaces brûlées EFFIS (2026-12-12)

**Décision : EFFIS plutôt que Meteosat (LSA SAF).**
- EFFIS (Copernicus) publie les contours des surfaces brûlées en Europe dans un seul fichier, sans compte, sous CC BY 4.0.
- LSA SAF demande un compte (un secret de plus dans la CI), des centaines de milliers de fichiers HDF5, et ses pixels de 3 km sont trop grossiers pour situer un feu dans une commune.

**Décision : intégrer EFFIS malgré un gain modeste.**
- Simulation sur les 282 feux de 100 ha et plus : 244 vus au lieu de 240 (86,5 % au lieu de 85,1 %), et 92,3 % au lieu de 90,1 % depuis 2016. Le taux de hasard ne bouge pas (4,3 %).
- Le gain est faible parce qu'EFFIS part en bonne partie des mêmes images MODIS que FIRMS. Titouan a choisi de l'intégrer quand même : une seconde source indépendante du traitement FIRMS rend le résultat plus solide, et un gain mesuré faible reste un résultat.
- Landiras (août 2022) reste manqué : EFFIS a tracé la surface, mais à Belin-Béliet, à plus de 2 km de la commune déclarée.

**Décision : un chargement par semaine.**
- Le fichier pèse 260 Mo pour toute l'Europe. EFFIS ne sert qu'à apparier les feux déclarés, dont les exports BDIFF changent une fois par an. Le recharger chaque jour ne servirait à rien.
- Seuls les contours français sont gardés, coordonnées arrondies à 5 décimales : 21 Mo.

**Problème : mes taux de hasard de l'étape 11 étaient sous-estimés.**
- Symptôme : en refaisant le calcul pour EFFIS avec une formule plus simple, je trouvais 4,3 % de hasard pour la règle actuelle, et non 3,4 %.
- Cause : je décalais les dates d'un an dans les deux sens et comptais un feu une seule fois s'il était « vu » dans l'un ou l'autre cas, avant de diviser par deux. Un feu vu par hasard dans les deux cas ne comptait que pour moitié.
- Résolution : chaque décalage compte séparément. Corrigé : 2,3 % (étape 10), 4,3 % (règle actuelle), 6,9 % (±7 jours), 9,4 % (10 km), 30 % (tout combiné). Le classement ne change pas. Les chiffres sont corrigés dans le README, la doc de l'étape 11, la page Méthode et le commentaire du modèle dbt.

**Problème : le téléchargement renvoyait une page HTML de 329 octets.**
- Cause : le lien publié redirige vers un autre domaine (`data.effis.emergency.copernicus.eu`), que le proxy de mon bac à sable bloquait.
- Résolution : le client suit les redirections, et les deux domaines ont été autorisés dans le bac à sable. Une archive illisible lève une erreur claire au lieu de charger une table vide.

**Problème : pyshp ne trouvait pas le shapefile.**
- Cause : le fichier s'appelle `modis.ba.poly.shp`, et pyshp coupe le nom au premier point.
- Résolution : le code ouvre lui-même les fichiers .shp, .shx et .dbf et les passe à pyshp.

## Chiffres de production après les étapes 11 et 12 (2026-12-12)

- Le run de production confirme les simulations : 244 feux de 100 ha et plus vus sur 282 (86,5 %), dont 4 par EFFIS seul ; 167 sur 181 depuis 2016.
- Sur les 50 946 feux localisés, 10,7 % sont vus (9,1 % avec la règle de l'étape 10), pour 74,3 % de la surface brûlée (71 %). Par classe : 6,0 % des moins de 1 ha, 17,7 % de 1 à 10 ha, 53,1 % de 10 à 100 ha.
- La hausse chez les petits feux (de 4,4 à 6,0 %) vient surtout des détections écartées comme industrielles ou persistantes, que l'appariement compte maintenant. Une partie peut être due au hasard, plus fort pour les petits feux, qui sont nombreux dans les communes proches des usines. Je ne l'ai pas mesuré classe par classe.
- Sur les 31 feux de plus de 1 000 ha, il n'en manque plus que 2 : Landiras (2022) et Vendémian (2009). Rognac (2016) est retrouvé.
- Vérification du taux de hasard de l'étape 10 pour les feux de 10 ha et plus : 2,9 % avec la formule corrigée, ce qui confirme les « 3 % » notés à l'étape 10. Le README attribuait par erreur le 1,8 % (qui vaut pour tous les feux) aux feux de 10 ha et plus : corrigé. Avec la règle actuelle, ce hasard est de 3,9 %.

## Étape 13a : la météo de chaque département (2026-12-12)

**Décision : Open-Meteo (réanalyse ERA5), un point par département.**
- Gratuit sans clé pour un usage non commercial, données sous CC BY 4.0, depuis 1940. Les variables utiles au risque de feu sont toutes là : température, pluie, vent, humidité, évapotranspiration, déficit de vapeur.
- Un seul point, le centre du département : 96 séries au lieu de milliers. C'est grossier en montagne, et noté dans les limites.

**Décision : un rattrapage par morceaux, avec un budget d'appels.**
- Coût mesuré avec l'en-tête `X-RateLimit-Cost` : 408 appels pour 26 ans et un point, environ 39 000 pour la France. Le quota gratuit est de 5 000 par heure et 10 000 par jour.
- Chaque exécution dépense au plus 4 500 appels et reprend après le dernier jour chargé de chaque département. Les mises à jour passent avant le rattrapage.

**Problème : le quota horaire est atteint avant 5 000 appels.**
- Symptôme : pendant l'aperçu, Open-Meteo a répondu « Hourly API request limit exceeded » au bout d'environ 3 300 appels.
- Cause probable : le quota est compté par adresse IP, et mon bac à sable partage la sienne. Les runners GitHub aussi.
- Résolution : un refus pour quota (HTTP 429) arrête l'exécution sans erreur. Ce qui est chargé est gardé, et la suite viendra au prochain run.

**Décision : des cumuls sur le calendrier, pas sur les lignes.**
- Les fenêtres dbt utilisent `range between interval 29 day preceding` : si un jour manque (rattrapage en cours, jour pas encore publié), les cumuls restent justes. Un test unitaire dbt le vérifie, avec un jour manquant.

**Premier aperçu (13 départements, 2012-2026).**
- En saison, un grand feu démarre 1,3 fois pour 1 000 jours le jour d'une pluie, contre 18,7 après plus de 30 jours sans pluie.
- Le bilan hydrique sur 30 jours sépare mieux encore : 15,4 contre 0,7 entre le cinquième des jours les plus secs et le cinquième des plus humides.
- C'est une corrélation : les jours secs sont aussi des jours d'été. Le modèle de l'étape 13b devra battre une simple moyenne par mois et par département.

## Incident : le pipeline quotidien coupé au téléchargement de la base (2026-12-12)

**Problème : l'exécution n° 16 échoue en 20 secondes.**
- Symptôme : l'étape « Restaurer la base depuis la release » s'arrête sur `read: connection reset by peer` pendant `gh release download`.
- Cause : une coupure réseau passagère entre le runner et GitHub. Le code n'y est pour rien : l'exécution précédente, sur le même commit, avait réussi.
- Conséquence : aucune. Le pipeline, la sauvegarde et le site ont été sautés, la base de la release et le site de la veille sont intacts.

**Problème caché, trouvé en lisant l'étape : une coupure pouvait effacer l'historique.**
- `gh release view` échouait de la même façon en cas de coupure ou en l'absence de release. Le script en concluait « premier lancement » et repartait d'une base vide.
- La sauvegarde, qui ne tourne que si la restauration a réussi, aurait alors remplacé la base de la release par cette base presque vide.

**Résolution.**
- L'existence de la release passe par l'API : seul un `HTTP 404` explicite veut dire « premier lancement ». Toute autre erreur est réessayée, puis arrête le job.
- Le téléchargement et l'envoi de la base sont réessayés 4 fois, avec une attente croissante (15, 30, 45 s). L'archive téléchargée est vérifiée (`gunzip -t`) avant d'être décompressée.

## Étape 14 : feux agricoles ou feux de végétation naturelle (2026-12-12)

**Décision : Corine Land Cover 2018 du SDES, résumé par maille de 0,01°.**
- Licence Ouverte, un seul fichier pour la métropole, hôte déjà autorisé. Une table statique `raw.clc_mailles` (746 604 mailles) calculée une fois : pas de téléchargement quotidien.
- Cinq milieux. La lande (maquis, garrigues, landes, zones incendiées) est regroupée avec la forêt : la BDIFF recense les deux.

**Problème : l'index spatial était trop lent.**
- Symptôme : 6 minutes pour un million de points (et plus de 15 minutes pour 4 × 4 points par maille dans l'ancienne discussion).
- Cause : des polygones géants (jusqu'à 214 568 sommets) ; chaque test de point les parcourt.
- Résolution : rastérisation à 100 m avec rasterio (28 s), puis lecture directe de 5 × 5 points par maille. 46 s au total.

**Problème : l'extension spatiale de DuckDB ne se télécharge pas dans mon bac à sable.**
- Les modèles dbt ont été vérifiés en rendant leur SQL à la main sur une copie de la base de production ; le build complet est laissé à la CI.

**Résultat (épisodes 2006-2025, métropole).**
- 59 % des épisodes FIRMS sont agricoles ; 4,5 % d'entre eux correspondent à un feu de la BDIFF, contre 17,8 % des épisodes en végétation naturelle et 9,0 % de l'ensemble.
- Face au seuil de taille (≥ 5 mailles-jours) : la végétation naturelle garde 75 % des épisodes liés à un feu déclaré de 10 ha ou plus, contre 25 % pour le seuil. Le seuil reste plus précis (28,8 % de déclarés) mais rate la plupart des feux moyens.

## Étape 15 : des alertes sans serveur (2026-12-12)

**Décision : une page « Feux en cours » et un flux RSS, générés avec le site.**
- Aucun serveur, aucun compte, aucune table nouvelle : `feux-site` les calcule à partir des épisodes déjà publiés, derrière la porte de qualité.

**Décision : alerter en végétation naturelle dès 3 mailles-jours, ou à 5 mailles-jours hors agricole.**
- Mesuré sur 2016-2025 : 189 alertes par an (367 à 2 mailles-jours, 116 à 4), dont 109 en février-mars.
- Les feux agricoles n'alertent jamais.

**Problème : la base de la release n'a pas encore l'occupation du sol.**
- La dernière exécution précède la fusion de l'étape 14 : ni `raw.clc_mailles` ni `type_feu`.
- Pour mesurer, j'ai recalculé Corine sur une copie de la base. Le code se replie sur le seuil de 5 mailles-jours tant que `type_feu` manque.

## Étape 16 : données ouvertes, documentation dbt et non-régression (2026-12-12)

**Décision : GeoParquet sans l'extension spatiale.**
- DuckDB 2.0 a un type `GEOMETRY` dans son cœur : il écrit le WKB et les métadonnées `geo`. Cinq couches (détections, mailles-jours, épisodes, feux déclarés au centre de leur commune, contours des départements), fabriquées depuis la publication, donc derrière la porte de qualité.

**Décision : documentation dbt statique sur le site.**
- `dbt docs generate --static` donne un seul fichier avec la lignée. Son échec n'empêche pas la mise en ligne.

**Décision : non-régression des chiffres clés avant l'export.**
- Les tests dbt ne voient pas une table cohérente mais amputée. Baisse de plus de 1 % d'un stock : publication bloquée ; hausse de plus de 25 % ou écart de plus d'un point sur une part : alerte. Référence dans `meta.chiffres_cles`. Une baisse voulue passe avec la case « accepter_baisse » du lancement manuel.
- Limite : le premier passage enregistre les chiffres sans comparer. GeoParquet réel et doc dbt vérifiés seulement en CI (extension spatiale absente du bac à sable).

## Étape 17a : premier modèle de risque de grands feux (2026-12-12)

**Décision : un département-jour, une cible, un modèle simple.**
- Cible : départ d'un grand feu (épisode d'au moins 5 mailles-jours) ce jour-là dans le département.
- 16 features connues le jour même ou avant : météo et cumuls, jour de l'année, part de forêt et lande et part agricole du département (Corine rastérisé sur les contours des départements, sans extension spatiale), taux de départs des années précédentes, mailles-jours en feu des 7 jours précédents.
- Gradient boosting sur arbres (scikit-learn), qui gère les valeurs manquantes. Arbres petits : quelques centaines de départs seulement.

**Décision : validation temporelle, contre une référence climatologique.**
- Chaque année de 2016 à 2026 est prédite par un modèle entraîné sur les années d'avant uniquement.
- Référence : taux de départs du département pour ce mois, lissé vers le taux national.

**Résultat sur 24 départements complets (25 avec la Drôme partielle, 2001-2026, 231 départs testés, taux de base 0,24 %).**
- Précision moyenne 0,065 contre 0,011 pour la référence (×5,7) ; AUC 0,895 contre 0,796.
- Les 5 % de départements-jours les plus risqués contiennent 53 % des départs (34 % pour la référence).
- En saison (juin-octobre) : précision moyenne 0,021 contre 0,010, rappel au sommet 35 % contre 28 %.
- Météo seule (sans occupation du sol ni historique) : précision moyenne 0,027, déjà ×2,4 la référence.
- Le modèle bat la référence 10 années sur 11 ; 2018 (4 départs) est l'exception.

**Décision : réentraîner seulement quand la couverture météo change.**
- Asset Dagster `modele_risque` après dbt, non bloquant. Il compte les départements dont la météo couvre 99 % des jours ; si ce nombre a changé depuis le dernier entraînement, il réentraîne et enregistre scores et modèle dans `meta.modele_risque` (sauvegardée avec la base dans la release).
- Le rattrapage météo terminé, il réentraîne une dernière fois sur les 96 départements, puis ne fait plus rien. `feux-prediction --force` pour réentraîner à la main.

**Limites.**
- Météo observée (réanalyse), pas prévue : pour prédire demain, il faudra les prévisions d'Open-Meteo.
- La définition d'un grand feu dépend des capteurs FIRMS (VIIRS depuis 2012 voit plus de mailles) : dérive possible entre les premières et les dernières années. Corrigé à l'étape 17b.

## Étape 17b : un seuil de grand feu par satellite (2026-12-12)

Demande de Titouan : corriger l'effet satellite sur la cible du modèle. Trois options comparées (MODIS seul, seuil par satellite, surfaces BDIFF/EFFIS) ; choix du seuil par satellite.

**Constat (métropole, base du 10/12/2026).**
- Avec un seuil unique de 5 mailles-jours, tous satellites confondus : 20,1 grands feux par an en 2001-2011, 89,6 en 2012-2025 (×4,5). L'arrivée de VIIRS, puis de NOAA-20 et NOAA-21, gonfle les épisodes.
- MODIS seul resterait homogène, mais Terra a cessé ses observations scientifiques le 1er décembre 2026.

**Décision : un satellite de référence par période, avec son seuil.**
- Un épisode est un grand feu s'il compte au moins N mailles-jours vues par le satellite de référence de sa date de début : MODIS (Terra + Aqua) jusqu'en 2011, Suomi NPP de 2012 à 2025, NOAA-20 depuis 2026 (Suomi NPP n'est plus produit depuis novembre 2026).
- Seuils calibrés pour donner autant de grands feux que MODIS à 5 sur les années pleines communes (`feux-calibrage`) : Suomi NPP à 7 (253 contre 240 en 2013-2025), NOAA-20 à 8 (132 contre 138 en 2019-2025).
- Un seul satellite à la fois, pas « au moins un des satellites » : chaque satellite ajouté ferait encore grossir les épisodes.
- Résultat : 20,1 grands feux par an en 2001-2011, 20,4 en 2012-2025.
- Variable dbt `grand_feu_capteurs` ; colonnes `capteur_reference`, `nb_mailles_jours_reference` et `est_grand_feu` dans `agg_episodes`.

**Effet sur le modèle (35 départements dont la météo était chargée, 2016-2026).**
- Cible plus rare : 81 départs testés au lieu de 372 (taux de base 0,07 % au lieu de 0,27 %).
- Précision moyenne 0,024 contre 0,0038 pour la référence (×6,4, contre ×3,9 avant) ; AUC 0,892 contre 0,740 ; les 5 % les plus risqués contiennent 59 % des départs (40 % pour la référence).

**Limites.**
- Les épisodes eux-mêmes sont construits avec tous les satellites : seule leur taille est mesurée par un seul.
- Le site (filtre « grands feux », alertes) garde le seuil de 5 mailles-jours tous satellites confondus : il décrit ce qu'on voit aujourd'hui, pas une série dans le temps.
- 2024 n'a aucun départ de grand feu dans ces 35 départements : l'année sort de l'évaluation.
- La définition d'un grand feu dépend des capteurs FIRMS (VIIRS depuis 2012 voit plus de mailles) : dérive possible entre les premières et les dernières années.

## Étape 18 : un chat sur les données, gratuit (2026-12-12)

**Choix du fournisseur : Workers AI (Cloudflare), Gemma 4 26B.** Premier choix, Mistral : son offre API gratuite n'existe plus (erreur 402 « You need a subscription » au premier essai, la documentation d'aide était périmée). Workers AI tourne dans le compte du proxy, sans clé, et l'allocation gratuite couvre près de 90 questions par jour. Gemini gratuit interdit de servir des utilisateurs européens ; Groq gratuit (8 000 jetons par minute) ne passe même pas une question avec le résumé.

**Architecture.** Un Cloudflare Worker appelle le modèle, limite le débit (4/min par IP, 30/min au total) et ajoute un résumé des données (`donnees/contexte-ia.md`, régénéré chaque jour avec le site). Le chat n'apparaît que si la variable `SITE_CHAT_URL` est définie. Détails : [docs/etape-18-chat.md](docs/etape-18-chat.md).

## Modèle de risque : réentraînement annuel (2026-12-16)

Le modèle ne se réentraînait que si le nombre de départements à météo complète changeait : bloqué à 96, il ne l'était plus jamais.
- Réentraînement au premier passage à partir du 1er novembre (saison juin-octobre terminée), en plus du changement de couverture météo et de `--force`.
- Le modèle final apprend sur tous les mois avant la coupure : années complètes, plus janvier-octobre de l'année en cours après le 1er novembre. La saison qui vient de finir compte donc dès novembre.
- L'évaluation (validation temporelle) est inchangée.

## Modèle de risque : indicateurs de sécheresse longue, testés et non retenus (2026-12-16)

Testés dans le modèle :
- pluie et bilan hydrique (pluie moins évapotranspiration) sur 90 jours ;
- écarts à la normale du mois du département (température maximale, bilan 90 jours), la normale étant calculée sur les années strictement antérieures (rien du futur) ;
- indice forêt-météo (IFM) et ses codes DC (sécheresse profonde) et DMC (humus), équations de Van Wagner (vérifiées sur l'exemple de référence à 0,1 près ; code dans le premier commit de la PR 49). Faute de valeurs de midi, il prend la température maximale, l'humidité minimale et le vent maximal du jour : un peu surestimé.

**Comparaison sur le même jeu de test** (2016-2026, 188 départs, base du 16 décembre), moyenne de 3 graines aléatoires (l'arrêt anticipé tire un jeu de validation au hasard) :

| | Précision moyenne | AUC | Rappel top 5 % | Précision moyenne juin-octobre |
|---|---|---|---|---|
| Avant | 0,0785 | 0,953 | 80,0 % | 0,0190 |
| + cumuls 90 j et écarts | 0,0798 (1 graine) | 0,954 | 76,6 % | 0,0170 |
| + IFM | 0,0777 (1 graine) | 0,954 | 78,7 % | 0,0159 |
| + tout | 0,0759 | 0,954 | 78,7 % | 0,0191 |
| Référence mois x département | 0,0274 | 0,831 | 60,1 % | 0,0038 |

**Aucun gain mesurable.** Les écarts entre variantes (±0,003 de précision moyenne) sont du même ordre que ceux entre graines d'une même variante (0,077 à 0,081). Les cumuls à 7 et 30 jours, le bilan hydrique 30 jours, les jours sans pluie et le déficit de vapeur captent déjà la sécheresse ; avec moins de 200 départs testés, un effet plus fin ne se voit pas. Le modèle bat toujours la référence d'un facteur 2,8 en précision moyenne.

**Décision : non retenus.** Sept features et environ 13 s de calcul en plus sans bénéfice mesuré ; le modèle reste inchangé.

## Modèle de risque : cible limitée aux feux de végétation naturelle (2026-12-16)

La cible (« départ de grand feu ») comptait tous les grands feux vus par satellite : écobuages (257 épisodes), brûlages agricoles (81) et « mixte ou autre » (11) compris, soit 543 épisodes dont 194 de végétation naturelle. Ce sont surtout des feux allumés volontairement : le modèle apprenait en partie le calendrier des écobuages des Pyrénées. Seuls les épisodes `type_feu = 'végétation naturelle'` comptent désormais dans `fct_meteo_departement_jour` (donc dans le modèle, le bilan de saison et `agg_meteo_grands_feux`). Les mailles-jours en feu des 7 jours précédents (feature) gardent tous les types.

**Scores** (validation temporelle, base du 16 décembre, 1 graine) :

| | Départs testés | Précision moyenne | AUC | Rappel top 5 % | Précision moyenne juin-octobre |
|---|---|---|---|---|---|
| Avant (tous grands feux) | 188 | 0,0807 | 0,954 | 81,9 % | 0,0241 |
| Référence mois x département | 188 | 0,0274 | 0,831 | 60,1 % | 0,0038 |
| Après (végétation naturelle) | 74 | 0,0160 | 0,968 | 82,4 % | 0,0173 |
| Référence mois x département | 74 | 0,0047 | 0,864 | 56,8 % | 0,0052 |

La précision moyenne baisse parce que la cible est 2 fois plus rare (taux de base 0,024 % au lieu de 0,049 %) ; elle n'est pas comparable d'une cible à l'autre. Le modèle bat toujours la référence (facteur 3,4) et classe mieux les départs (AUC 0,968). Avec 74 départs testés, et aucun en 2018 et 2024, les mesures sont plus bruitées.

**Bilan 2026** : 22 départs naturels (33 avant), tous de juillet à septembre ; le pic de février-mars disparaît. Le modèle en attendait 10,7 (27,9 avant) : il sous-estime une saison exceptionnelle. 15 départs sur 22 tombent dans les 5 % de jours les plus risqués (68 %, 76 % avant), 7 sont manqués (8 avant).

## Risque du jour et onglet « Prédiction » (2026-12-16)

Le modèle était entraîné et évalué, mais rien ne l'appliquait au jour présent. Nouvel asset Dagster `prediction/risque_jour` (module `risque_jour.py`), après `modele_risque`, non bloquant :

- **Météo du jour** : la réanalyse s'arrête la veille ; les jours manquants jusqu'à aujourd'hui viennent des prévisions d'Open-Meteo (`api.open-meteo.com/v1/forecast`, mêmes variables, une requête par département, environ 96 appels par jour). Elles restent en table temporaire : jamais dans `raw.meteo_jour`, le modèle n'apprend que sur la réanalyse.
- **Features** recalculées comme dans dbt et `SQL_FEATURES` ; vérifié sur la base du 16 décembre : pour trois jours passés, 96 départements, écart maximal 0,1 mm (arrondi des cumuls d'évapotranspiration).
- **Niveau** : rang centile du score du jour parmi les scores du même modèle sur tout l'historique (910 000 départements-jours, environ 10 s). Très élevé = 5 % les plus risqués (seuil d'alerte du bilan), Élevé = 5 % suivants, Modéré = 15 % suivants, Faible sinon. En hiver, presque tout est donc « Faible » : le niveau est absolu, pas relatif à la saison.
- **Historique gardé** dans `prediction.risque_jour` (clé jour × département), publié avec les tables métier mais hors non-régression, et facultatif pour le site (une ancienne publication sans cette table donne une page « pas encore de score »).

Page `prediction.html` : carte en 4 niveaux, tuiles par niveau, tableau des départements avec la probabilité (« 1 sur N ») et la météo qui la porte, limites, renvoi vers la vigilance officielle de Météo-France.

## Réentraînement quand la cible change (2026-12-16)

Premier risque du jour publié : l'Ariège en « très élevé » le 16 décembre. Le modèle utilisé datait du 14 décembre, entraîné sur l'**ancienne** cible (389 départs, écobuages compris) : le passage aux seuls feux naturels n'avait pas déclenché de réentraînement (même couverture météo, 1er novembre déjà passé). Nouvelle règle : le modèle est aussi réentraîné quand le nombre de départs qu'il apprendrait aujourd'hui diffère de celui du dernier modèle. Avec le modèle réentraîné (176 départs naturels), l'Ariège repasse en « faible » sur les 14 et 15 décembre.

## Niveaux de risque : seuils fixes plutôt qu'un classement (2026-12-16)

Le niveau était un rang centile parmi les scores historiques : un département un peu au-dessus des autres pouvait passer « très élevé » un jour de décembre (Ariège, probabilité 0,07 %, à peine 3,6 fois le taux moyen). Les niveaux sont maintenant des seuils fixes sur la probabilité du jour : « Modéré » dès 1 sur 1 000 (5 fois le taux moyen de 0,019 %), « Élevé » dès 1 sur 200, « Très élevé » dès 1 sur 50. Sur l'historique (scores en échantillon du modèle du 16 décembre) : 2,1 % des départements-jours au moins « Modéré », 0,6 % au moins « Élevé », 0,15 % « Très élevé » ; en juillet-août, 8 % au moins « Modéré » ; en décembre, 0,04 %. Le 16 décembre, les 96 départements sont « Faible ».

## Suites de l'audit (2026-12-23)

L'audit complet est dans `docs/audit/audit.md`. Corrections, une par une :

**Faux feux de janvier.** Les sites industriels étaient reconnus année par année, donc oubliés chaque 1er janvier : le 1er janvier 2026, 14 des 17 mailles-jours affichées étaient des usines, écartées quelques jours plus tard. Une maille reconnue par le registre une année le reste maintenant l'année suivante (`int_sites_persistants`). En rejouant les quinze premiers jours de janvier de 2020 à 2026, cela évite 868 fausses mailles-jours sur 939. Coût : 321 détections retenues en moins sur 147 501 (0,2 %).

**Licence de la BDIFF.** Le catalogue des données ouvertes annonçait « Licence Ouverte 2.0 ». Les mentions légales du site disent le contraire (droits de reproduction réservés) : le catalogue y renvoie désormais. Reste à décider si la table des feux déclarés doit rester publiée.

**Sauvegarde.** Remplacer un fichier de release, c'est le supprimer puis l'envoyer : un envoi coupé pouvait perdre l'unique copie de la base. Deux fichiers sont maintenant écrits à tour de rôle (`.github/base.sh`), et la restauration se rabat sur l'autre si le plus récent est illisible.

**Simplification.** Retirés, car devenus inutiles : les deux exécutions de nuit et leur job de garde (rattrapage météo fini depuis le 14 décembre), les branches prévues pour une base de moins de 400 jours ou sans type de feu, du code jamais appelé. La BDIFF n'est réécrite que si ses exports changent, et EFFIS (260 Mo) n'est retéléchargé que dans ce cas, au lieu de chaque semaine.

**Vitesse des modèles dbt.** `fct_mailles_jours` et `fct_incendies_declares` prenaient 351 s des 382 s de calcul en production. Leurs étapes intermédiaires sont maintenant de vraies tables (`int_mailles_jours`, `int_mailles_jours_voisines`, `int_detections_bdiff`) : quelques secondes pour les deux, et 12 s pour les 203 nœuds dbt (mesuré en local sur la base de production). Résultats comparés ligne à ligne : aucun épisode ni aucun feu déclaré ne change. Seul écart : pour une vingtaine de mailles à cheval sur deux départements, à égalité de détections, le département était tiré au sort à chaque calcul ; il est maintenant stable.

**Textes du site.** Trois affirmations corrigées, avec les mesures de l'audit :

- « km² en feu » n'est ni une surface brûlée, ni indépendant des satellites (1 338 par an en 2001-2011, 4 566 en 2012-2025, après l'arrivée de VIIRS) : la page Technique et l'assistant le disent maintenant ;
- la page Prédiction montre ce que valent ses niveaux (test sur 2016-2026) : bon classement, mais probabilités hautes environ deux fois trop fortes ;
- la page Feux déclarés donne la part de feux « vus » par hasard pour chaque taille, et plus seulement pour les 100 ha et plus.

Le flux RSS nomme les écobuages (« Écobuage probable »), environ la moitié des alertes. Le README perd les chiffres techniques qui vieillissaient (nombre de tests, taille de la base, durée).

## Attribution de la source BDIFF (2026-12-23)

- Centralisation de la source, fiche data.gouv.fr, licence annoncée et date d'export ; correction des mentions dans le site, le catalogue, les descriptions et la documentation.
- Les tables croisées sont identifiées comme une version transformée par l'auteur du projet. Les CSV d'origine restent inchangés ; confirmation de licence demandée à l'IGN.

## Capteur muet : MODIS alerte, VIIRS bloque (2026-12-24)

MODIS n'a rien vu en France depuis le 15 décembre. Ce n'est pas une panne : Terra s'est arrêté le 1er décembre ([NASA](https://earthdata.nasa.gov/data/alerts-outages/new-terra-observations-cease-december-1-2026)), Aqua continue, et le fichier mondial de FIRMS n'a lui non plus aucun point MODIS dans notre rectangle. Pourtant, ce silence aurait pu bloquer la publication dès le 30 décembre, alors qu'un arrêt de VIIRS en plein hiver ne l'aurait pas bloquée.

Le contrôle bloquant ne vise plus que VIIRS et n'exige plus d'activité ailleurs. Marche à suivre si un VIIRS s'arrête : [étape 4, § 8](docs/etape-4-qualite.md#8-le-capteur-muet).

## Documentation remise à jour (2026-12-24)

Le README, les deux fiches portfolio et l'étape 8 décrivaient encore le projet d'avant les étapes 13 à 18 (PR #80, qui remplace la #41).

- **README** : schéma refait en français et en anglais, avec le modèle de risque, le chat, les données ouvertes et les deux copies de la base. Les nombres qui vieillissent vite sont retirés ; les résultats sont datés du 23 décembre 2026.
- **Fiches portfolio** : étapes 13 à 18 ajoutées. Deux conclusions changent : la saison estivale ne commence pas nettement plus tôt, et les mailles-jours restent sensibles aux satellites.
- **Étape 8** : reste à faire, graphe dbt et source de chaque chiffre refaits.
- **Étape 15** : environ 110 alertes par an, et non plus 189. Les écobuages, classés à part depuis le 16 décembre, n'alertent qu'à partir de 5 mailles-jours au lieu de 3.

## Total national en mailles distinctes (2026-12-24)

**Problème.** En refaisant le README, deux totaux ne concordaient pas : 88 959 mailles-jours dans la base, 89 084 sur l'accueil du site. Le site additionnait les départements, et une maille à cheval sur deux départements compte dans chacun.

**Résolution.** Le total national se compte maintenant dans `fct_mailles_jours`, qui a une ligne par maille et par jour. Les chiffres par région et par département ne changent pas.

**Autres totaux nationaux, vérifiés sur la publication du 24 décembre.** La ligne « France entière » de la page Saisons additionnait les régions : même erreur, sur 73 mois, jusqu'à 17 mailles-jours de trop (août 2022) ; corrigée aussi. L'assistant ne recevait que des chiffres par région et par département : il reçoit maintenant le total national. Les filtres, la carte, la courbe par satellite, les bandes de saison et les grands feux comptaient déjà des mailles distinctes.

**Point connu, pas encore corrigé.** Les filtres de la page Régions rattachent chaque maille à un seul département : avec « Tous les feux probables », la Nouvelle-Aquitaine affiche 23 762 mailles-jours, alors que le README donne 23 788 (une maille à cheval sur deux départements y compte dans chacun).

## Premières corrections de l'audit australien (2026-12-25)

- **Flux d'alertes australien** : ses liens menaient à la carte de France, car l'adresse de base oubliait `/australie/`.
- **Carte, les deux pays** : le tableau ne décrit que les derniers jours. Son titre le dit, et il disparaît quand on choisit une année passée.
- **Avertissements** : « Ce n'est pas un outil d'urgence » passe en haut de la page « Feux en cours » des deux pays. La page Prédiction australienne dit avant la carte que « Faible » ne veut pas dire sans danger.
- **Mise en ligne** : `site.yml` ne reprend que les publications produites par ce dépôt.

## Suite des corrections de l'audit australien (2026-12-25)

**Exploitation.**

- Une sauvegarde introuvable arrête l'exécution au lieu de repartir de zéro ; une copie abîmée est remplacée, jamais la bonne.
- `site.yml` est le seul workflow qui met en ligne, et il a sa propre alerte. Chaque pays surveille l'âge des données de l'autre (36 h). Le site affiche lui-même un retard de plus de 36 h.
- Un rattrapage interrompu est redemandé jusqu'à cinq fois ; ensuite, un contrôle dbt signale le trou. Une étape facultative en échec apparaît dans le rapport et sur la page Santé.

**Données australiennes.** Jours sans satellite, feux déclarés mal datés, noms de la carte : mesures avant et après dans le [cahier des charges, § 9 septies](docs/cahier-des-charges-australie.md). Les totaux français ne changent pas.

**Probabilités du modèle français.** Testées sur 2016-2026, années sans aucun grand feu comprises (2018 et 2024, oubliées jusque-là), les niveaux « Élevé » et « Très élevé » annonçaient deux fois trop de départs (58,8 pour 29). Chaque prévision est maintenant multipliée par le rapport observés / annoncés des années précédentes (0,70 aujourd'hui) : 31,7 annoncés pour 25 observés. J'ai écarté la régression logistique, essayée sur les mêmes années : elle laissait 47,8 annoncés pour 28. En contrepartie, 37 % des départs tombent un jour « Faible » (34 % avant), et la page le dit en haut. L'Australie n'est pas corrigée : ses probabilités sont déjà justes, et la correction les dégradait.

**Égalités, les deux pays.** Trente feux français à cheval sur deux départements, à parts égales, pouvaient changer de département d'un jour à l'autre : dbt prenait l'un ou l'autre au hasard. Même chose pour le nom de l'usine la plus proche quand deux noms sont à la même adresse. Une règle fixe départage maintenant ; deux calculs de suite donnent le même résultat.

**Prédiction.** Le tableau de fiabilité était écrit à la main et serait devenu faux au prochain entraînement. Le modèle l'enregistre maintenant lui-même ; le premier passage après la fusion réentraîne donc chaque pays une fois.

**Affichage.** État après chaque région australienne, localités homonymes distinguées, valeurs des graphiques lisibles sans souris, noms pour les lecteurs d'écran, lien « Aller au contenu », page 404, icône, contour clair des plus grands feux, Plotly chargé seulement où il y a un graphique.

**Code.** Un seul gabarit Prédiction, une seule fonction de requête ArcGIS (`arcgis.py`), `pages.py` découpé par sujet (1 550 lignes, puis moins de 300), `feux-calibrage` retiré (sa requête est dans l'[étape 4](docs/etape-4-qualite.md)).
