# Cahier des charges : ajouter l'Australie

Version 3, **validée le 24 décembre 2026**. Travail sur la branche locale `australie`.

## Avancement

| Lot | État |
|---|---|
| 0. Vérifications | Terminé le 24 décembre 2026 |
| 1. Socle | Fait |
| 2. Site | Fait, en ligne depuis le 24 décembre 2026 (voir § 9 bis) |
| 3. Qualité des feux | Fait, en ligne depuis le 24 décembre 2026 (voir § 9 ter) |
| 4. Historique et saisons | Fait, en ligne depuis le 24 décembre 2026 (voir § 9 quater) |
| 5. Feux déclarés | Fait, en ligne depuis le 24 décembre 2026 (voir § 9 quinquies) |
| 6. Prédiction | Fait, en ligne depuis le 24 décembre 2026 (voir § 9 sexies) |
| 7. Corrections de l'audit | Voir § 9 septies |

Point de départ : 274 tests verts. Au 24 décembre 2026 : 328.

Codex a atteint son quota ce jour-là (retour annoncé le 22 janvier 2027) : Claude a terminé les quatre premiers tickets.

## 1. Objectif

Un visiteur choisit **France** ou **Australie** dans un menu en haut du site et retrouve, pour l'Australie, les mêmes pages que pour la France, adaptées quand les données ou le climat l'imposent.

**Règle absolue : la version française ne change pas.** Mêmes adresses, mêmes chiffres, même heure de mise à jour. Une panne australienne ne la bloque jamais.

Hors périmètre : d'autres pays, une version anglaise du site, une comparaison directe France / Australie, le chat sur les données australiennes.

## 2. Ce que les mesures ont montré

Mesures du 24 décembre 2026 : 12 fenêtres de 5 jours, une par mois de 2024, sur l'emprise `112,-44,154,-9`.

| Mesure | Valeur |
|---|---|
| Détections du seul satellite NOAA-20 | environ 1,2 million par an |
| Archive française complète, tous satellites, 26 ans | 829 642 |
| Pic mesuré (10 au 14 novembre 2024) | 42 167 détections en 5 jours, soit 18 016 mailles-jours |
| Archive australienne complète, tous satellites (extrapolation) | environ 40 millions |
| Sauvegarde française actuelle | 200 Mo compressés |
| Run quotidien français (23 décembre) | 4 min 50 s, pour une limite de 30 min |

**Conséquence : un an d'Australie avec un seul satellite dépasse 26 ans de France.** Copier le pipeline tel quel ne tiendrait pas. C'est cette contrainte qui guide la plupart des choix ci-dessous.

Limites de la mesure : une seule année, une fenêtre par mois. Le lot 1 la remplace par une année entière.

## 3. Décisions

### D1. Une base séparée par pays
**Retenu :** même code, une base DuckDB et une release (`donnees-australie`) propres à l'Australie.
**Pourquoi :** les données françaises ne peuvent pas être abîmées, et supprimer l'Australie revient à supprimer une release.

| Option éliminée | Raison |
|---|---|
| Une base commune avec une colonne `pays` | Toutes les tables, clés, requêtes et tests seraient à modifier, et la sauvegarde quotidienne française grossirait plusieurs fois |
| Un second dépôt | Chaque correction serait à faire deux fois, et les deux versions finiraient par diverger |

### D2. Un réglage `FEUX_PAYS`, pas un système d'extensions
**Retenu :** une variable (`france` par défaut) qui choisit emprise, contours, satellites et règles dbt.
**Pourquoi :** sans la variable, rien ne change pour la France.

| Option éliminée | Raison |
|---|---|
| Une dizaine de variables d'environnement à régler à la main | Une seule oubliée mélangerait les deux pays sans erreur visible |
| Une architecture générique pour n'importe quel pays | Personne ne l'a demandée ; deux pays ne suffisent pas pour savoir quoi généraliser |
| Un second projet dbt | Duplique les modèles, qui sont en grande partie communs |

### D3. NOAA-20 pour toutes les mesures, Himawari-9 pour suivre les feux en cours
**Retenu :** VIIRS NOAA-20 (NASA FIRMS), archive puis temps réel, pour les statistiques, les cartes et l'historique.
**Pourquoi :** c'est déjà le satellite de référence du projet depuis 2026. Avec un seul instrument, toutes les années sont comparables, et le volume reste traitable.

