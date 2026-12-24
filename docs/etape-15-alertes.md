# Étape 15 : des alertes sans serveur

## Le besoin

Être prévenu d'un nouveau grand feu sans revenir sur le site, et sans serveur ni compte : le site reste statique, publié par GitHub Pages.

## Ce qui est publié chaque matin

- **`en-cours.html`** (menu « En cours ») : les grands feux vus le dernier jour publié ou la veille, puis les alertes des 30 derniers jours, chacune avec un lien vers la carte zoomée sur son département.
- **`alertes.xml`** : un flux RSS 2.0 des alertes des 30 derniers jours, à coller dans n'importe quel lecteur de flux (Feedly, Thunderbird, NetNewsWire…). Chaque page du site le déclare (`<link rel="alternate">`), donc les lecteurs le trouvent depuis l'adresse du site.

Les deux sont générés par `feux-site` (module `tableau/alertes.py`) à partir de `agg_episodes` et `fct_mailles_jours`, déjà publiés : aucune table ni étape nouvelle, et ils passent derrière la porte de qualité comme le reste du site.

## La règle d'alerte

Un épisode alerte :

- s'il est en **végétation naturelle** (classement de l'étape 14) et compte au moins **3 mailles-jours** ;
- ou s'il compte au moins **5 mailles-jours** (le seuil « grand feu » de l'étape 11) sans être agricole (écobuage, mixte, ou hors de la couche Corine comme l'outre-mer).

Un **feu agricole n'alerte jamais**.

Mesure sur la publication du 24 décembre 2026, années 2016-2025 :

| Seuil en végétation naturelle | Alertes par an | dont février-mars | dont juin-septembre |
|---:|---:|---:|---:|
| 2 mailles-jours | 177 | 72 | 68 |
| **3 mailles-jours (retenu)** | **110** | **55** | **33** |
| 4 mailles-jours | 88 | 48 | 21 |

À 2, le flux enverrait plus d'une alerte par jour en février-mars et une tous les deux jours en été. À 3, c'est un peu moins d'une par jour en février-mars, et une tous les quatre jours en été.

Sur les 110 alertes, 57 sont des écobuages, nommés comme tels dans le flux. Le 12 décembre, la même règle en donnait 189 : les écobuages comptaient alors comme de la végétation naturelle et alertaient dès 3 mailles-jours. Classés à part depuis le 16 décembre, ils n'alertent plus qu'à partir de 5.

## La date d'une alerte

Un feu qui grandit sur trois jours n'alerte qu'au troisième. `date_alerte` est le premier jour où le cumul des mailles-jours de l'épisode atteint son seuil, calculé sur `fct_mailles_jours`. C'est la date de publication (`pubDate`) dans le flux. L'identifiant (`guid`) est celui de l'épisode : un lecteur ne signale pas deux fois le même feu quand il grandit.

## Limites

- **Pas un outil d'urgence** : les satellites passent quelques fois par jour et le site est publié vers 6 h (heure de Paris). La page le dit, avec le 18 et le 112.
- **L'écobuage domine en hiver** : la moitié des alertes tombent en février-mars, surtout dans les Pyrénées. Brûlages souvent autorisés, rarement déclarés comme incendies (étape 14).
- **Identifiant instable dans un cas rare** : si deux épisodes fusionnent, celui qui commence le plus tard prend l'identifiant de l'autre, et son alerte disparaît du flux.
- **Adresse du site** : déduite de `GITHUB_REPOSITORY` sur GitHub Actions (ou de `SITE_URL`). En local, sans l'une ni l'autre, les liens du flux restent relatifs.
