# Étape 2 : l'ingestion incrémentale, expliquée pas à pas

Ce document raconte comment l'ingestion a été construite, dans l'ordre réel, et surtout **pourquoi** chaque choix a été fait. Il sert de support de cours pour relire le code.

Plan :

0. Le but de l'étape
1. Lire la documentation de l'API avant d'écrire une ligne
2. Poser le squelette du projet (outillage, secrets, CI)
3. La configuration : tout vient de l'environnement
4. Le client HTTP : parler à FIRMS et survivre à ses pannes
5. Le stockage brut : DuckDB, la clé de dédoublonnage et les transactions
6. L'orchestration de l'ingestion : l'incrémental et la reprise
7. L'historique des exécutions (observabilité)
8. Les tests : prouver que ça marche sans appeler l'API
9. Ce qu'il reste à régler

---

## 0. Le but de l'étape

On veut récupérer **chaque jour** les détections de feux FIRMS sur la France, sans :

- tout re-télécharger à chaque fois (c'est lent et ça consomme le quota de l'API) ;
- perdre de données si l'API tombe ou si le script plante au milieu ;
- créer de doublons si on relance ;
- divulguer la clé d'API (le dépôt est public).

Ces quatre contraintes guident presque toutes les décisions qui suivent. Trois notions reviennent sans cesse :

| Notion | En une phrase |
|---|---|
| **Incrémental** | On ne demande que ce qu'on n'a pas encore. Il faut donc se souvenir de « où on en est » : c'est l'**état**. |
| **Idempotent** | Lancer deux fois la même chose donne le même résultat que la lancer une fois. Ça rend les relances sans danger. |
| **Atomique** | Une opération réussit en entier ou ne laisse aucune trace. Pas d'entre-deux. |

---

## 1. Lire la documentation de l'API avant d'écrire une ligne

**Pourquoi d'abord ?** Les limites de l'API dictent l'architecture : taille maximale d'une requête, quota, format des erreurs. Les découvrir après coup oblige à réécrire.

Ce que la documentation FIRMS nous a appris (vérifié le 2026-12-10) :

1. **Le format d'URL** :
   `/api/area/csv/{MAP_KEY}/{SOURCE}/{ouest,sud,est,nord}/{DAY_RANGE}/{DATE}`
   La réponse couvre les jours `DATE` à `DATE + DAY_RANGE - 1`.
2. **`DAY_RANGE` va de 1 à 10.** On ne peut donc pas demander un mois d'un coup : il faudra **découper la période en fenêtres**.
3. **Quota : 5 000 transactions par tranche de 10 minutes**, et une requête de plusieurs jours peut compter pour plusieurs transactions. Il faut donc éviter les requêtes inutiles et savoir réagir quand le quota est dépassé.
4. **Le point d'accès « par pays » était indiqué indisponible.** On utilise donc « par zone » (une *bounding box*, un rectangle de coordonnées). C'est même mieux : passer de la France au monde, c'est juste changer le rectangle en `-180,-90,180,90`.
5. **Plusieurs capteurs (« sources »)** : MODIS (ancien, 1 km, longue série) et trois VIIRS (375 m, plus précis). On les prend en version NRT (*Near Real Time*, publiée quelques heures après le passage du satellite). Le premier lancement réel a montré que VIIRS S-NPP n'est plus produit depuis novembre 2026 : il a été retiré (voir JOURNAL.md, « premier lancement réel »).

Un piège anticipé par prudence (à confirmer au premier appel réel) : une erreur comme « clé invalide » peut revenir **en texte brut avec un code HTTP 200** (« succès »). Se fier uniquement au code HTTP ferait enregistrer un message d'erreur comme si c'étaient des données. On verra comment on s'en protège au §4.

---

## 2. Poser le squelette du projet

Avant le code métier, on installe ce qui garantit la qualité **dès le premier commit**. Ajouter tests et CI « plus tard » ne se fait en pratique jamais.

