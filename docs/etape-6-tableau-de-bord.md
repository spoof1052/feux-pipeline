# Étape 6 : un tableau de bord statique, publié chaque jour

Les tables métier existent et passent les contrôles. Il reste à les montrer : un site que tout le monde peut ouvrir, mis à jour chaque jour, sans serveur à faire tourner.

Plan :

0. Le but de l'étape
1. Pourquoi un site statique
2. Le choix de l'outil : Evidence, Observable ou Python ?
3. Ne lire que la publication
4. L'organisation du code
5. Trois questions, des réponses honnêtes
6. La carte sans fond de carte externe
7. Les règles de lisibilité
8. La mise en ligne sur GitHub Pages
9. Tester un site
10. Ajouter une analyse plus tard

---

## 0. Le but de l'étape

- **Répondre aux questions du projet** avec les données publiées, et dire clairement quand on ne peut pas encore répondre.
- **Zéro serveur** : le site est un dossier de fichiers HTML hébergé gratuitement par GitHub Pages. Rien n'est exposé depuis une machine personnelle.
- **Toujours à jour** : il est régénéré après chaque exécution quotidienne réussie.
- **Jamais faux** : si un contrôle bloquant échoue, le site de la veille reste en ligne.

---

## 1. Pourquoi un site statique

Un tableau de bord « dynamique » (Metabase, Superset, Streamlit…) a besoin d'un serveur qui tourne en permanence et interroge la base à chaque visite. Ici, les données ne changent qu'une fois par jour : on peut tout calculer **au moment de la génération** et servir des fichiers figés.

| | Site statique | Application avec serveur |
|---|---|---|
| Hébergement | Gratuit (GitHub Pages) | Machine ou service payant à maintenir |
| Sécurité | Rien à attaquer : des fichiers | Un serveur exposé, une base accessible |
| Fraîcheur | Une fois par jour, comme les données | Temps réel, inutile ici |
| Interactivité | Info-bulles, zoom, tableaux dépliables | Filtres libres, requêtes à la volée |

---

## 2. Le choix de l'outil : Evidence, Observable ou Python ?

Trois candidats ont été comparés en décembre 2026 :

- **Evidence.dev** : pages écrites en Markdown + SQL, très adapté. Mais la version « classique », celle qui produit un site statique, n'a plus été publiée depuis février 2026. Son successeur, Evidence Core (août 2026), est construit autour de requêtes en direct et de conteneurs Docker, pas de sites statiques.
- **Observable Framework** : très beau rendu, avec des chargeurs de données en Python. Mais il ajoute toute une chaîne Node.js, et le projet n'a publié qu'une seule version en 2026.
- **Un générateur Python** : gabarits **Jinja2** pour le HTML, **Plotly** pour les graphiques. Même langage, mêmes tests (pytest) et même lint (ruff) que le reste du pipeline, et aucune dépendance à un outil en perte de vitesse.

Choix retenu (par Titouan) : **le générateur Python**. Le prix à payer : plus de code à écrire (environ 1 000 lignes, gabarits et style compris). Le gain : tout est compris et testé, et chaque analyse future s'ajoute comme une fonction Python.

---

## 3. Ne lire que la publication

Le site ne lit **jamais** la base DuckDB de travail. Il lit le dossier `data/publication/` produit par la porte de qualité (étape 4) : cinq fichiers Parquet et un `manifest.json`.

```
data/publication/  ──►  feux-site  ──►  site/
  *.parquet                               index.html, regions.html, ...
  manifest.json                           donnees/*.parquet (téléchargeables)
```

`donnees.py` ouvre ces fichiers dans un DuckDB **en mémoire** et crée une vue par table. Les pages peuvent alors écrire du SQL normal (`select ... from agg_feux_jour_departement`), comme dans Evidence, sans toucher la vraie base.

Si le manifeste ou une table manque, la génération s'arrête avec une erreur (`PublicationError`) : on ne publie pas un site à moitié vide.

