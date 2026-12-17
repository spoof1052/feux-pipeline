"""Figures Plotly du tableau de bord, en thème clair et sobre.

Direction artistique : fond clair, couleurs franches sans lueur, grands libellés sur les
plus gros groupes (à la manière des cartes de communautés), transposée à des données
géographiques : les « communautés » sont des épisodes de feu, groupes de
mailles en feu voisines dans l'espace et dans le temps (calculés par dbt).

Règles suivies (lisibilité et accessibilité) :
- une seule série par graphique statistique (couleur unique, braise, sans légende), sauf
  quand deux instruments sont comparés : deux couleurs et une légende ;
- intensité : une seule rampe, du crème (rien) au brun-rouge (beaucoup) : sur fond
  clair, « plus » se lit « plus foncé » ;
- carte des feux : 4 couleurs d'épisodes au plus, vérifiées pour les daltoniens
  (outil validate_palette, tous les couples, surface #ffffff), toujours accompagnées d'un
  libellé écrit sur la carte et d'un tableau, jamais la couleur seule ;
- axes et grille discrets, info-bulle sur chaque marque, un seul axe vertical.

Le JavaScript de Plotly n'est pas inclus dans chaque figure : il est copié une fois dans
le site (aucune requête vers un service tiers, rien n'est chargé depuis un CDN).
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import plotly.graph_objects as go

# Thème clair. Les mêmes valeurs sont reprises dans statique/style.css.
SURFACE = "#ffffff"  # fond des graphiques (cartes blanches)
TEXTE = "#1c1917"
TEXTE_SECONDAIRE = "#57534e"
GRILLE = "#e7e5e4"
ORANGE = "#ea580c"  # couleur des séries uniques
# Rampe d'intensité : du crème (0) au brun-rouge (maximum).
RAMPE = [
    [0.0, "#f5f0ea"],
    [0.2, "#fed7aa"],
    [0.45, "#fb923c"],
    [0.7, "#c2410c"],
    [1.0, "#7c2d12"],
]
# Ensembles de feux : 4 teintes au plus (au-delà, deux ensembles deviennent indiscernables
# pour un daltonien). Le plus grand prend la première ; des ensembles voisins sur la carte
# prennent des teintes différentes (exploration.regrouper).
COULEURS_EPISODES = ("#1d4ed8", "#be185d", "#0f766e", "#713f12")
# Les autres feux : orange clair, la couleur du feu, en retrait des épisodes nommés (qui
# n'utilisent pas d'orange pour rester distincts).
AUTRES_EPISODES = "#fb923c"
ANCIENS = "#78716c"  # recherche par commune : feux de plus de douze mois, gris moyen
ECARTEE = "#c8c3be"  # détections écartées : gris pâle, en retrait
POLICE = "'Geist Variable', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
# Plotly télécharge par défaut un fond de carte mondial sur son CDN, même invisible. On lui
# indique un fichier local, vide, copié dans le site : aucune requête vers l'extérieur.
FOND_CARTE_VIDE = {"type": "Topology", "objects": {}, "arcs": []}
CONFIG = {
    "displaylogo": False,
    "responsive": True,
    "locale": "fr",
    "topojsonURL": "./",
    # Outils de sélection inutiles ici ; la barre entière est masquée sur mobile (style.css).
    "modeBarButtonsToRemove": ["select2d", "lasso2d", "autoScale2d"],
}


def _mise_en_page(fig: go.Figure, hauteur: int) -> go.Figure:
    fig.update_layout(
        height=hauteur,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": POLICE, "color": TEXTE, "size": 13},
        hoverlabel={"bgcolor": SURFACE, "bordercolor": GRILLE, "font": {"color": TEXTE}},
        showlegend=False,
        separators=", ",  # décimale avec virgule, milliers avec espace
    )
    fig.update_xaxes(gridcolor=GRILLE, linecolor=GRILLE, tickfont={"color": TEXTE_SECONDAIRE})
    fig.update_yaxes(gridcolor=GRILLE, linecolor=GRILLE, tickfont={"color": TEXTE_SECONDAIRE})
    return fig


def html(fig: go.Figure, ident: str) -> str:
    """Fragment HTML d'une figure (sans le JavaScript de Plotly)."""
    return fig.to_html(full_html=False, include_plotlyjs=False, config=CONFIG, div_id=ident)


# Classes de la carte des départements : du crème (peu) au brun-rouge (beaucoup).
COULEURS_CLASSES = ("#fdeedc", "#fdba74", "#f97316", "#c2410c", "#7c2d12")


def _arrondi_lisible(v: float) -> int:
    """Arrondit une borne de classe à 2 chiffres significatifs (1 234 -> 1 200)."""
    if v < 100:
        return round(v)
    puissance = 10 ** (len(str(int(v))) - 2)
    return int(round(v / puissance) * puissance)


