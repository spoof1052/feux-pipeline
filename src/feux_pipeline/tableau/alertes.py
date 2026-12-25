"""Alertes sans serveur : la page « Feux en cours » et le flux RSS des nouveaux grands feux.

Les deux sont recalculés chaque jour avec le reste du site, à partir des épisodes publiés.

Règle d'alerte (étape 15) : un épisode alerte s'il est en végétation naturelle (forêt, lande,
maquis, garrigue, d'après Corine Land Cover, étape 14) et compte au moins
`SEUIL_VEGETATION` mailles-jours, ou s'il compte au moins `SEUIL_TOUS` mailles-jours
(le seuil « grand feu » de l'étape 11) sans être agricole. Les feux agricoles n'alertent
jamais : ce sont des brûlages de chaumes que la BDIFF ne recense pas.
Sur 2016-2025, cette règle donne environ 110 alertes par an, dont 57 écobuages : le flux
les nomme comme tels.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from email.utils import format_datetime
from typing import Any
from xml.sax.saxutils import escape

from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.pays import courant

SEUIL_VEGETATION = 3  # mailles-jours, pour un épisode en végétation naturelle
SEUIL_TOUS = 5  # mailles-jours, pour un épisode mixte ou hors de la couche Corine
JOURS_EN_COURS = 2  # « en cours » : vu le dernier jour publié ou la veille
JOURS_FLUX = 30  # le flux RSS garde les alertes des 30 derniers jours
FICHIER_FLUX = "alertes.xml"

VEGETATION = "végétation naturelle"
AGRICOLE = "agricole"
GENRES = {VEGETATION: "Feu de végétation", "écobuage": "Écobuage probable"}


def seuils() -> dict[str, int]:
    """Mailles-jours à partir desquelles un feu alerte, selon son type.

    En Australie, tout grand feu non agricole alerte : son seuil dépend de la région."""
    pays = courant()
    if pays.code == "france":
        return {"vegetation": SEUIL_VEGETATION, "tous": SEUIL_TOUS}
    return {"sud": pays.seuil, "nord": pays.seuil_nord}


def seuil_sql() -> str:
    """Seuil de chaque épisode (NULL : jamais d'alerte, feu agricole)."""
    if courant().nord:
        return f"case when e.type_feu = '{AGRICOLE}' then null else {courant().seuil_sql()} end"
    s = seuils()
    return f"""case
    when e.type_feu = '{VEGETATION}' then {s["vegetation"]}
    when e.type_feu = '{AGRICOLE}' then null
    else {s["tous"]}
end"""


def episodes_alerte(pub: Publication, depuis: date) -> list[dict[str, Any]]:
    """Épisodes qui alertent et sont encore actifs depuis `depuis`, le plus récent d'abord.

    `date_alerte` est le jour où l'épisode a franchi son seuil : un feu qui grandit sur
    trois jours n'alerte qu'au troisième, et le flux le date de ce jour-là.
    """
    return pub.lignes(
        f"""
        with candidats as (
            select e.*, {seuil_sql()} as seuil
            from agg_episodes as e
            where e.date_fin >= ?
        ),
        cumul as (
            select
                m.episode_id,
                m.date_acquisition,
                sum(count(*)) over (
                    partition by m.episode_id order by m.date_acquisition
                ) as mailles_jours_cumulees
            from fct_mailles_jours as m
            where m.episode_id in (select episode_id from candidats where seuil is not null)
            group by m.episode_id, m.date_acquisition
        )
        select
            c.episode_id, c.libelle, c.code_departement, c.nom_departement, c.code_region,
            c.date_debut, c.date_fin, c.nb_jours, c.nb_mailles, c.nb_mailles_jours,
            c.nb_detections, c.latitude, c.longitude, c.type_feu,
            c.part_vegetation_naturelle,
            min(k.date_acquisition) as date_alerte
        from candidats as c
        join cumul as k on k.episode_id = c.episode_id and k.mailles_jours_cumulees >= c.seuil
        group by all
        order by date_alerte desc, c.nb_mailles_jours desc, c.episode_id
        """,
        [depuis],
    )


def dernier_jour(pub: Publication) -> date | None:
    jour: date | None = pub.valeur("select max(date_acquisition) from fct_mailles_jours")
    return jour


def en_cours(pub: Publication) -> dict[str, Any]:
    """Contexte de la page « Feux en cours »."""
    fin = dernier_jour(pub)
    if fin is None:
        return {"fin": None, "en_cours": [], "recentes": [], "autres": {}}
    debut_en_cours = fin - timedelta(days=JOURS_EN_COURS - 1)
    recentes = episodes_alerte(pub, fin - timedelta(days=JOURS_FLUX - 1))
    actifs = [e for e in recentes if e["date_fin"] >= debut_en_cours]
    ids = [e["episode_id"] for e in actifs]
    # Épisodes actifs qui n'alertent pas : pour dire ce que la page laisse de côté.
    autres = pub.lignes(
        f"""
        select
            count(*) filter (where type_feu = '{AGRICOLE}') as agricoles,
            count(*) filter (where coalesce(type_feu, '') <> '{AGRICOLE}') as petits
        from agg_episodes
        where date_fin >= ? and not list_contains(?, episode_id)
        """,
        [debut_en_cours, ids],
    )[0]
    return {
        "fin": fin,
        "debut_en_cours": debut_en_cours,
        "en_cours": actifs,
        "recentes": [
            e for e in recentes if e["date_alerte"] >= fin - timedelta(days=JOURS_FLUX - 1)
        ],
        "autres": autres,
    }


def lien_carte(e: dict[str, Any]) -> str:
    return f"carte.html#dep={e['code_departement']}" if e.get("code_departement") else "carte.html"


def description(e: dict[str, Any]) -> str:
    """Une phrase lisible dans un lecteur de flux."""
    jours = "jour" if e["nb_jours"] == 1 else "jours"
    texte = (
        f"{e['nb_mailles_jours']} km² en feu cumulés (environ {e['nb_mailles']} km² touchés) "
        f"sur {e['nb_jours']} {jours}, du {e['date_debut']:%d/%m/%Y} au {e['date_fin']:%d/%m/%Y}."
    )
    if e.get("type_feu"):
        texte += f" Occupation du sol : {e['type_feu']}"
        if e.get("part_vegetation_naturelle") is not None:
            nature = "de la surface" if courant().nord else "de forêt ou de lande"
            texte += f" ({round(100 * e['part_vegetation_naturelle'])} % {nature})"
        texte += "."
    texte += (
        f" Centre : {e['latitude']:.3f}, {e['longitude']:.3f}."
        " Détection satellite NASA FIRMS, pas un incendie confirmé."
    )
    return texte


def flux_rss(pub: Publication, url_site: str, publie_le: str | None) -> str:
    """Flux RSS 2.0 des grands feux qui ont alerté ces `JOURS_FLUX` derniers jours."""
    base = url_site.rstrip("/") + "/" + courant().prefixe if url_site else ""
    contexte = en_cours(pub)
    maj = datetime.fromisoformat(publie_le) if publie_le else datetime.now(UTC)
    if maj.tzinfo is None:
        maj = maj.replace(tzinfo=UTC)
    items = []
    for e in contexte["recentes"]:
        date_pub = datetime.combine(e["date_alerte"], time(12), tzinfo=UTC)
        genre = GENRES.get(e["type_feu"], "Grand feu")
        items.append(
            "    <item>\n"
            f"      <title>{genre}"
            f" : {escape(e['nom_departement'] or 'hors ' + courant().dep)}"
            f" ({e['nb_mailles_jours']} km² en feu)</title>\n"
            f"      <link>{escape(base + lien_carte(e))}</link>\n"
            f"      <description>{escape(description(e))}</description>\n"
            f'      <guid isPermaLink="false">feux-pipeline:{escape(e["episode_id"])}</guid>\n'
            f"      <pubDate>{format_datetime(date_pub)}</pubDate>\n"
            "    </item>\n"
        )
    resume = (
        "Grands feux de végétation vus par les satellites de la NASA (FIRMS), "
        "hors brûlages agricoles. Mis à jour chaque jour."
        if courant().code == "france"
        else "Grands feux vus par le satellite NOAA-20 (NASA FIRMS). Mis à jour chaque jour."
    )
    autolien = (
        f'    <atom:link href="{escape(base + FICHIER_FLUX)}" rel="self" '
        'type="application/rss+xml"/>\n'
        if base
        else ""
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        f"    <title>Nouveaux grands feux détectés par satellite {courant().en}</title>\n"
        f"    <link>{escape(base + 'en-cours.html')}</link>\n"
        f"    <description>{resume}</description>\n"
        "    <language>fr</language>\n"
        f"    <lastBuildDate>{format_datetime(maj)}</lastBuildDate>\n"
        "    <ttl>720</ttl>\n"
        f"{autolien}"
        f"{''.join(items)}"
        "  </channel>\n"
        "</rss>\n"
    )