| Option éliminée | Raison |
|---|---|
| Les trois satellites, comme en France | NOAA-21 donne à peu près autant de détections que NOAA-20 : volume doublé, et une rupture dans la série à son arrivée |
| Suomi NPP | Plus produit depuis novembre 2026 |
| MODIS | Cinq fois moins de détections, donc moins de feux vus. Terra a cessé d'observer le 1er décembre 2026. Reste une option pour les saisons (lot 4) |
| Himawari-9 comme source principale | Pixel de 2 km contre 375 m : il manque plus de petits feux |
| DEA Hotspots à la place de FIRMS | Il mélange satellites et algorithmes : un même feu y figure plusieurs fois. Sa livraison a aussi pris plus de 45 h pour les données du 19 décembre 2026 |
| Sentinel-3 (Copernicus) | Pixel de 1 km ; feux de jour disponibles depuis mars 2022 seulement ; un nouveau format à traiter pour peu de gain |
| Landsat via FIRMS | Aucune détection renvoyée sur l'Australie |

**Complément retenu :** Himawari-9, voir D3 bis.

### D3 bis. Himawari-9 : ce qu'il apporte et comment l'utiliser
Source : produit « BRIGHT AHI » du service public australien DEA Hotspots, sans clé, CC BY 4.0. Un satellite géostationnaire, une image toutes les 10 minutes, un pixel de 2 km.

**Mesures** (12 jours : 10-13 novembre 2025, 10-13 juillet 2026, 20-23 décembre 2026), face aux détections VIIRS du même service :

| Question | Résultat |
|---|---|
| Zones de 5 km où NOAA-20 voit au moins 8 mailles : vues par Himawari ? | 96 à 99 % |
| Zones de 2 à 7 mailles | 51 à 75 % |
| Zones d'une seule maille | 16 à 44 % |
| Signal vu une seule fois dans la journée : confirmé par VIIRS à moins de 4 km et 24 h ? | 40 à 80 % |
| Signal vu 3 à 5 fois | 75 à 96 % |
| Signal vu 6 fois ou plus | 94 à 99 % |
| Avance de Himawari, quand il est le premier et que VIIRS confirme ensuite | 2 à 4 h (médiane) |

**Lecture :** il est mauvais pour compter les feux, très bon pour **suivre les grands**, et fiable dès qu'un signal **se répète**. « Confirmé » veut dire « source de chaleur vue aussi par VIIRS » : une mine peut l'être.

**Retenu, trois usages :**

1. **Suivi heure par heure des grands feux.** Pour chaque grand feu de « En cours » : première et dernière heure vues, nombre d'heures actives par jour, heure du pic. C'est ce que NOAA-20 ne peut pas donner avec quelques passages par jour.
2. **Signaux à confirmer.** Une zone de 2 km vue **au moins 3 fois** dans la journée, sans détection NOAA-20 à moins de 4 km dans les 24 h, apparaît dans une liste à part. Affichée comme un carré de 2 km, jamais comme un point, avec la mention « position approximative ».
3. **Rythme quotidien des grands feux.** On garde seulement un petit résumé par feu et par jour. Après une saison, il montrera à quelles heures les grands feux sont les plus actifs.

**Règles :**
- jamais dans les km², les classements, les saisons, le taux de détection, la prédiction ni le flux RSS ;
- le filtre industriel s'applique aussi aux signaux à confirmer, dès le lot 3 ;
- une observation isolée n'est jamais affichée ;
- les signaux vus seulement à moins d'une heure du lever ou du coucher du soleil sont écartés : l'éditeur les juge peu fiables ;
- détections brutes gardées 10 jours, les 3 derniers jours redemandés à chaque run pour rattraper les retards ;
- une réponse tronquée est traitée comme une erreur, pas comme une journée calme ;
- non bloquant : sans réponse du service, la page s'affiche sans ces éléments et le dit.

| Option éliminée | Raison |
|---|---|
| Afficher toutes ses détections sur la carte | Environ 10 000 par jour en juillet et 12 000 en novembre : illisible, et les signaux isolés sont les moins fiables |
| L'ajouter aux km² en feu | Un pixel couvre au moins quatre mailles : les surfaces seraient fausses |
| Déclencher des alertes RSS avec lui seul | Position imprécise, et une mine aussi chauffe en continu |
| Garder tout son historique | Volume important pour des données exclues des statistiques ; le résumé suffit |
| Interroger le service depuis le navigateur du visiteur | Plus frais, mais le site dépendrait d'un service tiers à chaque visite, et passerait pour un outil d'urgence |
| Le produit JAXA du même satellite | Compte obligatoire, conditions de réutilisation non trouvées |

Le site reste recalculé **une fois par jour** : ce n'est pas du temps réel. La page l'écrit, avec l'heure de la dernière donnée et un renvoi vers les services d'urgence australiens (numéro 000).

