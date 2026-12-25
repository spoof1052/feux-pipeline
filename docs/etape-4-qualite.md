# Étape 4 : la qualité des données, et pourquoi un échec doit bloquer la publication

Ce document explique comment le pipeline contrôle ses données et pourquoi un contrôle raté empêche de publier. Comme pour les étapes précédentes, il sert de support pour relire le code.

Plan :

0. Le but de l'étape
1. Une politique avant des tests : bloquant ou alerte ?
2. Les outils : tests dbt génériques, sur mesure et singuliers
3. Valeurs manquantes
4. Doublons
5. Bornes
6. Cohérence entre couches
7. Fraîcheur : le pipeline tourne-t-il encore ?
8. Le capteur muet
9. Bloquer la publication : la porte de qualité
10. Tester les tests
11. Ce qu'il reste à régler

---

## 0. Le but de l'étape

Un tableau de bord faux est pire qu'un tableau de bord en retard. Un tableau en retard, on le voit (la date l'indique). Un tableau faux, on y croit.

L'objectif : **aucune donnée ne doit être publiée si un contrôle important échoue**, et la publication précédente doit rester en place. Les anomalies moins graves doivent être visibles sans tout arrêter.

---

## 1. Une politique avant des tests : bloquant ou alerte ?

Écrire des tests est facile. Décider **lesquels arrêtent tout** est la vraie question, car un contrôle trop sévère bloque le pipeline pour rien, et on finit par l'ignorer.

Règle retenue :

| Sévérité | Quand | Effet |
|---|---|---|
| **Bloquant** (`error`) | La donnée est **fausse** ou le pipeline est **cassé** : valeur physiquement impossible, clé manquante, doublon, incohérence entre couches, ingestion arrêtée depuis plus de deux jours. | Pas de publication. Code de sortie 1 (la CI quotidienne de l'étape 5 sera rouge). |
| **Alerte** (`warn`) | La donnée est **suspecte** mais peut être juste : beaucoup de valeurs manquantes sur une mesure secondaire, capteur silencieux depuis une semaine, dernière ingestion partielle. | Publication quand même ; l'alerte est comptée dans le manifeste publié. |

Pour chaque contrôle, la question à se poser est : « si ce test échoue, est-ce que je préfère ne rien montrer ? ».

---

## 2. Les outils : tests dbt génériques, sur mesure et singuliers

dbt propose trois sortes de tests. Tous sont des requêtes SQL qui renvoient **les lignes en faute** : zéro ligne, le test passe.

| Sorte | Où | Exemple |
|---|---|---|
| Générique fourni | Dans le `.yml`, sur une colonne | `unique`, `not_null`, `accepted_values`, `relationships` |
| Générique sur mesure | `transform/tests/generic/*.sql`, réutilisable partout | `valeur_entre`, `taux_de_nuls_max`, `combinaison_unique`, `pas_dans_le_futur`, `proportion_vraie_min`, `capteur_muet` |
| Singulier | `transform/tests/*.sql`, une requête pour un cas précis | `assert_agregats_conservent_les_feux` |

Pourquoi écrire nos tests génériques plutôt qu'installer le paquet `dbt_utils` (qui en contient des équivalents) ? Un paquet dbt s'installe avec `dbt deps`, qui télécharge depuis internet à chaque environnement neuf. Six petites macros lisibles valent mieux qu'une dépendance de plus, surtout après l'incident de l'étape 3 (un paquet qui télécharge pendant l'installation).

La sévérité se règle par test, dans le `.yml` :

```yaml
- taux_de_nuls_max:
    arguments: {max_ratio: 0.01}
    config:
      severity: warn
```

---

## 3. Valeurs manquantes

Le nettoyage de l'étape 3 utilise `try_cast` : une valeur illisible devient NULL au lieu de faire planter la transformation. C'était voulu, à condition qu'**un test la remarque**. C'est le rôle de `not_null` sur les colonnes indispensables de `stg_firms__detections` :

- position (`latitude`, `longitude`), date et heure (`date_acquisition`, `acquis_le_utc`) : sans elles, la détection est inutilisable. **Bloquant.**
- `instrument`, `plateforme`, `classe_confiance` : NULL voudrait dire un produit ou un code de confiance inconnu, donc un changement de format chez FIRMS. **Bloquant**, pour qu'on adapte le nettoyage.
- `temperature_brillance_k` : toujours publiée par FIRMS. **Bloquant.**
- `frp_mw` (puissance) : mesure secondaire. Toléré jusqu'à 1 % de NULL, puis **alerte** (`taux_de_nuls_max`).
- `est_de_jour` : **alerte**.

---

## 4. Doublons

