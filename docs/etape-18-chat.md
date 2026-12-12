# Étape 18 : un chat sur les données, gratuit

Un bouton « Poser une question » en bas de chaque page ouvre un chat. Les réponses viennent d'un modèle de langage qui ne voit qu'un résumé des données publiées.

```
navigateur ──question──▶ proxy Cloudflare Worker ──question + résumé + clé──▶ API Mistral
                         (limite de débit, clé secrète)       ▲
                                                             └─ donnees/contexte-ia.md (site, cache 1 h)
```

## Ce qui a été ajouté

| Fichier | Rôle |
|---|---|
| `src/feux_pipeline/tableau/contexte_ia.py` | Écrit `donnees/contexte-ia.md` à chaque génération du site : définitions et agrégats (régions, années, 30 départements, 25 plus grands épisodes, saisons VIIRS, feux déclarés vus, sécheresse) |
| `chat/worker.js` | Proxy : vérifie l'origine, limite le débit, valide la question, ajoute les consignes et le résumé, appelle le modèle |
| `chat/wrangler.toml` | Configuration du Worker (fournisseur, modèle, limites) |
| `src/feux_pipeline/tableau/statique/chat.js` | Le chat dans la page, affiché seulement si la variable `SITE_CHAT_URL` est définie |

## Décisions

**Mistral (offre gratuite « Experiment »).** Entreprise française, hébergement en Europe, bon en français, et le quota le plus large des offres gratuites testées : 1 requête par seconde, 1 milliard de jetons par mois, sans carte bancaire. Écartés : Gemini, dont l'offre gratuite ne peut pas servir des utilisateurs de l'Espace économique européen ; Groq, limité à 200 000 jetons par jour, soit une soixantaine de questions avec le résumé des données. Le Worker parle le format « chat completions » d'OpenAI : changer de fournisseur, c'est changer `API_URL`, `MODELE` et la clé.

**Un résumé, pas de requêtes SQL.** Le modèle reçoit environ 10 000 jetons d'agrégats déjà publiés. Pas d'outil qui exécute des requêtes : rien à sécuriser côté base, et les chiffres sont ceux du site. Limite : une question trop fine (une commune, un jour précis) n'a pas de réponse ; le modèle doit alors le dire et renvoyer vers la page utile.

**La clé ne quitte jamais Cloudflare.** Elle est un secret du Worker. Le navigateur ne connaît que l'adresse du Worker. Les erreurs du fournisseur restent dans les journaux du Worker.

**Garde-fous.**
- Seule l'origine du site est acceptée (CORS et contrôle de l'en-tête `Origin`).
- Limites de débit Cloudflare : 4 questions par minute et par adresse IP, 30 par minute pour tout le site.
- Question de 1 000 caractères au plus, 8 messages d'historique, corps de 16 Ko, réponse de 700 jetons.
- Réponse affichée en texte brut (`textContent`) : rien n'est interprété comme du HTML.
- La politique de sécurité du contenu (CSP) n'autorise que l'adresse du Worker en plus de l'IGN.

## Mise en service

1. **Mistral** : créer un compte sur [console.mistral.ai](https://console.mistral.ai), choisir l'offre gratuite « Experiment » (numéro de téléphone demandé), créer une clé d'API. Dans les réglages de confidentialité de l'organisation, désactiver si possible l'usage des requêtes pour l'entraînement.
2. **Cloudflare** : créer un compte gratuit sur [dash.cloudflare.com](https://dash.cloudflare.com), puis :
   ```bash
   cd chat
   npx wrangler login
   npx wrangler secret put CLE_API   # coller la clé Mistral
   npx wrangler deploy               # affiche l'adresse https://feux-chat.<compte>.workers.dev
   ```
3. **GitHub** : dans *Settings → Secrets and variables → Actions → Variables*, créer la variable `SITE_CHAT_URL` avec l'adresse du Worker. Le chat apparaît au prochain « Pipeline quotidien ».

Pour couper le chat : supprimer la variable `SITE_CHAT_URL` (le bouton disparaît à la publication suivante) ou `npx wrangler delete`.

## Tests

- `node --test chat/worker.test.mjs` (9 tests, sans dépendance) : réponse, clé jamais renvoyée, origine refusée, préflight, limites de débit, quota du fournisseur, erreur du fournisseur masquée, contexte absent, validation.
- `tests/test_tableau.py` : site sans chat par défaut, résumé publié, chat et CSP sur chaque page quand `SITE_CHAT_URL` est définie, adresse non https refusée.

## Limites

- L'offre gratuite de Mistral peut utiliser les requêtes pour entraîner ses modèles : la note sous le chat demande de ne pas écrire d'informations personnelles.
- Les limites de débit de Cloudflare sont approximatives et comptées par centre de données ; l'en-tête `Origin` se falsifie hors navigateur. Un abus ne coûte rien (offres gratuites) mais peut épuiser le quota du jour.
- Un modèle peut se tromper malgré les consignes, ou être détourné du sujet par une question habile : les réponses ne servent qu'à orienter vers les pages du site.
- Le déploiement réel (Worker, Mistral) n'a pas été testé : seuls le code et l'affichage l'ont été, avec un faux fournisseur.