### D4. L'historique à partir du 1er juillet 2020
**Retenu :** du 1er juillet 2020 à aujourd'hui, environ 8 millions de détections.
**Pourquoi :** c'est le début exact de la base des feux déclarés (D7). Chaque feu déclaré a donc des détections à comparer.

| Option éliminée | Raison |
|---|---|
| Les 10 derniers jours seulement | Ni saisons, ni classement, ni détection, et le filtre des sources persistantes ne se déclenche pas |
| Toute l'archive depuis 2000 | Environ 40 millions de lignes : sauvegarde estimée entre 4 et 9 Go, pour 2 Go au plus par fichier de release GitHub |
| Depuis avril 2018 (début de NOAA-20) | Utile (étés 2018-19 et 2019-20, le « Black Summer »), mais risque de dépasser la limite. **À ajouter au lot 4 si la mesure du lot 1 le permet** |

**Incertitude :** la sauvegarde pour ce périmètre est estimée entre 0,8 et 1,9 Go. La fourchette part de 34 octets compressés par détection pour une seule copie (mesuré), et de 240 pour toute la base française, météo comprise. D'où le point d'arrêt du lot 1.

### D5. Découpage : États, puis régions NRM, puis localités
**Retenu :** États et territoires comme « régions » ; les 57 régions de gestion des ressources naturelles (NRM 2023, CC BY 3.0 AU) comme « départements » ; les 15 787 localités de Geoscape (CC BY 4.0) pour la recherche.
**Pourquoi :** un découpage officiel fait pour l'environnement, avec l'État indiqué pour chaque région. 57 points météo au lieu de 96 en France.

Sur les 64 entités du fichier, 7 sont écartées : la zone marine, quatre territoires extérieurs, l'île Macquarie et l'île Lord Howe.

| Option éliminée | Raison |
|---|---|
| Les zones statistiques SA4, retenues dans la version 2 | Découpent finement les grandes villes, où il y a peu de feux. Leur serveur (ABS) était en panne pendant tout le lot 0 |
| Les États seuls | Trop grands pour une carte ou un risque |
| Les communes (LGA) comme « départements » | Plusieurs centaines : trop pour un menu, et trop de points météo |
| Les districts météo d'alerte incendie | Une autre source, sans niveau inférieur pour la recherche |

**Limites :** le Territoire du Nord forme une seule région, et l'intérieur de l'Australie-Occidentale une autre, alors qu'on y brûle beaucoup. Les régions côtières incluent les eaux proches : une torchère en mer peut y être comptée, d'où le filtre de D6.

### D6. Filtrer les fausses alertes : registre NPI et règle des sources persistantes
**Retenu :** le National Pollutant Inventory (CC BY 4.0, 8 140 sites avec coordonnées) à la place d'IREP, plus la règle statistique existante.
**Pourquoi :** en France, les filtres de sites écartent plus de 60 % des détections. Sans eux, mines, torchères et fonderies fausseraient le classement.

| Option éliminée | Raison |
|---|---|
| La règle statistique seule | Demande au moins 30 jours de recul : un site récent passerait d'abord pour un feu |
| Une liste de sites faite à la main | Impossible à tenir à jour |

**À vérifier au lot 3 :** la règle des 4 jours chauds par an pourrait écarter de vrais feux de savane. On la testera sur les feux déclarés avant de la garder.

### D7. Feux déclarés : le fichier national de Geoscience Australia
**Retenu :** « Historical Bushfire Extents 2020-25 » (CC BY 4.0), chargé une fois puis à chaque nouvelle édition. Environ 11 450 feux classés « Bushfire », tous datés, avec surface et contour.
**Pourquoi :** une source, un format, une licence claire. Le contour est plus précis que la BDIFF, qui ne donne que la commune.

| Option éliminée | Raison |
|---|---|
| Un connecteur par État | Huit formats à maintenir pour gagner quelques mois de fraîcheur. Possible plus tard |
| Archiver les alertes en direct | Aucun passé, et surface non garantie |
| La version 3 du même fichier | Plus ancienne, licence non précisée, sans le Territoire du Nord |
| Les cicatrices de feu NAFI | Tirées des images MODIS : les comparer à des satellites serait circulaire |

