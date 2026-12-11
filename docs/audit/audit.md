# Audit du projet feux-pipeline

Audit du 11 décembre 2026, sur `main` au commit `155e818` (étapes 1 à 8 fusionnées).
Périmètre : le dépôt, le pipeline (GitHub Actions, Dagster, dbt, DuckDB) et le tableau de
bord publié sur GitHub Pages.

Méthode : lecture de tout le code, des gabarits et des workflows ; `ruff` et `pytest`
relancés ; base de production téléchargée depuis la release `donnees` et interrogée en SQL
pour vérifier ce que le site affiche. Le site en ligne date de l'exécution manuelle de
00:25 UTC (commit `6bcdcbc`) : les étapes 7 et 8 (page Santé) n'y seront qu'après la
prochaine exécution quotidienne.

## 1. Grille de notation (100 points)

La grille est fixée avant la notation. Chaque critère a un barème ; un point retiré l'est
pour un constat précis, et un point repris l'est pour une correction précise (section 4).

| Bloc | Critère | Points |
|---|---|---|
| **A. Sécurité** (30) | A1. Secrets et données sensibles (code, journaux, données publiées) | 6 |
| | A2. Droits des workflows GitHub Actions (moindre privilège) | 6 |
| | A3. Chaîne d'approvisionnement (actions, dépendances, mises à jour) | 6 |
| | A4. Sécurité du site (XSS, CSP, ressources externes) | 8 |
| | A5. Exposition des données publiées (release, Parquet) | 4 |
| **B. Normes de code** (30) | B1. Structure, lisibilité, duplication | 6 |
| | B2. Typage vérifié | 5 |
| | B3. Tests (couverture des chemins critiques) | 8 |
| | B4. Lint, format, CI, garde-fous locaux | 5 |
| | B5. Documentation et journal cohérents avec le code | 6 |
| **C. Justesse du site** (40) | C1. Exactitude des mesures affichées | 12 |
| | C2. Libellés et cohérence entre pages | 8 |
| | C3. Limites dites honnêtement | 10 |
| | C4. Page Santé et observabilité | 5 |
| | C5. Lisibilité et accessibilité des graphiques | 5 |

## 2. Note initiale : 66 / 100

