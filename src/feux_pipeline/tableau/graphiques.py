"""Figures Plotly du tableau de bord, en thème « nuit ».

Direction artistique : inspirée des cartes de communautés à la Nicolas Bouchaid (fond
sombre, nuages de couleur lumineux, grands libellés sur les plus gros groupes), transposée
à des données géographiques : les « communautés » sont des épisodes de feu, groupes de
mailles en feu voisines dans l'espace et dans le temps (calculés par dbt).

Règles suivies (lisibilité et accessibilité) :
- une seule série par graphique statistique (couleur unique, braise, sans légende), sauf
  quand deux instruments sont comparés : deux couleurs et une légende ;
- intensité : une seule rampe, du bleu nuit (rien) à l'orange clair (beaucoup) : sur fond
  sombre, « plus » se lit « plus lumineux » ;
- carte des feux : 4 couleurs d'épisodes au plus, vérifiées pour les daltoniens
  (outil validate_palette, tous les couples, surface #0b1020), toujours accompagnées d'un
  libellé écrit sur la carte et d'un tableau, jamais la couleur seule ;
- axes et grille discrets, info-bulle sur chaque marque, un seul axe vertical.

Le JavaScript de Plotly n'est pas inclus dans chaque figure : il est copié une fois dans
le site (aucune requête vers un service tiers, rien n'est chargé depuis un CDN).
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import plotly.graph_objects as go

# Thème nuit. Les mêmes valeurs sont reprises dans statique/style.css.
SURFACE = "#0b1020"  # bleu nuit, fond des graphiques
TEXTE = "#e8e6e3"
TEXTE_SECONDAIRE = "#9aa3b5"
GRILLE = "#232b45"
ORANGE = "#ee6a1c"  # braise : couleur des séries uniques
# Rampe d'intensité : du fond (0) à l'orange très clair (maximum).
RAMPE = [
    [0.0, "#151b30"],
    [0.2, "#4a2316"],
    [0.45, "#9a3a12"],
    [0.7, "#ee6a1c"],
    [1.0, "#ffd08a"],
]
# Épisodes de feu : 4 teintes au plus (au-delà, deux épisodes deviennent indiscernables pour
# un daltonien). Ordre fixe : le plus grand épisode prend toujours la première.
COULEURS_EPISODES = ("#ee6a1c", "#18a9bb", "#d9468a", "#8b76f2")
AUTRES_EPISODES = "#c3c8d4"  # gris clair, lumineux mais sans teinte
ECARTEE = "#4b5468"  # détections écartées : gris sombre, sans halo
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
        hoverlabel={"bgcolor": "#161d33", "bordercolor": GRILLE, "font": {"color": TEXTE}},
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
            marker={"line": {"color": GRILLE, "width": 0.6}},
            customdata=noms,
            hovertemplate="<b>%{customdata}</b> (%{location})<br>"
            + libelle
            + " : %{z:,}<extra></extra>",
            colorbar={"title": {"text": libelle, "side": "right"}, "thickness": 12},
        )
    )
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
COULEURS_INSTRUMENTS = {"VIIRS": ORANGE, "MODIS": "#18a9bb"}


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


def debut_saison(series: dict[str, tuple[list[int], list[int]]], region: str) -> go.Figure:
    """Jour de l'année où la saison démarre, par année et par instrument : « plus tôt ? »."""
    fig = go.Figure()
    for instrument, (annees, jours) in series.items():
        couleur = COULEURS_INSTRUMENTS.get(instrument, ORANGE)
        fig.add_trace(
            go.Scatter(
                x=annees,
                y=jours,
                name=instrument,
                mode="lines+markers",
                line={"color": couleur, "width": 2},
                marker={"size": 8, "color": couleur, "line": {"color": SURFACE, "width": 2}},
                hovertemplate="%{x}<br>Début de saison : jour %{y}<extra>"
                + f"{region}, {instrument}</extra>",
            )
        )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(title={"text": "Jour de l'année (1 = 1er janvier)"})
    _mise_en_page(fig, 320)
    if len(series) > 1:
        _legende_en_haut(fig)
    return fig


def series_mensuelles(
    mois: list[date], series: dict[str, list[float | None]], libelle: str
) -> go.Figure:
    """Une ligne par instrument, un point par mois : pour les longues périodes."""
    fig = go.Figure()
    for instrument, valeurs in series.items():
        fig.add_trace(
            go.Scatter(
                x=mois,
                y=valeurs,
                name=instrument,
                mode="lines",
                line={"color": COULEURS_INSTRUMENTS.get(instrument, ORANGE), "width": 2},
                hovertemplate="%{x|%m/%Y}<br>"
                + libelle
                + " : %{y:,}<extra>"
                + instrument
                + "</extra>",
            )
        )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(
        title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE}}, rangemode="tozero"
    )
    _mise_en_page(fig, 320)
    if len(series) > 1:
        _legende_en_haut(fig)
    return fig