def bornes_classes(valeurs: list[float], nb: int = len(COULEURS_CLASSES)) -> list[int]:
    """Bornes des classes par quantiles (autant de départements dans chaque classe).

    Une échelle linéaire laisserait un département très au-dessus des autres (les
    Pyrénées-Atlantiques et leurs écobuages) écraser toute la carte dans la même teinte.
    """
    triees = sorted(v for v in valeurs if v > 0)
    if not triees:
        return []
    bornes: list[int] = []
    for k in range(1, nb):
        b = _arrondi_lisible(triees[min(len(triees) - 1, k * len(triees) // nb)])
        if b > 0 and (not bornes or b > bornes[-1]):
            bornes.append(b)
    return bornes


def _fmt(v: float) -> str:
    return f"{int(v):,}".replace(",", "\u202f")


def carte_departements(
    geojson: dict[str, Any], valeurs: dict[str, float], libelle: str
) -> go.Figure:
    """Carte choroplèthe en classes de quantiles : une valeur par département (0 si aucun)."""
    codes = [f["id"] for f in geojson["features"]]
    noms = [f["properties"]["nom"] for f in geojson["features"]]
    brutes = [valeurs.get(c, 0) for c in codes]
    bornes = bornes_classes(brutes)
    nb = len(bornes) + 1
    couleurs = COULEURS_CLASSES[len(COULEURS_CLASSES) - nb :]
    classe = [sum(1 for b in bornes if v >= b) for v in brutes]
    # Échelle en paliers : chaque classe occupe une bande de couleur unie.
    echelle = []
    for k, couleur in enumerate(couleurs):
        echelle += [[k / nb, couleur], [(k + 1) / nb, couleur]]
    limites = [0, *bornes, max([*brutes, 1]) + 1]
    textes = [
        f"moins de {_fmt(limites[1])}"
        if k == 0 and nb > 1
        else f"{_fmt(limites[k])} et plus"
        if k == nb - 1
        else f"{_fmt(limites[k])} à {_fmt(limites[k + 1] - 1)}"
        for k in range(nb)
    ]
    fig = go.Figure(
        go.Choropleth(
            geojson=geojson,
            locations=codes,
            z=classe,
            featureidkey="id",
            colorscale=echelle,
            zmin=-0.5,
            zmax=nb - 0.5,
            marker={"line": {"color": GRILLE, "width": 0.6}},
            customdata=list(zip(noms, brutes, strict=True)),
            hovertemplate="<b>%{customdata[0]}</b> (%{location})<br>"
            + libelle
            + " : %{customdata[1]:,}<extra></extra>",
            colorbar={
                "title": {"text": libelle, "side": "right"},
                "thickness": 14,
                "tickvals": list(range(nb)),
                "ticktext": textes,
            },
        )
    )
    fig.update_geos(
        fitbounds="locations", visible=False, projection_type="mercator", bgcolor=SURFACE
    )
    return _mise_en_page(fig, 560)


def carte_niveaux(
    geojson: dict[str, Any],
    niveaux: dict[str, int],
    libelles: list[str],
    infobulles: dict[str, str],
) -> go.Figure:
    """Carte en classes ordonnées (0 = la plus basse) ; gris si le département n'a pas de valeur."""
    codes = [f["id"] for f in geojson["features"]]
    noms = {f["id"]: f["properties"]["nom"] for f in geojson["features"]}
    nb = len(libelles)
    couleurs = (
        COULEURS_CLASSES[:1] + COULEURS_CLASSES[-(nb - 1) :] if nb > 1 else COULEURS_CLASSES[:1]
    )
    echelle = []
    for k, couleur in enumerate(couleurs):
        echelle += [[k / nb, couleur], [(k + 1) / nb, couleur]]
    avec = [c for c in codes if c in niveaux]
    sans = [c for c in codes if c not in niveaux]
    traces = [
        go.Choropleth(
            geojson=geojson,
            locations=avec,
            z=[niveaux[c] for c in avec],
            featureidkey="id",
            colorscale=echelle,
            zmin=-0.5,
            zmax=nb - 0.5,
            marker={"line": {"color": GRILLE, "width": 0.6}},
            text=[f"<b>{noms[c]}</b> ({c})<br>{infobulles.get(c, '')}" for c in avec],
            hovertemplate="%{text}<extra></extra>",
            colorbar={
                "title": {"text": "Risque", "side": "right"},
                "thickness": 14,
                "tickvals": list(range(nb)),
                "ticktext": libelles,
            },
        )
    ]
    if sans:
        traces.append(
            go.Choropleth(
                geojson=geojson,
                locations=sans,
                z=[0] * len(sans),
                featureidkey="id",
                colorscale=[[0, GRILLE], [1, GRILLE]],
                showscale=False,
                marker={"line": {"color": SURFACE, "width": 0.6}},
                text=[f"<b>{noms[c]}</b> ({c})<br>pas de score" for c in sans],
                hovertemplate="%{text}<extra></extra>",
            )
        )
    fig = go.Figure(traces)
    fig.update_geos(
        fitbounds="locations", visible=False, projection_type="mercator", bgcolor=SURFACE
    )
    return _mise_en_page(fig, 560)


def barres_horizontales(
    noms: list[str], valeurs: list[float], libelle: str, format_valeur: str = ",.0f"
) -> go.Figure:
    """Barres horizontales triées, la plus grande en haut, valeur écrite au bout."""
    fig = go.Figure(
        go.Bar(
            x=valeurs,
            y=noms,
            orientation="h",
            marker={"color": ORANGE, "line": {"color": SURFACE, "width": 2}},
            texttemplate="%{x:" + format_valeur + "}",  # respecte les séparateurs
            textposition="outside",
            cliponaxis=False,
            hovertemplate="<b>%{y}</b><br>" + libelle + " : %{x:" + format_valeur + "}"
            "<extra></extra>",
        )
    )
    fig.update_yaxes(autorange="reversed", showgrid=False)
    # marge à droite pour que la valeur écrite au bout de la plus grande barre reste visible
    fig.update_xaxes(range=[0, max([*valeurs, 1]) * 1.18])
    fig.update_xaxes(title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}})
    return _mise_en_page(fig, max(220, 28 * len(noms) + 60))


def serie_quotidienne(jours: list[date], valeurs: list[float], libelle: str) -> go.Figure:
    """Une barre par jour. Les jours sans feu sont présents (valeur 0), pas absents."""
    fig = go.Figure(
        go.Bar(
            x=jours,
            y=valeurs,
            marker={"color": ORANGE, "line": {"color": SURFACE, "width": 1}},
            hovertemplate="%{x|%d/%m/%Y}<br>" + libelle + " : %{y:,}<extra></extra>",
        )
    )
    fig.update_xaxes(tickformat="%d/%m", showgrid=False)
    fig.update_yaxes(
        title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}}, rangemode="tozero"
    )
    return _mise_en_page(fig, 300)


