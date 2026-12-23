---
title: "Feux détectés par satellite en France"
summary: "Un pipeline de données automatisé et gratuit sur 26 ans de détections de feux de la NASA : ingestion incrémentale, DuckDB et dbt, porte de qualité bloquante, Dagster, exécution quotidienne sur GitHub Actions, comparaison avec les feux déclarés aux pompiers et tableau de bord public."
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
- **Une porte de qualité bloquante** : 132 tests de données et 6 tests unitaires dbt. Les tables ne sont exportées qu'après tous les contrôles, et si un seul échoue, la publication de la veille reste en place.
- **L'orchestration** avec Dagster, où chaque modèle dbt devient un asset et chaque test un contrôle. Le même job tourne chaque matin sur GitHub Actions, et la base est conservée d'un jour à l'autre dans une release GitHub.
- **Un tableau de bord statique** généré en Python (Jinja2, Plotly) et publié sur GitHub Pages. Il comprend une carte de chaque détection à la précision du pixel satellite et un thème « nuit » inspiré des cartes de Nicolas Bouchaid.
- **Le rattrapage de toute l'archive**, de novembre 2000 à aujourd'hui, par fenêtres de 5 jours, avec un budget de requêtes qui respecte le quota de l'API et une reprise là où le run précédent s'est arrêté. L'archive validée par la NASA remplace ensuite les données temps réel des mêmes jours, et MODIS et VIIRS restent deux séries séparées.
- **Le croisement avec les feux déclarés** : 52 811 feux de forêt déclarés aux pompiers de 2006 à 2025 (base BDIFF), qui ne donnent que la commune. Un feu déclaré compte comme vu si une détection satellite tombe dans sa commune, ou à moins de 2 km, entre la veille de l'alerte et 3 jours après, ou si une surface brûlée cartographiée par EFFIS (Copernicus) y touche aux mêmes dates. Le calcul de distance se fait en SQL spatial, en Lambert-93.
  Source : [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (ministère de l'Agriculture et IGN), [fiche data.gouv.fr](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff). Licence Ouverte 2.0 selon data.gouv.fr, confirmation demandée à l'IGN ; feux de 2006 à 2025, exportés le 11 décembre 2026. Le croisement est une version transformée par l'auteur du projet.
- **Un site qu'on explore** : les grands feux (5 mailles-jours et plus) affichés par défaut, des filtres par année et par saison, et une recherche « des feux près de chez moi » par commune, à partir de fichiers JSON précalculés, sans serveur.
- **L'observabilité** : chaque étape de chaque exécution est enregistrée, et une page « Santé du pipeline » les montre. Un rapport s'affiche sur chaque run, et une issue GitHub s'ouvre au premier échec puis se ferme au retour à la normale.
- Chaque décision et chaque problème sont notés dans un journal de bord.

## Comment je l'ai évalué

- **197 tests pytest** (API simulée, reprise sur erreur, quota, idempotence, porte de qualité, génération du site) et **132 contrôles dbt**. La CI les lance à chaque modification, y compris les tests spatiaux et le job Dagster complet.
- **Incrémental vérifié sur données réelles** : le premier lancement fait 8 requêtes et charge 335 détections en 12,2 s. Le second fait 3 requêtes, reçoit 39 lignes et n'en insère aucune : il n'y a aucun doublon.
- **Le filtre industriel vérifié à la main** : sur les dix premiers jours, les 143 détections écartées sur 222 tombent autour de quatre établissements de la zone de Fos-sur-Mer et de l'étang de Berre. J'ai vérifié chaque établissement par son nom (chaux, chimie, raffinage d'huiles).
- **En production** : le rattrapage a chargé 3 343 fenêtres sans échec, soit 794 772 lignes, en 1 h 22 dont 40 min de pauses dues au quota. Le pipeline complet tourne ensuite en moins de 2 minutes sur les 26 ans, et la base pèse 135 Mo compressée. Le coût est de 0 €.
- **L'appariement avec les feux déclarés mis à l'épreuve** : à 0 ou 5 km au lieu de 2, la part des feux de 10 ha et plus vus passe de 55,5 % à 50,4 % ou 58,0 %. Avec les dates décalées d'un an, 2,9 % des feux de 10 ha et plus seraient « vus » par hasard. J'ai aussi testé un rayon qui grandit avec la surface du feu : il ne récupère que 4 grands feux sur 282, je ne l'ai pas gardé.
- **Chaque assouplissement de l'appariement simulé avant d'être codé**, sur les 282 feux de 100 ha et plus, en mesurant le hasard : une fenêtre de ±7 jours ou un rayon de 10 km gagnaient 8 feux mais triplaient ou quadruplaient le hasard. Compter les détections écartées comme industrielles gagne les mêmes 8 feux avec moins de hasard (de 2,3 à 4,3 %) ; EFFIS en ajoute 4 sans hasard de plus. La production a donné exactement les chiffres simulés.
- **Le filtre industriel confronté à un vrai incendie** : pendant les feux de Gironde de juillet 2022, il écarte environ 490 détections sur 5 670 (9 %). Une règle plus stricte n'en récupérait qu'une centaine, donc je l'ai gardée et j'ai noté cette limite.
- **La porte de qualité testée par un vrai incident** : le premier lancement sur GitHub Actions a échoué (dbt recevait un chemin relatif sur une machine neuve). Rien n'a été publié.

## Ce que ça a changé

- **Le classement des régions s'est inversé.** Sur 26 ans, 60 % des détections en France (248 204) tombent sur des sites industriels. Sans les filtres, Provence-Alpes-Côte d'Azur (43 286 mailles-jours) et les Hauts-de-France (35 789) arrivaient en tête. Avec eux, la Nouvelle-Aquitaine (23 815) et l'Occitanie (19 419) passent devant, et les Hauts-de-France tombent à 2 924.
- **Un audit a trouvé une aciérie en tête des « feux ».** Le premier épisode de la carte était la zone des hauts-fourneaux de Dunkerque, vue chaude 2 jours seulement, sous le seuil de 3 jours de la règle industrielle. Seuil passé à 2 jours après avoir vérifié sur la base que rien d'autre n'était écarté : 11 détections de plus écartées, les Hauts-de-France passent de 8 à 1 maille-jour.
- Il reste **147 454 feux probables**, soit 89 196 mailles-jours en 52 153 épisodes, dans les 96 départements. Les plus grands sont la Gironde en juillet 2026 (1 064 mailles-jours en 11 jours) et en juillet 2022 (542), et les Pyrénées-Atlantiques en février 2026 (744).
- **La saison commence plus tôt dans le nord agricole, pas dans le sud.** La pente du début de saison est de −17,5 jours par décennie avec MODIS et −20,2 avec VIIRS en Centre-Val de Loire, et de −17,2 et −15,6 dans les Hauts-de-France. Elle est presque nulle en Provence-Alpes-Côte d'Azur (−0,7 et −5,0) et en Nouvelle-Aquitaine (+1,1 et +1,8). Les deux satellites donnent le même signe dans 11 régions sur 13. C'est une description, pas un test statistique.
- **Les satellites voient les grands feux, pas les petits.** Sur 50 946 feux déclarés en métropole, 10,7 % seulement sont vus, mais ils représentent 74,3 % de la surface brûlée. 86,5 % des feux de 100 ha et plus sont vus (82,3 % avec la première règle), contre 6,0 % des feux de moins de 1 ha. L'arrivée de VIIRS en 2012 fait passer les feux de 10 ha et plus vus de 40 % à 64 %.
- Le pipeline tourne seul chaque matin, et le site public dit lui-même quand il a été mis à jour.

## Ce que j'en retiens

- **Tester depuis une machine neuve.** Mon environnement gardait un fichier généré qui masquait un bug de chemin relatif. Seule la première exécution sur un runner vierge l'a révélé.
- **Une source peut s'arrêter sans erreur.** Le satellite Suomi NPP a cessé d'être traité par FIRMS, mais l'API renvoyait simplement zéro ligne. D'où le contrôle « capteur muet », qui compare chaque capteur aux autres.
- **Ne pas croire la documentation d'une API sur parole.** Elle annonçait des fenêtres de 10 jours, l'API n'en accepte que 5, et le quota se signale par une erreur 400 et non 429. Un arrêt après 10 échecs consécutifs et une simulation avant le vrai run m'ont évité de brûler le quota pour rien.
- **Les données brutes mentent par défaut.** Sur 26 ans, 60 % des points chauds en France étaient des usines. Croiser avec un référentiel public a plus apporté que n'importe quel réglage de seuil.
- **Mesurer le hasard avant de conclure.** Un appariement par commune et par date trouve toujours quelque chose. Décaler les dates d'un an donne le taux de coïncidences, et c'est ce qui rend le résultat crédible. En refaisant ce calcul pour une nouvelle source, j'ai trouvé ma propre erreur : je sous-estimais le hasard (4,3 % et non 3,4 % pour la règle retenue). Je l'ai corrigée partout et notée dans le journal.
- **Une seconde source n'apporte pas forcément beaucoup.** EFFIS ne retrouve que 4 grands feux de plus, parce qu'il part des mêmes images MODIS que FIRMS. Je l'ai mesuré avant de l'intégrer, et un gain faible mais mesuré reste un résultat.
- **Mesurer ce qui ne dépend pas de l'instrument.** Compter des mailles-jours plutôt que des détections rend les comparaisons possibles quand la flotte de satellites change.
- **Dire ce qu'on ne sait pas.** Avant l'historique, la page annonçait « pas encore de réponse possible » plutôt qu'une tendance calculée sur dix jours. Après, elle montre deux séries séparées et le dit.