---

## 4. L'organisation du code

```
src/feux_pipeline/tableau/
├── donnees.py      ouvre la publication, l'expose en SQL
├── carto.py        allège les contours des départements pour la carte
├── graphiques.py   les figures Plotly (carte, barres, série, saison)
├── pages.py        liste des pages et du menu ; pages Recherche, Technique et Santé
├── accueil.py, saisons.py, feux.py, risque.py, declares.py
│                   une fonction par page : requêtes SQL -> contexte
├── commun.py       ce que plusieurs pages partagent (période observée...)
├── pays.py         ce qui change entre la France et l'Australie
├── build.py        assemble le site (commande feux-site)
├── templates/      gabarits Jinja2 (base + une page chacun)
└── statique/       style.css
```

Le principe : **les pages calculent, les gabarits affichent**. Une fonction de page renvoie un dictionnaire (chiffres, lignes de tableau, figures en HTML) ; le gabarit ne fait que le mettre en forme. Tout le calcul est donc testable sans lire de HTML.

Deux réglages de Jinja2 méritent d'être notés :

- `autoescape` : un nom de département contenant `<` ou `&` ne peut pas casser la page ;
- `StrictUndefined` : une variable oubliée dans un gabarit fait **échouer** la génération, au lieu d'afficher silencieusement un vide.

---

## 5. Trois questions, des réponses honnêtes

| Question | Ce que montre le site aujourd'hui |
|---|---|
| Quelles régions brûlent le plus ? | Deux classements : en volume, et rapporté à 10 000 km². Le volume favorise les grandes régions ; la densité les compare à surface égale. Avec un encadré « à lire avec prudence » : 10 jours de décembre ne disent rien d'un été. |
| La saison commence-t-elle plus tôt ? | **Pas encore de réponse.** Il faut au moins deux années entièrement couvertes. La page l'affiche, avec le nombre de jours couverts par année. Les graphiques apparaîtront d'eux-mêmes quand l'historique le permettra. |
| Quelle part des feux déclarés est détectée ? | Demande la BDIFF, pas encore intégrée. La page « Méthode » explique ce qu'il faudra faire. |

Afficher « pas encore de réponse » est un choix délibéré. Un graphique tracé sur 10 jours aurait l'air d'une réponse, et serait faux.

La mesure affichée partout est la **maille-jour en feu** : une maille d'environ 1 km² où au moins un satellite a vu un feu ce jour-là. On l'a choisie à l'étape 3 parce qu'elle ne dépend pas du nombre de satellites en service.

---

## 6. La carte sans fond de carte externe

Deux problèmes, deux solutions :

1. **Le poids des contours.** Les contours publiés sont précis à 100 m environ, soit plusieurs mégaoctets. `carto.py` applique l'algorithme de **Douglas-Peucker** : on garde le premier et le dernier point d'une ligne, on cherche le point le plus éloigné du segment qui les relie, et on ne le garde que s'il s'en écarte de plus de 0,004° (environ 400 m). On recommence sur chaque moitié. Résultat : la page d'accueil, carte comprise, pèse moins de 500 Ko. Les petites îles qui deviennent des triangles plats disparaissent, mais un département n'est jamais supprimé en entier.
2. **Les requêtes cachées.** Même avec un fond invisible, Plotly télécharge une carte du monde sur son CDN. On l'a vu en testant la page dans un navigateur sans accès à Internet. On lui fournit donc un fichier local vide (`world_110m.json`) : le site ne fait **aucune requête** vers un autre domaine. Un test le vérifie.

---

## 7. Les règles de lisibilité