# Deux instruments, deux séries (page saison, série longue de l'accueil). Couleurs reprises
# de la palette des épisodes (validées pour les daltoniens sur ce fond), toujours avec une
# légende : jamais la couleur seule.
COULEURS_INSTRUMENTS = {"VIIRS": ORANGE, "MODIS": "#0e7c8a"}


def _legende_en_haut(fig: go.Figure) -> None:
    fig.update_layout(
        showlegend=True,
        legend={
            "orientation": "h",
            "x": 0,
            "y": 1.02,
            "yanchor": "bottom",
            "font": {"color": TEXTE},
            "bgcolor": "rgba(0,0,0,0)",
        },
        margin={"t": 36},
    )


MOIS_AXE = (
    *("janv.", "févr.", "mars", "avr.", "mai", "juin"),
    *("juil.", "août", "sept.", "oct.", "nov.", "déc."),
)


def graduations_jours(bas: int, haut: int) -> tuple[list[int], list[str]]:
    """Graduations d'un axe en jour de l'année, en dates lisibles (« 1er juil. »)."""
    positions, textes = [], []
    # Le 15 seulement sur une plage courte : sinon les libellés s'entassent.
    jours_du_mois = (1, 15) if haut - bas <= 75 else (1,)
    for mois in range(1, 13):
        for jour in jours_du_mois:
            j = date(2001, mois, jour).timetuple().tm_yday  # année non bissextile
            if bas <= j <= haut:
                positions.append(j)
                textes.append(f"{'1er' if jour == 1 else jour} {MOIS_AXE[mois - 1]}")
    return positions, textes


def droite_tendance(annees: list[int], jours: list[int]) -> tuple[list[int], list[float]]:
    """Extrémités de la droite des moindres carrés (pour la tracer)."""
    n = len(annees)
    mx, my = sum(annees) / n, sum(jours) / n
    sxx = sum((x - mx) ** 2 for x in annees)
    pente = sum((x - mx) * (y - my) for x, y in zip(annees, jours, strict=True)) / sxx
    x = [min(annees), max(annees)]
    return x, [my + pente * (xi - mx) for xi in x]


