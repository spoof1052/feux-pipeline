"""Figures Plotly du tableau de bord.

Règles suivies (lisibilité et accessibilité) :
- une seule série par graphique, donc pas de légende, et une couleur unique (orange) ;
- carte : une seule teinte, du clair (peu de feux) au foncé (beaucoup) ;
- axes et grille discrets, info-bulle sur chaque marque, un seul axe vertical ;
- chaque graphique est accompagné d'un tableau des mêmes données dans la page.

Le JavaScript de Plotly n'est pas inclus dans chaque figure : il est copié une fois dans
le site (aucune requête vers un service tiers, rien n'est chargé depuis un CDN).
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import plotly.graph_objects as go

ORANGE = "#f47230"
TEXTE = "#191919"
TEXTE_SECONDAIRE = "#666666"
GRILLE = "#e6e6e6"
SURFACE = "#ffffff"
# Rampe séquentielle à une seule teinte (orange), du presque blanc au brun-orangé.
RAMPE = [
    [0.0, "#fdebe0"],
    [0.25, "#f9b993"],
    [0.5, "#f47230"],
    [0.75, "#c4521a"],
    [1.0, "#7a2f08"],
]
POLICE = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
# Plotly télécharge par défaut un fond de carte mondial sur son CDN, même invisible. On lui
# indique un fichier local, vide, copié dans le site : aucune requête vers l'extérieur.
FOND_CARTE_VIDE = {"type": "Topology", "objects": {}, "arcs": []}
CONFIG = {"displaylogo": False, "responsive": True, "locale": "fr", "topojsonURL": "./"}


def _mise_en_page(fig: go.Figure, hauteur: int) -> go.Figure:
    fig.update_layout(
        height=hauteur,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        paper_bgcolor=SURFACE,
        plot_bgcolor=SURFACE,
        font={"family": POLICE, "color": TEXTE, "size": 13},
        hoverlabel={"bgcolor": SURFACE, "font": {"color": TEXTE}},
        showlegend=False,
        separators=", ",  # décimale avec virgule, milliers avec espace
    )
    fig.update_xaxes(gridcolor=GRILLE, linecolor=GRILLE, tickfont={"color": TEXTE_SECONDAIRE})
    fig.update_yaxes(gridcolor=GRILLE, linecolor=GRILLE, tickfont={"color": TEXTE_SECONDAIRE})
    return fig


def html(fig: go.Figure, ident: str) -> str:
    """Fragment HTML d'une figure (sans le JavaScript de Plotly)."""
    return fig.to_html(full_html=False, include_plotlyjs=False, config=CONFIG, div_id=ident)


def carte_departements(
    geojson: dict[str, Any], valeurs: dict[str, float], libelle: str
) -> go.Figure:
    """Carte choroplèthe : une valeur par département (0 si aucun feu)."""
    codes = [f["id"] for f in geojson["features"]]
    noms = [f["properties"]["nom"] for f in geojson["features"]]
    z = [valeurs.get(c, 0) for c in codes]
    fig = go.Figure(
        go.Choropleth(
            geojson=geojson,
            locations=codes,
            z=z,
            featureidkey="id",
            colorscale=RAMPE,
            zmin=0,
            marker={"line": {"color": SURFACE, "width": 0.6}},
            customdata=noms,
            hovertemplate="<b>%{customdata}</b> (%{location})<br>"
            + libelle
            + " : %{z:,}<extra></extra>",
            colorbar={"title": {"text": libelle, "side": "right"}, "thickness": 12},
        )
    )
    fig.update_geos(fitbounds="locations", visible=False, projection_type="mercator")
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


def debut_saison(annees: list[int], jours: list[int], region: str) -> go.Figure:
    """Jour de l'année où la saison démarre, par année : la question « plus tôt ? »."""
    fig = go.Figure(
        go.Scatter(
            x=annees,
            y=jours,
            mode="lines+markers",
            line={"color": ORANGE, "width": 2},
            marker={"size": 9, "color": ORANGE, "line": {"color": SURFACE, "width": 2}},
            hovertemplate="%{x}<br>Début de saison : jour %{y}<extra>" + region + "</extra>",
        )
    )
    fig.update_xaxes(dtick=1, showgrid=False)
    fig.update_yaxes(title={"text": "Jour de l'année (1 = 1er janvier)"})
    return _mise_en_page(fig, 300)