La couche brute a une clé primaire : un doublon exact est impossible. Mais il existe des doublons **sémantiques** : le même pixel, vu par le même satellite au même instant, peut arriver par deux produits différents (par exemple le produit quasi temps réel puis, plus tard, l'archive standard). Leurs lignes brutes diffèrent par le produit, donc la clé ne les arrête pas.

Test `combinaison_unique` sur `(plateforme, acquis_le_utc, latitude, longitude)` : **bloquant**. Si on charge un jour l'archive, il faudra choisir explicitement quelle version garder, au lieu de compter deux fois.

Même test sur l'agrégat `(date_acquisition, code_departement)`, et `unique` sur tous les identifiants (`detection_id`, `maille_id`, `code_departement`...).

---

## 5. Bornes

`valeur_entre` vérifie qu'une valeur reste dans un intervalle. Les bornes choisies sont **physiques**, pas statistiques : on ne cherche pas les valeurs rares, mais les valeurs impossibles.

| Colonne | Bornes | Pourquoi |
|---|---|---|
| `latitude` / `longitude` | [-90, 90] / [-180, 180] | Définition des coordonnées. |
| `date_acquisition` | du 2000-11-01 à aujourd'hui + 1 jour | Premier jour de données MODIS ; une observation ne peut pas venir du futur (`pas_dans_le_futur`, avec un jour de marge pour les fuseaux horaires). |
| `temperature_brillance_k` | [150, 800] K | Bien au-delà de ce que les capteurs mesurent ; en dehors, la valeur est corrompue. |
| `frp_mw` | [0, 100 000] MW | Une puissance négative n'a pas de sens ; 100 000 MW pour un seul pixel non plus. |
| `taille_pixel_*_km` | [0, 10] km | Un pixel VIIRS fait 0,375 à 0,8 km, un pixel MODIS 1 à 4,8 km en bord de fauchée. |

Un garde-fou de plus, en **alerte** : `proportion_vraie_min` vérifie qu'au moins 30 % des détections de l'emprise tombent en France. Aujourd'hui, c'est 66 % (222 sur 335). Si un jour latitude et longitude étaient inversées quelque part, ce taux tomberait à 0 sans qu'aucun autre test ne le voie. Ce seuil est un paramètre (`part_min_en_france`) à remettre à 0 quand l'emprise deviendra le monde.

---

## 6. Cohérence entre couches

Chaque couche peut être juste isolément et fausse par rapport aux autres : une jointure qui duplique des lignes, un filtre qui en perd. Deux tests singuliers, **bloquants**, vérifient la conservation :

- `assert_faits_couvrent_la_france` : autant de lignes dans `fct_detections` que de détections localisées en France ;
- `assert_agregats_conservent_les_feux` : la somme de `nb_detections` de l'agrégat quotidien égale le nombre de feux probables de la table de faits.

Plus les `relationships` déjà posés à l'étape 3 (chaque détection a un département connu, chaque département une région connue). On a vu au premier lancement réel que ce type de test attrape de vrais problèmes : les 8 collectivités d'outre-mer.

---

## 7. Fraîcheur : le pipeline tourne-t-il encore ?

Une base peut être parfaitement cohérente et complètement périmée. Il faut vérifier que l'ingestion tourne.

**Sur quoi mesurer la fraîcheur ?** Pas sur les détections : en hiver, une journée sans feu sur la France est normale, et ne veut pas dire que le pipeline est arrêté. On mesure donc sur `meta.ingestion_runs`, l'historique des exécutions de l'étape 2 :

```yaml
- name: ingestion_runs
  config:
    loaded_at_field: finished_at
    freshness:
      warn_after: {count: 30, period: hour}
      error_after: {count: 54, period: hour}
      filter: "status in ('success', 'partial')"
```

L'ingestion est quotidienne : **alerte** après 30 heures sans exécution réussie (une exécution en retard), **blocage** après 54 heures (deux exécutions manquées). C'est `dbt source freshness` qui fait ce contrôle.

Un test singulier, en **alerte**, signale en plus quand la dernière ingestion est partielle ou en échec (`assert_derniere_ingestion_reussie`) : les données déjà chargées restent bonnes, mais il faut regarder les journaux.

---

## 8. Le capteur muet

À l'étape 2, VIIRS S-NPP a cessé d'être produit **sans que l'API renvoie d'erreur** : juste zéro ligne. L'ingestion se contentait d'un avertissement dans les journaux. Le test générique `capteur_muet` en fait un vrai contrôle.

Il croise deux sources : les fenêtres d'ingestion réussies (`meta.ingestion_windows`, pour savoir quels capteurs ont été interrogés) et les détections. Un capteur est muet s'il a été interrogé sur les N derniers jours, n'a **rien** renvoyé, alors que **les autres** capteurs ont vu au moins M détections sur la même période.

« Interrogé » veut dire : demandé lors de la **dernière ingestion terminée**. La première version regardait toutes les fenêtres de la période, et a déclenché une fausse alerte au premier lancement réel : VIIRS S-NPP, interrogé le 10 décembre puis volontairement retiré de la configuration, apparaissait encore comme « interrogé et muet ». Un contrôle sur l'historique doit tenir compte des changements de configuration.

Pourquoi comparer aux autres capteurs ? Parce qu'un silence peut être normal : en hiver, sur la France, il y a très peu de feux. Si tous les capteurs sont silencieux, c'est la météo ; si un seul l'est alors que les autres voient des centaines de points, c'est une panne.

| Niveau | Fenêtre | Activité exigée ailleurs | Pourquoi |
|---|---|---|---|
| Alerte | 7 jours | ≥ 50 détections | Signale tôt le cas S-NPP (0 contre ~170 par capteur en 10 jours). |
| Bloquant, VIIRS seulement | 15 jours | aucune | De février 2024 à décembre 2026, NOAA-20 a toujours vu au moins 181 détections en 15 jours, et NOAA-21 au moins 98 : zéro veut dire panne ou arrêt. |

Les quatre seuils sont des `vars` dans `dbt_project.yml`.

**Pourquoi MODIS ne bloque pas.** MODIS volait sur deux satellites. Terra a cessé d'observer le **1er décembre 2026** ([annonce de la NASA](https://earthdata.nasa.gov/data/alerts-outages/new-terra-observations-cease-december-1-2026)) ; il ne reste qu'Aqua. Avec des pixels de 1 km et moitié moins de passages, MODIS peut ne rien voir en France pendant des jours en hiver : du 16 au 23 décembre 2026, le fichier mondial de FIRMS avait des milliers de points Aqua par jour, mais aucun dans notre rectangle. Son silence donne donc une alerte, jamais un blocage.

**Pourquoi le blocage VIIRS n'exige rien des autres capteurs.** Le seuil était de 500 détections ailleurs. En hiver, un seul VIIRS n'y arrive pas (272 en 15 jours fin décembre 2026) ; et si les deux VIIRS s'arrêtaient ensemble, MODIS n'y arriverait presque jamais. Le blocage n'aurait pas joué.

Le motif `VIIRS%` ne s'applique qu'aux capteurs de la dernière ingestion quotidienne : ni un ancien capteur (S-NPP), ni les archives (`VIIRS_..._SP`) chargées par `feux-historique` ne peuvent bloquer. Limite : le contrôle ne voit que les requêtes réussies. Si l'API répond par une erreur pour un capteur, c'est `assert_derniere_ingestion_reussie` qui alerte, sans bloquer.

### Un VIIRS est muet et le site est bloqué : que faire ?

Le site garde sa dernière version, et les données des autres capteurs continuent d'être sauvegardées.

1. **Chercher la cause** : les [alertes Earthdata](https://www.earthdata.nasa.gov/data/alerts-outages) et la [FAQ de FIRMS](https://www.earthdata.nasa.gov/data/tools/firms/faq).
2. **Panne passagère** : attendre. Le blocage se lève seul dès que le capteur renvoie une détection. Si la panne dure, retirer le capteur comme ci-dessous, puis le remettre à son retour : l'ingestion reprend à la dernière date chargée.
3. **Arrêt définitif** : retirer le capteur de `DEFAULT_SOURCES` (`src/feux_pipeline/config.py`), de `.env.example` et du `.env` local. Son historique est conservé.
4. **Si c'est NOAA-20** : c'est aussi le satellite de référence des grands feux. Calculer le seuil de son remplaçant (ci-dessous), puis l'ajouter dans `grand_feu_capteurs` (`dbt_project.yml`).
5. **Débloquer** : après la fusion, lancer « Pipeline quotidien » à la main dans l'onglet Actions. La nouvelle ingestion n'interroge plus le capteur, donc le contrôle l'ignore et la publication repart. La fusion seule ne suffit pas : elle reconstruit le site avec les dernières données publiées.

**Calculer le seuil d'un nouveau satellite.** On cherche le seuil qui donne autant de grands feux que MODIS à 5 mailles-jours, sur les années pleines communes aux deux (ni la première ni la dernière du satellite). La requête, à lancer sur `data/feux.duckdb`, donne pour chaque seuil le nombre de grands feux ; retenir celui dont `ecart` est le plus petit.

```sql
with tailles as (
    with capteurs as (
        select distinct
            m.episode_id, m.maille_id, m.date_acquisition,
            case when d.instrument = 'MODIS' then 'MODIS' else d.plateforme end as capteur
        from metier.fct_mailles_jours as m
        inner join metier.fct_detections as d using (maille_id, date_acquisition)
        where d.est_feu_probable
    )
    select c.capteur, year(e.date_debut) as annee, e.episode_id, count(*) as nb_mailles_jours
    from capteurs as c
    inner join metier.agg_episodes as e using (episode_id)
    where e.code_departement not like '97%'
    group by all
),
bornes as (  -- années pleines du satellite à calibrer
    select year(min(date_acquisition)) + 1 as a, year(max(date_acquisition)) - 1 as b
    from metier.fct_detections where plateforme = 'NOAA-20'
)
select seuil,
    count(*) filter (where capteur = 'NOAA-20' and nb_mailles_jours >= seuil) as grands_feux,
    abs(grands_feux - count(*) filter (where capteur = 'MODIS' and nb_mailles_jours >= 5)) as ecart
from tailles, bornes, range(1, 51) as t(seuil)
where annee between a and b
group by seuil order by ecart, seuil limit 5;
```

Si les deux VIIRS s'arrêtent, les retirer débloque aussi le site, mais il ne reste que MODIS, qui rate la plupart des petits feux : mieux vaut d'abord ajouter un autre capteur.

---

## 9. Bloquer la publication : la porte de qualité

Il y a un piège dans `dbt build`. Pour chaque modèle, dbt **reconstruit la table, puis la teste**. Si un test échoue, dbt n'exécute pas la suite, mais la table fautive a déjà remplacé l'ancienne dans la base. Un tableau de bord qui lirait directement `metier.fct_detections` afficherait donc des données qui viennent d'échouer à leurs tests.

Solution : le tableau de bord ne lira **jamais la base de travail**, mais un **export publié**, qui n'est remplacé que si tout est au vert. C'est `feux-publish` (`src/feux_pipeline/publish.py`) :

1. `dbt source freshness` : si l'ingestion est trop ancienne, on s'arrête là ;
2. `dbt build` : modèles, tests unitaires, tests de données ; au moindre test bloquant en échec, on s'arrête ;
3. export des 5 tables métier en Parquet dans un **dossier temporaire**, avec un `manifest.json` (date, nombre de contrôles par statut, nombre d'alertes, nombre de lignes par table) ;
4. **bascule** : l'ancien dossier `data/publication` est mis de côté, le nouveau prend sa place, l'ancien est supprimé.

Si quoi que ce soit échoue avant la bascule, `data/publication` n'a pas bougé : le tableau de bord continue d'afficher la dernière version valide, et le manifeste dit de quand elle date. Si l'export lui-même plante, le dossier temporaire est supprimé : jamais de publication à moitié écrite.

C'est le même principe que la transaction de l'étape 2 (tout ou rien), appliqué à des fichiers.

Pourquoi Parquet ? Format en colonnes, compact, lu nativement par DuckDB, Evidence.dev et pandas : c'est ce que consommera le tableau de bord de l'étape 6, sans avoir besoin de l'extension spatiale.

---

## 10. Tester les tests

Un test qui ne peut pas échouer ne protège de rien. Le test de bout en bout (`tests/test_dbt_models.py`) vérifie donc les trois chemins, sur une vraie base DuckDB et un vrai `dbt` :

| Scénario | Attendu |
|---|---|
| Données propres, ingestion récente | Publication : 5 fichiers Parquet + manifeste, 9 détections en France. |
| Une latitude de 95° arrive dans la couche brute | Le test de bornes échoue, `feux-publish` renvoie 1, **le manifeste publié est identique à avant**. |
| Dernière ingestion il y a 3 jours | La fraîcheur bloque, rien n'est publié, dbt build n'est même pas lancé. |

Et `tests/test_publish.py` vérifie la porte seule, avec un faux dbt : chaque type d'échec bloque, la publication précédente reste intacte, un export qui plante ne laisse aucun dossier partiel.

---

## 11. Ce qu'il reste à régler

- **Garder l'historique des contrôles** : aujourd'hui, le manifeste ne décrit que la dernière publication. L'étape 7 (observabilité) conservera le résultat de chaque exécution (`target/run_results.json`) pour suivre les tests dans le temps.
- **Être prévenu** : un échec ne se voit que si on regarde. À l'étape 5, l'exécution quotidienne sur GitHub Actions sera rouge et GitHub enverra un courriel.
- **Seuils** : ceux du capteur muet sont calés sur 10 jours de décembre. Ils seront à revoir après une saison d'été.