def debut_saison(
    series: dict[str, tuple[list[int], list[int]]],
    region: str,
    plage: tuple[int, int] | None = None,
    annees: tuple[int, int] | None = None,
    min_tendance: int = 10,
) -> go.Figure:
    """Jour où la saison démarre, par année et par instrument : « plus tôt ? ».

    `plage` (jours de l'année) et `annees` sont les mêmes pour toutes les régions : les
    petits graphiques se comparent alors d'un coup d'œil. La droite de tendance n'est
    tracée qu'à partir de `min_tendance` saisons, comme la pente du tableau.
    """
    fig = go.Figure()
    for instrument, (les_annees, jours) in series.items():
        couleur = COULEURS_INSTRUMENTS.get(instrument, ORANGE)
        fig.add_trace(
            go.Scatter(
                x=les_annees,
                y=jours,
                name=instrument,
                mode="lines+markers",
                line={"color": couleur, "width": 1},
                opacity=0.85,
                marker={"size": 8, "color": couleur, "line": {"color": SURFACE, "width": 2}},
                customdata=[
                    f"{d.day if d.day > 1 else '1er'} {MOIS_AXE[d.month - 1]}"
                    for d in (date(2001, 1, 1) + timedelta(days=j - 1) for j in jours)
                ],
                hovertemplate="%{x}<br>Début de saison : %{customdata}<extra>"
                + f"{region}, {instrument}</extra>",
            )
        )
        if len(les_annees) >= min_tendance:
            x, y = droite_tendance(les_annees, jours)
            fig.add_trace(
                go.Scatter(
                    x=x,
                    y=y,
                    mode="lines",
                    line={"color": couleur, "width": 3, "dash": "dash"},
                    name=f"Tendance {instrument}",
                    showlegend=False,
                    hoverinfo="skip",
                )
            )
    tous = [j for _, jours in series.values() for j in jours]
    bas, haut = plage or (min(tous), max(tous))
    bas, haut = bas - 4, haut + 4
    positions, textes = graduations_jours(bas, haut)
    # Les dates les plus tardives en haut : « plus tôt » se lit comme une pente descendante.
    fig.update_yaxes(range=[bas, haut], tickvals=positions, ticktext=textes)
    fig.update_xaxes(showgrid=False, dtick=5)
    if annees:
        fig.update_xaxes(range=[annees[0] - 0.5, annees[1] + 0.5])
    _mise_en_page(fig, 260)
    if len(series) > 1:
        _legende_en_haut(fig)
    return fig


def points_pentes(pentes: list[dict[str, Any]]) -> go.Figure:
    """Pente du début de saison par région : un point par instrument, sur la même ligne.

    Les deux points proches : les instruments disent la même chose. À gauche du zéro, la
    saison commence plus tôt.
    """
    regions = sorted(
        {p["region"] for p in pentes},
        key=lambda r: min(p["pente"] for p in pentes if p["region"] == r),
    )
    fig = go.Figure()
    fig.add_vline(x=0, line={"color": TEXTE_SECONDAIRE, "width": 1})
    for instrument in ("MODIS", "VIIRS"):
        points = [p for p in pentes if p["instrument"] == instrument]
        if not points:
            continue
        couleur = COULEURS_INSTRUMENTS[instrument]
        fig.add_trace(
            go.Scatter(
                x=[p["pente"] for p in points],
                y=[p["region"] for p in points],
                name=instrument,
                mode="markers",
                marker={"size": 11, "color": couleur, "line": {"color": SURFACE, "width": 2}},
                customdata=[
                    f"{p['nb_saisons']} saisons, {p['premiere']}-{p['derniere']}" for p in points
                ],
                hovertemplate="<b>%{y}</b><br>%{x:+.1f} jours par décennie<br>%{customdata}"
                "<extra>" + instrument + "</extra>",
            )
        )
    fig.update_yaxes(categoryorder="array", categoryarray=regions, showgrid=True)
    fig.update_xaxes(
        title={
            "text": "Jours par décennie (négatif : plus tôt)",
            "font": {"color": TEXTE_SECONDAIRE},
        },
        zeroline=False,
    )
    _mise_en_page(fig, max(260, 30 * len(regions) + 90))
    _legende_en_haut(fig)
    return fig


def taux_par_annee(
    annees: list[int], taux: list[float | None], effectifs: list[int], libelle: str
) -> go.Figure:
    """Taux annuel, un point par année ; la taille du point suit le nombre de feux.

    Un taux calculé sur peu de feux saute d'une année à l'autre : le petit point le dit.
    """
    plus_grand = max([*effectifs, 1])
    fig = go.Figure(
        go.Scatter(
            x=annees,
            y=taux,
            mode="lines+markers",
            line={"color": ORANGE, "width": 1},
            marker={
                "size": [8 + 14 * math.sqrt(n / plus_grand) for n in effectifs],
                "color": ORANGE,
                "line": {"color": SURFACE, "width": 2},
            },
            customdata=effectifs,
            hovertemplate="%{x}<br>" + libelle + " : %{y:.1f} %<br>sur %{customdata:,} feux"
            "<extra></extra>",
        )
    )
    fig.update_xaxes(showgrid=False, dtick=2)
    fig.update_yaxes(
        title={"text": libelle + " (%)", "font": {"color": TEXTE_SECONDAIRE}},
        range=[0, 100],
    )
    return _mise_en_page(fig, 300)


