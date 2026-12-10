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
