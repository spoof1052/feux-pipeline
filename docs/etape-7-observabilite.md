# Étape 7 : l'observabilité

Le pipeline tourne tout seul chaque matin, et personne ne regarde. Il faut donc qu'il dise lui-même s'il va bien, et qu'il prévienne quand ce n'est pas le cas.

Plan :

0. Le but de l'étape
1. Surveiller, ce n'est pas tester
2. Ce qu'on enregistre : les étapes et les contrôles
3. Enregistrer même quand tout casse
4. Raconter : des modèles dbt sur l'historique
5. Montrer : la page « Santé du pipeline »
6. Prévenir : le rapport et l'issue d'alerte
7. Ce que je n'ai pas fait, et pourquoi
8. Tester l'observabilité
9. Limites

---

## 0. Le but de l'étape

Répondre à trois questions sans ouvrir un seul journal :

1. **Le pipeline a-t-il tourné, et jusqu'où est-il allé ?** Il a pu publier, être bloqué par un contrôle, ou planter.
2. **Quels contrôles ont réussi, alerté ou échoué, et depuis quand ?** Un contrôle qui alerte un jour sur deux ne se voit pas dans un seul rapport.
3. **Les données sont-elles à jour, et les satellites envoient-ils encore ?** Le pipeline peut réussir avec des données qui vieillissent.

Contraintes du projet : des outils **gratuits et légers**, et **rien d'exposé** depuis un serveur personnel. Pas de Grafana, pas de Prometheus, pas de service de supervision payant.

---

## 1. Surveiller, ce n'est pas tester

L'étape 4 a mis en place des **contrôles** : ils regardent les données d'**une** exécution et décident si on peut publier. L'observabilité regarde **le pipeline dans le temps** :

| | Contrôles (étape 4) | Observabilité (étape 7) |
|---|---|---|
| Question | Ces données sont-elles bonnes ? | Le pipeline va-t-il bien ? |
| Portée | Une exécution | Toutes les exécutions |
| Action | Bloquer la publication | Garder une trace, montrer, prévenir |
| Exemple | « 3 détections hors des bornes physiques » | « Ce contrôle alerte depuis 5 jours », « L'ingestion prend deux fois plus de temps qu'avant » |

Les deux se complètent. Un contrôle bloquant fait son travail ; l'observabilité dit qu'il l'a fait, quand, et prévient quelqu'un.

---

## 2. Ce qu'on enregistre : les étapes et les contrôles

Deux nouvelles tables dans le schéma `meta`, écrites par le code Python :

**`meta.pipeline_etapes`** : une ligne par étape et par exécution. Les étapes lancées avant `feux-publish` par le workflow australien (occupation du sol, feux déclarés, Himawari, météo) y entrent par la variable `FEUX_ETAPES` : `nom=résultat`, séparés par des espaces.

| Colonne | Exemple |
|---|---|
| `run_id` | identifiant du run Dagster, ou `cli-20261211T0517Z-...` en ligne de commande |
| `etape` | `ingestion`, `departements`, `sites_industriels`, `build`, `fraicheur`, `publication` |
| `debut`, `fin` | horodatages UTC |
| `statut` | `en cours`, `succes`, `avertissement`, `bloque`, `echec` |
| `details` | JSON : lignes nouvelles, nombre de tests par statut, message d'erreur... |

Les deux statuts d'échec ne veulent pas dire la même chose :

- **`bloque`** : un contrôle a fait son travail. Les données étaient mauvaises, la publication a été arrêtée exprès. C'est le système qui fonctionne.
- **`echec`** : une erreur inattendue (réseau, bug, fichier illisible). C'est le système qui casse.

**`meta.resultats_dbt`** : une ligne par nœud dbt (modèle, test, test unitaire) et par exécution, copiée du fichier `run_results.json` que dbt écrit à chaque `dbt build`. On garde le statut, le nombre de lignes en cause, la durée et le message.

Pourquoi dans DuckDB, et pas dans les journaux ? Parce que la base est déjà sauvegardée chaque jour dans la release GitHub. L'historique survit donc aux machines jetables de GitHub Actions, et il s'interroge en SQL, comme le reste.

---

## 3. Enregistrer même quand tout casse

C'est le piège de l'observabilité : le code qui enregistre doit tourner **surtout** quand le reste plante. Le module `observabilite.py` fournit un gestionnaire de contexte :

```python
with observabilite.etape(db, run_id, "ingestion") as suivi:
    report = ingest.run(settings)
    suivi.details = {"lignes_nouvelles": report.rows_inserted}
    if report.status == "partial":
        suivi.statut = observabilite.AVERTISSEMENT
```

Ce qu'il fait :

