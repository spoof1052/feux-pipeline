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
ANCIENS = "#78716c"  # recherche par commune : feux de plus de douze mois, gris moyen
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


# Carte fixe : ni zoom, ni déplacement, ni barre d'outils ; le survol reste.
CONFIG_FIXE = {**CONFIG, "scrollZoom": False, "doubleClick": False, "displayModeBar": False}


def html(fig: go.Figure, ident: str, *, fixe: bool = False) -> str:
    """Fragment HTML d'une figure (sans le JavaScript de Plotly)."""
    config = CONFIG_FIXE if fixe else CONFIG
    return fig.to_html(full_html=False, include_plotlyjs=False, config=config, div_id=ident)


# Classes de la carte des départements : du crème (peu) au brun-rouge (beaucoup).
COULEURS_CLASSES = ("#fdeedc", "#fdba74", "#f97316", "#c2410c", "#7c2d12")
# Carte de l'accueil, sur fond sombre comme la carte des feux : de l'ocre éteint (peu) au
# rouge (beaucoup), la rampe des points de la carte des feux.
COULEURS_CARTE = ("#5b5233", "#f7d35c", "#f4a53b", "#ec7030", "#c63a2b")
FOND_CARTE = "#26282c"
TRAIT_CARTE = "#45484f"
TEXTE_CARTE = "#ecebe9"
TEXTE_CARTE_2 = "#a8a6a2"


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
    """Carte choroplèthe en classes de quantiles : une valeur par département (0 si aucun).

    Même apparence que la carte des feux : fond sombre (sa grille de points vient du CSS),
    projection conique conforme de Lambert, couleurs de la rampe des feux.
    """
    codes = [f["id"] for f in geojson["features"]]
    noms = [f["properties"]["nom"] for f in geojson["features"]]
    brutes = [valeurs.get(c, 0) for c in codes]
    bornes = bornes_classes(brutes)
    nb = len(bornes) + 1
    couleurs = COULEURS_CARTE[len(COULEURS_CARTE) - nb :]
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
            marker={"line": {"color": TRAIT_CARTE, "width": 0.6}},
            customdata=list(zip(noms, brutes, strict=True)),
            hovertemplate="<b>%{customdata[0]}</b> (%{location})<br>"
            + libelle
            + " : %{customdata[1]:,}<extra></extra>",
            colorbar={
                # Légende en bandeau sous la carte : la carte garde toute la largeur (mobile).
                "orientation": "h",
                "x": 0.5,
                "xanchor": "center",
                "y": 0,
                "yanchor": "top",
                "len": 0.96,
                "title": {"text": libelle, "side": "top", "font": {"color": TEXTE_CARTE_2}},
                "thickness": 10,
                "outlinewidth": 0,
                "tickvals": list(range(nb)),
                "ticktext": textes,
                "tickfont": {"color": TEXTE_CARTE_2, "size": 10},
                "tickangle": 0,
            },
        )
    )
    # Cadre fixe serré sur la métropole et la Corse (pas de fitbounds : Plotly y ajoute une
    # marge qui dézoome) ; la carte occupe tout le cadre au-dessus de la légende.
    fig.update_geos(
        fitbounds=False,
        visible=False,
        projection={"type": "conic conformal", "parallels": [44, 49], "rotation": {"lon": 3}},
        lonaxis={"range": [-4.9, 9.6]},
        lataxis={"range": [41.3, 51.15]},
        center={"lon": 2.4, "lat": 46.3},
        bgcolor="rgba(0,0,0,0)",
        domain={"x": [0, 1], "y": [0.08, 1]},
    )
    fig = _mise_en_page(fig, 560)
    fig.update_layout(
        # Hauteur donnée par le CSS (#carte-departements) : plus basse sur mobile.
        height=None,
        autosize=True,
        dragmode=False,
        margin={"l": 0, "r": 0, "t": 0, "b": 4},
        paper_bgcolor="rgba(0,0,0,0)",
        font={"color": TEXTE_CARTE},
        hoverlabel={
            "bgcolor": FOND_CARTE,
            "bordercolor": TRAIT_CARTE,
            "font": {"color": TEXTE_CARTE},
        },
    )
    return fig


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


# --- Carte de la recherche par commune ----------------------------------------------------
# Fond de carte de l'IGN (Géoplateforme) : service public, gratuit, sans clé ni cookie,
# Licence Ouverte Etalab 2.0. C'est la seule ressource externe du site : le navigateur du
# visiteur télécharge les tuiles chez l'IGN quand il ouvre la page « Ma commune ». La carte
# des feux, elle, est dessinée par le site lui-même (statique/carte.js).
TUILES_IGN = (
    "https://data.geopf.fr/wmts?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&STYLE=normal"
    "&TILEMATRIXSET=PM_0_19&FORMAT={format}&LAYER={couche}"
    "&TILEMATRIX={{z}}&TILEROW={{y}}&TILECOL={{x}}"
)
ATTRIBUTION_IGN = "© IGN, Géoplateforme"
# Plan IGN en niveaux de gris, éclairci : les feux restent la seule couleur de la carte.
PEINTURE_PLAN = {
    "raster-saturation": -1,
    "raster-brightness-min": 0.15,
    "raster-contrast": -0.1,
    "raster-opacity": 0.8,
}


def style_ign(
    couche: str, format_image: str, peinture: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Style MapLibre minimal : un fond clair et une couche de tuiles raster IGN."""
    return {
        "version": 8,
        "sources": {
            "ign": {
                "type": "raster",
                "tiles": [TUILES_IGN.format(format=format_image, couche=couche)],
                "tileSize": 256,
                "maxzoom": 19,
                "attribution": ATTRIBUTION_IGN,
            }
        },
        "layers": [
            {"id": "fond", "type": "background", "paint": {"background-color": SURFACE}},
            {"id": "ign", "type": "raster", "source": "ign", "paint": peinture or {}},
        ],
    }


STYLE_PLAN = style_ign("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png", PEINTURE_PLAN)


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

    Fond IGN en niveaux de gris ; le cercle de recherche et les points sont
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
                "color": "#a8a29e",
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
            "bgcolor": "rgba(255,255,255,0.9)",
            "bordercolor": GRILLE,
            "borderwidth": 1,
            "font": {"color": TEXTE},
        },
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
