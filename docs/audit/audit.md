# Audit du projet feux-pipeline

Audit du 23 décembre 2026, sur `main` au commit `c716ff2` (PR #74 comprise). Il remplace celui du 11 décembre, qui s'arrêtait à l'étape 8 et reste lisible dans l'historique git (commit `4daee0a`).

Priorités retenues : **1. simplifier, 2. vérifier les chiffres publiés, 3. fiabiliser l'exécution quotidienne**. Aucun code n'a été modifié.

> **Suites (23 décembre 2026).** Corrigés depuis ce rapport : 3.1, 3.4, 4.1, le texte de licence de 4.4 (confirmation IGN en cours, table maintenue avec attribution et transformation), les simplifications sans perte et la lenteur des deux modèles dbt. Corrigés en partie : 3.2 (textes corrigés, mais la mesure garde son nom et les classements couvrent toujours toute la période), 3.3 (tableau de fiabilité publié, probabilités non recalibrées) et 3.5. Détail dans `JOURNAL.md`. Le reste du rapport décrit l'état d'avant.

## 1. L'essentiel

**Note : 72 / 100.** Le code est propre et testé, la chaîne tourne et le modèle de risque fait mieux que sa référence. Les points perdus viennent surtout de quelques affirmations du site que les données contredisent, et d'un projet qui a grossi plus vite que son nettoyage.

Les dix constats principaux, par ordre d'action conseillé :

| # | Gravité | Constat | Taille |
|---|---|---|---|
| 1 | **Haute, avant le 1er janvier** | Chaque 1er janvier, les sites industriels redeviennent des « feux » pendant plusieurs semaines | Petite |
| 2 | **Haute** | La seule sauvegarde de la base est supprimée avant l'envoi de la nouvelle | Petite |
| 3 | **Haute** | « km² en feu » ne permet pas de comparer les années, contrairement à ce que dit le site | Moyenne |
| 4 | **Haute** | Les données BDIFF sont annoncées sous une licence qui n'est pas la leur | Petite |
| 5 | Moyenne | Les probabilités du risque « Très élevé » sont environ 2 fois trop hautes | Petite à moyenne |
| 6 | Moyenne | Deux modèles dbt prennent 92 % du temps de calcul, sans nécessité | Moyenne |
| 7 | Moyenne | Le site dit « chaque matin », mais paraît entre 11 h 50 et 14 h | Petite |
| 8 | Moyenne | Environ la moitié des feux de moins de 1 ha « vus » le seraient par hasard | Petite |
| 9 | Moyenne | Le README et la fiche portfolio contredisent le site actuel | Petite |
| 10 | Moyenne | Une fusion met le site en ligne sans attendre les tests | Petite |

## 2. Méthode

- Lecture du code Python, des workflows, du chat, des principaux modèles dbt et des gabarits du site.
- Contrôles relancés dans une copie isolée : `ruff`, `mypy`, 13 tests du chat et 268 tests pytest, dont `dbt build` de bout en bout. Tout passe, avec 92 % de couverture.
- Base de production du 23 décembre téléchargée et interrogée en lecture seule.
- Site en ligne consulté. Le chat a été lu et testé localement, jamais sollicité en production.

**Non vérifié :** l'accessibilité et l'affichage dans un navigateur, l'écart entre météo prévue et observée, la qualité des réponses du chat et la configuration du compte Cloudflare.

## 3. Constats sur la justesse

### 3.1 Les sites industriels redeviennent des feux chaque 1er janvier (haute)

**Où :** `transform/models/nettoye/int_sites_persistants.sql:90-126`.

Les règles d'exclusion comptent les jours chauds par année civile. Au 1er janvier, le compteur repart de zéro : une aciérie connue depuis dix ans est de nouveau un « feu probable » jusqu'à son deuxième jour chaud.

Rejeu avec les seules données connues à chaque date : part des mailles-jours affichées qui seront finalement écartées.

| Année | 1er janv. | 3 janv. | 7 janv. | 15 janv. | 31 janv. |
|---|---|---|---|---|---|
| 2022 | 41 % | 32 % | 26 % | 16 % | 6 % |
| 2023 | 100 % | 75 % | 25 % | 32 % | 22 % |
| 2024 | 100 % | 83 % | 24 % | 31 % | 5 % |
| 2025 | 50 % | 56 % | 36 % | 24 % | 14 % |
| 2026 | 82 % | 36 % | 25 % | 21 % | 34 % |

**Correction :** considérer aussi comme industrielle une maille qui l'était l'année précédente. De 2020 à 2026, 868 des 939 mailles-jours finalement écartées dans les 15 premiers jours de janvier (92 %) étaient dans ce cas. Coût sur 2013-2025 : 206 mailles-jours de plus écartées sur 59 889 (0,3 %). Ajouter un test unitaire dbt du passage d'année.

### 3.2 « km² en feu » dépend bien du nombre de satellites (haute)

**Où :** `methode.html.j2:21`, `README.md:118`, tuile et carte de l'accueil, page Régions, résumé donné au chat.

La page Technique affirme que cette mesure « ne dépend pas du nombre de satellites en service, ce qui permet de comparer les années ». Les données disent le contraire :

- moyenne de 1 338 mailles-jours par an en 2001-2011, puis **4 566 en 2012-2025**, après l'arrivée de VIIRS ;
- depuis 2012, le total vaut 3,2 à 6,5 fois celui de MODIS seul, selon l'année ;
- le classement cumulé des régions pèse donc surtout les années récentes. Centre-Val de Loire est 3e avant 2012 et 6e après.

Le mot « km² » suggère aussi une surface brûlée. En été, les mailles-jours de végétation naturelle valent **1,5 à 16,5 fois** la surface déclarée dans la BDIFF, selon l'année. Le site l'explique dans une bulle, mais pas dans le chiffre principal (« 89 358 km² en feu »).

**Correction :**
1. Retirer l'affirmation fausse et la remplacer par : « comparable seulement à satellites constants ».
2. Afficher par défaut la période 2012 à aujourd'hui pour les classements.
3. Renommer la mesure, par exemple « km² × jours avec un feu ».

Les courbes par satellite et la page Saison, qui n'utilisent qu'un instrument, ne sont pas touchées.

### 3.3 Le modèle de risque classe bien, mais annonce trop haut (moyenne)

Chaque année de 2016 à 2026 a été prédite par un modèle entraîné sur les années précédentes seulement.

**Ce qui est solide.** L'AUC est de 0,967 contre 0,851 pour la référence (mois × département). La précision moyenne est 4,2 fois meilleure (intervalle à 95 % : 2,4 à 7,4). Aucune fuite de données futures trouvée.

**Ce qui ne l'est pas :**

| Niveau | Départements-jours | Départs attendus | Départs observés | Fréquence réelle |
|---|---|---|---|---|
| Faible | 375 703 | 16,8 | 23 | 1 sur 16 335 |
| Modéré | 6 219 | 13,8 | 19 | 1 sur 327 |
| Élevé | 2 221 | 21,3 | 11 | 1 sur 202 |
| Très élevé | 721 | 36,7 | 17 | 1 sur 42 |

- En « Élevé » et « Très élevé », le modèle attend 58 départs et il y en a eu 28. La probabilité affichée est environ deux fois trop forte.
- Un tiers des départs (23 sur 70) tombe un jour « Faible ».
- Les seuils ont été choisis sur des scores en échantillon (`risque_jour.py:76`), où le modèle paraît bien meilleur : 116 départs sur 167 y sont en « Très élevé ».

**Correction :** publier le tableau ci-dessus sur la page Prédiction, et remplacer « 1 sur N » par la fréquence observée du niveau. Une recalibration est possible, mais 70 départs suffisent à peine à l'ajuster : à traiter comme une amélioration, pas un préalable.

### 3.4 Petits feux « vus » par hasard (moyenne)

**Où :** `detection.html.j2`, `methode.html.j2:108`.

J'ai repris l'appariement FIRMS en décalant les dates de 364 jours, sur 2013-2024. Les deux petites classes sont un échantillon d'un feu sur six.

| Surface | Vus | Vus avec dates décalées |
|---|---|---|
| Moins de 1 ha | 8,0 % | 4,1 à 4,3 % |
| 1 à 10 ha | 20,8 % | 3,3 à 3,5 % |
| 10 à 100 ha | 58,0 % | 4,1 à 4,5 % |
| 100 ha et plus | 89,4 % | 4,3 à 4,8 % |

La conclusion du site tient (les grands feux sont vus, les petits non). Mais le site ne donne le taux de hasard que pour les feux de 100 ha et plus, là où il compte le moins.

**Correction :** ajouter une colonne « par hasard » au tableau par taille.

### 3.5 Textes que le projet a dépassés (moyenne)

- **Saison :** le README (ligne 166) et la fiche portfolio annoncent « −17,5 jours par décennie » en Centre-Val de Loire, brûlages agricoles compris. Le site les retire désormais et conclut : « 1 jour plus tôt » au niveau national. Un lecteur qui compare voit deux réponses.
- **README :** « neuf pages », 197 tests, 132 contrôles, base de 135 Mo, pipeline en 1 min 41. Réalité : 10 pages, 268 tests, 156 contrôles et 9 tests unitaires dbt, 212 Mo, 7 à 10 minutes. La page Prédiction et le chat n'y sont pas présentés.
- **Alertes :** `alertes.py:10` annonce 190 alertes par an. La règle en donne maintenant 110, dont 57 écobuages, publiés comme « Grand feu » dans le flux RSS (`alertes.py:161`), alors que la page s'intitule « Grands feux de végétation ».
- **« Grand feu » a deux sens :** au moins 5 mailles-jours pour le site (1 646 feux), un seuil par satellite pour le modèle (543). La page Prédiction n'explique pas la différence.

**Correction :** générer les chiffres du README depuis le manifeste ou les supprimer ; nommer les écobuages dans le flux ; donner un autre nom à la cible du modèle.

## 4. Constats sur la fiabilité

### 4.1 La sauvegarde peut être perdue (haute)

**Où :** `quotidien.yml:196`.

`gh release upload --clobber` supprime l'ancien fichier **avant** d'envoyer le nouveau. L'aide de `gh` le dit : « If the upload fails, the original assets will be lost ». Si les quatre essais échouent, ou si le runner est coupé pendant l'envoi de 212 Mo, il n'y a plus de base complète. Seules les tables publiées restent, dans un artefact gardé 30 jours.

FIRMS et la météo pourraient être rechargés, au prix de plusieurs heures et de plusieurs jours de quota. Le détail des exécutions et les anciens modèles seraient perdus ; les risques annoncés seraient à reprendre à la main dans l'artefact.

**Correction :** alterner deux noms de fichier (jour pair, jour impair) et restaurer le plus récent. Il reste toujours une copie intacte.

### 4.2 Le site ne paraît pas le matin (moyenne)

**Où :** `quotidien.yml:9`, `base.html.j2:22`, accueil, « Feux en cours », flux RSS.

L'exécution prévue à 05:17 UTC démarre 5 h 30 à 7 h 40 plus tard, à cause des retards de GitHub. Du 17 au 23 décembre, elle s'est terminée entre 11 h 51 et 14 h 03, heure de Paris. Le « risque du jour » paraît donc quand la journée est à moitié passée.

**Correction :** écrire « chaque jour » et afficher l'heure de mise à jour. Avancer l'horaire ne garantit rien ; pour une vraie heure fixe, un déclencheur externe doit appeler le workflow, avec un jeton de plus à gérer.

### 4.3 Mise en ligne sans attendre les tests (moyenne)

**Où :** `site.yml:8-11`. La branche `main` n'est pas protégée, et `site.yml` part à chaque fusion en même temps que la CI. Un code dont les tests échouent peut donc être publié.

**Correction :** rendre la CI obligatoire dans les réglages GitHub (gratuit sur un dépôt public).

### 4.4 Licence BDIFF (haute)

**Où :** `donnees_ouvertes.py:87`, qui affiche « BDIFF, Licence Ouverte 2.0 » dans le catalogue public.

Les [mentions légales de la BDIFF](https://bdiff.agriculture.gouv.fr/mentions-legales) disent autre chose : droits de reproduction « réservés et strictement limités », usage commercial exclu, **aucune modification**, citation du site. Le README et `data/bdiff/README.md` le disent correctement.

**Correction :** corriger le texte tout de suite. Les fichiers Parquet et GeoParquet publient une version transformée de ces données : demander l'accord du gestionnaire, ou ne publier que les agrégats (`agg_bdiff_detection`) et retirer `fct_incendies_declares` des téléchargements. Ceci est une lecture des mentions, pas un avis juridique.

**Note du 23 décembre 2026.** La fiche [data.gouv.fr publiée par l'IGN](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff) annonce la Licence Ouverte 2.0. Les [mentions légales du site BDIFF](https://bdiff.agriculture.gouv.fr/mentions-legales) parlent de droits « réservés et strictement limités » et d'« aucune modification » ; les deux se contredisent. Le constat 4.4 ne citait que le site. Confirmation demandée à l'IGN en cours. En attendant, la table reste publiée avec source, licence annoncée, date d'export et mention de transformation.

## 5. Simplification

### 5.1 À simplifier sans rien changer pour le visiteur

| Quoi | Preuve | Proposition | Taille |
|---|---|---|---|
| **Modèles dbt lents** `fct_mailles_jours` et `fct_incendies_declares` | 351 s sur 382 le 23 décembre | Écrire les étapes intermédiaires dans de vraies tables (nœuds, arêtes, détections projetées). Prototype : **1,6 s et 0,6 s** en local, mêmes épisodes et mêmes nombres de détections que la production (hors appariement EFFIS, non inclus). Le modèle d'épisodes actuel prend 119 s sur la même machine. `as materialized` seul ne suffit pas (68 s) | Moyenne |
| **Exécutions de nuit** (deux crons, job `garde`, `feux-meteo --reste`) | La météo des 96 départements est complète depuis le 14 décembre ; la base est téléchargée deux fois par nuit pour le constater | Supprimer. L'exécution quotidienne sait déjà rattraper un retard | Petite |
| **Rechargement BDIFF** | 36 s par jour pour des CSV mis à jour une fois par an | Ne recharger que si les fichiers ont changé | Petite |
| **Téléchargement EFFIS** | 260 Mo par semaine, utilisés seulement pour l'appariement avec la BDIFF, qui s'arrête en 2025 | Recharger avec chaque nouvelle campagne BDIFF | Petite |
| **Branches de démarrage** : série quotidienne (moins de 400 jours), bases sans `type_feu`, filtre d'écobuage facultatif | 9 548 jours de données, colonnes toujours présentes (`pages.py:81` et `348`, `alertes.py:33`, `graphiques.py:393`) | Supprimer ces branches et leurs tests | Petite |
| **Code mort** : `emprises_departements`, `parse_communes` | Appelés seulement par les tests | Supprimer | Petite |
| **Répétitions** : saison juin-octobre et noms des mois | `(6, 10)` défini trois fois en Python et réécrit en dur en SQL ; mois définis à sept endroits | Une seule définition par langage | Petite |
| **`pages.py`** (1 174 lignes) | Dix pages dans un fichier | Un fichier par page, **après** les suppressions | Moyenne |

### 5.2 À retirer ou à remplacer

| Quoi | Pourquoi ne pas le garder tel quel | Alternative | Ce qui est perdu |
|---|---|---|---|
| **365 jours passés recalculés** de la page Prédiction | Le modèle a appris sur ces jours : son score y est flatteur, la page le dit elle-même. Ils font l'essentiel des 2,4 Mo de la page | Garder les jours réellement annoncés et les prévisions ; ajouter le tableau de calibration (3.3) | Un an de navigation, sans valeur de preuve |
| **`feux-publish`** | Deuxième orchestrateur à maintenir en parallèle de Dagster ; aucun workflow ne l'utilise | Garder `verifier_fraicheur` et `publier`, et lancer le job Dagster en local | Un lancement local sans Dagster. Ses tests sont à porter sur Dagster |
| **Doubles téléchargements** | Cinq tables existent en Parquet et en GeoParquet | Garder le GeoParquet, lisible aussi comme un Parquet | Des liens directs changent |
| **`feux-calibrage`** | Outil ponctuel, utile seulement au changement de satellite de référence | Garder la requête SQL dans la doc de l'étape 17 | Une commande |

### 5.3 À garder

- **Dagster et dbt.** Un script suffirait pour onze étapes en série, mais ils démontrent un savoir-faire et la porte de qualité repose dessus.
- **Le modèle de risque.** Son gain est réel et mesuré ; c'est sa présentation qu'il faut corriger.
- **EFFIS.** Le gain est faible (90,1 % à 92,3 % des 181 feux de 100 ha et plus, soit 4 feux), mais une fois le téléchargement hebdomadaire supprimé, il ne coûte presque rien.
- **Le chat, sous condition.** C'est environ 640 lignes et un service externe de plus. À garder s'il sert le portfolio. Alternative sans service : une page de questions fréquentes générée par le pipeline. À trancher **avant** de fusionner la PR #57, qui l'agrandit.
- **L'observabilité et la non-régression.** Elles ont servi : l'échec du 17 décembre a été signalé, puis l'alerte refermée.

## 6. Note détaillée

La grille du 11 décembre (blocs A, B, C) est reprise, avec un critère de simplicité et un bloc « modèle et chat ». Le total sur 130 est ramené sur 100. La note a été refaite de zéro.

| Critère | Note | Raison principale |
|---|---|---|
| A1. Secrets | 6 / 6 | Clé masquée partout où un message est publié |
| A2. Droits des workflows | 5 / 6 | Moindre privilège respecté ; `main` non protégée |
| A3. Chaîne d'approvisionnement | 5 / 6 | Actions épinglées ; PR Dependabot #12 ouverte depuis le 11 décembre |
| A4. Sécurité du site | 7 / 8 | CSP stricte sur les pages, absente du catalogue de données |
| A5. Données publiées | 2 / 4 | Licence BDIFF |
| B1. Structure, duplication | 4 / 6 | Répétitions et branches mortes |
| B2. Typage | 4 / 5 | `mypy` sans erreur, mode non strict |
| B3. Tests | 7 / 8 | 92 % de couverture ; passage d'année non testé |
| B4. Lint et CI | 5 / 5 | Rien à signaler |
| B5. Documentation | 3 / 6 | README et portfolio dépassés |
| C1. Exactitude | 7 / 12 | 1er janvier ; comparaison entre années |
| C2. Libellés | 5 / 8 | « km² en feu », « grand feu », « chaque matin » |
| C3. Limites dites | 7 / 10 | Nombreuses et honnêtes, une fausse, hasard incomplet |
| C4. Santé et observabilité | 2 / 5 | Bon suivi, mais sauvegarde fragile |
| C5. Accessibilité | 5 / 5 | **Non réévaluée**, note du 11 décembre reprise |
| **Sous-total ancienne grille** | **74 / 100** | Contre 97 le 11 décembre, sur un projet bien plus petit |
| B6. Simplicité (nouveau) | 5 / 10 | Voir partie 5 |
| D1. Validation du modèle (nouveau) | 5 / 6 | Validation temporelle propre, peu de départs |
| D2. Présentation du risque (nouveau) | 3 / 6 | Probabilités trop hautes, seuils en échantillon |
| D3. Sécurité du chat (nouveau) | 3 / 4 | Aucune clé exposée, réponses en texte brut |
| D4. Données données au chat (nouveau) | 3 / 4 | Reprend les cumuls toutes années (3.2) |
| **Total** | **93 / 130, soit 72 / 100** | |

## 7. Ordre conseillé

1. **Avant le 1er janvier :** 3.1 (sites industriels), 4.1 (sauvegarde) et le texte de licence de 4.4.
2. **Ensuite, simplifier :** exécutions de nuit, code mort, branches de démarrage, puis les modèles lents.
3. **Puis les textes du site :** 3.2, 3.3, 3.4, 4.2.
4. **Enfin :** README et portfolio (la PR #41 y touche déjà), protection de `main`, retraits de la partie 5.2.

## 8. À confirmer

- **Cause exacte de la lenteur des deux modèles.** Le remède est mesuré, pas l'explication : la jointure des épisodes, isolée, ne prend que 0,3 s. Le gain est à remesurer sur GitHub.
- **Résultats non reproductibles à l'identique.** Reconstruire `fct_mailles_jours` avec le SQL actuel donne une poignée de lignes différentes de la production. Piste : `mode()` départage au hasard les mailles à cheval sur deux départements.
- **Blocage possible par MODIS.** Terra est arrêté et MODIS n'a rien vu depuis le 15 décembre. Après 15 jours de silence, le contrôle bloque la publication si les autres capteurs dépassent 500 détections. Au rythme de décembre (environ 25 par jour), le seuil ne serait pas atteint, mais une période d'écobuage pourrait y suffire. **Corrigé le 24 décembre 2026** : seul un VIIRS muet bloque, MODIS ne fait plus qu'alerter ([étape 4, § 8](../etape-4-qualite.md#8-le-capteur-muet)).
- **Accord de réutilisation BDIFF** : confirmation demandée à l'IGN ; tables maintenues avec source, licence annoncée, date d'export et mention de transformation.