def series_annuelles(
    annees: list[int], series: dict[str, list[float | None]], libelle: str
) -> go.Figure:
    """Une ligne par instrument, un point par année : pour les longues périodes.

    Un point par mois sur 26 ans fait 300 pics illisibles ; l'année lisse les saisons et
    laisse voir les années exceptionnelles. La dernière année, incomplète, est signalée.
    """
    fig = go.Figure()
    for instrument, valeurs in series.items():
        couleur = COULEURS_INSTRUMENTS.get(instrument, ORANGE)
        fig.add_trace(
            go.Scatter(
                x=annees,
                y=valeurs,
                name=instrument,
                mode="lines+markers",
                line={"color": couleur, "width": 2},
                marker={"size": 8, "color": couleur, "line": {"color": SURFACE, "width": 2}},
                hovertemplate="%{x}<br>" + libelle + " : %{y:,}<extra>" + instrument + "</extra>",
            )
        )
    fig.update_xaxes(showgrid=False, dtick=2)
    fig.update_yaxes(
        title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}}, rangemode="tozero"
    )
    _mise_en_page(fig, 320)
    if len(series) > 1:
        _legende_en_haut(fig)
    return fig


def carte_chaleur(
    colonnes: list[str],
    lignes: list[str],
    z: list[list[float | None]],
    libelle: str,
    z_tous: list[list[float | None]] | None = None,
) -> go.Figure:
    """Carte de chaleur (une teinte) : lignes = régions, colonnes = mois.

    Une valeur None (mois non collecté) laisse la case vide : ce n'est pas un zéro.
    Avec `z_tous`, une seconde trace, masquée, porte tous les feux : la page bascule de l'une
    à l'autre (case « Écobuages et brûlages agricoles »), chacune avec sa propre échelle.
    """

    def trace(valeurs: list[list[float | None]], visible: bool) -> go.Heatmap:
        return go.Heatmap(
            x=colonnes,
            y=lignes,
            z=valeurs,
            visible=visible,
            colorscale=RAMPE,
            zmin=0,
            xgap=2,
            ygap=2,
            hovertemplate="<b>%{y}</b><br>%{x}<br>" + libelle + " : %{z:,}<extra></extra>",
            colorbar={"title": {"text": libelle, "side": "right"}, "thickness": 12},
        )

    fig = go.Figure(trace(z, True))
    if z_tous is not None:
        fig.add_trace(trace(z_tous, False))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showgrid=False, side="top")
    return _mise_en_page(fig, max(260, 26 * len(lignes) + 80))


# --- Carte des points de feu -------------------------------------------------------------
# Fonds de carte, sans la Géoplateforme de l'IGN :
# - le plan : tuiles vectorielles OpenStreetMap servies par OpenFreeMap (gratuit, sans clé ni
#   cookie), dessinées avec le style du site ci-dessous ;
# - l'image satellite : Sentinel-2 cloudless d'EOX (mosaïque sans nuages, pixel de 10 m),
#   assez fine pour voir une zone brûlée.
# Ce sont les seules ressources externes du site : le navigateur du visiteur télécharge les
# tuiles chez ces deux hôtes quand il ouvre une carte.
HOTE_PLAN = "https://tiles.openfreemap.org"
HOTE_SATELLITE = "https://tiles.maps.eox.at"
ATTRIBUTION_PLAN = "© contributeurs OpenStreetMap, OpenFreeMap"
ATTRIBUTION_SATELLITE = "Sentinel-2 cloudless 2024 par EOX (données Copernicus Sentinel modifiées)"
# Plan sombre, gris anthracite : les feux (jaune, orange, rouge) y ressortent comme des
# braises. La mer plus foncée que la terre, la forêt teintée de vert (c'est elle qui brûle),
# routes et limites à peine marquées. Rien n'est vif : les feux restent la seule couleur.
MER = "#1f2125"
TERRE = "#2e3035"
FORET = "#2f3833"
VILLE = "#36383e"
ROUTE = "#3d4046"
GRANDE_ROUTE = "#565a62"
LIMITE = "#474a51"
CONTOURS = "#5b5f67"  # contours des départements, tracés depuis nos données
FRONTIERE = "#8b8f97"
TEXTE_CARTE = "#e7e5e4"
TEXTE_CARTE_SECONDAIRE = "#a8a29e"
# Légende, menu et infobulles posés sur la carte : panneaux sombres assortis au plan.
PANNEAU_CARTE = {
    "bgcolor": "rgba(31,33,37,0.88)",
    "bordercolor": LIMITE,
    "font": {"color": TEXTE_CARTE},
}
# Les noms des lieux : en français quand OpenStreetMap le donne, sinon le nom local.
NOM = ["coalesce", ["get", "name:fr"], ["get", "name"]]


