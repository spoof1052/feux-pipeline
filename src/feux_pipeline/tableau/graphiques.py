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
import statistics
from datetime import date, timedelta
from typing import Any

import plotly.graph_objects as go

from feux_pipeline.tableau.pays import courant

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
ANCIENS = "#8a8782"  # recherche par commune : feux de plus de douze mois, gris sur fond sombre
POLICE = "'Geist Variable', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"
# Plotly télécharge par défaut un fond de carte mondial sur son CDN, même invisible. On lui
# indique un fichier local, vide, copié dans le site : aucune requête vers l'extérieur.
FOND_CARTE_VIDE = {"type": "Topology", "objects": {}, "arcs": []}
CONFIG = {
    "displaylogo": False,
    "responsive": True,
    "locale": "fr",
    "topojsonURL": "./",
    "displayModeBar": False,  # boutons en anglais, inutiles ici : le survol suffit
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


# Carte fixe : ni zoom, ni déplacement ; le survol reste.
CONFIG_FIXE = {**CONFIG, "scrollZoom": False, "doubleClick": False}


def html(fig: go.Figure, ident: str, *, fixe: bool = False) -> str:
    """Fragment HTML d'une figure (sans le JavaScript de Plotly)."""
    config = CONFIG_FIXE if fixe else CONFIG
    return str(fig.to_html(full_html=False, include_plotlyjs=False, config=config, div_id=ident))


# Classes de la carte des départements : du crème (peu) au brun-rouge (beaucoup).
COULEURS_CLASSES = ("#fdeedc", "#fdba74", "#f97316", "#c2410c", "#7c2d12")
# Carte de l'accueil, sur fond sombre comme la carte des feux : de l'ocre éteint (peu) au
# rouge (beaucoup), la rampe des points de la carte des feux.
COULEURS_CARTE = ("#5b5233", "#f7d35c", "#f4a53b", "#ec7030", "#c63a2b")
FOND_CARTE = "#26282c"
TRAIT_CARTE = "#45484f"
TEXTE_CARTE = "#ecebe9"
TEXTE_CARTE_2 = "#a8a6a2"
TERRE_CARTE = "#2f3236"  # département sans valeur, comme la terre de la carte des feux
HOVER_SOMBRE = {"bgcolor": FOND_CARTE, "bordercolor": TRAIT_CARTE, "font": {"color": TEXTE_CARTE}}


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


def _avec_code(nom: str, code: str) -> str:
    """« Gard (30) » ; en Australie, le code ne dit rien au lecteur."""
    return nom if courant().nord else f"{nom} ({code})"


def _deux_lignes(nom: str) -> str:
    """Coupe un nom long vers son milieu : sur un téléphone, il prenait la place du graphique."""
    espaces = [i for i, c in enumerate(nom) if c == " "]
    if len(nom) <= 24 or not espaces:
        return nom
    i = min(espaces, key=lambda i: abs(i - len(nom) / 2))
    return f"{nom[:i]}<br>{nom[i + 1 :]}"


def _fmt(v: float) -> str:
    return f"{int(v):,}".replace(",", "\u202f")


def carte_departements(
    geojson: dict[str, Any], valeurs: dict[str, float], libelle: str
) -> go.Figure:
    """Carte choroplèthe en classes de quantiles : une valeur par département (0 si aucun).

    Couleurs de la rampe des feux, apparence de _geo_sombre.
    """
    codes = [f["id"] for f in geojson["features"]]
    noms = [_avec_code(f["properties"]["nom"], f["id"]) for f in geojson["features"]]
    brutes = [valeurs.get(c, 0) for c in codes]
    bornes = bornes_classes(brutes)
    nb = len(bornes) + 1
    couleurs = COULEURS_CARTE[len(COULEURS_CARTE) - nb :]
    classe = [sum(1 for b in bornes if v >= b) for v in brutes]
    echelle = _paliers(couleurs)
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
            hovertemplate="<b>%{customdata[0]}</b><br>"
            + libelle
            + " : %{customdata[1]:,}<extra></extra>",
            colorbar=_legende_sombre(libelle, textes),
        )
    )
    return _geo_sombre(fig)