def carte_chaleur(
    colonnes: list[str], lignes: list[str], z: list[list[float]], libelle: str
) -> go.Figure:
    """Carte de chaleur (une teinte) : lignes = régions, colonnes = mois."""
    fig = go.Figure(
        go.Heatmap(
            x=colonnes,
            y=lignes,
            z=z,
            colorscale=RAMPE,
            zmin=0,
            xgap=2,
            ygap=2,
            hovertemplate="<b>%{y}</b><br>%{x}<br>" + libelle + " : %{z:,}<extra></extra>",
            colorbar={"title": {"text": libelle, "side": "right"}, "thickness": 12},
        )
    )
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showgrid=False, side="top")
    return _mise_en_page(fig, max(260, 26 * len(lignes) + 80))


# --- Carte des points de feu -------------------------------------------------------------
# Fonds de carte de l'IGN (Géoplateforme) : service public, gratuit, sans clé ni cookie,
# Licence Ouverte Etalab 2.0. C'est la seule ressource externe du site : le navigateur du
# visiteur télécharge les tuiles chez l'IGN quand il ouvre la carte.
TUILES_IGN = (
    "https://data.geopf.fr/wmts?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile&STYLE=normal"
    "&TILEMATRIXSET=PM_0_19&FORMAT={format}&LAYER={couche}"
    "&TILEMATRIX={{z}}&TILEROW={{y}}&TILECOL={{x}}"
)
ATTRIBUTION_IGN = "© IGN, Géoplateforme"
GRIS = "#8a8a8a"


def style_ign(couche: str, format_image: str) -> dict[str, Any]:
    """Style MapLibre minimal : une seule couche de tuiles raster IGN."""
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
        "layers": [{"id": "ign", "type": "raster", "source": "ign"}],
    }


STYLE_PLAN = style_ign("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png")
STYLE_PHOTOS = style_ign("ORTHOIMAGERY.ORTHOPHOTOS", "image/jpeg")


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


def carte_points(points: list[dict[str, Any]]) -> go.Figure:
    """Chaque détection : son pixel au sol (rectangle) et un point cliquable au centre.

    `points` : dictionnaires avec latitude, longitude, taille_pixel_scan_km,
    taille_pixel_trace_km, est_feu_probable et `infobulle` (texte HTML).
    """
    couches = []
    traces = []
    for probable, couleur, nom in ((False, GRIS, "Écartée"), (True, ORANGE, "Feu probable")):
        groupe = [p for p in points if bool(p["est_feu_probable"]) is probable]
        if not groupe:
            continue
        pixels = {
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
        couches += [
            {
                "sourcetype": "geojson",
                "source": pixels,
                "type": "fill",
                "color": couleur,
                "opacity": 0.3,
            },
            {
                "sourcetype": "geojson",
                "source": pixels,
                "type": "line",
                "color": couleur,
                "line": {"width": 1.5},
            },
        ]
        traces.append(
            go.Scattermap(
                lat=[p["latitude"] for p in groupe],
                lon=[p["longitude"] for p in groupe],
                mode="markers",
                name=nom,
                marker={"size": 7, "color": couleur},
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
                "type": "buttons",
                "direction": "right",
                "x": 0.01,
                "y": 0.99,
                "xanchor": "left",
                "yanchor": "top",
                "bgcolor": SURFACE,
                "bordercolor": GRILLE,
                "buttons": [
                    {
                        "label": "Plan IGN",
                        "method": "relayout",
                        "args": [{"map.style": STYLE_PLAN}],
                    },
                    {
                        "label": "Photos aériennes",
                        "method": "relayout",
                        "args": [{"map.style": STYLE_PHOTOS}],
                    },
                ],
            }
        ],
    )
    fig = _mise_en_page(fig, 640)
    fig.update_layout(
        showlegend=True,
        legend={"x": 0.99, "y": 0.99, "xanchor": "right", "bgcolor": SURFACE},
    )
    return fig