| Fichier | Rôle | Pourquoi ce choix |
|---|---|---|
| `pyproject.toml` | Déclare le paquet, ses dépendances, la config de ruff et pytest | Standard Python moderne : un seul fichier de config. |
| `uv.lock` | Versions exactes de toutes les dépendances | La CI et ta machine installent **exactement** la même chose. `uv` est très rapide et gère aussi la version de Python. |
| `src/feux_pipeline/` | Le code, en « src layout » | Oblige à installer le paquet pour l'importer : les tests testent ce qui sera vraiment livré, pas un fichier qui traîne. |
| `.env.example` | Liste des variables attendues, **sans valeurs secrètes** | Documente la config ; le vrai `.env` est ignoré par git. |
| `.gitignore` | Exclut `.env`, `data/`, `logs/`, `*.duckdb` | Ni secret ni donnée dans le dépôt public. |
| `.github/workflows/ci.yml` | À chaque push / PR : `uv sync --locked`, `ruff check`, `ruff format --check`, `pytest` | Un code qui ne passe pas le lint ou les tests est signalé en rouge immédiatement. |

Dépendances, volontairement peu nombreuses :

- `httpx` : client HTTP moderne, avec timeouts et un écosystème de test (`respx`) ;
- `duckdb` : base analytique dans un simple fichier, sans serveur à administrer (gratuit, léger, parfait pour dbt ensuite) ;
- `python-dotenv` : lit le fichier `.env`.

