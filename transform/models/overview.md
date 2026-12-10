{% docs __overview__ %}
# Feux : du point chaud satellite au feu probable

Ce projet dbt transforme les détections NASA FIRMS en tables prêtes à l'analyse.

| Couche | Schéma DuckDB | Rôle | Écrite par |
|---|---|---|---|
| Brute | `raw`, `meta` | Données telles que reçues, en texte, plus l'historique d'ingestion | Python (`feux-ingest`, `feux-ref`) |
| Nettoyée | `nettoye` | Typage, harmonisation MODIS / VIIRS, rattachement au département, repérage des sites persistants | dbt |
| Métier | `metier` | Faits qualifiés et agrégats qui répondent aux questions du projet | dbt |
| Référentiel | `referentiel` | Petits référentiels versionnés (régions) | dbt (seeds) |

Principe : **on signale, on ne supprime pas**. Une détection douteuse reste dans
`fct_detections` avec un motif ; ce sont les agrégats qui filtrent.

Données : NASA FIRMS ; contours des départements : data.gouv.fr (ODbL).
{% enddocs %}