- **Une seule série par graphique**, donc pas de légende à déchiffrer, et une seule couleur (orange).
- **Carte en une seule teinte**, du clair (peu de feux) au foncé (beaucoup). Pas d'arc-en-ciel.
- **Jamais deux axes verticaux** : volume et densité sont deux graphiques côte à côte.
- **Les jours sans feu valent 0** dans la série quotidienne, au lieu d'être absents. Sinon, les barres se resserrent et cachent les jours calmes.
- **Un tableau sous chaque graphique** (« Voir les données ») : lisible au clavier, par un lecteur d'écran, ou pour copier les chiffres.
- **Typographie française** : `1 234,5` (espace fine pour les milliers, virgule décimale) et « 1er décembre 2026 ».

---

## 8. La mise en ligne sur GitHub Pages

Le workflow quotidien gagne deux étapes et un job :

```
job pipeline     : ... pipeline Dagster ... -> feux-site -> upload-pages-artifact
job deploiement  : (seulement si pipeline a réussi) -> deploy-pages
```

- `feux-site` et l'envoi du site ne tournent que si tout ce qui précède a réussi (`if: success()`).
- Le job `deploiement` est **séparé** : c'est le seul qui reçoit les droits `pages: write` et `id-token: write`. Le job principal n'en a pas besoin.
- Si un contrôle bloque, aucune publication n'existe sur le runner, donc pas de site, donc pas de déploiement : la version de la veille reste en ligne.

**Réglage à faire une fois** dans le dépôt : *Settings → Pages → Build and deployment → Source : GitHub Actions*.

---

## 9. Tester un site

`tests/test_tableau.py` (17 tests) crée une petite publication fictive (3 départements, 2 régions, quelques feux) et vérifie :

- le formatage (nombres et dates en français) ;
- la simplification des contours (points alignés supprimés, angles gardés, anneaux fermés, petites îles) ;
- les calculs de chaque page (jours sans feu à 0, région sans feu listée, densité, saison sans historique puis avec trois années complètes) ;
- le site complet : toutes les pages et fichiers présents, aucune ressource externe, remplacement propre de l'ancien site, code de sortie 2 sans publication.

Les tests ne regardent pas le rendu visuel. Pour cela, le site a été généré à partir des vraies données du premier run quotidien et inspecté dans un navigateur headless (Playwright). C'est ce contrôle qui a révélé la requête cachée vers le CDN de Plotly et un graphique qui débordait de sa colonne.

---

## 10. Ajouter une analyse plus tard

Pour la future couche d'analyse (dans l'esprit de la cartographie de la scène Twitch française de Nicolas Bouchaid), il suffit de :

1. écrire une fonction `ma_page(pub) -> dict` dans `pages.py` (ou un nouveau module) ;
2. écrire son gabarit `templates/ma_page.html.j2` qui étend `base.html.j2` ;
3. l'ajouter à `PAGES`.

Le menu, le style, la mention de fraîcheur et la mise en ligne suivent automatiquement. Une visualisation d'un autre type (un graphe de réseau, par exemple) peut apporter sa propre bibliothèque JavaScript, copiée dans le site comme Plotly.

---

## 11. Correctifs après la première mise en ligne

### La saison des feux dure toute l'année

Premier retour sur le site en ligne : en France, **il y a des feux toute l'année**. L'écobuage et les brûlages agricoles ont lieu en fin d'hiver, surtout en montagne (Pyrénées, Massif central). Les incendies de végétation ont lieu en été, surtout autour de la Méditerranée. Un seuil de 10 % / 90 % calculé sur l'année civile mélange les deux pics : il donnerait une « saison » de février à octobre, qui ne veut rien dire.

Choix retenu (par Titouan) :

- **Un profil mois par mois**, par région : nouveau modèle `agg_feux_mois_region` (mailles-jours, détections, jours collectés dans le mois). Sur le site, c'est une carte de chaleur région × mois. Un astérisque signale un mois incomplet.
- **Le début de saison n'est mesuré que sur la saison estivale** (juin à octobre, réglable avec `saison_mois_debut` et `saison_mois_fin` dans `dbt_project.yml`). C'est la seule période où la question « plus tôt ? » a un sens. `est_annee_complete` devient `est_saison_complete`, calculé sur les 153 jours de la saison.
- Le calcul des jours couverts par la collecte sert maintenant à deux modèles. Il est donc dans une macro, `jours_couverts()`, plutôt que copié.
- Un nouveau test vérifie que le total mensuel égale le total quotidien (`assert_agregat_mensuel_conserve_les_feux`).

