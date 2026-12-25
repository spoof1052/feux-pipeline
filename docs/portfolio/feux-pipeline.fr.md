---
title: "Feux détectés par satellite en France"
summary: "Un pipeline de données automatisé et gratuit sur 26 ans de détections de feux de la NASA : ingestion incrémentale, DuckDB et dbt, porte de qualité bloquante, Dagster, exécution quotidienne sur GitHub Actions, comparaison avec les feux déclarés aux pompiers, modèle de risque de grands feux, alertes, données ouvertes et tableau de bord public."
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
- **Une porte de qualité bloquante** : 160 tests de données et 12 tests unitaires dbt (au 23 décembre 2026). Les tables ne sont exportées qu'après tous les contrôles, et si un contrôle bloquant échoue, la publication de la veille reste en place. Un contrôle de non-régression compare aussi les chiffres clés à la dernière publication : une baisse de plus de 1 % d'un stock bloque tout, car les tests dbt ne voient pas une table cohérente mais amputée.
- **L'orchestration** avec Dagster, où chaque modèle dbt devient un asset et chaque test un contrôle. Le même job tourne chaque jour sur GitHub Actions. La base est conservée d'un jour à l'autre dans une release GitHub, en deux copies écrites à tour de rôle : un envoi coupé ne peut pas la perdre.
- **Un tableau de bord statique** de 10 pages, généré en Python (Jinja2, Plotly) et publié sur GitHub Pages. Sa carte des feux, dessinée sans tuiles ni service externe, descend de la France à la commune, jusqu'à la maille d'environ 1 km. À chaque fusion sur `main`, le site est reconstruit à partir de la dernière publication validée.
- **Le rattrapage de toute l'archive**, de novembre 2000 à aujourd'hui, par fenêtres de 5 jours, avec un budget de requêtes qui respecte le quota de l'API et une reprise là où le run précédent s'est arrêté. L'archive validée par la NASA remplace ensuite les données temps réel des mêmes jours, et MODIS et VIIRS restent deux séries séparées.
- **Le croisement avec les feux déclarés** : 52 811 feux de forêt déclarés aux pompiers de 2006 à 2025 (base BDIFF), qui ne donnent que la commune. Un feu déclaré compte comme vu si une détection satellite tombe dans sa commune, ou à moins de 2 km, entre la veille de l'alerte et 3 jours après, ou si une surface brûlée cartographiée par EFFIS (Copernicus) y touche aux mêmes dates. Le calcul de distance se fait en SQL spatial, en Lambert-93.
  Source : [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (ministère de l'Agriculture et IGN), [fiche data.gouv.fr](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff). Licence Ouverte 2.0 selon data.gouv.fr, confirmation demandée à l'IGN ; feux de 2006 à 2025, exportés le 11 décembre 2026. Le croisement est une version transformée par l'auteur du projet.
- **Un site qu'on explore** : les grands feux (5 mailles-jours et plus) affichés par défaut, des filtres par année et par saison, et une recherche « des feux près de chez moi » par commune, à partir de fichiers JSON précalculés, sans serveur.
- **La météo de chaque département** depuis novembre 2000 (Open-Meteo, réanalyse ERA5) : température, pluie, vent, humidité, bilan hydrique. Les cumuls sont calculés sur le calendrier, pas sur les lignes, pour rester justes quand un jour manque.
- **Le type de feu** d'après Corine Land Cover 2018 : végétation naturelle, écobuage, agricole. Des polygones géants (jusqu'à 214 568 sommets) rendaient le croisement spatial trop lent ; je les ai rastérisés à 100 m, et les 746 604 mailles se calculent en 46 s.
- **Un modèle de risque de grands feux** par département et par jour, jusqu'à 15 jours à l'avance : gradient boosting (scikit-learn) sur 16 variables (météo, saison, occupation du sol, historique), réentraîné chaque année en novembre.
- **Des alertes sans serveur** : une page « Feux en cours » et un flux RSS, générés avec le site, hors feux agricoles.
- **Des données ouvertes** : cinq couches en GeoParquet et la documentation dbt avec sa lignée, produites derrière la porte de qualité.
- **Un chat sur les données** : un Cloudflare Worker interroge Workers AI (Gemma 4) avec un résumé régénéré chaque jour, et limite le débit par adresse IP. Gratuit, sans clé dans le site.
- **L'observabilité** : chaque étape de chaque exécution est enregistrée, et une page « Santé du pipeline » les montre. Un rapport s'affiche sur chaque run, et une issue GitHub s'ouvre au premier échec puis se ferme au retour à la normale.
- Chaque décision et chaque problème sont notés dans un journal de bord.

## Comment je l'ai évalué

- **274 tests pytest** (API simulée, reprise sur erreur, quota, idempotence, porte de qualité, génération du site, modèle), **172 contrôles dbt** et 13 tests du chat, plus ruff et mypy (au 23 décembre 2026). La CI les lance à chaque modification, y compris les tests spatiaux et le job Dagster complet.
- **Incrémental vérifié sur données réelles** : le premier lancement fait 8 requêtes et charge 335 détections en 12,2 s. Le second fait 3 requêtes, reçoit 39 lignes et n'en insère aucune : il n'y a aucun doublon.
- **Le filtre industriel vérifié à la main** : sur les dix premiers jours, les 143 détections écartées sur 222 tombent autour de quatre établissements de la zone de Fos-sur-Mer et de l'étang de Berre. J'ai vérifié chaque établissement par son nom (chaux, chimie, raffinage d'huiles).
- **En production** : le rattrapage a chargé 3 343 fenêtres sans échec, soit 794 772 lignes, en 1 h 22 dont 40 min de pauses dues au quota. Le 23 décembre 2026, après l'accélération de deux modèles dbt lents, une exécution complète a pris 4 min 24 s (une seule mesure), et sa sauvegarde compressée pesait 200 Mo. Le coût est de 0 €.
- **L'appariement avec les feux déclarés mis à l'épreuve** : à 0 ou 5 km au lieu de 2, la part des feux de 10 ha et plus vus passe de 55,5 % à 50,4 % ou 58,0 %. Avec les dates décalées d'un an, 2,9 % des feux de 10 ha et plus seraient « vus » par hasard. J'ai aussi testé un rayon qui grandit avec la surface du feu : il ne récupère que 4 grands feux sur 282, je ne l'ai pas gardé.
- **Chaque assouplissement de l'appariement simulé avant d'être codé**, sur les 282 feux de 100 ha et plus, en mesurant le hasard : une fenêtre de ±7 jours ou un rayon de 10 km gagnaient 8 feux mais triplaient ou quadruplaient le hasard. Compter les détections écartées comme industrielles gagne les mêmes 8 feux avec moins de hasard (de 2,3 à 4,3 %) ; EFFIS en ajoute 4 sans hasard de plus. La production a donné exactement les chiffres simulés.
- **Le filtre industriel confronté à un vrai incendie** : pendant les feux de Gironde de juillet 2022, il écarte environ 490 détections sur 5 670 (9 %). Une règle plus stricte n'en récupérait qu'une centaine, donc je l'ai gardée et j'ai noté cette limite.
- **La porte de qualité testée par un vrai incident** : le premier lancement sur GitHub Actions a échoué (dbt recevait un chemin relatif sur une machine neuve). Rien n'a été publié.
- **Le modèle de risque comparé à une référence simple**, le taux de départs du département pour ce mois. Chaque année de 2016 à 2026 est prédite par un modèle qui n'a vu que les années d'avant. Pour le modèle entraîné le 20 décembre 2026 : précision moyenne de 0,0185 contre 0,0042, AUC de 0,965 contre 0,848, et 80 % des départs dans les 5 % de départements-jours les plus risqués, contre 53 %. Le test ne porte que sur 70 départs.
- **Le modèle classe bien les jours, mais annonce trop haut.** Dans les niveaux « Élevé » et « Très élevé », ses probabilités étaient environ deux fois trop fortes. Corrigées par ce que valaient les années d'avant, elles restent environ 1,3 fois trop fortes (32 départs attendus, 25 observés sur 2016-2026), et le site le dit.
- **L'effet satellite mesuré avant d'être corrigé** : avec un seuil unique, on comptait 20,1 grands feux par an en 2001-2011 et 89,6 en 2012-2025, surtout parce que VIIRS voit plus de mailles. Avec un satellite de référence et un seuil par période : 20,1 et 20,4.
- **Deux audits notés sur 100** : 66 puis 97 après corrections le 11 décembre 2026, puis 72 le 23 décembre, avec une grille élargie et sur un projet bien plus gros. Le second a trouvé que les usines redevenaient des « feux » chaque 1er janvier. La correction évite 868 des 939 fausses mailles-jours de début janvier, de 2020 à 2026.

## Ce que ça a changé

- **Le classement des régions s'est inversé.** Au 23 décembre 2026, 60 % des détections en France depuis novembre 2000 (248 767 sur 412 681) tombent sur des sites industriels. Sans les filtres de sites, Provence-Alpes-Côte d'Azur (43 356 mailles-jours) et les Hauts-de-France (35 814) arriveraient en tête. Avec eux, la Nouvelle-Aquitaine (23 788) et l'Occitanie (19 378) passent devant, et les Hauts-de-France tombent à 2 916. (Chiffres par région du site : une maille à cheval sur deux départements compte dans chacun.)
- **Un audit a trouvé une aciérie en tête des « feux ».** Le premier épisode de la carte était la zone des hauts-fourneaux de Dunkerque, vue chaude 2 jours seulement, sous le seuil de 3 jours de la règle industrielle. Seuil passé à 2 jours après avoir vérifié sur la base que rien d'autre n'était écarté : 11 détections de plus écartées, les Hauts-de-France passent de 8 à 1 maille-jour.
- Il reste **147 180 feux probables** au 23 décembre 2026, soit 88 959 mailles-jours et 51 971 épisodes, dans les 96 départements. Les plus grands sont la Gironde en juillet 2026 (1 064 mailles-jours en 11 jours), les Pyrénées-Atlantiques en février 2026 (743) et en février 2019 (603), et la Gironde en juillet 2022 (542).
- **La saison estivale ne commence pas nettement plus tôt.** Vue par MODIS et sans les brûlages agricoles ni les écobuages, elle démarre d'habitude vers le 1er juillet en 2001-2013 et vers le 30 juin en 2014-2026. Avec les brûlages, certaines pentes régionales racontent autre chose (−17,5 jours par décennie en Centre-Val de Loire) ; le site les retire. C'est une description, pas un test statistique.
- **Les satellites voient les grands feux, pas les petits.** Sur 50 946 feux déclarés en métropole, 10,7 % seulement sont vus, mais ils représentent 74,3 % de la surface brûlée. 86,5 % des feux de 100 ha et plus sont vus (82,3 % avec la première règle), contre 6,0 % des feux de moins de 1 ha. L'arrivée de VIIRS en 2012 fait passer les feux de 10 ha et plus vus de 40 % à 64 %.
- **Les grands feux suivent la sécheresse.** De juin à octobre, on compte 0,07 départ de grand feu pour 1 000 départements-jours un jour de pluie, contre 2,4 après 15 à 30 jours sans pluie, et 9,1 au-delà de 30 jours, mais sur neuf départs seulement (au 23 décembre 2026). C'est une corrélation : les jours secs sont aussi des jours d'été.
- **La plupart des feux vus sont agricoles** : 59 % des épisodes de 2006 à 2025. Les alertes les écartent. Il en reste environ 110 par an sur 2016-2025, dont 57 écobuages, nommés comme tels.
- Le pipeline tourne seul chaque jour, et le site public dit lui-même quand il a été mis à jour.

## Ce que j'en retiens

- **Tester depuis une machine neuve.** Mon environnement gardait un fichier généré qui masquait un bug de chemin relatif. Seule la première exécution sur un runner vierge l'a révélé.
- **Une source peut s'arrêter sans erreur.** Le satellite Suomi NPP a cessé d'être traité par FIRMS, mais l'API renvoyait simplement zéro ligne. D'où le contrôle « capteur muet », qui signale un capteur interrogé mais resté sans détection.
- **Ne pas croire la documentation d'une API sur parole.** Elle annonçait des fenêtres de 10 jours, l'API n'en accepte que 5, et le quota se signale par une erreur 400 et non 429. Un arrêt après 10 échecs consécutifs et une simulation avant le vrai run m'ont évité de brûler le quota pour rien.
- **Les données brutes mentent par défaut.** Sur 26 ans, 60 % des points chauds en France étaient des usines. Croiser avec un référentiel public a plus apporté que n'importe quel réglage de seuil.
- **Mesurer le hasard avant de conclure.** Un appariement par commune et par date trouve toujours quelque chose. Décaler les dates d'un an donne le taux de coïncidences, et c'est ce qui rend le résultat crédible. En refaisant ce calcul pour une nouvelle source, j'ai trouvé ma propre erreur : je sous-estimais le hasard (4,3 % et non 3,4 % pour la règle retenue). Je l'ai corrigée partout et notée dans le journal.
- **Une seconde source n'apporte pas forcément beaucoup.** EFFIS ne retrouve que 4 grands feux de plus, parce qu'il part des mêmes images MODIS que FIRMS. Je l'ai mesuré avant de l'intégrer, et un gain faible mais mesuré reste un résultat.
- **Aucune mesure n'est tout à fait indépendante de l'instrument.** Compter des mailles-jours évite de compter plusieurs fois un feu vu par plusieurs satellites, mais VIIRS voit quand même des feux que MODIS manque. Je ne compare donc des années qu'avec un seul instrument.
- **Un modèle doit battre une référence, pas zéro.** Les jours secs sont aussi des jours d'été : sans comparaison à une moyenne par mois et par département, un bon score n'aurait rien prouvé.
- **Une coupure réseau ne doit pas ressembler à un premier lancement.** Un incident de téléchargement m'a montré qu'une erreur réseau aurait pu faire repartir le pipeline d'une base vide, puis écraser l'historique. Seul un « 404 » explicite veut maintenant dire « premier lancement ».
- **Une offre gratuite peut disparaître.** L'API prévue pour le chat n'avait plus d'offre gratuite au premier essai : j'ai changé de fournisseur.
- **Dire ce qu'on ne sait pas.** Avant l'historique, la page annonçait « pas encore de réponse possible » plutôt qu'une tendance calculée sur dix jours. Après, elle ne montre qu'un seul instrument, MODIS, et le dit.