def carte_chaleur(
    colonnes: list[str], lignes: list[str], z: list[list[float | None]], libelle: str
) -> go.Figure:
    """Carte de chaleur (une teinte) : lignes = régions, colonnes = mois.

    Une valeur None (mois non collecté) laisse la case vide : ce n'est pas un zéro.
    """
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
# Plan IGN « de nuit » : l'IGN ne publie pas de fond sombre en tuiles images. On passe le
# plan en niveaux de gris et on inverse sa luminosité (luminosité min > max) : le fond blanc
# devient bleu nuit, les routes et les noms deviennent clairs. Atténué pour que les feux
# restent la seule chose lumineuse.
PEINTURE_NUIT = {
    "raster-saturation": -1,
    "raster-brightness-min": 0.32,
    "raster-brightness-max": 0.0,
    "raster-contrast": 0.1,
    "raster-opacity": 0.75,
}


def style_ign(
    couche: str, format_image: str, peinture: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Style MapLibre minimal : un fond bleu nuit et une couche de tuiles raster IGN."""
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
            {"id": "nuit", "type": "background", "paint": {"background-color": SURFACE}},
            {"id": "ign", "type": "raster", "source": "ign", "paint": peinture or {}},
        ],
    }


STYLE_NUIT = style_ign("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png", PEINTURE_NUIT)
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


def couleur_episode(rang: int | None) -> str:
    """Couleur d'un épisode selon son rang (1 = le plus grand) ; au-delà de 4, gris clair."""
    if rang is not None and 1 <= rang <= len(COULEURS_EPISODES):
        return COULEURS_EPISODES[rang - 1]
    return AUTRES_EPISODES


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


def _lueur(groupe: list[dict[str, Any]], couleur: str, nom: str) -> list[go.Scattermap]:
    """Point lumineux : deux halos transparents sous un cœur net. Là où les détections se
    superposent, les halos s'additionnent et la lueur s'intensifie."""
    lat = [p["latitude"] for p in groupe]
    lon = [p["longitude"] for p in groupe]
    halos = [
        go.Scattermap(
            lat=lat,
            lon=lon,
            mode="markers",
            marker={"size": taille, "color": couleur, "opacity": opacite},
            hoverinfo="skip",
            showlegend=False,
            legendgroup=nom,
        )
        for taille, opacite in ((26, 0.12), (13, 0.28))
    ]
    coeur = go.Scattermap(
        lat=lat,
        lon=lon,
        mode="markers",
        name=nom,
        legendgroup=nom,
        marker={"size": 6, "color": couleur},
        text=[p["infobulle"] for p in groupe],
        hovertemplate="%{text}<extra></extra>",
    )
    return [*halos, coeur]


def carte_points(
    points: list[dict[str, Any]],
    episodes: list[dict[str, Any]] | None = None,
    contours: dict[str, Any] | None = None,
) -> go.Figure:
    """Chaque détection : son pixel au sol (rectangle) et un point lumineux au centre.

    `points` : dictionnaires avec latitude, longitude, taille_pixel_scan_km,
    taille_pixel_trace_km, est_feu_probable, `rang_episode` (None si écartée ou hors des
    grands épisodes) et `infobulle` (texte HTML).
    `episodes` : les grands épisodes (rang, libelle), le plus grand en premier ; chacun
    a sa couleur et son entrée de légende.
    `contours` : contours des départements (GeoJSON), tracés en trait très fin : la forme
    de la France reste lisible même si les fonds de l'IGN ne se chargent pas.

    Les grands noms écrits sur la carte ne sont pas des traces Plotly : MapLibre ne sait
    écrire du texte qu'avec des polices téléchargées sur un serveur (« glyphs »), ce qui
    ajouterait une ressource externe. Ils sont posés en HTML par carte.html.j2.
    """
    episodes = episodes or []
    groupes: list[tuple[str, str, list[dict[str, Any]], bool]] = [
        ("Écartées", ECARTEE, [p for p in points if not p["est_feu_probable"]], False)
    ]
    for e in episodes:
        groupe = [p for p in points if p["est_feu_probable"] and p["rang_episode"] == e["rang"]]
        groupes.append((e["libelle"], couleur_episode(e["rang"]), groupe, True))
    nommes = {e["rang"] for e in episodes}
    groupes.insert(
        1,
        (
            "Autres feux probables",
            AUTRES_EPISODES,
            [p for p in points if p["est_feu_probable"] and p["rang_episode"] not in nommes],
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
                "color": "#3a4466",
                "line": {"width": 0.6},
                "maxzoom": 9,  # contours simplifiés : trop grossiers de près
            }
        )
    traces: list[go.Scattermap] = []
    for nom, couleur, groupe, lumineux in groupes:
        if not groupe:
            continue
        pixels = _pixels(groupe)
        couches += [
            {
                "sourcetype": "geojson",
                "source": pixels,
                "type": "fill",
                "color": couleur,
                "opacity": 0.22 if lumineux else 0.12,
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
        if lumineux:
            traces += _lueur(groupe, couleur, nom)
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
            "style": STYLE_NUIT,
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
                "bgcolor": "#161d33",
                "bordercolor": GRILLE,
                "font": {"color": TEXTE},
                "buttons": [
                    {
                        "label": "Plan de nuit",
                        "method": "relayout",
                        "args": [{"map.style": STYLE_NUIT}],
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
    fig = _mise_en_page(fig, 680)
    fig.update_layout(
        showlegend=True,
        legend={
            "x": 0.99,
            "y": 0.99,
            "xanchor": "right",
            "bgcolor": "rgba(11,16,32,0.8)",
            "bordercolor": GRILLE,
            "borderwidth": 1,
            "font": {"color": TEXTE},
        },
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