### Localiser chaque point de feu

Deuxième retour : pouvoir voir **chaque détection à sa vraie place**. La page « Carte des feux » montre les 30 derniers jours :

- **Le pixel au sol**, pas un simple point. Un satellite ne voit pas un feu, il voit un pixel plus chaud que ses voisins. Le feu est quelque part dans ce pixel. FIRMS fournit sa taille (`scan` et `track`, désormais dans `fct_detections` sous les noms `taille_pixel_scan_km` et `taille_pixel_trace_km`) : environ 375 m pour VIIRS et 1 km pour MODIS à la verticale du satellite, jusqu'à 2 à 5 fois plus au bord de la zone balayée. Sur les données de décembre, les pixels VIIRS vont de 320 à 780 m.
- **Un fond IGN** (Géoplateforme) : le plan IGN ou les photos aériennes, au choix, pour voir ce qui brûle (champ, forêt, usine). C'est un service public gratuit, sans clé ni cookie (Licence Ouverte Etalab 2.0). Choix de Titouan, avec une contrepartie assumée : c'est la **seule ressource externe** du site. Le navigateur du visiteur télécharge les tuiles chez l'IGN. Le test « aucune ressource externe » accepte donc ce seul domaine.
- Plotly sait afficher une carte MapLibre avec un style fourni sous forme de dictionnaire : pas de bibliothèque de plus.

Cette carte a fait apparaître un problème de données. Plus de la moitié des détections des Bouches-du-Rhône tombent sur deux ou trois mailles de Fos-sur-Mer, vues chaque jour depuis le 1er décembre. C'est très probablement la zone industrielle (aciérie, raffineries), pas des feux. La règle « site persistant » (4 jours répartis sur au moins 30 jours) ne peut pas encore la repérer avec seulement 10 jours d'historique.

### Écarter les sites industriels avec un registre public

Choix de Titouan parmi trois options : abaisser le seuil de la règle statistique, croiser avec une liste de sites industriels, ou attendre 30 jours. Il a choisi **la liste**, plus juste.

