# Étape 18 : un chat sur les données, gratuit

Un bouton « Poser une question » en bas de chaque page ouvre un chat. Les réponses viennent d'un modèle de langage qui ne voit qu'un résumé des données publiées.

```
navigateur ──question──▶ proxy Cloudflare Worker ──question + résumé──▶ Workers AI (Gemma 4)
                         (limite de débit)                    ▲
                                                             └─ donnees/contexte-ia.md (site, cache 1 h)
```

## Ce qui a été ajouté

| Fichier | Rôle |
|---|---|
| `src/feux_pipeline/tableau/contexte_ia.py` | Écrit `donnees/contexte-ia.md` à chaque génération du site : un résumé court des classements (définitions, régions, une ligne par année, 15 départements, 10 plus grands épisodes, 30 derniers jours, feux déclarés vus, sécheresse) |
| `src/feux_pipeline/tableau/fiches_ia.py` | Écrit `donnees/fiches/` : une fiche texte par département, grand épisode, région (toute la période et par année), commune touchée et année, plus l'index des noms |
| `chat/worker.js` | Proxy : vérifie l'origine, limite le débit, valide la question, ajoute les consignes et le résumé, appelle le modèle |
| `chat/wrangler.toml` | Configuration du Worker (fournisseur, modèle, limites) |
| `src/feux_pipeline/tableau/statique/chat.js` | Le chat dans la page, affiché seulement si la variable `SITE_CHAT_URL` est définie |

## Décisions

**Workers AI (Cloudflare), modèle Gemma 4 26B.** Le premier choix, l'offre gratuite de l'API Mistral, n'existe plus en décembre 2026 : la clé répondait « You need a subscription » (402). Workers AI tourne dans le même compte que le proxy : pas de second compte, pas de clé. L'allocation gratuite (10 000 neurones par jour) couvre près de 90 questions avec le résumé des données. Gemma 4 26B A4B est le meilleur rapport qualité/coût du catalogue gratuit (9 091 neurones par million de jetons lus, 27 273 par million écrits), avec une fenêtre de 256 000 jetons. Écartés : Gemini gratuit, interdit pour des utilisateurs de l'Espace économique européen ; Groq gratuit, limité à 8 000 jetons par minute, moins qu'une seule question avec le résumé. Le Worker sait aussi appeler une API compatible « chat completions » (variable `API_URL` et secret `CLE_API`), pour passer à un fournisseur payant sans changer le code.

**Un résumé et des fiches, pas de requêtes SQL.** Pas d'outil qui exécute des requêtes : rien à sécuriser côté base, et les chiffres sont ceux du site. Le modèle reçoit toujours un résumé court des classements (environ 2 000 à 3 000 jetons), car une recherche de fiches répond mal à « le plus grand » ou « quelle région ». Le proxy y ajoute les fiches des lieux et des années nommés dans la question (au plus 12 000 caractères, environ 3 500 jetons).

**Recherche par noms, sans base vectorielle.** `index.json` associe chaque nom normalisé (minuscules, sans accents ni ponctuation, « St » écrit « Saint ») à son code ; le proxy cherche dans la question les noms les plus longs d'abord (« Landes » le département avant la commune homonyme), puis les années et les mois. Une relance sans lieu (« Et en 2019 ? ») reprend les lieux de la question précédente. Une commune a une fiche si un feu déclaré y a démarré ou si une maille d'un grand épisode est plus proche de son centre que de celui de toute autre commune. Les mots courants qui sont aussi des communes (« mars », « feux », « bois ») ne comptent jamais seuls. Écarté pour l'instant : Cloudflare Vectorize (embeddings, index à mettre à jour chaque jour, jeton Cloudflare dans GitHub).

Limite : un jour précis ou un feu sans nom de lieu n'a pas de fiche ; le modèle doit alors le dire et renvoyer vers la page utile.

**Aucune clé côté navigateur.** Avec Workers AI, il n'y a pas de clé du tout ; avec une API externe, la clé est un secret du Worker. Le navigateur ne connaît que l'adresse du Worker. Les erreurs du modèle restent dans les journaux du Worker (`npx wrangler tail`).

**Garde-fous.**
- Seule l'origine du site est acceptée (CORS et contrôle de l'en-tête `Origin`).
- Limites de débit Cloudflare : 4 questions par minute et par adresse IP, 30 par minute pour tout le site.
- Question de 1 000 caractères au plus, 8 messages d'historique, corps de 16 Ko, réponse de 1 500 jetons, sans réflexion préalable du modèle.
- Réponse affichée en texte brut (`textContent`) : rien n'est interprété comme du HTML.
- La politique de sécurité du contenu (CSP) n'autorise que l'adresse du Worker en plus de l'IGN.

## Mise en service

1. **Cloudflare** : créer un compte gratuit sur [dash.cloudflare.com](https://dash.cloudflare.com) et valider l'adresse e-mail, puis :
   ```bash
   cd chat
   npx wrangler login
   npx wrangler deploy               # affiche l'adresse https://feux-chat.<sous-domaine>.workers.dev
   ```
   Sous Windows PowerShell, écrire `npx.cmd` au lieu de `npx`.
2. **GitHub** : dans *Settings → Secrets and variables → Actions → Variables*, créer la variable `SITE_CHAT_URL` avec l'adresse du Worker. Le chat apparaît au prochain « Pipeline quotidien ».

Pour couper le chat : supprimer la variable `SITE_CHAT_URL` (le bouton disparaît à la publication suivante) ou `npx wrangler delete`.

## Tests

- `node --test chat/worker.test.mjs` (22 tests, sans dépendance) : réponse par Workers AI et par une API externe, quota du jour épuisé, clé jamais renvoyée, origine refusée, préflight, limites de débit, quota du fournisseur, erreur du fournisseur masquée, contexte absent, validation ; normalisation des noms, repérage (nom le plus long, mots courants, homonymes, relance), choix des fiches, budget de caractères, fiches indisponibles (résumé seul).
- `tests/test_tableau.py::test_fiches_du_chat` : index, fiches de département, d'épisode, de commune, de région et d'année sur la publication fictive ; `test_normaliser_comme_le_proxy` garde la même normalisation des deux côtés.
- `tests/test_tableau.py` : site sans chat par défaut, résumé publié, chat et CSP sur chaque page quand `SITE_CHAT_URL` est définie, adresse non https refusée.

## Limites

- Au-delà de ~90 questions par jour, le chat répond que le quota est atteint jusqu'à minuit UTC (1 h à Paris).
- Les limites de débit de Cloudflare sont approximatives et comptées par centre de données ; l'en-tête `Origin` se falsifie hors navigateur. Un abus ne coûte rien (offres gratuites) mais peut épuiser le quota du jour.
- Un modèle peut se tromper malgré les consignes, ou être détourné du sujet par une question habile : les réponses ne servent qu'à orienter vers les pages du site.
- Workers AI n'est testé qu'avec une liaison simulée : le premier essai réel se fait après déploiement.