1. **À l'entrée**, il écrit la ligne avec le statut `en cours`. Si la machine s'arrête net (délai dépassé, runner coupé), la ligne reste `en cours` : on sait où le pipeline s'est arrêté.
2. **À la sortie normale**, il écrit la fin et le statut choisi par le code (`succes` par défaut).
3. **Sur une exception**, il écrit `echec` avec le message d'erreur, puis **relance l'exception**. L'observabilité ne doit jamais masquer une erreur : Dagster doit toujours voir l'étape échouer.

Chaque écriture ouvre et ferme sa propre connexion. C'est voulu : DuckDB n'accepte qu'un écrivain à la fois, et dbt a besoin de la base pendant le `build`.

Le même code sert partout : dans les assets Dagster (le `run_id` est celui de Dagster) et dans `feux-publish` en ligne de commande (`run_id` en `cli-...`). Le manifeste de publication reprend le `run_id`, ce qui relie le site à l'exécution qui l'a produit.

---

## 4. Raconter : des modèles dbt sur l'historique

Les tables `meta` sont brutes. Trois modèles dbt, dans un nouveau schéma `observabilite`, en tirent ce qu'on veut savoir :

- **`obs_executions`** : une ligne par exécution. On y trouve la durée, les nouvelles détections, les contrôles réussis, en alerte et en échec, et l'âge des données. Son statut se déduit de ses étapes, dans cet ordre de gravité : `echec`, puis `bloquee`, puis `publiee`, sinon `incomplete`. Un test unitaire vérifie les quatre cas.
- **`obs_capteurs_jour`** : les détections reçues par jour et par capteur, **seulement sur les jours interrogés**. Un jour absent n'a pas été demandé : ce n'est pas un zéro. La colonne `est_capteur_actif` écarte les capteurs retirés de la configuration (VIIRS S-NPP à l'étape 2), qui ressembleraient sinon à une panne.
- **`obs_controles`** : l'historique de chaque contrôle. On y trouve le nombre d'exécutions, de réussites, d'alertes et d'échecs, le dernier statut et la date du dernier problème.

**L'âge des données** mérite une explication. Le pipeline peut réussir tous les jours avec des données qui vieillissent, par exemple si FIRMS ne publie plus. On mesure donc, à la fin de chaque ingestion, l'âge de la détection la plus récente connue. Il additionne le délai de la NASA (quelques heures en temps quasi réel) et l'heure de passage du pipeline. Quand l'ingestion échoue, cet âge continue de grandir : le test unitaire le vérifie (27,3 h dans son exemple).

Un nouveau contrôle **non bloquant**, `assert_publication_recente`, alerte si aucune publication n'a réussi depuis plus de 48 heures. La fraîcheur dbt surveille l'ingestion ; ce contrôle surveille ce que voit le public.

**Une subtilité.** Ces modèles sont construits **pendant** l'exécution qu'ils décrivent : à ce moment-là, l'exécution en cours n'a pas encore publié, et ses propres résultats de contrôles ne sont pas encore enregistrés. Deux solutions simples :

- le site reconnaît l'exécution courante grâce au `run_id` du manifeste, et l'affiche « publiée » (si la page existe, c'est qu'elle a publié) ;
- les contrôles de l'exécution courante sont lus dans le manifeste, qui les compte déjà depuis l'étape 4.

Les trois tables sont publiées avec les tables métier et téléchargeables en Parquet.

---

## 5. Montrer : la page « Santé du pipeline »

Une sixième page sur le site, pour le public comme pour moi :

- **des tuiles** : date de la dernière mise à jour, âge de la détection la plus récente, exécutions publiées sur 30 jours, contrôles réussis ;
- **le tableau des exécutions** : statut écrit en toutes lettres avec un symbole (✅ ⛔ ❌ ⏳), jamais la couleur seule, puis la durée, les nouvelles détections, les contrôles, et l'étape en cause s'il y en a une ;
- **un graphique par capteur** : une ligne par satellite, sur les 30 derniers jours. Un capteur qui tombe à zéro pendant que les autres continuent saute aux yeux ;
- **les contrôles à surveiller** : seulement ceux qui ont déjà alerté ou échoué. Sinon, une phrase dit qu'aucun n'a jamais alerté.

Limite assumée : le site n'est reconstruit qu'après une exécution **réussie**. Un échec n'apparaît donc sur la page qu'au lendemain, quand une exécution repasse. Pour le jour même, c'est le rôle de l'alerte.

---

## 6. Prévenir : le rapport et l'issue d'alerte

**Le rapport.** `uv run feux-rapport` lit la base et écrit un résumé Markdown de la dernière exécution : le verdict, un tableau des étapes (statut, durée, détails), le décompte des contrôles, la liste de ceux qui alertent ou échouent avec leur message, et l'âge des données. Dans GitHub Actions, il s'affiche directement sur la page du run (`$GITHUB_STEP_SUMMARY`). Ce rapport remplace le simple manifeste JSON affiché jusqu'ici, qui n'existait que si la publication avait réussi.

**L'alerte.** GitHub sait déjà envoyer un e-mail quand un workflow planifié échoue, mais seulement à la personne qui a modifié le planning en dernier, et sans détail. On ajoute une **issue d'alerte** :

1. Au premier échec, le workflow ouvre une issue « Pipeline quotidien en échec » avec l'étiquette `alerte-pipeline`. Elle contient le lien vers le run, le rapport complet, et une mention du propriétaire du dépôt : la mention garantit la notification.
2. Aux échecs suivants, il **commente la même issue** au lieu d'en ouvrir une nouvelle. Une panne de 5 jours donne une issue avec 5 rapports, pas 5 issues.
3. Dès qu'une exécution réussit, il **ferme l'issue** avec un commentaire « Rétabli ».

Tout passe par `gh`, la ligne de commande GitHub, avec le jeton fourni par Actions, et la seule permission ajoutée est `issues: write`. Aucun service tiers, aucun secret supplémentaire. L'historique des pannes reste consultable dans les issues fermées.

---

## 7. Ce que je n'ai pas fait, et pourquoi

| Idée | Pourquoi pas |
|---|---|
| Grafana, Prometheus, une base de séries temporelles | Un serveur à faire tourner et à exposer. Contraire aux règles du projet, et démesuré pour une exécution par jour. |
| Un service de supervision externe (Healthchecks, etc.) | Un compte et un secret de plus pour une seule information. L'issue d'alerte suffit. |
| Le démon Dagster et ses capteurs d'échec | Il faudrait qu'il tourne en permanence quelque part. En local, l'interface Dagster montre déjà l'historique des runs. |
| Des journaux structurés en JSON | Personne ne les lit : les questions de l'étape se répondent en SQL sur `meta`. |

---

## 8. Tester l'observabilité

- **`tests/test_observabilite.py`** :
  - une étape réussie passe de `en cours` à `succes` ;
  - une exception est enregistrée comme `echec`, **et relancée** ;
  - un blocage garde son statut ;
  - les résultats dbt ne sont pas dupliqués si on les réenregistre ;
  - le rapport contient le verdict, les étapes et les contrôles en cause.
- **`tests/test_publish.py`** : `feux-publish` enregistre ses trois étapes, et un contrôle en échec laisse une étape `bloque` sans étape de publication.
- **`tests/test_dbt_models.py`**, en CI avec l'extension spatiale :
  - le vrai job Dagster enregistre les six étapes sous son `run_id`, et le manifeste reprend ce `run_id` ;
  - quand un test échoue, l'étape `build` est `bloque` et les tests fautifs sont dans `meta.resultats_dbt`.
- **Test unitaire dbt** `test_statut_des_executions` : les quatre statuts possibles et l'âge des données.
- **`tests/test_tableau.py`** :
  - la page reconnaît l'exécution courante ;
  - elle ne liste que les contrôles qui ont posé problème ;
  - elle n'affiche pas un capteur retiré.

Le workflow lui-même (ouverture et fermeture de l'issue) ne se teste qu'en vrai. Pour le vérifier, il suffit de lancer le workflow à la main avec une clé FIRMS volontairement fausse : l'issue doit s'ouvrir. Il faut ensuite le relancer avec la bonne clé : elle doit se fermer.

---

## 9. Limites

- **Une exécution qui n'a jamais lieu ne prévient personne.** GitHub désactive les workflows planifiés d'un dépôt public après 60 jours sans activité sur le dépôt (il prévient par e-mail avant). Ni l'issue ni le contrôle de 48 heures ne peuvent le détecter, puisque rien ne tourne. Le site affiche toujours la date de sa dernière mise à jour.
- **La mise en ligne a sa propre issue** (depuis le 25 décembre 2026) : `site.yml` l'ouvre si l'assemblage ou le déploiement échoue. Chaque pays vérifie aussi l'âge des données de l'autre et alerte au-delà de 36 h. Reste un angle mort : si GitHub suspend toutes les tâches programmées (dépôt sans activité depuis 60 jours), rien ne prévient, sauf l'avertissement affiché sur le site.
- **L'historique grandit d'environ 100 lignes par jour** dans `meta.resultats_dbt`, soit environ 36 000 par an. C'est négligeable pour DuckDB : pas besoin de purge avant longtemps.
