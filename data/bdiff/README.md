# Exports de la BDIFF

Source : Base de données sur les incendies de forêts en France, [BDIFF, https://bdiff.agriculture.gouv.fr](https://bdiff.agriculture.gouv.fr) (ministère de l'Agriculture et de la Souveraineté alimentaire, IGN), [fiche data.gouv.fr](https://www.data.gouv.fr/datasets/base-de-donnees-sur-les-incendies-de-forets-en-france-bdiff).

Les fichiers `*.csv` de ce dossier sont des exports du site, faits le 11 décembre 2026 et reproduits sans aucune modification. La table croisée avec les détections satellite, publiée sur le site du projet, est en revanche une version transformée par l'auteur du projet.

Licence : data.gouv.fr annonce la Licence Ouverte 2.0, alors que les [mentions légales](https://bdiff.agriculture.gouv.fr/mentions-legales) de la BDIFF parlent de droits de reproduction réservés et strictement limités, pour un usage non commercial. Une confirmation est demandée à l'IGN.

Exports actuels : 2006-2011, 2012-2017, 2018-2024 et 2025, soit 52 811 feux (limite du site : 30 000 lignes par export).

À chaque export annuel, mettre à jour la date d'export dans `src/feux_pipeline/bdiff.py`.

Pour ajouter une campagne : sur le site, « Recherche et consultation des incendies », choisir les dates, filtrer, exporter en CSV, puis déposer le fichier ici sous le nom `bdiff-<années>.csv` et lancer `uv run feux-bdiff`.