def _selon_zoom(*paliers: float) -> list[Any]:
    """Valeur qui grandit avec le zoom : paliers (zoom, valeur) alternés."""
    return ["interpolate", ["exponential", 1.5], ["zoom"], *paliers]


def _route(ident: str, classes: list[str], couleur: str, largeur: Any, minzoom: float) -> dict:
    return {
        "id": ident,
        "type": "line",
        "source": "osm",
        "source-layer": "transportation",
        "minzoom": minzoom,
        "filter": ["match", ["get", "class"], classes, True, False],
        "layout": {"line-cap": "round", "line-join": "round"},
        "paint": {"line-color": couleur, "line-width": largeur},
    }


def _noms(ident: str, classes: list[str], taille: Any, couleur: str, minzoom: float) -> dict:
    return {
        "id": ident,
        "type": "symbol",
        "source": "osm",
        "source-layer": "place",
        "minzoom": minzoom,
        "filter": ["match", ["get", "class"], classes, True, False],
        "layout": {
            "text-field": NOM,
            "text-font": ["Noto Sans Regular"],
            "text-size": taille,
            "text-max-width": 8,
        },
        "paint": {"text-color": couleur, "text-halo-color": MER, "text-halo-width": 1.4},
    }


STYLE_PLAN: dict[str, Any] = {
    "version": 8,
    "glyphs": HOTE_PLAN + "/fonts/{fontstack}/{range}.pbf",
    "sources": {
        "osm": {"type": "vector", "url": HOTE_PLAN + "/planet", "attribution": ATTRIBUTION_PLAN}
    },
    "layers": [
        {"id": "terre", "type": "background", "paint": {"background-color": TERRE}},
        {
            "id": "foret",
            "type": "fill",
            "source": "osm",
            "source-layer": "landcover",
            "filter": ["==", ["get", "class"], "wood"],
            "paint": {"fill-color": FORET},
        },
        {
            "id": "ville",
            "type": "fill",
            "source": "osm",
            "source-layer": "landuse",
            "filter": ["match", ["get", "class"], ["residential", "industrial"], True, False],
            "paint": {"fill-color": VILLE},
        },
        {
            "id": "cours-d-eau",
            "type": "line",
            "source": "osm",
            "source-layer": "waterway",
            "minzoom": 8,
            "paint": {"line-color": MER, "line-width": _selon_zoom(8, 0.5, 14, 2)},
        },
        {
            "id": "eau",
            "type": "fill",
            "source": "osm",
            "source-layer": "water",
            "paint": {"fill-color": MER},
        },
        {
            "id": "batiments",
            "type": "fill",
            "source": "osm",
            "source-layer": "building",
            "minzoom": 14,
            "paint": {"fill-color": ROUTE},
        },
        _route(
            "petites-routes", ["minor", "service", "track"], ROUTE, _selon_zoom(12, 0.5, 16, 4), 12
        ),
        _route("routes", ["secondary", "tertiary"], ROUTE, _selon_zoom(8, 0.5, 16, 6), 8),
        _route(
            "grandes-routes",
            ["motorway", "trunk", "primary"],
            GRANDE_ROUTE,
            _selon_zoom(5, 0.4, 16, 8),
            5,
        ),
        {
            "id": "limites",
            "type": "line",
            "source": "osm",
            "source-layer": "boundary",
            "minzoom": 6,
            "filter": [
                "all",
                ["in", ["get", "admin_level"], ["literal", [4, 6]]],
                ["==", ["get", "maritime"], 0],
            ],
            "paint": {"line-color": LIMITE, "line-width": 0.8, "line-dasharray": [3, 2]},
        },
        {
            "id": "frontieres",
            "type": "line",
            "source": "osm",
            "source-layer": "boundary",
            "filter": ["all", ["==", ["get", "admin_level"], 2], ["==", ["get", "maritime"], 0]],
            "paint": {"line-color": FRONTIERE, "line-width": _selon_zoom(3, 0.6, 10, 1.6)},
        },
        _noms("villages", ["village", "hamlet"], 11, TEXTE_CARTE_SECONDAIRE, 10),
        _noms("bourgs", ["town"], _selon_zoom(8, 11, 14, 15), TEXTE_CARTE_SECONDAIRE, 8),
        _noms("villes", ["city"], _selon_zoom(5, 11, 12, 18), TEXTE_CARTE, 5),
    ],
}
STYLE_SATELLITE: dict[str, Any] = {
    "version": 8,
    # Même adresse de polices que le plan, même inutilisée : MapLibre refuse de passer
    # d'un style qui en a à un style qui n'en a pas.
    "glyphs": STYLE_PLAN["glyphs"],
    "sources": {
        "satellite": {
            "type": "raster",
            "tiles": [
                HOTE_SATELLITE + "/wmts/1.0.0/s2cloudless-2024_3857/default/g/{z}/{y}/{x}.jpg"
            ],
            "tileSize": 256,
            "maxzoom": 15,  # pixel de 10 m : au-delà, l'image serait seulement agrandie
            "attribution": ATTRIBUTION_SATELLITE,
        }
    },
    "layers": [
        {"id": "fond", "type": "background", "paint": {"background-color": MER}},
        {"id": "satellite", "type": "raster", "source": "satellite"},
    ],
}