def _geo_sombre(fig: go.Figure) -> go.Figure:
    """Apparence commune des cartes de départements : celle de la carte des feux.

    Fond sombre (sa grille de points vient du CSS, .carte-sombre), projection conique
    conforme de Lambert, cadre fixe serré sur le pays (pas de fitbounds :
    Plotly y ajoute une marge qui dézoome), légende en bandeau sous la carte.
    """
    pays = courant()
    fig.update_geos(
        fitbounds=False,
        visible=False,
        projection={
            "type": "conic conformal",
            "parallels": list(pays.parallelles),
            "rotation": {"lon": pays.rotation},
        },
        lonaxis={"range": list(pays.cadre_lon)},
        lataxis={"range": list(pays.cadre_lat)},
        center={"lon": pays.centre[0], "lat": pays.centre[1]},
        bgcolor="rgba(0,0,0,0)",
        domain={"x": [0, 1], "y": [0.08, 1]},
    )
    fig = _mise_en_page(fig, 560)
    fig.update_layout(
        # Hauteur donnée par le CSS (.carte-sombre) : plus basse sur mobile.
        height=None,
        autosize=True,
        dragmode=False,
        margin={"l": 0, "r": 0, "t": 0, "b": 4},
        paper_bgcolor="rgba(0,0,0,0)",
        font={"color": TEXTE_CARTE},
        hoverlabel=HOVER_SOMBRE,
    )
    return fig


def _legende_sombre(titre: str, textes: list[str]) -> dict[str, Any]:
    """Barre de couleurs en paliers, en bandeau sous la carte (la carte garde la largeur)."""
    return {
        "orientation": "h",
        "x": 0.5,
        "xanchor": "center",
        "y": 0,
        "yanchor": "top",
        "len": 0.96,
        "title": {"text": titre, "side": "top", "font": {"color": TEXTE_CARTE_2}},
        "thickness": 10,
        "outlinewidth": 0,
        "tickvals": list(range(len(textes))),
        "ticktext": textes,
        "tickfont": {"color": TEXTE_CARTE_2, "size": 10},
        "tickangle": 0,
    }


def _paliers(couleurs: tuple[str, ...] | list[str]) -> list[list[Any]]:
    """Échelle en paliers : chaque classe occupe une bande de couleur unie."""
    nb = len(couleurs)
    echelle: list[list[Any]] = []
    for k, couleur in enumerate(couleurs):
        echelle += [[k / nb, couleur], [(k + 1) / nb, couleur]]
    return echelle


def carte_niveaux(
    geojson: dict[str, Any],
    niveaux: dict[str, int],
    libelles: list[str],
    infobulles: dict[str, str],
) -> go.Figure:
    """Carte en classes ordonnées (0 = la plus basse) ; terre nue si le département n'a pas
    de valeur. Même apparence que la carte de l'accueil."""
    codes = [f["id"] for f in geojson["features"]]
    noms = {f["id"]: _avec_code(f["properties"]["nom"], f["id"]) for f in geojson["features"]}
    nb = len(libelles)
    # La classe la plus basse prend l'ocre éteint, les autres la fin de la rampe des feux.
    couleurs = COULEURS_CARTE[:1] + COULEURS_CARTE[-(nb - 1) :] if nb > 1 else COULEURS_CARTE[:1]
    avec = [c for c in codes if c in niveaux]
    sans = [c for c in codes if c not in niveaux]
    trait = {"line": {"color": TRAIT_CARTE, "width": 0.6}}
    traces = [
        go.Choropleth(
            geojson=geojson,
            locations=avec,
            z=[niveaux[c] for c in avec],
            featureidkey="id",
            colorscale=_paliers(couleurs),
            zmin=-0.5,
            zmax=nb - 0.5,
            # Le rouge ressort peu sur le fond : contour clair pour la classe la plus haute.
            marker={
                "line": {
                    "color": [TEXTE_CARTE if niveaux[c] == nb - 1 else TRAIT_CARTE for c in avec],
                    "width": [1.5 if niveaux[c] == nb - 1 else 0.6 for c in avec],
                }
            },
            text=[f"<b>{noms[c]}</b><br>{infobulles.get(c, '')}" for c in avec],
            hovertemplate="%{text}<extra></extra>",
            colorbar=_legende_sombre("Risque", libelles),
        )
    ]
    if sans:
        traces.append(
            go.Choropleth(
                geojson=geojson,
                locations=sans,
                z=[0] * len(sans),
                featureidkey="id",
                colorscale=[[0, TERRE_CARTE], [1, TERRE_CARTE]],
                showscale=False,
                marker=trait,
                text=[f"<b>{noms[c]}</b><br>pas de score" for c in sans],
                hovertemplate="%{text}<extra></extra>",
            )
        )
    return _geo_sombre(go.Figure(traces))


