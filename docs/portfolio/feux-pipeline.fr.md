---
title: "Feux détectés par satellite en France"
summary: "Un pipeline de données automatisé et gratuit sur 26 ans de détections de feux de la NASA : ingestion incrémentale, DuckDB et dbt, porte de qualité bloquante, Dagster, exécution quotidienne sur GitHub Actions, comparaison avec les feux déclarés aux pompiers, météo et occupation du sol, modèle de risque de grands feux, alertes, données ouvertes, chat sur les données et tableau de bord public."
period: "Décembre 2026"
context: "Projet personnel"
stack: ["Python", "DuckDB", "dbt", "Dagster", "scikit-learn", "GitHub Actions", "GitHub Pages", "Cloudflare Workers AI", "GeoParquet", "Plotly", "pytest", "ruff", "mypy"]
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
- **Une porte de qualité bloquante** : 153 tests de données et 8 tests unitaires dbt. Les tables ne sont exportées qu'après tous les contrôles, et si un seul échoue, la publication de la veille reste en place. Un contrôle de non-régression compare en plus les chiffres clés à la veille : une baisse de plus de 1 % d'un stock bloque la publication, car les tests dbt ne voient pas une table cohérente mais amputée.
- **L'orchestration** avec Dagster, où chaque modèle dbt devient un asset et chaque test un contrôle. Le même job tourne chaque matin sur GitHub Actions, et la base est conservée d'un jour à l'autre dans une release GitHub.
- **Un tableau de bord statique** généré en Python (Jinja2, Plotly) et publié sur GitHub Pages. Il comprend une carte de chaque détection à la précision du pixel satellite et un thème « nuit » inspiré des cartes de Nicolas Bouchaid.
- **Le rattrapage de toute l'archive**, de novembre 2000 à aujourd'hui, par fenêtres de 5 jours, avec un budget de requêtes qui respecte le quota de l'API et une reprise là où le run précédent s'est arrêté. L'archive validée par la NASA remplace ensuite les données temps réel des mêmes jours, et MODIS et VIIRS restent deux séries séparées.
- **Le croisement avec les feux déclarés** : 52 811 feux de forêt déclarés aux pompiers de 2006 à 2025 (base BDIFF), qui ne donnent que la commune. Un feu déclaré compte comme vu si une détection satellite tombe dans sa commune, ou à moins de 2 km, entre la veille de l'alerte et 3 jours après, ou si une surface brûlée cartographiée par EFFIS (Copernicus) y touche aux mêmes dates. Le calcul de distance se fait en SQL spatial, en Lambert-93.
- **Un site qu'on explore** : les grands feux (5 mailles-jours et plus) affichés par défaut, des filtres par année et par saison, et une recherche « des feux près de chez moi » par commune, à partir de fichiers JSON précalculés, sans serveur.
- **La météo de chaque département** depuis 2001 (Open-Meteo, réanalyse ERA5) : température, pluie, vent, humidité, bilan hydrique. Le rattrapage dépense au plus 4 500 appels par exécution et reprend où il s'est arrêté, et les cumuls sur 30 jours sont calculés sur le calendrier, pas sur les lignes, pour rester justes quand un jour manque.
- **Le type de feu** d'après Corine Land Cover 2018 : végétation naturelle ou agricole. Les polygones géants (jusqu'à 214 568 sommets) rendaient le croisement spatial trop lent ; je les ai rastérisés à 100 m, ce qui fait passer le calcul de 6 min à 46 s pour 746 604 mailles.
- **Un modèle de risque de grands feux** par département et par jour : gradient boosting (scikit-learn) sur 16 variables connues le jour même (météo, saison, occupation du sol, historique), validé année par année sur des modèles entraînés uniquement sur le passé, et réentraîné automatiquement quand la couverture météo change.
- **La correction de l'effet satellite** sur la définition d'un grand feu : chaque période a son satellite de référence (MODIS, Suomi NPP, NOAA-20) et son seuil, calibré pour donner autant de grands feux que MODIS sur les années communes.
- **Des alertes sans serveur** : une page « Feux en cours » et un flux RSS des nouveaux grands feux, générés avec le site, hors feux agricoles.
- **Des données ouvertes** : cinq couches en GeoParquet et la documentation dbt avec sa lignée, en ligne, toutes produites derrière la porte de qualité.
- **Un chat sur les données** : un Cloudflare Worker appelle Workers AI (Gemma 4) avec un résumé des données régénéré chaque jour, et limite le débit par adresse IP. Gratuit, sans clé dans le site.
- **L'observabilité** : chaque étape de chaque exécution est enregistrée, et une page « Santé du pipeline » les montre. Un rapport s'affiche sur chaque run, et une issue GitHub s'ouvre au premier échec puis se ferme au retour à la normale.
- **Le site republié à chaque fusion** sur `main`, à partir de la dernière publication validée, sans rappeler l'API FIRMS.
- Chaque décision et chaque problème sont notés dans un journal de bord.

