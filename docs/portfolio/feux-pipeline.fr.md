---
title: "Feux détectés par satellite en France"
summary: "Un pipeline de données automatisé et gratuit sur les détections de feux de la NASA : ingestion incrémentale, DuckDB et dbt, porte de qualité bloquante, Dagster, exécution quotidienne sur GitHub Actions et tableau de bord public."
period: "Décembre 2026"
context: "Projet personnel"
stack: ["Python", "DuckDB", "dbt", "Dagster", "GitHub Actions", "GitHub Pages", "Plotly", "pytest", "ruff"]
repo: "https://github.com/spoof1052/feux-pipeline"
kind: data
order: 1
---

## Le problème

Je voulais répondre à trois questions avec des données ouvertes :

- quelles régions françaises brûlent le plus ;
- si la saison des feux commence plus tôt ;
- quelle part des feux déclarés les satellites détectent.

La NASA publie chaque jour les points chauds vus par ses satellites (FIRMS), mais deux pièges rendent ces données trompeuses telles quelles :

- un point chaud n'est pas forcément un feu : une aciérie chauffe tous les jours au même endroit ;
- le nombre de détections dépend du nombre de satellites en orbite.

Le défi était donc double : construire une chaîne qui tourne seule chaque jour, sans serveur ni coût, et qui ne publie **jamais** de données fausses.

## Ce que j'ai fait

- **Ingestion incrémentale** en Python depuis l'API FIRMS. Elle ne redemande que les jours manquants, plus la veille pour les données tardives. Les erreurs temporaires sont relancées, chaque fenêtre est chargée de façon atomique, et les doublons sont ignorés grâce à une clé primaire.
- **Stockage et transformation** avec DuckDB et dbt, en trois couches (brute, nettoyée, métier). Chaque détection est rattachée à son département par SQL spatial. Les détections douteuses sont **qualifiées plutôt que supprimées** : confiance faible, source de chaleur persistante, ou site industriel repéré par croisement avec le registre public IREP (9 526 établissements).
- **Une mesure robuste** : les mailles-jours, c'est-à-dire les mailles d'environ 1 km en feu chaque jour, plutôt que le nombre de détections. Les mailles voisines dans l'espace et le temps sont regroupées en **épisodes de feu** par une requête SQL récursive.
- **Une porte de qualité bloquante** : 94 tests de données et 5 tests unitaires dbt. Les tables ne sont exportées qu'après tous les contrôles, et si un seul échoue, la publication de la veille reste en place.
- **L'orchestration** avec Dagster, où chaque modèle dbt devient un asset et chaque test un contrôle. Le même job tourne chaque matin sur GitHub Actions, et la base est conservée d'un jour à l'autre dans une release GitHub.
- **Un tableau de bord statique** généré en Python (Jinja2, Plotly) et publié sur GitHub Pages. Il comprend une carte de chaque détection à la précision du pixel satellite et un thème « nuit » inspiré des cartes de Nicolas Bouchaid.
- **L'observabilité** : chaque étape de chaque exécution est enregistrée, et une page « Santé du pipeline » les montre. Un rapport s'affiche sur chaque run, et une issue GitHub s'ouvre au premier échec puis se ferme au retour à la normale.
- Chaque décision et chaque problème sont notés dans un journal de bord.

## Comment je l'ai évalué

- **127 tests pytest** (API simulée, reprise sur erreur, idempotence, porte de qualité, génération du site) et **99 contrôles dbt**. La CI les lance à chaque modification, y compris les tests spatiaux et le job Dagster complet.
- **Incrémental vérifié sur données réelles** : le premier lancement fait 8 requêtes et charge 335 détections en 12,2 s. Le second fait 3 requêtes, reçoit 39 lignes et n'en insère aucune : il n'y a aucun doublon.
- **Le filtre industriel vérifié à la main** : les 143 détections écartées sur 222 tombent autour de quatre établissements de la zone de Fos-sur-Mer et de l'étang de Berre. J'ai vérifié chaque établissement par son nom (chaux, chimie, raffinage d'huiles).
- **En production** : le job quotidien dure de 31 à 55 s, plus 12 à 18 s de mise en ligne, et la base compressée pèse 4,4 Mo. Le coût est de 0 €.
- **La porte de qualité testée par un vrai incident** : le premier lancement sur GitHub Actions a échoué (dbt recevait un chemin relatif sur une machine neuve). Rien n'a été publié.

## Ce que ça a changé

- **Le classement des régions s'est inversé.** Sans le filtre industriel, Provence-Alpes-Côte d'Azur arrivait en tête avec 63 mailles-jours, presque toutes dues à la zone industrielle de Fos. Une fois les 143 détections industrielles écartées (64 % des détections en France), elle tombe à 7, derrière l'Occitanie (30).
- **Un audit a trouvé une aciérie en tête des « feux ».** Le premier épisode de la carte était la zone des hauts-fourneaux de Dunkerque, vue chaude 2 jours seulement, sous le seuil de 3 jours de la règle industrielle. Seuil passé à 2 jours après avoir vérifié sur la base que rien d'autre n'était écarté : 11 détections de plus écartées, les Hauts-de-France passent de 8 à 1 maille-jour.
- Sur les dix premiers jours de décembre 2026, il reste **66 feux probables**, soit 49 mailles-jours en 32 épisodes, dans 18 départements.
- Le pipeline tourne seul chaque matin. Le site public dit lui-même quand il a été mis à jour, et ce qu'il ne sait pas encore : la tendance de la saison demande plusieurs étés de données.

## Ce que j'en retiens

- **Tester depuis une machine neuve.** Mon environnement gardait un fichier généré qui masquait un bug de chemin relatif. Seule la première exécution sur un runner vierge l'a révélé.
- **Une source peut s'arrêter sans erreur.** Le satellite Suomi NPP a cessé d'être traité par FIRMS, mais l'API renvoyait simplement zéro ligne. D'où le contrôle « capteur muet », qui compare chaque capteur aux autres.
- **Les données brutes mentent par défaut.** Près des deux tiers des points chauds en France sur la période étaient des usines. Croiser avec un référentiel public a plus apporté que n'importe quel réglage de seuil.
- **Mesurer ce qui ne dépend pas de l'instrument.** Compter des mailles-jours plutôt que des détections rend les comparaisons possibles quand la flotte de satellites change.
- **Dire ce qu'on ne sait pas.** Une page qui annonce « pas encore de réponse possible » vaut mieux qu'une tendance calculée sur dix jours.