| Critère | Note | Constats |
|---|---|---|
| A1 | 4 / 6 | Bien : aucune clé dans le code, `.env.example`, clé masquée dans les journaux (`firms_client.redact`), journaux `httpx` coupés. **Manque** : le message d'une erreur est enregistré tel quel (`observabilite.etape`, `ingest._ingest_window`) puis **publié** sur la page Santé, dans la release publique et dans l'issue d'alerte. Une erreur réseau qui contiendrait l'URL de l'API (où se trouve la clé) serait publiée. |
| A2 | 3 / 6 | Bien : déploiement Pages dans un job séparé, seul à avoir `pages: write`. **Manque** : `GH_TOKEN` (droit d'écriture sur le dépôt et les issues) est déclaré pour **tout** le workflow, donc visible du code Dagster/dbt et des données téléchargées ; `actions/checkout` garde le jeton dans `.git/config` (`persist-credentials` par défaut). |
| A3 | 2 / 6 | Bien : `uv.lock` et `uv sync --locked`. **Manque** : actions tierces épinglées par étiquette (`@v6`, `@v8.0.0`), modifiables par leur auteur ; aucune mise à jour automatique (Dependabot) ; le job de production installe aussi les dépendances de développement ; cache `setup-uv` partagé avec un job qui a des droits d'écriture. |
| A4 | 5 / 8 | Bien : échappement automatique Jinja2, info-bulles échappées (`html.escape`), JSON Plotly échappé (vérifié avec `</script>`), aucun CDN, Plotly copié localement. **Manque** : aucune politique de sécurité du contenu (CSP) ni politique de référent ; rien ne limiterait un script injecté. |
| A5 | 4 / 4 | Release et Parquet : détections satellite, contours, registre IREP (établissements, pas de personnes). Aucune donnée personnelle. |
| B1 | 4 / 6 | Modules bien découpés, docstrings utiles. **Manque** : la logique « contrôle puis publication » est écrite deux fois (`publish.run` et `orchestration.publication`) ; `publish.run` recopie le corps de `publish.controler`. |
| B2 | 2 / 5 | Annotations presque partout, mais aucun vérificateur de types en CI ; plusieurs paramètres sans type (`result`, `con`, `client`). |
| B3 | 6 / 8 | 127 tests, 90 % de couverture, `dbt build` de bout en bout en CI. **Manque** : la porte de qualité telle qu'elle tourne en production (`orchestration.publication`) n'est pas testée (fichier couvert à 39 %). C'est pourtant l'exigence « un échec doit bloquer la publication ». |
| B4 | 4 / 5 | `ruff check` et `ruff format` en CI. **Manque** : aucun garde-fou avant commit (pre-commit). |
| B5 | 5 / 6 | README FR/EN, une doc par étape, journal tenu. **Manque** : petites incohérences (`dim_regions.sql` parle de « détections par 1 000 km² » alors que le site rapporte à 10 000 km²). |
| C1 | 5 / 12 | **Le premier « épisode de feu » de la carte (« Nord, 7 déc. ») est la zone industrialo-portuaire de Dunkerque** : 6 détections de nuit (02:21 UTC) à 1,4 km de SGA, Dillinger, EQIOM, à côté des hauts-fourneaux. Vue chaude 2 jours sur 10, sous le seuil de 3 jours de la règle « site industriel ». Elle fait aussi des Hauts-de-France la 2e région « qui brûle le plus » (7 de ses 8 mailles-jours). **Et** l'accueil affiche « 18 départements touchés sur 101 » alors que la zone interrogée ne couvre que les 96 départements de métropole. |
| C2 | 6 / 8 | La carte annonce « chaque détection des 30 derniers jours » alors qu'il n'y en a que 10. La carte de chaleur affiche 0 pour un mois non collecté (trou de collecte) au lieu d'une case vide : « aucun feu » et « pas de données » se confondent. |
| C3 | 6 / 10 | Bien : période courte, saison non encore mesurable, BDIFF absente, détection ≠ incendie. **Manque** : la page Méthode présente la règle « source de chaleur persistante » (4 jours étalés sur 30 jours) comme active, alors qu'elle ne peut pas se déclencher avant 30 jours d'historique ; rien ne dit que la règle industrielle a besoin de quelques jours de recul pour reconnaître un site (cas de Dunkerque). |
| C4 | 5 / 5 | Historique des exécutions, durée, lignes, contrôles, capteurs muets, statut de la publication courante corrigé : complet et vérifié par les tests. |
| C5 | 5 / 5 | Tableaux de données sous chaque graphique, palette vérifiée pour les daltoniens, noms d'épisodes écrits et doublés d'un tableau, `aria-*` en place. |
| **Total** | **66 / 100** | A 18 / 30 · B 21 / 30 · C 27 / 40 |

## 3. Plan de corrections

Chaque ligne dit ce qui change et les points qu'elle peut rendre, une fois vérifiée.

| # | Correction | Critère | Points |
|---|---|---|---|
| 1 | Masquer la clé FIRMS (et tout secret connu) dans chaque message d'erreur avant de l'enregistrer, de le publier ou de l'écrire dans l'issue ; test qui le prouve | A1 | +2 |
| 2 | `GH_TOKEN` déclaré seulement dans les étapes qui en ont besoin ; `persist-credentials: false` | A2 | +3 |
| 3 | Actions épinglées par empreinte (SHA) ; Dependabot (actions et uv) ; `--no-dev` et sans cache dans le job de production | A3 | +4 |
| 4 | CSP en balise `meta`, avec l'empreinte SHA-256 de chaque script en ligne calculée à la génération ; politique de référent ; test qui vérifie qu'aucun script n'échappe à la CSP ; vérification dans un vrai navigateur | A4 | +3 |
| 5 | Une seule implémentation de la porte de qualité, partagée par la CLI et Dagster | B1 | +1 |
| 6 | `mypy` en CI sur `src/`, paramètres typés | B2 | +2 |
| 7 | Tests de l'asset `publication` : fraîcheur en échec = rien n'est publié ; succès = publication et manifeste | B3 | +2 |
| 8 | Configuration pre-commit (ruff) | B4 | +1 |
| 9 | Commentaires et docs remis d'accord avec le code | B5 | +1 |
| 10 | Règle industrielle : seuil abaissé de 3 à 2 jours d'activité autour d'un établissement. Vérifié sur la base de production : écarte exactement les 11 détections de Dunkerque (7 mailles-jours), aucun autre feu touché | C1 | +5 |
| 11 | Dénominateur des départements : métropole seulement (96) | C1 | +2 |
| 12 | Libellé de la carte : nombre de jours réellement affichés ; carte de chaleur : case vide pour un mois non collecté | C2 | +2 |
| 13 | Page Méthode : dire quand chaque règle d'exclusion devient active, et ce que cela implique pendant les premières semaines | C3 | +3 |

Note visée après corrections : **97 / 100**. Points qui resteraient perdus, et pourquoi :
B1 (−1) : l'import du module Dagster a des effets de bord (variables d'environnement,
`dbt parse`), inhérents à la façon dont `dagster-dbt` charge un projet ; B2 (−1) : `mypy`
en mode standard, pas strict (Dagster et dbt ne sont pas entièrement typés) ; C3 (−1) : le site
n'est reconstruit qu'à l'exécution quotidienne, pas à chaque fusion sur `main` (choix
volontaire pour ne pas multiplier les appels à l'API FIRMS, mais un changement de code
met jusqu'à 24 h à être visible).