# Feux en cours : les feux actifs en rouge, les autres alertes du mois en jaune (rampe des
# feux) ; la taille du point suit les km² en feu.
COULEUR_EN_COURS = COULEURS_CARTE[-1]
COULEUR_ALERTE = COULEURS_CARTE[1]


def _taille_point(km2: float) -> float:
    """Aire du point proportionnelle aux km² en feu, bornée pour rester lisible."""
    return float(min(34, 7 + 2.2 * max(km2, 0) ** 0.5))


def carte_alertes(
    geojson: dict[str, Any],
    en_cours: list[dict[str, Any]],
    alertes: list[dict[str, Any]],
    jours_alertes: int,
    signaux: list[dict[str, Any]] | tuple[()] = (),
) -> go.Figure:
    """Départements en terre nue et un point par feu, sur le fond de la carte de l'accueil.

    `en_cours` et `alertes` : épisodes avec latitude, longitude, nom_departement,
    date_debut, date_fin et nb_mailles_jours. Un feu en cours n'est tracé qu'une fois.
    """
    codes = [f["id"] for f in geojson["features"]]
    actifs = {e["episode_id"] for e in en_cours}

    def points(
        episodes: list[dict[str, Any]], nom: str, couleur: str, contour: str
    ) -> go.Scattergeo:
        episodes = [e for e in episodes if e.get("latitude") is not None]
        return go.Scattergeo(
            lat=[e["latitude"] for e in episodes],
            lon=[e["longitude"] for e in episodes],
            mode="markers",
            name=nom,
            marker={
                "size": [_taille_point(e["nb_mailles_jours"]) for e in episodes],
                "color": couleur,
                "opacity": 0.9,
                "line": {"color": contour, "width": 1},
            },
            text=[
                f"<b>{e.get('nom_departement') or 'Hors ' + courant().dep}</b><br>"
                f"du {e['date_debut']:%d/%m} au {e['date_fin']:%d/%m}<br>"
                f"{_fmt(e['nb_mailles_jours'])} km² en feu (cumulés)"
                for e in episodes
            ],
            hovertemplate="%{text}<extra></extra>",
        )

    fig = go.Figure(
        [
            go.Choropleth(
                geojson=geojson,
                locations=codes,
                z=[0] * len(codes),
                featureidkey="id",
                colorscale=[[0, TERRE_CARTE], [1, TERRE_CARTE]],
                showscale=False,
                marker={"line": {"color": TRAIT_CARTE, "width": 0.6}},
                hoverinfo="skip",
            ),
            # Les alertes d'abord : les feux en cours sont dessinés par-dessus.
            points(
                [e for e in alertes if e["episode_id"] not in actifs],
                f"Alerte des {jours_alertes} derniers jours",
                COULEUR_ALERTE,
                FOND_CARTE,
            ),
            points(en_cours, "En cours", COULEUR_EN_COURS, TEXTE_CARTE),
        ]
    )
    if signaux:  # Himawari-9 : carré vide, pour ne pas les confondre avec un feu vu par NOAA-20
        fig.add_trace(
            go.Scattergeo(
                lat=[s["latitude"] for s in signaux],
                lon=[s["longitude"] for s in signaux],
                mode="markers",
                name="Signal à confirmer",
                marker={"symbol": "square-open", "size": 9, "color": "#ffffff"},
                text=[
                    f"<b>{s['nom_departement']}</b><br>Signal à confirmer, position approximative"
                    for s in signaux
                ],
                hovertemplate="%{text}<extra></extra>",
            )
        )
    fig = _geo_sombre(fig)
    fig.update_layout(
        showlegend=True,
        legend={
            "orientation": "h",
            "x": 0.5,
            "xanchor": "center",
            "y": 0.02,
            "yanchor": "bottom",
            "bgcolor": "rgba(0,0,0,0)",
            "font": {"color": TEXTE_CARTE_2, "size": 12},
            "itemclick": False,
            "itemdoubleclick": False,
        },
    )
    return fig