**Règles de calcul :**
- Feux « Bushfire » d'au moins 10 ha, hors Territoire du Nord : 4 592 feux. Dans ce territoire, tous les contours viennent de satellites.
- Contours relevés par satellite exclus partout où la méthode est connue. Elle manque pour environ 70 % des feux.
- Un **second taux de contrôle**, limité aux relevés au sol ou aériens (environ 630 feux de toute taille). S'il s'écarte nettement du premier, la page le dit.
- Doublons fusionnés par date et chevauchement : 95 ont exactement la même date et la même surface (2 %). Les contours d'un même identifiant dans un État forment un seul feu.
- Dates au 1er janvier écartées (25 feux), car souvent mises par défaut.
- Dates prises telles quelles : les 4 592 sont à 0 h UTC, donc sans heure réelle.
- Taux de hasard mesuré avec des dates décalées d'un an, comme en France.
- Mention obligatoire : **taux non comparable à celui de la France**.

### D8. Deux saisons au lieu d'une
**Retenu :** nord d'avril à novembre (année civile) ; sud d'octobre à mars, noté « 2025-26 ». Chaque région NRM appartient à une zone.
**Pourquoi :** les savanes du nord brûlent en saison sèche, le sud en été austral.

| Option éliminée | Raison |
|---|---|
| Juin à octobre, comme en France | Coupe l'été austral |
| Une seule année de juillet à juin | Convient au sud, mais coupe la saison sèche du nord en deux |

**Limite assumée :** avec 6 saisons, la page **décrit** les saisons. Elle ne dit pas si elles commencent plus tôt.

### D9. Type de feu : occupation du sol ABARES
**Retenu :** la carte ABARES à 50 m (CC BY 4.0, décembre 2023), regroupée en « végétation naturelle », « agricole », « autre ». La règle française des écobuages est désactivée.

| Option éliminée | Raison |
|---|---|
| Corine Land Cover | N'existe que pour l'Europe |
| Garder les mois d'écobuage français | Pratique pastorale française : ses mois n'ont pas de sens en Australie |

### D10. Prédiction : en dernier, et seulement si elle est bonne
**Retenu :** un modèle réentraîné sur l'Australie, avec la météo Open-Meteo par région NRM. Page publiée seulement si le modèle bat la moyenne historique par mois et par zone sur une année jamais vue.

| Option éliminée | Raison |
|---|---|
| Appliquer le modèle français | Appris sur un autre climat et une autre végétation : des niveaux de risque faux, sur un sujet de sécurité |
| Reprendre l'indice de danger officiel | Ce serait afficher un autre produit, pas l'équivalent de la page française |

La page renverra vers les services d'alerte officiels.

### D11. Menu : des liens simples, un sous-dossier `/australie/`
**Retenu :** un menu « Pays » dans l'en-tête. Il mène à la même page dans l'autre pays, ou à l'accueil si elle n'existe pas encore.
**Pourquoi :** les adresses françaises restent valables, et le menu marche au clavier et sans JavaScript.

| Option éliminée | Raison |
|---|---|
| Changer les données dans la page en JavaScript | Les pages sont calculées à l'avance : il faudrait charger les deux pays et réécrire les graphiques |
| Déplacer la France dans `/france/` | Casse les liens existants et le flux RSS |

### D12. Carte allégée
**Retenu :** projection adaptée à l'Australie ; grands feux au détail ; tous les feux seulement sur les derniers jours ; années passées en mailles plus larges. Table brute des détections non publiée en téléchargement.
**Pourquoi :** environ 500 000 mailles-jours par an, contre 89 000 en 26 ans pour la France. Un navigateur ne les afficherait pas.

| Option éliminée | Raison |
|---|---|
| Envoyer toutes les mailles, comme en France | Pages trop lourdes, surtout sur mobile |
| Un serveur de tuiles | Contraire au principe du projet : gratuit, sans serveur |

### D13. Un workflow quotidien séparé
**Retenu :** un workflow australien vers 09:17 UTC, avec sa propre alerte. Il dépose sa publication dans `donnees-australie`, puis déclenche `site.yml`, qui assemble les deux pays.
**Pourquoi :** une panne australienne ne touche pas le run français. À cette heure, les passages de l'après-midi sur tout le pays sont en principe disponibles.

| Option éliminée | Raison |
|---|---|
| Tout dans le run français | Ajoute de la durée et des pannes au run qui doit rester fiable |
| Deux déploiements indépendants | GitHub Pages remplace tout le site à chaque déploiement : le second effacerait le premier |

`quotidien.yml` et `site.yml` devront donc tous deux inclure l'Australie. Si sa publication manque, `/australie/` affiche « données indisponibles » et la France est publiée normalement.

## 4. Pages