## 4. Note après corrections : 97 / 100

Chaque point repris correspond à une correction de la branche, vérifiée comme indiqué.

| Critère | Avant | Après | Correction et vérification |
|---|---|---|---|
| A1 | 4 | **6** | `config.masquer_secrets()` appliqué aux erreurs d'ingestion, aux détails des étapes, aux messages dbt et au rapport. Tests : une erreur contenant la clé est enregistrée avec `***` (`test_erreur_enregistree_sans_la_cle`, `test_etape_en_erreur_ne_publie_jamais_la_cle`). |
| A2 | 3 | **6** | `permissions: {}` au niveau du workflow, droits déclarés par job ; `GH_TOKEN` seulement dans les 3 étapes qui appellent `gh` ; `persist-credentials: false`. |
| A3 | 2 | **6** | 5 actions épinglées par SHA (résolu avec `git ls-remote`), `.github/dependabot.yml` (actions et uv, chaque semaine), job de production en `uv sync --locked --no-dev` + `UV_NO_SYNC`, sans cache. |
| A4 | 5 | **8** | CSP `default-src 'none'`, scripts autorisés par empreinte SHA-256, seule origine externe `data.geopf.fr` ; `referrer` limité à l'origine. Vérifié dans Chromium : aucune violation sur les 6 pages, la carte MapLibre se dessine, un script injecté est bloqué. Test : chaque page a une CSP qui couvre tous ses scripts, sans `unsafe-inline` ni `unsafe-eval`. |
| A5 | 4 | 4 | Rien à corriger. |
| B1 | 4 | **5** | `publish.verifier_fraicheur()` et `publish.publier()` partagés par la CLI et Dagster ; `publier()` refuse une étape en échec. Reste : effets de bord à l'import du module Dagster. |
| B2 | 2 | **4** | `mypy` en CI (`check_untyped_defs`, `disallow_incomplete_defs`) : 20 erreurs corrigées, 0 restante. Reste : mode non strict. |
| B3 | 6 | **8** | Deux tests de l'asset `publication` exécuté par Dagster (`materialize`) : publie si tout est vert ; si la fraîcheur échoue, rien n'est publié et l'étape est enregistrée « bloque ». 130 tests réussis (9 tests dbt ignorés en local, exigés en CI). |
| B4 | 4 | **5** | `.pre-commit-config.yaml` (ruff, format, mypy), documenté dans le README. |
| B5 | 5 | **6** | Commentaires dbt et docs alignés (seuil, 10 000 km²) ; journal complété. |
| C1 | 5 | **12** | Seuil industriel à 2 jours : sur la base de production, Dunkerque (11 détections, 3 épisodes) est écarté et rien d'autre ; test unitaire dbt du cas. Dénominateur des départements limité à la métropole, testé. |
| C2 | 6 | **8** | La carte annonce les jours réellement montrés ; la carte de chaleur laisse vide un mois non collecté. Testés. |
| C3 | 6 | **9** | Encadré « Ces deux règles ont besoin de recul » sur la page Méthode, avec le nombre de jours de données. Reste : le site n'est reconstruit qu'à l'exécution quotidienne. |
| C4 | 5 | 5 | Rien à corriger. |
| C5 | 5 | 5 | Rien à corriger. |
| **Total** | **66** | **97** | A 30 / 30 · B 28 / 30 · C 39 / 40 |

Chiffres du site après correction (simulés en SQL sur la base de production, à confirmer
par la prochaine exécution quotidienne) : 154 détections écartées comme industrielles sur
222 (69 %), 66 feux probables, 49 mailles-jours, 32 épisodes, 18 départements ; régions :
Occitanie 30, Provence-Alpes-Côte d'Azur 7, Corse 5.

## 5. Recommandations hors note

- Reconstruire le site à chaque fusion sur `main` (déclencheur `push` limité à `src/` et
  `transform/`), si quelques appels de plus à l'API FIRMS sont acceptables.
- Avec un an de données, revoir la règle industrielle : compter les jours sur une fenêtre
  glissante plutôt que sur tout l'historique.