- **La source** : le Registre français des émissions polluantes (IREP, Géorisques / INERIS, Licence Ouverte). Il liste les établissements industriels qui déclarent leurs rejets (aciéries, raffineries, cimenteries, incinérateurs...), avec leurs coordonnées. La base des installations classées (ICPE) a été écartée : son fichier géographique date de 2021 et mélange des milliers de petites installations (élevages, entrepôts) sans source de chaleur.
- **Le chargement** (`industriels.py`, lancé par `feux-ref` et par l'asset Dagster `referentiel_industriels`). Le contenu exact de l'archive (dossiers par année, séparateur, encodage, noms de colonnes) n'est pas documenté de façon stable. Le code le **détecte** donc : il prend le fichier d'établissements de l'année la plus récente, devine le séparateur, essaie UTF-8 puis Windows-1252, et reconnaît plusieurs noms possibles pour chaque colonne. S'il manque une colonne indispensable, il s'arrête en listant les colonnes trouvées : l'erreur dit directement quoi corriger.
- **La conversion de coordonnées.** L'IREP donne des coordonnées en Lambert-93 (EPSG:2154), la projection officielle française en mètres. On les convertit en latitude et longitude avec les formules publiées par l'IGN, en Python pur. Un test vérifie l'origine de la projection (700 000 ; 6 600 000 donne exactement 46,5° N, 3° E) et des allers-retours.
- **La règle** (dans `int_sites_persistants`) : une maille à moins de **2 km** d'un établissement du registre est un site industriel quand les environs de cet établissement ont été vus chauds au moins **2 jours** différents (3 jusqu'à l'audit de décembre 2026, voir `docs/audit/audit.md`). Deux kilomètres couvrent l'étendue d'une grande usine et l'imprécision du pixel. Les jours sont comptés **autour de l'établissement**, toutes mailles confondues : la chaleur d'une aciérie tombe chaque jour dans une maille un peu différente, et un comptage maille par maille la laissait passer. Un feu isolé près d'un établissement calme reste compté. Les deux seuils sont réglables dans `dbt_project.yml`.
- **Non bloquant.** Si le registre ne se télécharge pas, le pipeline continue avec l'ancienne liste (ou sans liste). Un test dbt de sévérité « warn » signale un registre vide. La règle statistique reste active de toute façon.
- `fct_detections` gagne `est_site_industriel`, `site_industriel_proche` (le nom de l'établissement) et un nouveau motif d'exclusion, « site industriel ». La carte affiche ce nom dans l'info-bulle.

**Résultat sur la vraie base** (10 jours de décembre 2026) : le registre compte 9 526 établissements en métropole. **143 des 222 détections** passent en « site industriel », autour de quatre établissements, tous dans la zone de Fos-sur-Mer et de l'étang de Berre (Compagnie industrielle des fillers et chaux, Appryl, Oxochimie, Wilmar). Le classement change : l'Occitanie passe en tête (30 mailles-jours), devant les Hauts-de-France (8) et Provence-Alpes-Côte d'Azur (7, contre 63 avant). Le nom affiché est celui de l'établissement **le plus proche**, pas forcément la source de chaleur. À Fos, l'aciérie elle-même est déclarée à environ 4 km des pixels chauds, mais son voisin direct suffit à repérer la zone.

**Limite** : l'archive IREP publiée sur data.gouv.fr ne contient que l'année **2019**, malgré sa mise à jour de septembre 2026. Un site fermé depuis peut encore écarter des détections à tort, et un site ouvert depuis peut être manqué. La règle statistique (30 jours) rattrape les seconds.

## 12. Direction artistique « nuit » et épisodes de feu

Titouan voulait une direction artistique proche de la cartographie de Nicolas Bouchaid. Sa carte de la communauté Twitch française est un graphe : chaque chaîne est un point, les liens entre chaînes rapprochent les points, un algorithme colore les communautés, et les plus grosses chaînes portent un grand nom. Le tout tient sur un **fond noir**, avec des **nuages de couleur lumineux**.

Nos données sont géographiques, pas un réseau : inventer des liens pour imiter le graphe aurait été trompeur. On reprend donc le **langage visuel**, pas la forme. Titouan a choisi d'appliquer le thème à tout le site, sans page « réseau » pour l'instant.

**Les « communautés » deviennent des épisodes de feu.** Un épisode est un ensemble de mailles-jours (mailles d'environ 1 km en feu un jour donné) qui se touchent de proche en proche :

- deux mailles-jours sont **voisines** si leurs mailles sont à 2 mailles au plus l'une de l'autre (environ 2 km, la taille d'un pixel MODIS) **et** si leurs jours sont à 1 jour au plus ;
- un épisode est une **composante connexe** de ce graphe de voisinage. Un feu qui avance d'un kilomètre par jour pendant une semaine forme un seul épisode, même si son premier et son dernier jour sont à 7 km l'un de l'autre.

Le calcul est fait dans dbt (`fct_mailles_jours`), en SQL, avec une **requête récursive**. On part de chaque maille-jour, puis on suit les voisins ; `union` (et non `union all`) supprime les doublons, donc la requête s'arrête quand plus rien de nouveau n'est atteint. L'identifiant d'un épisode est le plus petit identifiant de ses mailles-jours. Comme il commence par la date, c'est son premier jour : il ne dépend que des données, et il reste le même d'une exécution à l'autre. Les deux seuils sont des variables dans `dbt_project.yml`.

- `fct_mailles_jours` : une ligne par maille-jour en feu (feux probables), avec son épisode. Elle est publiée : c'est la mesure principale du projet, à une ligne par unité.
- `agg_episodes` : une ligne par épisode, avec ses dates, sa taille, son département principal, un libellé (« Aude, décembre 2026 ») et son rang (1 = le plus grand, en mailles-jours).
- Contrôles : un test unitaire (une chaîne de 4 mailles-jours qui avance vers l'est forme un épisode ; la même maille 3 jours plus tard, ou une maille à 3 mailles, en forme d'autres ; une détection non probable ne relie rien) et un test de conservation (les épisodes totalisent exactement les feux probables).

**Le thème.**

- **Fond bleu nuit** (`#0b1020`) sur toutes les pages ; texte clair ; titres plus gras.
- **Intensité = lumière.** Sur fond sombre, « beaucoup » se lit « lumineux ». La rampe des cartes de chaleur et des départements va donc du bleu nuit (zéro) à l'orange très clair (maximum). C'est l'inverse du thème clair, mais toujours une seule teinte.
- **Carte des feux.** Chaque feu probable est un point net entouré de deux halos transparents. Là où des détections se superposent, les halos s'additionnent et la lueur s'intensifie. Les détections écartées restent visibles, en gris sombre et sans halo.
- **Fond de carte de nuit.** L'IGN ne publie pas de plan sombre en tuiles images. On passe donc le plan IGN en niveaux de gris, puis on **inverse sa luminosité** dans MapLibre : en réglant la luminosité minimale au-dessus de la maximale, le blanc devient sombre et les routes deviennent claires. Les contours des départements sont aussi dessinés en trait fin, depuis nos propres données : la forme de la France reste lisible même si les tuiles de l'IGN ne se chargent pas.
- **Couleurs des épisodes.** Seuls les **4 plus grands** épisodes de la période ont une couleur ; les autres feux probables sont en gris clair. J'ai vérifié la palette avec un outil de contrôle des couleurs : bande de luminosité, saturation, distance entre chaque couple de couleurs pour les trois formes de daltonisme, et contraste sur le fond. Une cinquième couleur (jaune ou vert) devenait indiscernable de l'orange pour un daltonien. La séparation des 4 couleurs retenues reste juste (écart de 7,6 pour un seuil conseillé de 8). C'est acceptable parce que la couleur n'est **jamais seule** : chaque épisode porte son nom sur la carte et dans la légende, et un tableau sous la carte donne les mêmes informations.
- **Les grands noms**, comme les noms de streamers chez Bouchaid : « Lozère, 7–8 déc. » est écrit en gras sur la carte, avec une lueur de la couleur de l'épisode. MapLibre ne sait écrire du texte sur une carte qu'avec des polices téléchargées sur un serveur, ce qui aurait ajouté une ressource externe. Les noms sont donc posés en HTML au-dessus de la carte, et un petit script les recale à chaque déplacement. Quand deux noms se chevauchent, le plus petit épisode descend d'une ligne.

**Résultat sur la vraie base** (10 jours de décembre 2026) : les 77 feux probables forment **56 mailles-jours** en **35 épisodes**, dont 24 d'une seule maille-jour. Le plus grand est dans le Nord le 7 décembre (5 mailles, 6 détections). Viennent ensuite la Lozère les 7 et 8 décembre (4 mailles-jours), l'Aude les 8 et 9 décembre (3) et l'Ariège le 8 décembre (3).

**Limites.**

- En hiver, les épisodes sont petits : ce sont surtout des brûlages agricoles. Le découpage prendra son sens avec les grands feux d'été.
- Le seuil « 1 jour d'écart » coupe un feu qui disparaît des images pendant 2 jours, par exemple sous les nuages : il compte alors pour deux épisodes.
- L'épisode du Nord est à Dunkerque : c'est probablement la zone industrielle, et non un feu (voir la limite du registre IREP ci-dessus).
