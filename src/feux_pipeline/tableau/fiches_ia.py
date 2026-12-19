"""Fiches texte pour le chat : `donnees/fiches/`.

Le proxy du chat (`chat/worker.js`) repère dans la question les noms de départements, de
régions et de communes, et les années ; il charge alors les fiches correspondantes et les
donne au modèle avec le résumé court de `contexte_ia.py`. C'est une recherche par noms, sans
base vectorielle : peu de jetons par question, et toutes les données couvertes.

Fichiers écrits :

- `index.json` : nom normalisé -> code, pour les départements, les régions et les communes
  qui ont une fiche (`normaliser` doit rester identique à celle du proxy) ;
- `annees.json` : une fiche par année, pour la France ;
- `regions/<code>.json` : une fiche pour toute la période (`tout`) et une par année ;
- `departements/<code>.json` : la fiche du département, ses grands épisodes (une fiche
  chacun) et ses communes touchées (une fiche chacune).

Une commune est « touchée » si un feu de forêt déclaré (BDIFF) y a démarré, ou si une maille
d'un grand épisode est plus proche de son centre que de celui de toute autre commune.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from feux_pipeline.tableau.donnees import Publication
from feux_pipeline.tableau.exploration import SEUIL_GRAND_FEU

DOSSIER = "fiches"
MOIS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]
# Noms courants des régions, en plus du nom officiel.
ALIAS_REGIONS = {"paca": "93", "idf": "11"}
NB_EPISODES_FICHE = 5  # plus grands épisodes cités dans une fiche
NB_FEUX_DECLARES = 3  # plus grands feux déclarés cités dans une fiche


def normaliser(texte: str) -> str:
    """Minuscules sans accents ni ponctuation ; « St »/« Ste » écrits en entier.

    Même règle que `normaliser` dans chat/worker.js : « Saint-Étienne-du-Var » et
    « st etienne du var » donnent « saint etienne du var ».
    """
    texte = unicodedata.normalize("NFD", texte.lower().replace("œ", "oe").replace("æ", "ae"))
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    mots = re.sub(r"[^a-z0-9]+", " ", texte).split()
    return " ".join({"st": "saint", "ste": "sainte"}.get(m, m) for m in mots)


def _n(valeur: Any, decimales: int = 0) -> str:
    """Nombre lisible par le modèle : espace des milliers, virgule décimale."""
    if valeur is None:
        return "-"
    v = float(valeur) if isinstance(valeur, Decimal) else valeur
    texte = f"{v:,.{decimales}f}" if isinstance(v, float) else f"{v:,}"
    return texte.replace(",", " ").replace(".", ",")


def _ha(valeur: Any) -> str:
    return f"{_n(valeur, 1 if valeur is not None and float(valeur) < 10 else 0)} ha"


def _part(num: Any, den: Any) -> str:
    return f"{_n(100 * float(num) / float(den))} %" if den else "-"


def _par_annee(valeurs: dict[int, str]) -> str:
    return " ; ".join(f"{a} : {v}" for a, v in sorted(valeurs.items())) or "aucune"


def _episode_court(e: dict[str, Any]) -> str:
    return (
        f"{e['libelle']} (du {e['date_debut']} au {e['date_fin']}, "
        f"{_n(e['nb_mailles_jours'])} mailles-jours, {e['type_feu'] or 'type inconnu'}"
        + (f", rang {e['rang']} en France)" if e["rang"] is not None else ")")
    )


def _par_rang(e: dict[str, Any]) -> tuple[bool, int]:
    return (e["rang"] is None, e["rang"] or 0)


def _feu_court(f: dict[str, Any]) -> str:
    vu = "vu par satellite" if f["est_vu"] else "non vu"
    return f"{f['nom_commune']}, {f['date_alerte']}, {_ha(f['surface_ha'])}, {vu}"


class Fiches:
    """Lit la publication une fois, puis écrit chaque fiche à partir des lignes en mémoire."""

    def __init__(self, pub: Publication) -> None:
        self.pub = pub
        self.deps = {
            d["code_departement"]: d
            for d in pub.lignes(
                "select code_departement, nom_departement, code_region, nom_region, "
                "est_metropole, superficie_km2 from dim_departements"
            )
        }
        self.regions = {
            r["code_region"]: r
            for r in pub.lignes(
                "select code_region, nom_region, est_metropole, superficie_km2 from dim_regions"
            )
        }
        self.communes = {
            c["code_commune"]: c
            for c in pub.lignes(
                "select code_commune, nom_commune, code_departement from dim_communes"
            )
        }
        # Mailles-jours par département et par année : la base de presque toutes les fiches.
        self.dep_annee = pub.lignes(
            """
            select code_departement, code_region, year(date_acquisition) as annee,
                sum(nb_mailles_feu) as mailles, sum(nb_detections) as detections,
                coalesce(sum(nb_mailles_feu) filter (
                    where month(date_acquisition) between 6 and 10), 0) as mailles_ete
            from agg_feux_jour_departement
            group by all
            """
        )
        self.fin = pub.valeur("select max(date_acquisition) from agg_feux_jour_departement")
        self.debut = pub.valeur("select min(date_acquisition) from agg_feux_jour_departement")
        self.episodes = pub.lignes(
            f"""
            select episode_id, libelle, date_debut, date_fin, nb_jours, nb_mailles,
                nb_mailles_jours, nb_detections, frp_total_mw, code_departement, code_region,
                type_feu, rang, year(date_debut) as annee, month(date_debut) as mois
            from agg_episodes
            where nb_mailles_jours >= {SEUIL_GRAND_FEU} and code_departement is not null
            order by rang nulls last, episode_id
            """
        )
        self.feux = pub.lignes(
            """
            select i.code_departement, d.code_region, i.code_insee, i.nom_commune,
                i.date_alerte, year(i.date_alerte) as annee, i.surface_ha, i.est_vu
            from fct_incendies_declares as i
            join dim_departements as d using (code_departement)
            where i.est_metropole
            order by i.surface_ha desc nulls last, i.date_alerte, i.code_insee
            """
        )
        self.feux_par_dep: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in self.feux:
            self.feux_par_dep[f["code_departement"]].append(f)
        self.episodes_par_id = {e["episode_id"]: e for e in self.episodes}
        self.communes_episodes = self._communes_des_episodes()

    def _communes_des_episodes(self) -> dict[str, list[tuple[str, int]]]:
        """Communes de chaque grand épisode : (code, mailles), les plus touchées d'abord.

        Chaque maille va à la commune dont le centre est le plus proche, cherchée dans les
        cases de 0,1° voisines (jointure par égalité, rapide même sur toute la France).
        """
        lignes = self.pub.lignes(
            f"""
            with mailles as (
                select m.episode_id, m.maille_id, avg(m.latitude) as lat,
                    avg(m.longitude) as lon
                from fct_mailles_jours as m
                join agg_episodes as e using (episode_id)
                where e.nb_mailles_jours >= {SEUIL_GRAND_FEU}
                group by all
            ),
            voisines as (
                select *, unnest([-1, 0, 1]) as di from mailles
            ),
            cases as (
                select *, unnest([-1, 0, 1]) as dj,
                    cast(floor(lat * 10) as integer) + di as ci
                from voisines
            ),
            communes as (
                select code_commune, latitude, longitude,
                    cast(floor(latitude * 10) as integer) as ci,
                    cast(floor(longitude * 10) as integer) as cj
                from dim_communes
            ),
            plus_proche as (
                select k.episode_id, k.maille_id,
                    arg_min(c.code_commune, pow(c.latitude - k.lat, 2)
                        + pow((c.longitude - k.lon) * cos(radians(k.lat)), 2)) as code
                from cases as k
                join communes as c
                    on c.ci = k.ci and c.cj = cast(floor(k.lon * 10) as integer) + k.dj
                group by all
            )
            select episode_id, code, count(*) as mailles
            from plus_proche
            group by all
            order by episode_id, mailles desc, code
            """
        )
        par_episode: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for r in lignes:
            par_episode[r["episode_id"]].append((r["code"], r["mailles"]))
        return par_episode

    # --- fiches ---------------------------------------------------------------------------

    def _periode(self) -> str:
        return f"du {self.debut} au {self.fin}"

    def _bdiff(self, feux: list[dict[str, Any]], par_annee: bool = True) -> str:
        if not feux:
            return "Feux de forêt déclarés (BDIFF) : aucun."
        surface = sum(float(f["surface_ha"] or 0) for f in feux)
        vus = sum(1 for f in feux if f["est_vu"])
        lignes = [
            f"Feux de forêt déclarés (BDIFF) : {_n(len(feux))} feux, {_ha(surface)} au total, "
            f"{_part(vus, len(feux))} vus par satellite."
        ]
        if par_annee:
            annees: dict[int, list[float]] = defaultdict(list)
            for f in feux:
                annees[f["annee"]].append(float(f["surface_ha"] or 0))
            lignes.append(
                "Feux déclarés par année : "
                + _par_annee({a: f"{len(s)} ({_ha(sum(s))})" for a, s in annees.items()})
                + "."
            )
        # `self.feux` est déjà trié par surface décroissante.
        lignes.append(
            "Plus grands feux déclarés : "
            + " ; ".join(_feu_court(f) for f in feux[:NB_FEUX_DECLARES])
            + "."
        )
        return "\n".join(lignes)

    def _plus_grands(self, episodes: list[dict[str, Any]]) -> str:
        if not episodes:
            return f"Grands épisodes (au moins {SEUIL_GRAND_FEU} mailles-jours) : aucun."
        return (
            "Plus grands épisodes : "
            + " ; ".join(_episode_court(e) for e in episodes[:NB_EPISODES_FICHE])
            + "."
        )

    def departement(self, code: str) -> str:
        d = self.deps[code]
        lignes = [r for r in self.dep_annee if r["code_departement"] == code]
        mailles = sum(r["mailles"] for r in lignes)
        totaux = {c: 0 for c, x in self.deps.items() if x["est_metropole"]}
        for r in self.dep_annee:
            if r["code_departement"] in totaux:
                totaux[r["code_departement"]] += r["mailles"]
        rang = 1 + sum(1 for v in totaux.values() if v > mailles)
        ete = sum(r["mailles_ete"] for r in lignes)
        recents = self.pub.lignes(
            """
            select coalesce(sum(nb_mailles_feu), 0) as mailles, max(date_acquisition) as dernier
            from agg_feux_jour_departement
            where code_departement = ? and date_acquisition > ? - 30
            """,
            [code, self.fin],
        )[0]
        communes: dict[str, list[dict[str, Any]]] = defaultdict(list)
        feux = self.feux_par_dep[code]
        for f in feux:
            communes[f["nom_commune"]].append(f)
        top_communes = sorted(communes.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:5]
        texte = [
            f"Fiche département : {d['nom_departement']} ({code}), région {d['nom_region']}, "
            f"{_n(d['superficie_km2'])} km².",
            f"Feux vus par satellite {self._periode()} : {_n(mailles)} mailles-jours"
            + (f" (rang {rang} sur {len(totaux)} départements de métropole)" if totaux else "")
            + f", densité {_n(mailles * 10000 / float(d['superficie_km2']), 1)}"
            f" mailles-jours pour 10 000 km², {_part(ete, mailles)} de juin à octobre, "
            f"{_n(sum(r['detections'] for r in lignes))} détections.",
            "Mailles-jours par année : "
            + _par_annee({r["annee"]: _n(r["mailles"]) for r in lignes if r["mailles"]})
            + ".",
            f"30 derniers jours (jusqu'au {self.fin}) : {_n(recents['mailles'])} mailles-jours"
            + (f", dernier feu vu le {recents['dernier']}." if recents["dernier"] else "."),
            self._plus_grands([e for e in self.episodes if e["code_departement"] == code]),
            self._bdiff(feux),
        ]
        if top_communes:
            texte.append(
                "Communes avec le plus de feux déclarés : "
                + " ; ".join(
                    f"{nom} ({len(fs)} feux, {_ha(sum(float(f['surface_ha'] or 0) for f in fs))})"
                    for nom, fs in top_communes
                )
                + "."
            )
        return "\n".join(texte)

    def episode(self, e: dict[str, Any]) -> str:
        noms = [
            self.communes[c]["nom_commune"]
            for c, _ in self.communes_episodes.get(e["episode_id"], [])[:5]
            if c in self.communes
        ]
        declares = [
            f
            for f in self.feux_par_dep[e["code_departement"]]
            if (e["date_debut"] - f["date_alerte"]).days <= 1 and f["date_alerte"] <= e["date_fin"]
        ]
        texte = [
            f"Fiche épisode : {e['libelle']}"
            + (f", rang {e['rang']} des épisodes en France." if e["rang"] is not None else "."),
            f"Du {e['date_debut']} au {e['date_fin']} ({e['nb_jours']} jours avec feu) : "
            f"{_n(e['nb_mailles_jours'])} mailles-jours, {_n(e['nb_mailles'])} mailles "
            f"distinctes (environ {_n(e['nb_mailles'])} km²), {_n(e['nb_detections'])} "
            f"détections, puissance radiative cumulée {_n(e['frp_total_mw'])} MW.",
            f"Type de feu (occupation du sol) : {e['type_feu'] or 'inconnu'}.",
        ]
        if noms:
            texte.append("Communes les plus touchées : " + ", ".join(noms) + ".")
        if declares:
            texte.append(
                "Feux déclarés (BDIFF) du département au même moment : "
                + " ; ".join(_feu_court(f) for f in declares[:NB_FEUX_DECLARES])
                + "."
            )
        return "\n".join(texte)

    def commune(self, code: str, feux: list[dict[str, Any]], episodes: list[str]) -> str:
        c = self.communes[code]
        d = self.deps.get(c["code_departement"], {})
        texte = [
            f"Fiche commune : {c['nom_commune']} ({d.get('nom_departement', '?')}, "
            f"{c['code_departement']}), code INSEE {code}.",
            self._bdiff([{**f, "nom_commune": c["nom_commune"]} for f in feux]),
        ]
        par_id = self.episodes_par_id
        proches = sorted((par_id[i] for i in episodes if i in par_id), key=_par_rang)
        texte.append(
            "Grands épisodes vus par satellite sur la commune (mailles plus proches de son "
            "centre que de toute autre commune) : "
            + (" ; ".join(_episode_court(e) for e in proches[:NB_EPISODES_FICHE]) or "aucun")
            + "."
        )
        return "\n".join(texte)

    def region(self, code: str, annee: int | None) -> str:
        r = self.regions[code]
        lignes = [
            x
            for x in self.dep_annee
            if x["code_region"] == code and (annee is None or x["annee"] == annee)
        ]
        mailles = sum(x["mailles"] for x in lignes)
        par_dep: dict[str, int] = defaultdict(int)
        for x in lignes:
            par_dep[x["code_departement"]] += x["mailles"]
        quand = f"en {annee}" if annee else self._periode()
        titre = f"année {annee}" if annee else "toute la période"
        texte = [
            f"Fiche région : {r['nom_region']}, {titre}.",
            f"Feux vus par satellite {quand} : {_n(mailles)} mailles-jours, "
            f"{_n(sum(x['detections'] for x in lignes))} détections, densité "
            f"{_n(mailles * 10000 / float(r['superficie_km2']), 1)} mailles-jours pour "
            "10 000 km².",
            "Départements : "
            + (
                " ; ".join(
                    f"{self.deps[c]['nom_departement']} {_n(v)}"
                    for c, v in sorted(par_dep.items(), key=lambda kv: (-kv[1], kv[0]))
                    if c in self.deps and v
                )
                or "aucun feu vu"
            )
            + ".",
        ]
        if annee is None:
            annees: dict[int, int] = defaultdict(int)
            for x in lignes:
                annees[x["annee"]] += x["mailles"]
            texte.append(
                "Mailles-jours par année : "
                + _par_annee({a: _n(v) for a, v in annees.items()})
                + "."
            )
        else:
            mois = self.pub.lignes(
                "select numero_mois, nb_mailles_jours from agg_feux_mois_region "
                "where code_region = ? and annee = ? order by numero_mois",
                [code, annee],
            )
            if mois:
                texte.append(
                    "Mailles-jours par mois : "
                    + " ; ".join(
                        f"{MOIS[m['numero_mois'] - 1]} {_n(m['nb_mailles_jours'])}" for m in mois
                    )
                    + "."
                )
            for s in self.pub.lignes(
                "select instrument, date_debut_saison, date_pic, date_fin_saison "
                "from agg_saison_region_annee "
                "where code_region = ? and annee = ? and est_saison_complete",
                [code, annee],
            ):
                texte.append(
                    f"Saison estivale ({s['instrument']}) : début {s['date_debut_saison']}, "
                    f"pic {s['date_pic']}, fin {s['date_fin_saison']}."
                )
        texte.append(
            self._plus_grands(
                [
                    e
                    for e in self.episodes
                    if e["code_region"] == code and (annee is None or e["annee"] == annee)
                ]
            )
        )
        texte.append(
            self._bdiff(
                [
                    f
                    for f in self.feux
                    if f["code_region"] == code and (annee is None or f["annee"] == annee)
                ],
                par_annee=annee is None,
            )
        )
        return "\n".join(texte)

    def annee(self, annee: int) -> str:
        lignes = [x for x in self.dep_annee if x["annee"] == annee]
        par_region: dict[str, int] = defaultdict(int)
        par_dep: dict[str, int] = defaultdict(int)
        for x in lignes:
            par_region[x["code_region"]] += x["mailles"]
            par_dep[x["code_departement"]] += x["mailles"]

        def classement(valeurs: dict[str, int], noms: dict[str, str], n: int) -> str:
            tri = sorted(valeurs.items(), key=lambda kv: (-kv[1], kv[0]))
            return (
                " ; ".join(f"{noms.get(c, c)} {_n(v)}" for c, v in tri[:n] if v) or "aucun feu vu"
            )

        return "\n".join(
            [
                f"Fiche année {annee}, France.",
                f"Feux vus par satellite : {_n(sum(x['mailles'] for x in lignes))} "
                f"mailles-jours, {_n(sum(x['detections'] for x in lignes))} détections.",
                "Régions : "
                + classement(par_region, {c: r["nom_region"] for c, r in self.regions.items()}, 20)
                + ".",
                "10 départements les plus touchés : "
                + classement(par_dep, {c: d["nom_departement"] for c, d in self.deps.items()}, 10)
                + ".",
                self._plus_grands([e for e in self.episodes if e["annee"] == annee]),
                self._bdiff([f for f in self.feux if f["annee"] == annee], par_annee=False),
            ]
        )


def _ecrire(chemin: Path, donnees: Any) -> int:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    texte = json.dumps(donnees, ensure_ascii=False, separators=(",", ":"))
    chemin.write_text(texte, encoding="utf-8")
    return len(texte.encode())


def ecrire(pub: Publication, dossier: Path) -> dict[str, int]:
    """Écrit toutes les fiches dans `dossier`. Renvoie la taille de chaque fichier."""
    f = Fiches(pub)
    tailles: dict[str, int] = {}

    annees = sorted({x["annee"] for x in f.dep_annee} | {x["annee"] for x in f.feux})
    tailles["annees.json"] = _ecrire(dossier / "annees.json", {a: f.annee(a) for a in annees})

    index_regions: dict[str, str] = {}
    for code, r in f.regions.items():
        if not r["est_metropole"]:
            continue
        index_regions[normaliser(r["nom_region"])] = code
        presentes = sorted(
            {x["annee"] for x in f.dep_annee if x["code_region"] == code}
            | {x["annee"] for x in f.feux if x["code_region"] == code}
        )
        contenu = {"tout": f.region(code, None)} | {str(a): f.region(code, a) for a in presentes}
        tailles[f"regions/{code}.json"] = _ecrire(dossier / "regions" / f"{code}.json", contenu)
    for alias, code in ALIAS_REGIONS.items():
        if code in index_regions.values():
            index_regions[alias] = code

    # Communes touchées : feux déclarés et grands épisodes, rangés par commune.
    feux_commune: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in f.feux:
        if x["code_insee"] in f.communes:
            feux_commune[x["code_insee"]].append(x)
    episodes_commune: dict[str, list[str]] = defaultdict(list)
    for episode_id, communes in f.communes_episodes.items():
        for code, _ in communes:
            episodes_commune[code].append(episode_id)

    index_deps: dict[str, str] = {}
    index_communes: dict[str, list[str]] = defaultdict(list)
    for code, d in f.deps.items():
        if not d["est_metropole"]:
            continue
        index_deps[normaliser(d["nom_departement"])] = code
        touchees = sorted(
            c
            for c in set(feux_commune) | set(episodes_commune)
            if f.communes[c]["code_departement"] == code
        )
        for c in touchees:
            index_communes[normaliser(f.communes[c]["nom_commune"])].append(c)
        contenu_dep: dict[str, Any] = {
            "fiche": f.departement(code),
            # [année, mois, texte], du plus grand épisode au plus petit.
            "episodes": [
                [e["annee"], e["mois"], f.episode(e)]
                for e in f.episodes
                if e["code_departement"] == code
            ],
            "communes": {
                c: f.commune(c, feux_commune.get(c, []), episodes_commune.get(c, []))
                for c in touchees
            },
        }
        tailles[f"departements/{code}.json"] = _ecrire(
            dossier / "departements" / f"{code}.json", contenu_dep
        )

    tailles["index.json"] = _ecrire(
        dossier / "index.json",
        {
            "departements": index_deps,
            "regions": index_regions,
            "communes": dict(sorted(index_communes.items())),
        },
    )
    return tailles