En développement seulement : `pytest`, `pytest-cov` (couverture), `respx` (simule l'API), `ruff` (lint + formatage).

---

## 3. La configuration : tout vient de l'environnement

Fichier : `src/feux_pipeline/config.py`

**Principe :** le code ne contient aucune valeur propre à une machine ou secrète. Tout passe par des variables d'environnement (règle « 12-factor app »). Avantages :

- la clé n'est jamais dans git ;
- le même code tourne en local (`.env`) et dans GitHub Actions (secrets du dépôt) ;
- passer au monde = changer `FIRMS_BBOX`, sans toucher au code.

Ce que fait le module, dans l'ordre :

1. `load_dotenv()` charge `.env` s'il existe (sans écraser une variable déjà définie).
2. Chaque variable est **validée tout de suite** : rectangle bien formé et dans les bornes, capteurs connus, entiers dans une plage raisonnable (`FIRMS_CHUNK_DAYS` entre 1 et 10, puisque c'est la limite de l'API).
3. En cas de problème, on lève une `ConfigError` avec un message clair (« FIRMS_MAP_KEY manquante : copiez .env.example en .env… »), et le programme sort avec le code 2.

**Pourquoi valider au démarrage ?** C'est le principe « *fail fast* » : mieux vaut planter en 0,1 s avec un message explicite que faire 40 requêtes avant de découvrir une faute de frappe.

Le résultat est un objet `Settings` **immuable** (`frozen=True`) : personne ne peut le modifier en cours de route par accident.

---

## 4. Le client HTTP : parler à FIRMS et survivre à ses pannes

Fichier : `src/feux_pipeline/firms_client.py`

### 4.1 Classer les erreurs avant de réessayer

La question centrale : **cette erreur vaut-elle la peine de réessayer ?** Réessayer une clé invalide 5 fois ne sert à rien et consomme du quota. On définit donc trois types d'erreurs :

| Exception | Exemples | Réaction |
|---|---|---|
| `FirmsError` (définitive) | clé invalide, HTTP 400/403/404 | On abandonne tout de suite. |
| `FirmsRetryableError` (transitoire) | HTTP 500/502/503/504, timeout, coupure réseau, réponse inattendue | On réessaie après une attente. |
| `FirmsRateLimitError` (quota) | HTTP 429, « Exceeding allowed transaction limit » | On réessaie, mais après une **longue** attente (120 s). |

### 4.2 Vérifier le contenu, pas seulement le code HTTP

`check_body()` regarde la première ligne de la réponse. Si elle commence par `latitude`, c'est bien l'en-tête du CSV. Sinon, on lit le message pour décider s'il s'agit d'un problème de quota, de clé ou d'autre chose. C'est la parade au piège du « 200 qui est en fait une erreur » vu au §1.

### 4.3 La reprise avec attente exponentielle (*exponential backoff*)

Quand un serveur est surchargé, le bombarder de nouvelles requêtes aggrave la situation. On attend donc de plus en plus longtemps entre les essais : 2 s, 4 s, 8 s, 16 s (doublement, plafonné à 60 s), pour 5 essais au maximum. Au-delà, on abandonne proprement et c'est l'étage au-dessus (§6) qui décide quoi faire.

Détail de conception : la fonction d'attente (`sleep`) est **injectée** dans le constructeur. En production c'est `time.sleep` ; dans les tests, une fonction qui note juste la durée demandée. Les tests vérifient ainsi la séquence 1 s puis 2 s **sans attendre réellement**.

### 4.4 Ne jamais afficher la clé

La clé fait partie de l'URL. Deux protections :

- `redact()` remplace la clé par `***` dans tous nos messages de log ;
- les logs de la bibliothèque `httpx` (qui affichent l'URL complète) sont limités au niveau WARNING.

---

## 5. Le stockage brut : DuckDB, la clé de dédoublonnage et les transactions

Fichier : `src/feux_pipeline/storage.py`

### 5.1 Quatre tables, deux schémas

| Table | Contenu |
|---|---|
| `raw.firms_detections` | Les détections, telles que reçues |
| `meta.ingestion_state` | Pour chaque (capteur, zone) : la dernière date chargée avec succès |
| `meta.ingestion_runs` | Une ligne par exécution du script |
| `meta.ingestion_windows` | Une ligne par fenêtre demandée à l'API |

Le schéma `raw` contient les données, `meta` contient les informations **sur** le pipeline. Les séparer évite de les mélanger quand dbt arrivera.

### 5.2 Pourquoi tout stocker en texte dans la couche brute ?

C'est la règle de la couche « bronze » / « brut » : **ne rien interpréter à l'ingestion**. Si on convertissait `confidence` en nombre maintenant, les valeurs VIIRS (`l`, `n`, `h`) planteraient ou seraient perdues. En gardant le texte d'origine, on peut toujours refaire le nettoyage autrement plus tard, sans retélécharger. Le typage se fera dans dbt, à l'étape 3.

MODIS et VIIRS n'ont pas exactement les mêmes colonnes (`brightness` d'un côté, `bright_ti4` de l'autre). Plutôt que deux tables, on prend l'**union des colonnes** : chaque capteur remplit les siennes, les autres restent à `NULL`.

### 5.3 La clé primaire, source de l'idempotence

Une détection est identifiée par : capteur + latitude + longitude + date + heure + satellite. Cette combinaison est déclarée **clé primaire**, et l'insertion utilise `on conflict do nothing` : une ligne déjà présente est simplement ignorée.

Conséquence : on peut redemander une période déjà chargée sans créer de doublon. C'est ce qui rend possibles la relance après erreur **et** le chevauchement volontaire du §6.2.

### 5.4 La transaction, source de l'atomicité

`load_window()` fait trois choses :

1. insérer les lignes du fichier CSV ;
2. compter combien étaient vraiment nouvelles ;
3. avancer l'état (`last_end_date`) à la fin de la fenêtre.

Les trois sont dans **une seule transaction** (`begin` … `commit`, et `rollback` en cas d'exception). Imaginons que le script plante entre l'étape 1 et l'étape 3, sans transaction :

- soit les données sont là mais l'état n'a pas avancé (pas grave grâce à l'idempotence) ;
- soit, pire, l'état a avancé mais pas les données, et **ces jours ne seront plus jamais redemandés**. C'est une perte silencieuse.

Avec la transaction, ce second cas est impossible : l'état n'avance que si les données sont bien écrites.

Un détail : l'état est mis à jour avec `greatest(ancien, nouveau)`, pour qu'il ne puisse jamais reculer.

---

## 6. L'orchestration de l'ingestion : l'incrémental et la reprise

Fichier : `src/feux_pipeline/ingest.py`

### 6.1 Planifier les fenêtres (`plan_windows`)

C'est une **fonction pure** : elle prend des dates et renvoie une liste de fenêtres, sans réseau ni base de données. Elle est donc facile à tester exhaustivement.

- **Premier lancement** (aucun état) : on remonte `FIRMS_BACKFILL_DAYS` jours (10 par défaut).
- **Lancements suivants** : on repart de la dernière date chargée.
- On avance jusqu'à **aujourd'hui en UTC** (les dates FIRMS sont en UTC ; utiliser l'heure de Paris décalerait les jours).
- On découpe en fenêtres de `FIRMS_CHUNK_DAYS` jours (5 par défaut, max 10).

Exemple : dernière date chargée le 7 juillet, on est le 10, fenêtres de 5 jours, donc une seule fenêtre du 7 au 10.

**Pourquoi 5 jours et pas 10 ?** Si une requête échoue, on perd moins de travail, et une grosse requête compte pour plus de transactions dans le quota. C'est réglable.

### 6.2 Le chevauchement d'un jour

Les données NRT d'une journée **continuent d'arriver** après coup : si on lance à 8 h UTC, les passages de satellite de l'après-midi ne sont pas encore publiés. On redemande donc toujours le dernier jour déjà chargé (`FIRMS_OVERLAP_DAYS=1`). Les détections déjà connues sont ignorées par la clé primaire, seules les nouvelles s'ajoutent. **Le chevauchement n'est sûr que parce que l'insertion est idempotente** : les deux décisions vont ensemble.

### 6.3 Pour chaque fenêtre (`_ingest_window`)

1. Appeler l'API (avec ses reprises, §4).
2. Écrire la réponse **telle quelle** dans `data/landing/firms/{capteur}/{début}_{n}d.csv`. C'est la **zone de dépôt** : si le chargement en base échoue ou si on veut le rejouer, on a le fichier sans reconsommer le quota. C'est aussi précieux pour déboguer (« qu'est-ce que l'API a vraiment renvoyé ? »).
3. Charger le fichier dans DuckDB (transaction du §5.4).
4. Enregistrer le résultat de la fenêtre dans `meta.ingestion_windows`, succès ou échec.

Entre deux requêtes, une pause d'une seconde, par politesse envers l'API.

### 6.4 Que faire quand une fenêtre échoue ?

Les choix possibles étaient :

- tout arrêter : un capteur en panne bloquerait les autres ;
- sauter la fenêtre et continuer ce capteur : l'état avancerait par-dessus un **trou** qui ne serait jamais comblé ;
- **arrêter ce capteur seulement et passer aux autres** : c'est le choix retenu.

L'état du capteur en panne reste sur la dernière fenêtre réussie, donc le prochain lancement reprend exactement là. Le script finit avec le **code de sortie 1** : dans GitHub Actions, l'exécution apparaîtra en rouge, ce qui rend l'échec visible au lieu de le cacher.

Statut final d'une exécution : `success` (tout est passé), `partial` (une partie a échoué), `failed` (rien n'est passé).

### 6.5 Les journaux (logs)

Chaque message part à la fois sur la console et dans `logs/ingest.log`, avec horodatage et niveau (INFO, WARNING, ERROR). La dernière ligne résume l'exécution :

```
Fin 20261210T200102Z-a1b2c3 : statut=success fenêtres=4/4 lignes reçues=312 nouvelles=287 durée=9.4s
```

---

## 7. L'historique des exécutions (observabilité)

Les logs sont faits pour un humain qui lit ; une **table** se prête aux requêtes et aux graphiques. Chaque exécution laisse donc une ligne dans `meta.ingestion_runs` :

`run_id`, début, fin, statut, zone, capteurs, fenêtres réussies / échouées, nombre de requêtes HTTP, lignes reçues, lignes **nouvelles**, durée, message d'erreur.

La ligne est créée au début avec le statut `running` puis complétée à la fin dans un bloc `finally`, donc **même si le script plante**. Une ligne restée à `running` signale un plantage dur.

L'écart entre « lignes reçues » et « lignes nouvelles » montre le chevauchement à l'œuvre. C'est aussi un indicateur de santé : si « nouvelles » tombe à 0 plusieurs jours de suite en plein été, quelque chose cloche. Cette table alimentera directement l'étape 7 (tableau d'observabilité).

---

## 8. Les tests : prouver que ça marche sans appeler l'API

Fichiers : `tests/`. Bilan : 40 tests, 93 % de couverture, quelques secondes.

**Pourquoi ne pas appeler la vraie API dans les tests ?** Les tests doivent être rapides, gratuits, reproductibles, et tourner en CI sans clé. On simule donc l'API, de deux façons :

- **`respx`** intercepte les requêtes `httpx` et renvoie ce qu'on veut : un 503, un timeout, un texte « Invalid MAP_KEY »… On teste ainsi le client HTTP pour de vrai, réseau excepté.
- **`FakeClient`** remplace complètement le client pour tester l'orchestration : on lui dit « pour telle fenêtre, réponds ce CSV » ou « lève une erreur ».

Ce qui est couvert, par fichier :

| Fichier | Ce qu'on vérifie |
|---|---|
| `test_config.py` | Variables valides acceptées ; zone inversée, capteur inconnu ou clé absente refusés avec un message clair |
| `test_firms_client.py` | Succès ; 503 puis timeout puis succès avec attentes 1 s puis 2 s ; abandon après 5 essais ; quota, donc attente longue ; clé invalide et HTTP 400 **non** réessayés ; clé masquée dans les logs |
| `test_ingest.py` | Découpage des fenêtres (premier lancement, incrémental, après un trou, et pour **chaque** taille de 1 à 10 : aucune date oubliée ni en double) ; chargement complet et historique ; **relance idempotente** (aucun doublon) ; **panne au milieu puis reprise** au bon endroit ; MODIS et VIIRS dans la même table |

Le test « panne puis reprise » est le plus important : il reproduit exactement le scénario redouté (l'API tombe à la 2e fenêtre), vérifie que l'état est resté à la 1re fenêtre, puis relance et vérifie que tout est rattrapé sans doublon.

---

## 9. Ce qu'il reste à régler

- **Premier appel réel** : l'environnement de développement n'avait pas accès à FIRMS. Le comportement réel (format exact, volumes) est à confirmer au premier lancement avec une vraie clé.
- **Persistance dans GitHub Actions** (étape 5) : le runner repart de zéro à chaque fois, donc la base DuckDB et l'état disparaîtraient. Il faudra les stocker quelque part entre deux exécutions.
- **Profondeur de l'historique NRT** via l'API : pour remonter plusieurs années, il faudra les produits « SP » ou l'archive FIRMS.
- **Filtrage des faux feux** (industries, torchères) : couche nettoyée, étape 3.

---

## Récapitulatif : l'ordre et la logique

1. **Lire la doc**, parce que les limites de l'API imposent le découpage en fenêtres, la gestion du quota et la vérification du contenu.
2. **Squelette et CI**, pour que la qualité soit garantie dès le départ.
3. **Configuration validée**, pour un code sans secret, réutilisable de la France au monde, qui échoue vite.
4. **Client robuste**, avec des erreurs classées et des reprises à attente croissante.
5. **Stockage**, où la clé primaire apporte l'idempotence et la transaction l'atomicité.
6. **Orchestration**, où l'état apporte l'incrémental, le chevauchement rattrape les données tardives et l'arrêt par capteur évite les trous.
7. **Historique**, qui rend chaque exécution mesurable.
8. **Tests**, qui démontrent chaque garantie, en particulier la reprise après panne.