def empreinte(lat: float, lon: float, scan_km: float, trace_km: float) -> list[list[float]]:
    """Rectangle du pixel au sol, centré sur la détection.

    Approximation : balayage d'est en ouest, trace du nord au sud (les satellites VIIRS et
    MODIS ont une orbite quasi polaire ; l'inclinaison réelle de quelques degrés est ignorée).
    """
    demi_lat = trace_km / 2 / 111.32
    demi_lon = scan_km / 2 / (111.32 * math.cos(math.radians(lat)))
    return [
        [lon - demi_lon, lat - demi_lat],
        [lon + demi_lon, lat - demi_lat],
        [lon + demi_lon, lat + demi_lat],
        [lon - demi_lon, lat + demi_lat],
        [lon - demi_lon, lat - demi_lat],
    ]


def _pixels(groupe: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        empreinte(
                            p["latitude"],
                            p["longitude"],
                            p["taille_pixel_scan_km"] or 0.375,
                            p["taille_pixel_trace_km"] or 0.375,
                        )
                    ],
                },
            }
            for p in groupe
        ],
    }


def _points_episode(groupe: list[dict[str, Any]], couleur: str, nom: str) -> go.Scattermap:
    """Points d'un épisode nommé : un point net par détection, sans halo."""
    return go.Scattermap(
        lat=[p["latitude"] for p in groupe],
        lon=[p["longitude"] for p in groupe],
        mode="markers",
        name=nom,
        legendgroup=nom,
        marker={"size": 7, "color": couleur},
        text=[p["infobulle"] for p in groupe],
        hovertemplate="%{text}<extra></extra>",
    )


def carte_points(
    points: list[dict[str, Any]],
    episodes: list[dict[str, Any]] | None = None,
    contours: dict[str, Any] | None = None,
) -> go.Figure:
    """Chaque détection : son pixel au sol (rectangle) et un point au centre.

    `points` : dictionnaires avec latitude, longitude, taille_pixel_scan_km,
    taille_pixel_trace_km, est_feu_probable, `ensemble` (None si écartée ou hors des
    ensembles nommés) et `infobulle` (texte HTML).
    `episodes` : les ensembles de feux nommés (g, nom_court, couleur), le plus grand en
    premier ; chacun a son entrée de légende.
    `contours` : contours des départements (GeoJSON), tracés en trait très fin : la forme
    de la France reste lisible même si les tuiles du fond ne se chargent pas.

    Les noms des grands épisodes ne sont pas des traces Plotly : ils sont posés en HTML par
    carte.html.j2, avec la police et les couleurs du site.
    """
    episodes = episodes or []
    groupes: list[tuple[str, str, list[dict[str, Any]], bool]] = [
        ("Écartées", ECARTEE, [p for p in points if not p["est_feu_probable"]], False)
    ]
    for e in episodes:
        groupe = [p for p in points if p["est_feu_probable"] and p["ensemble"] == e["g"]]
        groupes.append((e["nom_court"], e["couleur"], groupe, True))
    nommes = {e["g"] for e in episodes}
    groupes.insert(
        1,
        (
            "Autres feux probables",
            AUTRES_EPISODES,
            [p for p in points if p["est_feu_probable"] and p["ensemble"] not in nommes],
            True,
        ),
    )

    couches: list[dict[str, Any]] = []
    if contours:
        couches.append(
            {
                "sourcetype": "geojson",
                "source": contours,
                "type": "line",
                "color": CONTOURS,
                "line": {"width": 0.6},
                "maxzoom": 9,  # contours simplifiés : trop grossiers de près
            }
        )
    traces: list[go.Scattermap] = []
    for nom, couleur, groupe, nomme in groupes:
        if not groupe:
            continue
        pixels = _pixels(groupe)
        couches += [
            {
                "sourcetype": "geojson",
                "source": pixels,
                "type": "fill",
                "color": couleur,
                "opacity": 0.22 if nomme else 0.12,
                "minzoom": 9,  # inutile de dessiner des pixels de 375 m vus de loin
            },
            {
                "sourcetype": "geojson",
                "source": pixels,
                "type": "line",
                "color": couleur,
                "line": {"width": 1.2},
                "minzoom": 9,
            },
        ]
        if nomme:
            traces.append(_points_episode(groupe, couleur, nom))
        else:
            traces.append(
                go.Scattermap(
                    lat=[p["latitude"] for p in groupe],
                    lon=[p["longitude"] for p in groupe],
                    mode="markers",
                    name=nom,
                    marker={"size": 5, "color": couleur},
                    text=[p["infobulle"] for p in groupe],
                    hovertemplate="%{text}<extra></extra>",
                )
            )
    fig = go.Figure(traces)
    fig.update_layout(
        map={
            "style": STYLE_PLAN,
            "center": {"lat": 46.6, "lon": 2.4},
            "zoom": 4.6,
            "layers": couches,
        },
        updatemenus=[
            {
                # Liste déroulante : son en-tête affiche le fond choisi.
                "type": "dropdown",
                "direction": "down",
                "showactive": True,
                "x": 0.01,
                "y": 0.99,
                "xanchor": "left",
                "yanchor": "top",
                **PANNEAU_CARTE,
                "buttons": [
                    {
                        "label": "Plan",
                        "method": "relayout",
                        "args": [{"map.style": STYLE_PLAN}],
                    },
                    {
                        "label": "Satellite",
                        "method": "relayout",
                        "args": [{"map.style": STYLE_SATELLITE}],
                    },
                ],
            }
        ],
    )
    fig = _mise_en_page(fig, 680)
    fig.update_layout(
        showlegend=True,
        legend={
            "x": 0.99,
            "y": 0.99,
            "xanchor": "right",
            **PANNEAU_CARTE,
            "grouptitlefont": PANNEAU_CARTE["font"],
            "borderwidth": 1,
        },
        hoverlabel={**PANNEAU_CARTE, "bgcolor": MER},
    )
    return fig