| Page | Lot | Différence avec la France |
|---|---|---|
| Accueil, Carte, En cours | 2 | NOAA-20 seul, carte allégée ; suivi horaire et signaux à confirmer sur « En cours » (D3 bis) |
| Technique, Santé | 2 | Sources et limites australiennes |
| Régions | 3 | États et régions NRM |
| Ma commune | 3 | Localités ; fond de carte à choisir (le fond actuel est celui de l'IGN) |
| Saisons | 4 | Deux zones, description seulement |
| Feux déclarés | 5 | Contours, seuil de 10 ha, taux non comparable |
| Prédiction | 6 | Sous condition (D10) |

## 5. Lots

Chaque lot est découpé en tickets pour Codex, un à la fois. Claude relit le diff et relance les tests. Un lot ne commence que si le précédent est accepté.

| Lot | Contenu | Accepté si |
|---|---|---|
| **0. Vérifications** (sans code) | Contours, registre NPI, fichier des feux déclarés | **Fait** : champs, coordonnées et licences confirmés |
| **1. Socle** | `FEUX_PAYS`, contours, ingestion, base séparée, **une année complète chargée en local** | France identique ; volume, durée et taille mesurés |
| **2. Site** | Menu, 5 premières pages, Himawari-9 (D3 bis), workflow séparé | Site français inchangé hors menu ; panne australienne et panne de DEA Hotspots simulées sans effet |
| **3. Qualité des feux** | NPI, sources persistantes, occupation du sol, Régions, Ma commune | Part écartée expliquée ; règle testée sur les feux déclarés |
| **4. Historique et saisons** | Depuis juillet 2020, puis 2018 si possible | Limites du chapitre 6 tenues |
| **5. Feux déclarés** | Chargement, nettoyage, comparaison | Deux taux et taux de hasard publiés |
| **6. Prédiction** | Météo, modèle | Bat la référence, sinon page non publiée |

**Pourquoi le site avant les filtres ?** Pour voir tôt un résultat réel. En contrepartie, la version du lot 2 reste **non publiée** : sans filtre industriel, elle montrerait des mines comme des feux. La première mise en ligne a lieu à la fin du lot 3.

## 6. Limites à ne pas dépasser

| Mesure | Limite | Si elle est dépassée |
|---|---|---|
| Sauvegarde compressée | 1,5 Go (maximum GitHub : 2 Go par fichier) | Ne plus stocker plusieurs copies des détections, puis réduire l'historique |
| Durée totale des appels à DEA Hotspots | 2 min | Page publiée sans Himawari-9 |
| Run quotidien australien | 20 min | Recalculer seulement les années récentes |
| Données chargées à l'ouverture d'une page | 2 Mo | Mailles plus larges |
| Site complet, deux pays | 800 Mo (maximum GitHub Pages : 1 Go) | Retirer des téléchargements australiens |
| Coût | 0 € | Arrêt et discussion |

**Point d'arrêt après le lot 1 :** si l'année mesurée, extrapolée à tout l'historique, dépasse ces limites, on revoit D4 avant de continuer.

## 7. Contrôles obligatoires

- **France** : tests existants verts, et tables publiées identiques avant et après, à partir de la même base.
- **Mélange des pays** : un test échoue si la base d'un pays est ouverte avec le réglage de l'autre.
- **Australie** : contrôles dbt adaptés, avec des seuils mesurés et non recopiés de la France.
- **Himawari-9** : un test vérifie que retirer ses données ne change aucune table de statistiques ; un autre, qu'une observation isolée n'est pas affichée.
- **Sources** : attribution CC BY visible sur chaque page concernée.

## 8. Risques

| Risque | Gravité | Réponse |
|---|---|---|
| Volume trop grand | Forte | D3, D4, mesure au lot 1 |
| Vrais feux de savane écartés comme « persistants » | Forte | Test sur les feux déclarés avant de fixer la règle |
| Taux de détection gonflé par des contours tirés de satellites | Moyenne | Exclusions et taux de contrôle (D7) |
| Himawari-9 en retard (environ 2 jours pour le 19 décembre) ou en panne | Moyenne | Non bloquant, 3 jours redemandés, heure de la dernière donnée affichée |
| Mine prise pour un signal à confirmer | Moyenne | Filtre industriel avant toute mise en ligne (fin du lot 3) |
| Fichier national mis à jour « selon les besoins » | Moyenne | Date de l'édition affichée ; connecteurs par État plus tard |
| Seuil de grand feu calibré sur la France | Moyenne | Provisoire aux lots 2 et 3, recalibré au lot 4 |

## 9. Mesures du lot 1

Année de juillet 2023 à juin 2024, chargée sur un PC le 24 décembre 2026.

| Mesure | Résultat |
|---|---|
| Détections NOAA-20 reçues | 1 735 225 |
| Téléchargement | 4 min |
| Transformation et contrôles dbt | 1 min 30 |
| Mailles-jours en feu | 672 602 |
| Épisodes de feu | 64 901, dont 9 337 « grands feux » au seuil français |
| Base entière compressée | 598 Mo par an |
| Données brutes et suivi seuls, compressés | 32 Mo par an |

**Sauvegarde : données brutes et suivi seulement.** Sur 6 ans et demi, la base entière dépasserait 3,5 Go, donc la limite de 1,5 Go et celle de GitHub (2 Gio par fichier). Les données brutes feraient environ 210 Mo, et dbt recalcule le reste. Raccourcir l'historique est écarté : on perdrait des saisons pour stocker des tables recalculables.

**Regroupement en épisodes réécrit.** L'ancien calcul ne finissait pas en 4 minutes sur un an d'Australie ; le nouveau prend 20 s. Résultat identique à un calcul indépendant (union-find) sur l'Australie, et à l'ancien code sur la base française locale.

**À régler au lot 3 :** un « feu » du Territoire du Nord compte 46 786 mailles-jours en 41 jours. Ce sont des feux de savane distincts qui se touchent de proche en proche : la règle française de regroupement et le seuil de grand feu ne conviennent pas au nord.

## 9 bis. Mesures du lot 2

Faites le 24 décembre 2026, avec un an de données plus les 40 derniers jours.

| Vérification | Résultat |
|---|---|
| Site français | Identique, sauf le menu « Pays » |
| Panne de DEA Hotspots simulée | Seule la page « Feux en cours » change, et elle le dit |
| Publication australienne absente | `/australie/` affiche « données indisponibles », la France est inchangée |
| Copie brute restaurée, puis chaîne complète | 206 contrôles verts, publication en 61 s |
| Signaux Himawari-9 une fois NOAA-20 pris en compte | 18 sur deux jours |
| Carte des 30 derniers jours | 0,17 Mo compressé |

**Workflow sans Dagster :** `australie.yml` enchaîne les commandes. Le job Dagster chargerait aussi les sources françaises (BDIFF, EFFIS, Corine).

## 9 ter. Mesures du lot 3

Faites le 24 décembre 2026, sur juillet 2023 à juin 2024 et les 40 derniers jours.

**Part écartée**, sur 1 862 639 détections :

| Motif | Détections | Part |
|---|---|---|
| Confiance faible | 198 085 | 10,6 % |
| Site industriel (NPI) | 17 600 | 0,9 % |
| Source de chaleur persistante | 14 431 | 0,8 % |

La France écarte plus de 60 % de ses détections avec ces filtres de sites. L'Australie en écarte moins de 2 %, car les feux de végétation y sont bien plus nombreux.

**Règle des sources persistantes gardée.** Part des détections tombant dans un feu déclaré d'au moins 10 ha, hors Territoire du Nord :

| Détections | Dans un feu déclaré |
|---|---|
| Feux probables (échantillon de 1 sur 8) | 18,5 % |
| Source persistante | 4,5 % |
| Site industriel | 2,9 % |
| Hasard (dates décalées d'un an) | 0,1 % |

La règle coûte environ 500 détections de vrais feux sur 820 000. Limite : elle n'est pas vérifiable dans le Territoire du Nord, où les contours viennent de satellites ; elle y écarte 0,4 % des détections.

**Regroupement en épisodes gardé à 2 km.** À 1 km, le plus grand « feu » de savane passe de 46 786 à 15 865 mailles-jours, donc reste géant. En contrepartie, un feu déclaré d'au moins 1 000 ha se casse en 4,8 épisodes en moyenne, contre 2,8.

**Seuil de grand feu par zone :** 20 km² cumulés au sud, 100 au nord (13 régions NRM dont le centre est au nord de 26° sud).

| Seuil | Feux actifs par jour au nord (moyenne, maximum) | Au sud |
|---|---|---|
| 20 | 77, 266 | 7, 39 |
| 100 | 34, 136 | 3, 12 |

**Occupation du sol :** 6,9 millions de mailles, lues en 47 s dans l'Atlas numérique australien (data.gov.au était en panne). Les feux agricoles font 3,8 % des mailles-jours, mais 65 % au Victoria et 39 % en Nouvelle-Galles du Sud. Le pâturage de végétation naturelle est compté comme végétation naturelle. La règle française du brûlage isolé est désactivée, comme celle des écobuages.

**Recherche :** 15 660 localités, fond de carte topographique de Geoscience Australia. Site australien : 79 Mo pour 13 mois de données.

## 9 quater. Mesures du lot 4

Toute la période NOAA-20, du 1er avril 2018 au 24 décembre 2026, chargée sur un PC. L'historique remonte donc à 2018 au lieu de 2020, et couvre l'été 2019-20.

| Mesure | Résultat | Limite |
|---|---|---|
| Détections reçues | 10 695 998, en 28 min | – |
| Transformation, contrôles et publication | 7 min (208 contrôles verts) | 20 min pour tout le run |
| Sauvegarde compressée | 0,59 Go | 1,5 Go |
| Publication | 245 Mo, dont 1,4 Mo pour les détections (au lieu d'environ 1 Go) | 2 Go par fichier |
| Site australien | 194 Mo | 800 Mo pour les deux pays |

**Ce qui a été allégé :** les détections sont publiées sans leur maille ni leur heure au-delà de 45 jours, car le site n'en fait que des comptes. La table des mailles-jours (217 Mo) reste dans la release, mais n'est plus en téléchargement sur le site. Les données de la recherche sont découpées en tuiles de 0,5° au lieu de 1°.

**Seuils de grand feu gardés** (20 et 100 km²). Feux actifs par jour, en moyenne annuelle : 10 à 29 au nord, 1 à 13 au sud. Le maximum au sud est de 88, pendant l'été 2019-20. Ces chiffres sont hors feux agricoles.

**Saisons :** d'habitude du 5 mai au 10 novembre au nord, et du 16 octobre au 5 mars au sud. Saisons les plus intenses : 2023 au nord, 2019-20 au sud.

## 9 quinquies. Mesures du lot 5

| Surface brûlée | Feux | Vus | Relevés au sol ou par avion | Hasard |
|---|---|---|---|---|
| 10 à 50 ha | 1 498 | 37,7 % | 57,3 % | 0,3 % |
| 50 à 100 ha | 538 | 59,1 % | 71,4 % | 0,7 % |
| 100 à 500 ha | 881 | 70,9 % | 78,8 % | 1,1 % |
| 500 à 1 000 ha | 259 | 84,6 % | trop peu de feux | 2,7 % |
| 1 000 ha et plus | 849 | 92,5 % | 96,5 % | 5,4 % |
| **Tous** | **4 025** | **62,4 %** | **74,0 %** | **1,8 %** |

- **Marge de 0,005° (environ 500 m, un pixel) autour du contour.** Sans marge, les petits feux sont pénalisés par l'imprécision du satellite. À 1 km, on ne gagne presque rien et le hasard augmente.
- **Fenêtre de la France gardée** : de la veille à trois jours après. Attendre 30 jours fait gagner 1 à 3 points, mais multiplie le hasard.
- **Les 298 contours manquants sont retrouvés.** Le service les perdait en simplifiant les tracés, dont un feu de 174 831 ha. Ils sont redemandés sans simplification.
- **Le contrôle ne vaut que pour un État** (corrigé après l'audit) : 303 des 308 relevés au sol ou par avion sont en Australie-Occidentale. Ils y sont vus à 73,9 %, contre 87,4 % pour les autres feux de cet État. L'écart de 12 points dans l'autre sens, écrit ici d'abord, venait de la comparaison avec la moyenne du pays. La page nomme maintenant l'État.

## 9 sexies. Mesures du lot 6

Règle fixée avant de voir les résultats : battre la moyenne historique par région et par mois, dans chaque zone, à la fois pour classer les jours (précision moyenne) et pour l'exactitude des probabilités (score de Brier). Chaque année de 2020 à 2026 est prédite par un modèle qui n'a appris que les années d'avant. Météo observée, 57 régions.

| | Nord : précision moyenne | Nord : Brier | Sud : précision moyenne | Sud : Brier |
|---|---|---|---|---|
| Moyenne historique, région et mois | 0,346 | 0,0560 | 0,028 | 0,0115 |
| **Modèle, le jour même** | **0,430** | **0,0472** | **0,108** | **0,0108** |
| Modèle, à trois jours | 0,427 | 0,0483 | 0,099 | 0,0109 |

(Précision moyenne : plus haut est mieux. Brier : plus bas est mieux.)

**La règle est respectée : la page est publiée.** Le pipeline refait ce test à chaque réentraînement et refuse un modèle qui ne bat plus la référence.

- **Le gain vient surtout des feux des 7 jours précédents.** Un essai fait pendant le développement, sans cette information, ne battait plus la référence. Refait à l'audit avec le modèle final, il la bat encore, mais de moins loin : la météo apporte donc quelque chose, sans être l'essentiel.
- **La page s'arrête donc à trois jours**, au lieu de quinze en France. À trois jours, les probabilités sont déjà environ 15 % trop faibles.
- **Niveaux propres à l'Australie** (2, 10 et 30 %) : avec ceux de la France, le nord serait en « Très élevé » presque chaque jour.
- **Limite au sud :** quatre départs sur cinq ont lieu un jour « Faible » ou « Modéré ».
- **Météo :** environ 7 900 appels à Open-Meteo pour l'historique, donc deux exécutions quotidiennes. Aucun modèle n'est appris avant que les 57 régions soient complètes.

## 9 septies. Corrections après l'audit du 25 décembre

Mesuré sur toute la base (10,5 millions de détections), avant et après.

| Mesure | Avant | Après |
|---|---|---|
| Jours observés | 3 190 | 3 182 (7 jours sans aucune donnée et 1 jour vu seulement la nuit, retirés) |
| Départs de grands feux affichés le 1er octobre 2023, au retour du satellite | 59 | 26 |
| Feux reconstitués | 555 018 | 554 733 |
| km² en feu cumulés | 4 271 602 | 4 271 602 |
| Feux déclarés comparés, et vus | 4 025, dont 62,4 % | 3 938, dont 62,7 % |
| Modèle, précision moyenne au nord (référence) | 0,431 (0,346) | 0,428 (0,347) |
| Modèle, précision moyenne au sud (référence) | 0,106 (0,028) | 0,106 (0,028) |

- **Jour sans satellite :** il y a toujours un feu quelque part en Australie. Un jour sans aucune détection de jour dans tout le pays est donc une panne : 19 au 22 juillet et 30 septembre 2023, 4 et 5 février 2024 (rien), 1er octobre 2023 (nuit seulement). Un feu vu avant et après reste un seul feu, et ces jours ne comptent plus comme observés.
- **Feux déclarés :** les morceaux de surface nulle gardent leur date ; un même identifiant à plus de 60 jours d'écart donne des feux différents (un code bouche-trou, 999, en réunissait trois).
- **Sources persistantes, règle gardée.** Part des carrés chauds situés dans un feu déclaré, de juillet 2020 à juin 2025, hors Territoire du Nord : 6,8 % pour les carrés gardés ; 2,7 % pour ceux écartés une seule année ; 0,15 % pour deux ou trois années ; 0,02 % au-delà. Environ quatre exclusions « d'une seule année » sur dix seraient donc de vrais feux. Exiger deux années en rendrait moins que de fausses sources.
- **Prédiction :** le tableau de fiabilité est mesuré à chaque entraînement et publié avec les données. En 2026, au nord, la moyenne historique classe un peu mieux les jours que le modèle : la page le montre.

## 10. Pas encore vérifié

- **Prédiction avec une météo prévue** : le test utilise la météo observée. À comparer aux risques annoncés après quelques mois.
- **Himawari-9** : règles tirées de 12 jours, sur trois périodes. À remesurer sur un mois, avec les seuls NOAA-20 de FIRMS (deux jours mesurés au lot 2).
- **Doublons partiels** dans les feux déclarés : seuls les doublons exacts sont comptés.
- **Heure de disponibilité** des détections australiennes : à observer avant de fixer l'horaire du workflow.

## 11. Choix validés

1. NOAA-20 pour les mesures, Himawari-9 pour le suivi horaire et les signaux à confirmer (D3, D3 bis).
2. L'historique à partir de juillet 2020 (D4), donc sans le « Black Summer » 2019-20 au départ.
3. La première mise en ligne à la fin du lot 3, et non du lot 2.

## Sources

- [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/)
- [DEA Hotspots](https://knowledge.dea.ga.gov.au/data/product/dea-hotspots/index.html), Geoscience Australia
- Limites GitHub : [releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases), [Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)
- [Historical Bushfire Extents 2020-25](https://digital.atlas.gov.au/maps/8f7e2ae98cdd40feacfc06e001615243/about), Geoscience Australia
- [Régions NRM 2023](https://services1.arcgis.com/gtRkYQyUQLMTM1uS/arcgis/rest/services/NRM_regions2023/FeatureServer/0), gouvernement australien
- [Localités](https://services-ap1.arcgis.com/ypkPEy1AmwPKGNNv/arcgis/rest/services/Localities/FeatureServer/0), Geoscape
- [National Pollutant Inventory](https://services-ap1.arcgis.com/ypkPEy1AmwPKGNNv/arcgis/rest/services/National_Pollutant_Inventory/FeatureServer/0), copie de l'Atlas numérique de Geoscience Australia
- [Occupation du sol, décembre 2023](https://data.gov.au/data/dataset/8af26be3-da5d-4255-b554-f615e950e46d), ABARES