def barres_horizontales(
    noms: list[str], valeurs: list[float], libelle: str, format_valeur: str = ",.0f"
) -> go.Figure:
    """Barres horizontales triées, la plus grande en haut, valeur écrite au bout."""
    fig = go.Figure(
        go.Bar(
            x=valeurs,
            y=[_deux_lignes(n) for n in noms],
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
    fig.update_xaxes(range=[0, max([*valeurs, 1]) * 1.4])
    fig.update_xaxes(title={"text": libelle, "font": {"color": TEXTE_SECONDAIRE, "size": 12}})
    return _mise_en_page(fig, max(220, 28 * len(noms) + 60))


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


def jour_lisible(jour: int) -> str:
    """Jour de l'année en date courte (« 1er juil. »), sur une année non bissextile."""
    d = date(2001, 1, 1) + timedelta(days=jour - 1)
    return f"{d.day if d.day > 1 else '1er'} {MOIS_AXE[d.month - 1]}"


def graduations_jours(bas: int, haut: int) -> tuple[list[int], list[str]]:
    """Graduations d'un axe en jour de l'année, en dates lisibles (« 1er juil. »)."""
    positions, textes = [], []
    # Le 15 seulement sur une plage courte : sinon les libellés s'entassent.
    jours_du_mois = (1, 15) if haut - bas <= 75 else (1,)
    # Au-delà de 12, les mois de l'année suivante : l'été austral est à cheval sur deux années.
    for mois in range(18):
        for jour in jours_du_mois:
            jour_date = date(2001 + mois // 12, mois % 12 + 1, jour)  # année non bissextile
            j = (jour_date - date(2001, 1, 1)).days + 1
            if bas <= j <= haut:
                positions.append(j)
                textes.append(f"{'1er' if jour == 1 else jour} {MOIS_AXE[mois % 12]}")
    return positions, textes


PLUS_TOT, PLUS_TARD = "#c2410c", "#0e7c8a"


def ecart_lisible(ecart: float, sujet: str = "") -> str:
    """« 6 jours plus tôt », « 1 jour plus tard », « à la même date »."""
    n = round(abs(ecart))
    if n == 0:
        return f"{sujet}à la même date"
    return f"{sujet}{n} jour{'s' if n > 1 else ''} plus {'tôt' if ecart < 0 else 'tard'}"


def bandes_saison(bandes: dict[str, Any]) -> go.Figure:
    """Une bande par année, du début (10 % des feux de l'été) à la fin (90 %) de la saison.

    La couleur de la bande dit l'intensité de la saison (`total`, km² en feu sur l'été, même
    rampe que le reste du site : plus foncé, plus de feux) ; le total est écrit au bout.
    Années de haut en bas : si la saison commence plus tôt, le bord gauche des bandes glisse
    vers la gauche en descendant. Le point marque le début, la ligne pointillée la date
    habituelle (médiane de toutes les années). Points en couleur neutre : l'orange est déjà
    pris par l'intensité.
    """
    annees, debut, milieu, fin, total = (
        bandes[k] for k in ("annees", "debut", "milieu", "fin", "total")
    )
    habituel = statistics.median(debut)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            y=annees,
            x=[f - d for d, f in zip(debut, fin, strict=True)],
            base=debut,
            orientation="h",
            width=0.62,
            # Rampe sans son premier palier (crème) : une saison calme reste visible.
            marker={
                "color": total,
                "colorscale": [[0, RAMPE[1][1]], *RAMPE[2:]],
                "cmin": 0,
                "line": {"width": 0},
            },
            text=[f"{t:,}".replace(",", "\N{NARROW NO-BREAK SPACE}") for t in total],
            textposition="outside",
            textfont={"size": 11, "color": TEXTE_SECONDAIRE},
            cliponaxis=False,
            customdata=[
                [jour_lisible(d), jour_lisible(m), jour_lisible(f)]
                for d, m, f in zip(debut, milieu, fin, strict=True)
            ],
            hovertemplate="<b>%{y}</b> · %{text} km² en feu<br>Début : %{customdata[0]}<br>"
            "Moitié des feux : %{customdata[1]}<br>Fin : %{customdata[2]}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            y=annees,
            x=debut,
            mode="markers",
            marker={"size": 9, "color": TEXTE, "line": {"color": SURFACE, "width": 1.5}},
            customdata=[
                ecart_lisible(d - habituel) + (" que d'habitude" if round(d - habituel) else "")
                for d in debut
            ],
            text=[jour_lisible(d) for d in debut],
            hovertemplate="<b>%{y}</b> · début le %{text}<br>%{customdata}<extra></extra>",
        )
    )
    fig.add_vline(
        x=habituel,
        line={"color": TEXTE_SECONDAIRE, "width": 1, "dash": "dot"},
        annotation={
            "text": f"début habituel : {jour_lisible(round(habituel))}",
            "font": {"color": TEXTE_SECONDAIRE, "size": 11},
            "xanchor": "left",
        },
        annotation_position="bottom right",
    )
    # Place pour le total au bout des bandes, y compris sur un téléphone.
    bas, haut = min(debut) - 5, max(fin) + round(0.2 * (max(fin) - min(debut)))
    positions, textes = graduations_jours(bas, haut)
    fig.update_xaxes(
        range=[bas, haut], tickvals=positions, ticktext=textes, side="top", zeroline=False
    )
    graduees = [a for a in annees if a % 5 == 0 or a == annees[0]] if len(annees) > 12 else annees
    fig.update_yaxes(
        range=[annees[-1] + 1.6, annees[0] - 0.7],  # une ligne libre pour la date habituelle
        tickvals=graduees,
        showgrid=False,
        fixedrange=True,
    )
    if "noms" in bandes:  # « 2019-20 » au lieu de 2019 ; repris au survol
        fig.update_yaxes(tickvals=annees, ticktext=bandes["noms"])
    _mise_en_page(fig, 20 * len(annees) + 90)
    fig.update_layout(bargap=0, margin={"t": 32, "b": 28})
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


def carte_chaleur(colonnes: list[str], lignes: list[str], vues: list[dict[str, Any]]) -> go.Figure:
    """Carte de chaleur (une teinte) : une ligne France entière, puis une ligne par région.

    `lignes`, `z` et `notes` commencent par la France.
    La ligne France a sa propre échelle de couleurs : à l'échelle des régions, elle serait
    toujours la plus foncée et n'apprendrait rien.
    Chaque vue (une année, ou l'année type) donne `nom`, `libelle` et `z` ; avec `z_tous`, une
    seconde série porte tous les feux (case « Écobuages et brûlages agricoles »). `notes`
    (même forme que `z`) complète le survol, par exemple pour un mois collecté en partie.
    Chaque trace porte `meta` = [nom de la vue, "defaut" | "tous"] ; seules les traces de la
    première série sont visibles, la page bascule de l'une à l'autre.
    Une valeur None (mois non collecté) laisse la case vide : ce n'est pas un zéro.
    """
    hauteur = max(320, 26 * len(lignes) + 170)
    # Part de la hauteur de tracé pour la ligne France, et espace sous elle.
    trace_h = hauteur - 110
    lignes = [_deux_lignes(n) for n in lignes]
    part, ecart = 26 / trace_h, 16 / trace_h
    fig = go.Figure()
    for vue in vues:
        notes = vue.get("notes") or [[""] * len(colonnes) for _ in lignes]
        for genre, z in (("defaut", vue["z"]), ("tous", vue.get("z_tous"))):
            if z is None:
                continue
            visible = not fig.data
            commun = {
                "x": colonnes,
                "meta": [vue["nom"], genre],
                "visible": visible,
                "colorscale": RAMPE,
                "zmin": 0,
                "xgap": 2,
                "ygap": 2,
                "hovertemplate": "<b>%{y}</b><br>%{x}<br>"
                + vue["libelle"]
                + " : %{z:,}%{customdata}<extra></extra>",
            }
            fig.add_trace(
                go.Heatmap(
                    **commun,
                    y=lignes[:1],
                    z=z[:1],
                    customdata=notes[:1],
                    yaxis="y2",
                    showscale=False,  # une barre de 26 px serait illisible ; le survol suffit
                )
            )
            fig.add_trace(
                go.Heatmap(
                    **commun,
                    y=lignes[1:],
                    z=z[1:],
                    customdata=notes[1:],
                    colorbar={
                        # Sous la figure : à droite, elle prendrait un quart du téléphone.
                        "title": {"text": vue["libelle"], "side": "bottom", "font": {"size": 11}},
                        "orientation": "h",
                        "thickness": 12,
                        "y": 0,
                        "yanchor": "top",
                    },
                )
            )
    fig.update_layout(
        yaxis={"domain": [0, 1 - part - ecart], "autorange": "reversed", "showgrid": False},
        yaxis2={"domain": [1 - part, 1], "showgrid": False},
    )
    # Les mois en haut de la figure, au-dessus de la ligne France.
    fig.update_xaxes(showgrid=False, side="top", anchor="y2", dtick=1)
    _mise_en_page(fig, hauteur)
    fig.update_layout(yaxis2_tickfont={"color": TEXTE, "weight": "bold"})
    return fig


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
# Attribution écrite sous la carte (recherche.html.j2) plutôt que dans une bulle sur la carte.
# Plan IGN en niveaux de gris, inversé (luminosité min > max) : fond anthracite et traits
# clairs, comme la carte des feux ; les feux restent la seule couleur de la carte.
PEINTURE_PLAN = {
    "raster-saturation": -1,
    "raster-brightness-min": 0.62,
    "raster-brightness-max": 0.15,
    "raster-contrast": -0.2,
}


def style_plan() -> dict[str, Any]:
    """Fond de la recherche : l'IGN, ou la carte topographique de Geoscience Australia
    (CC BY 4.0, sans clé), avec la même peinture sombre."""
    if not (tuiles := courant().tuiles):
        return STYLE_PLAN
    source = {**STYLE_PLAN["sources"]["ign"], "tiles": [tuiles], "maxzoom": 14}
    return {**STYLE_PLAN, "sources": {"ign": source}}


def style_ign(
    couche: str, format_image: str, peinture: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Style MapLibre minimal : un fond anthracite et une couche de tuiles raster IGN."""
    return {
        "version": 8,
        "sources": {
            "ign": {
                "type": "raster",
                "tiles": [TUILES_IGN.format(format=format_image, couche=couche)],
                "tileSize": 256,
                "maxzoom": 19,
            }
        },
        "layers": [
            {"id": "fond", "type": "background", "paint": {"background-color": FOND_CARTE}},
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

    Fond IGN sombre, comme la carte des feux ; le cercle de recherche et les points sont
    tracés par recherche.js une fois la commune choisie.
    """
    france, (lon, lat) = courant().code == "france", courant().centre
    fig = go.Figure(go.Scattermap(lat=[], lon=[], mode="markers", showlegend=False))
    couches = []
    if contours:
        couches.append(
            {
                "sourcetype": "geojson",
                "source": contours,
                "type": "line",
                "color": TRAIT_CARTE,
                "line": {"width": 0.6},
            }
        )
    fig.update_layout(
        map={
            "style": style_plan(),
            "center": {"lat": 46.6, "lon": 2.4} if france else {"lat": lat, "lon": lon},
            "zoom": 4.6 if france else 3,
            "layers": couches,
        }
    )
    fig = _mise_en_page(fig, 460)
    fig.update_layout(
        showlegend=True,
        paper_bgcolor=FOND_CARTE,
        font={"color": TEXTE_CARTE},
        hoverlabel=HOVER_SOMBRE,
        legend={
            "x": 0.01,
            "y": 0.01,
            "yanchor": "bottom",
            "bgcolor": "rgba(38,40,44,0.9)",
            "bordercolor": TRAIT_CARTE,
            "borderwidth": 1,
            "font": {"color": TEXTE_CARTE},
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
