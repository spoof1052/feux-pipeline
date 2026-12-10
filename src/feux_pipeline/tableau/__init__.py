"""Tableau de bord statique (étape 6).

Le site est généré en Python à partir de la **publication** (Parquet + manifeste), jamais
de la base de travail : ce qui est affiché a donc toujours passé la porte de qualité.

Organisation, pensée pour ajouter des analyses plus tard :
- `donnees` : ouvre la publication et l'expose en SQL (DuckDB, en mémoire) ;
- `carto` : simplifie les contours des départements pour la carte ;
- `graphiques` : construit les figures Plotly ;
- `pages` : une fonction par page, qui interroge les données et prépare le contexte ;
- `build` : assemble le site (gabarits Jinja2, fichiers statiques, données téléchargeables).

Ajouter une analyse = écrire une fonction de page et l'ajouter à `pages.PAGES`.
"""