## Comment je l'ai évalué

- **245 tests pytest** (API simulée, reprise sur erreur, quota, idempotence, porte de qualité, génération du site, modèle) et **161 contrôles dbt**, plus ruff et mypy. La CI les lance à chaque modification, y compris les tests spatiaux et le job Dagster complet.
- **Incrémental vérifié sur données réelles** : le premier lancement fait 8 requêtes et charge 335 détections en 12,2 s. Le second fait 3 requêtes, reçoit 39 lignes et n'en insère aucune : il n'y a aucun doublon.
- **Le filtre industriel vérifié à la main** : sur les dix premiers jours, les 143 détections écartées sur 222 tombent autour de quatre établissements de la zone de Fos-sur-Mer et de l'étang de Berre. J'ai vérifié chaque établissement par son nom (chaux, chimie, raffinage d'huiles).
- **En production** : le rattrapage a chargé 3 343 fenêtres sans échec, soit 794 772 lignes, en 1 h 22 dont 40 min de pauses dues au quota. Le pipeline complet tourne ensuite en moins de 2 minutes sur les 26 ans, et la base pèse 135 Mo compressée. Le coût est de 0 €.
- **L'appariement avec les feux déclarés mis à l'épreuve** : à 0 ou 5 km au lieu de 2, la part des feux de 10 ha et plus vus passe de 55,5 % à 50,4 % ou 58,0 %. Avec les dates décalées d'un an, 2,9 % des feux de 10 ha et plus seraient « vus » par hasard. J'ai aussi testé un rayon qui grandit avec la surface du feu : il ne récupère que 4 grands feux sur 282, je ne l'ai pas gardé.
- **Chaque assouplissement de l'appariement simulé avant d'être codé**, sur les 282 feux de 100 ha et plus, en mesurant le hasard : une fenêtre de ±7 jours ou un rayon de 10 km gagnaient 8 feux mais triplaient ou quadruplaient le hasard. Compter les détections écartées comme industrielles gagne les mêmes 8 feux avec moins de hasard (de 2,3 à 4,3 %) ; EFFIS en ajoute 4 sans hasard de plus. La production a donné exactement les chiffres simulés.
- **Le filtre industriel confronté à un vrai incendie** : pendant les feux de Gironde de juillet 2022, il écarte environ 490 détections sur 5 670 (9 %). Une règle plus stricte n'en récupérait qu'une centaine, donc je l'ai gardée et j'ai noté cette limite.
- **La porte de qualité testée par un vrai incident** : le premier lancement sur GitHub Actions a échoué (dbt recevait un chemin relatif sur une machine neuve). Rien n'a été publié.
- **Le modèle de risque comparé à une référence simple** (le taux de départs du département pour ce mois) et non à zéro : sur 2016-2026, sa précision moyenne est 6,4 fois celle de la référence (0,024 contre 0,0038), son AUC de 0,892 contre 0,740, et les 5 % de départements-jours les plus risqués contiennent 59 % des départs de grands feux (40 % pour la référence).
- **L'effet satellite mesuré avant d'être corrigé** : avec un seuil unique, on comptait 20,1 grands feux par an en 2001-2011 et 89,6 en 2012-2025, uniquement parce que VIIRS voit plus de mailles. Avec un seuil par satellite : 20,1 et 20,4.
- **Un audit noté sur 100** (sécurité, code, justesse du site), passé de 66 à 97 après corrections : clé d'API masquée dans toute erreur publiée, droits minimaux des workflows, actions épinglées par empreinte, politique de sécurité du contenu vérifiée dans un vrai navigateur, mypy en CI.

## Ce que ça a changé

- **Le classement des régions s'est inversé.** Sur 26 ans, 60 % des détections en France (248 204) tombent sur des sites industriels. Sans les filtres, Provence-Alpes-Côte d'Azur (43 286 mailles-jours) et les Hauts-de-France (35 789) arrivaient en tête. Avec eux, la Nouvelle-Aquitaine (23 815) et l'Occitanie (19 419) passent devant, et les Hauts-de-France tombent à 2 924.
- **Un audit a trouvé une aciérie en tête des « feux ».** Le premier épisode de la carte était la zone des hauts-fourneaux de Dunkerque, vue chaude 2 jours seulement, sous le seuil de 3 jours de la règle industrielle. Seuil passé à 2 jours après avoir vérifié sur la base que rien d'autre n'était écarté : 11 détections de plus écartées, les Hauts-de-France passent de 8 à 1 maille-jour.
- Il reste **147 454 feux probables**, soit 89 196 mailles-jours en 52 153 épisodes, dans les 96 départements. Les plus grands sont la Gironde en juillet 2026 (1 064 mailles-jours en 11 jours) et en juillet 2022 (542), et les Pyrénées-Atlantiques en février 2026 (744).
- **La saison commence plus tôt dans le nord agricole, pas dans le sud.** La pente du début de saison est de −17,5 jours par décennie avec MODIS et −20,2 avec VIIRS en Centre-Val de Loire, et de −17,2 et −15,6 dans les Hauts-de-France. Elle est presque nulle en Provence-Alpes-Côte d'Azur (−0,7 et −5,0) et en Nouvelle-Aquitaine (+1,1 et +1,8). Les deux satellites donnent le même signe dans 11 régions sur 13. C'est une description, pas un test statistique.
- **Les satellites voient les grands feux, pas les petits.** Sur 50 946 feux déclarés en métropole, 10,7 % seulement sont vus, mais ils représentent 74,3 % de la surface brûlée. 86,5 % des feux de 100 ha et plus sont vus (82,3 % avec la première règle), contre 6,0 % des feux de moins de 1 ha. L'arrivée de VIIRS en 2012 fait passer les feux de 10 ha et plus vus de 40 % à 64 %.
- **La sécheresse annonce les grands feux.** En saison, un grand feu démarre 1,3 fois pour 1 000 jours le jour d'une pluie, contre 18,7 après plus de 30 jours sans pluie. C'est une corrélation, d'où un modèle jugé contre une référence saisonnière.
- **La plupart des feux vus sont agricoles.** 59 % des épisodes détectés tombent sur des terres agricoles, et 4,5 % d'entre eux seulement correspondent à un feu déclaré, contre 17,8 % en végétation naturelle. Les alertes les écartent : 189 par an sur 2016-2025.
- Le pipeline tourne seul chaque matin, et le site public dit lui-même quand il a été mis à jour.

## Ce que j'en retiens

- **Tester depuis une machine neuve.** Mon environnement gardait un fichier généré qui masquait un bug de chemin relatif. Seule la première exécution sur un runner vierge l'a révélé.
- **Une source peut s'arrêter sans erreur.** Le satellite Suomi NPP a cessé d'être traité par FIRMS, mais l'API renvoyait simplement zéro ligne. D'où le contrôle « capteur muet », qui compare chaque capteur aux autres.
- **Ne pas croire la documentation d'une API sur parole.** Elle annonçait des fenêtres de 10 jours, l'API n'en accepte que 5, et le quota se signale par une erreur 400 et non 429. Un arrêt après 10 échecs consécutifs et une simulation avant le vrai run m'ont évité de brûler le quota pour rien.
- **Les données brutes mentent par défaut.** Sur 26 ans, 60 % des points chauds en France étaient des usines. Croiser avec un référentiel public a plus apporté que n'importe quel réglage de seuil.
- **Mesurer le hasard avant de conclure.** Un appariement par commune et par date trouve toujours quelque chose. Décaler les dates d'un an donne le taux de coïncidences, et c'est ce qui rend le résultat crédible. En refaisant ce calcul pour une nouvelle source, j'ai trouvé ma propre erreur : je sous-estimais le hasard (4,3 % et non 3,4 % pour la règle retenue). Je l'ai corrigée partout et notée dans le journal.
- **Une seconde source n'apporte pas forcément beaucoup.** EFFIS ne retrouve que 4 grands feux de plus, parce qu'il part des mêmes images MODIS que FIRMS. Je l'ai mesuré avant de l'intégrer, et un gain faible mais mesuré reste un résultat.
- **Mesurer ce qui ne dépend pas de l'instrument.** Compter des mailles-jours plutôt que des détections rend les comparaisons possibles quand la flotte de satellites change.
- **Un modèle doit battre une référence, pas zéro.** Les jours secs sont aussi des jours d'été : sans comparaison à une moyenne par mois et par département, un bon score n'aurait rien prouvé.
- **Corriger l'instrument avant la cible.** Le premier modèle apprenait en partie l'arrivée de nouveaux satellites. Recalibrer la définition d'un grand feu a rendu la cible plus rare et le gain sur la référence plus net (×6,4 au lieu de ×3,9).
- **Une coupure réseau ne doit pas ressembler à un premier lancement.** Un incident de téléchargement m'a fait voir qu'une erreur réseau aurait pu faire repartir le pipeline d'une base vide, puis écraser l'historique. Seul un « 404 » explicite veut maintenant dire « premier lancement ».
- **Une offre gratuite peut disparaître.** L'API gratuite prévue pour le chat n'existait plus au premier essai. Tester le fournisseur avant de coder l'intégration m'a évité de la construire pour rien.
- **Dire ce qu'on ne sait pas.** Avant l'historique, la page annonçait « pas encore de réponse possible » plutôt qu'une tendance calculée sur dix jours. Après, elle montre deux séries séparées et le dit.