def series_capteurs(
    jours: list[date], series: dict[str, list[float | None]], libelle: str
) -> go.Figure:
    """Une ligne par capteur, nommée au bout de la ligne et dans la légende.

    3 capteurs au plus : les 3 premières couleurs des épisodes, vérifiées pour les
    daltoniens sur tous les couples.
    """
    fig = go.Figure()
    for (nom, valeurs), couleur in zip(series.items(), COULEURS_EPISODES, strict=False):
        fig.add_trace(
            go.Scatter(
                x=jours,
                y=valeurs,
                name=nom,
                mode="lines+markers",
                line={"color": couleur, "width": 2},
                marker={"size": 8, "color": couleur, "line": {"color": SURFACE, "width": 2}},
                hovertemplate="%{x|%d/%m/%Y}<br>" + nom + " : %{y:,}<extra></extra>",
            )
        )
    fig.update_xaxes(tickformat="%d/%m", showgrid=False)
    fig.update_yaxes(
        title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}}, rangemode="tozero"
    )
    fig = _mise_en_page(fig, 320)
    fig.update_layout(
        showlegend=True,
        legend={"orientation": "h", "y": 1.12, "x": 0, "font": {"color": TEXTE}},
        hovermode="x unified",
    )
    return fig


def carte_recherche(contours: dict[str, Any] | None = None) -> go.Figure:
    """Carte vide de la recherche par commune : le navigateur y ajoute les feux trouvés.

    Même fond que la carte des feux ; le cercle de recherche et les points sont
    tracés par recherche.js une fois la commune choisie.
    """
    fig = go.Figure(go.Scattermap(lat=[], lon=[], mode="markers", showlegend=False))
    couches = []
    if contours:
        couches.append(
            {
                "sourcetype": "geojson",
                "source": contours,
                "type": "line",
                "color": CONTOURS,
                "line": {"width": 0.6},
            }
        )
    fig.update_layout(
        map={
            "style": STYLE_PLAN,
            "center": {"lat": 46.6, "lon": 2.4},
            "zoom": 4.6,
            "layers": couches,
        }
    )
    fig = _mise_en_page(fig, 460)
    fig.update_layout(
        showlegend=True,
        legend={
            "x": 0.01,
            "y": 0.01,
            "yanchor": "bottom",
            **PANNEAU_CARTE,
            "grouptitlefont": PANNEAU_CARTE["font"],
            "borderwidth": 1,
        },
        hoverlabel={**PANNEAU_CARTE, "bgcolor": MER},
    )
    return fig


def barres_annees(libelle: str) -> go.Figure:
    """Barres par année, vides : remplies dans le navigateur (recherche par commune)."""
    fig = go.Figure(
        go.Bar(
            x=[],
            y=[],
            marker={"color": ORANGE, "line": {"color": SURFACE, "width": 2}},
            hovertemplate="%{x}<br>" + libelle + " : %{y:,}<extra></extra>",
        )
    )
    fig.update_xaxes(showgrid=False, dtick=2)
    fig.update_yaxes(
        title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}}, rangemode="tozero"
    )
    return _mise_en_page(fig, 280)
