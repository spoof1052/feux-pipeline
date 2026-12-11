# Exports de la BDIFF

Source : Base de données sur les incendies de forêts en France, http://bdiff.agriculture.gouv.fr (ministère de l'Agriculture et de la Souveraineté alimentaire, IGN).

Les fichiers `*.csv` de ce dossier sont des exports du site, reproduits sans aucune modification. Droits de reproduction réservés et strictement limités : usage non commercial uniquement, conformément aux mentions légales du site.

Exports actuels : 2006-2011, 2012-2017, 2018-2024 et 2025, soit 52 811 feux (limite du site : 30 000 lignes par export).

Pour ajouter une campagne : sur le site, « Recherche et consultation des incendies », choisir les dates, filtrer, exporter en CSV, puis déposer le fichier ici sous le nom `bdiff-<années>.csv` et lancer `uv run feux-bdiff`.
