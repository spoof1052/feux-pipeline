"""Observabilité : garder la trace de chaque exécution, et la raconter.

Trois questions auxquelles on doit pouvoir répondre sans ouvrir les journaux :
1. Le pipeline a-t-il tourné, et jusqu'où est-il allé ? (`meta.pipeline_etapes`)
2. Quels contrôles ont réussi, alerté ou échoué, et depuis quand ? (`meta.resultats_dbt`)
3. Les données sont-elles à jour, et les capteurs envoient-ils encore ? (modèles dbt du
   schéma `observabilite`, publiés avec les autres tables et affichés sur le site)

Chaque étape s'enregistre elle-même, au début (statut « en cours ») puis à la fin. Une
étape restée « en cours » signale un arrêt brutal (machine coupée, délai dépassé).

`feux-rapport` écrit le résumé de la dernière exécution en Markdown : GitHub Actions
l'affiche sur la page du run, et le même texte sert de corps à l'issue d'alerte.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, load_settings, masquer_secrets

log = logging.getLogger("feux_pipeline.observabilite")

# Statuts d'une étape. « bloque » : un contrôle a fait son travail et arrêté la publication ;
# « echec » : une erreur inattendue (réseau, bug, base illisible).
EN_COURS, SUCCES, AVERTISSEMENT, BLOQUE, ECHEC = (
    "en cours",
    "succes",
    "avertissement",
    "bloque",
    "echec",
)
STATUTS = (EN_COURS, SUCCES, AVERTISSEMENT, BLOQUE, ECHEC)


def _maintenant() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def enregistrer_etape(
    db_path: Path,
    run_id: str,
    etape: str,
    *,
    debut: datetime,
    statut: str,
    fin: datetime | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Crée ou met à jour la ligne (run_id, etape)."""
    if statut not in STATUTS:
        raise ValueError(f"statut inconnu : {statut}")
    con = storage.connect(db_path)
    try:
        con.execute(
            """
            insert into meta.pipeline_etapes (run_id, etape, debut, fin, statut, details)
            values (?, ?, ?, ?, ?, ?)
            on conflict (run_id, etape) do update set
                fin = excluded.fin, statut = excluded.statut, details = excluded.details
            """,
            [
                run_id,
                etape,
                debut,
                fin,
                statut,
                # Les détails sont publiés (page Santé, release) : aucun secret ne doit y passer.
                masquer_secrets(json.dumps(details, ensure_ascii=False, default=str))
                if details
                else None,
            ],
        )
    finally:
        con.close()


@dataclass
class Etape:
    """Ce que le code de l'étape peut préciser avant la fin : statut et détails."""

    statut: str = SUCCES
    details: dict[str, Any] = field(default_factory=dict)


@contextmanager
def etape(db_path: Path, run_id: str, nom: str) -> Iterator[Etape]:
    """Enregistre une étape : « en cours » à l'entrée, puis son statut final.

    Une exception non rattrapée est enregistrée comme « echec » (avec son message), puis
    relancée : l'observabilité ne doit jamais masquer une erreur.
    """
    debut = _maintenant()
    enregistrer_etape(db_path, run_id, nom, debut=debut, statut=EN_COURS)
    suivi = Etape()
    try:
        yield suivi
    except BaseException as exc:
        statut = suivi.statut if suivi.statut in (BLOQUE, ECHEC) else ECHEC
        details = {**suivi.details, "erreur": str(exc)[:1000] or type(exc).__name__}
        enregistrer_etape(
            db_path, run_id, nom, debut=debut, fin=_maintenant(), statut=statut, details=details
        )
        raise
    enregistrer_etape(
        db_path,
        run_id,
        nom,
        debut=debut,
        fin=_maintenant(),
        statut=suivi.statut,
        details=suivi.details,
    )


def enregistrer_resultats_dbt(db_path: Path, run_id: str, run_results: dict[str, Any]) -> int:
    """Copie le fichier run_results.json de dbt dans meta.resultats_dbt."""
    genere_le = run_results.get("metadata", {}).get("generated_at")
    execute_le = (
        datetime.fromisoformat(genere_le.replace("Z", "+00:00")).astimezone(UTC)
        if genere_le
        else datetime.now(UTC)
    ).replace(tzinfo=None)
    lignes: dict[str, list[Any]] = {}  # par unique_id : un nœud n'apparaît qu'une fois par run
    for r in run_results.get("results", []):
        unique_id = r.get("unique_id") or "?"
        # model.feux.<nom>, test.feux.<nom>.<empreinte>, unit_test.feux.<modèle>.<nom>
        morceaux = unique_id.split(".")
        type_noeud = morceaux[0]
        nom = morceaux[-1] if type_noeud == "unit_test" or len(morceaux) < 3 else morceaux[2]
        lignes[unique_id] = [
            run_id,
            execute_le,
            unique_id,
            type_noeud,
            nom,
            str(r.get("status")).lower(),
            r.get("failures"),
            r.get("execution_time"),
            masquer_secrets(r.get("message") or "")[:500] or None,
        ]
    con = storage.connect(db_path)
    try:
        con.execute("begin transaction")
        try:
            con.execute("delete from meta.resultats_dbt where run_id = ?", [run_id])
            if lignes:
                con.executemany(
                    "insert into meta.resultats_dbt values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    list(lignes.values()),
                )
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise
    finally:
        con.close()
    return len(lignes)


# --- Rapport ------------------------------------------------------------------------------

LIBELLES = {
    EN_COURS: "⏳ en cours (interrompue ?)",
    SUCCES: "✅ succès",
    AVERTISSEMENT: "⚠️ avertissement",
    BLOQUE: "⛔ bloquée par un contrôle",
    ECHEC: "❌ échec",
}


def _duree(debut: datetime, fin: datetime | None) -> str:
    if fin is None:
        return "?"
    secondes = (fin - debut).total_seconds()
    return f"{secondes:.0f} s" if secondes < 120 else f"{secondes / 60:.1f} min"


def rapport(db_path: Path, run_id: str | None = None) -> str:
    """Résumé Markdown d'une exécution (la plus récente par défaut)."""
    con = storage.connect(db_path)
    try:
        if run_id is None:
            ligne = con.execute(
                "select run_id from meta.pipeline_etapes group by run_id order by min(debut) desc "
                "limit 1"
            ).fetchone()
            if ligne is None:
                return "## Pipeline quotidien\n\nAucune exécution enregistrée.\n"
            run_id = ligne[0]
        etapes = con.execute(
            "select etape, debut, fin, statut, details from meta.pipeline_etapes "
            "where run_id = ? order by debut",
            [run_id],
        ).fetchall()
        controles = con.execute(
            """
            select statut, count(*) from meta.resultats_dbt
            where run_id = ? and type_noeud in ('test', 'unit_test')
            group by statut order by statut
            """,
            [run_id],
        ).fetchall()
        problemes = con.execute(
            """
            select statut, nom, nb_echecs, message from meta.resultats_dbt
            where run_id = ? and statut in ('warn', 'fail', 'error')
            order by statut desc, nom
            """,
            [run_id],
        ).fetchall()
        donnees = storage.scalaire(
            con,
            """
            select max(strptime(acq_date || lpad(acq_time, 4, '0'), '%Y-%m-%d%H%M'))
            from raw.firms_detections
            """,
        )
    finally:
        con.close()

    statuts = [e[3] for e in etapes]
    verdict = next((s for s in (ECHEC, BLOQUE, EN_COURS, AVERTISSEMENT) if s in statuts), SUCCES)
    debut = min(e[1] for e in etapes)
    fins = [e[2] for e in etapes if e[2] is not None]
    duree = _duree(debut, max(fins, default=None))
    lignes = [
        "## Pipeline quotidien",
        "",
        f"**Exécution `{run_id}`** : {LIBELLES[verdict]}, "
        f"démarrée le {debut:%d/%m/%Y à %H:%M} UTC, durée {duree}.",
        "",
        "| Étape | Statut | Durée | Détails |",
        "|---|---|---|---|",
    ]
    for nom, e_debut, e_fin, statut, details in etapes:
        infos = json.loads(details) if details else {}
        texte = ", ".join(f"{k} : {v}" for k, v in infos.items()).replace("|", "/")
        lignes.append(f"| {nom} | {LIBELLES[statut]} | {_duree(e_debut, e_fin)} | {texte} |")
    if controles:
        compte = ", ".join(f"{n} {s}" for s, n in controles)
        lignes += ["", f"**Contrôles dbt** : {compte}."]
    if problemes:
        lignes += ["", "| Contrôle | Statut | Lignes en cause | Message |", "|---|---|---|---|"]
        for statut, nom, nb, message in problemes:
            msg = (message or "").replace("|", "/").replace("\n", " ")[:200]
            lignes.append(f"| `{nom}` | {statut} | {nb if nb is not None else ''} | {msg} |")
    if donnees is not None:
        age = (_maintenant() - donnees).total_seconds() / 3600
        lignes += [
            "",
            f"**Détection la plus récente** : {donnees:%d/%m/%Y %H:%M} UTC (il y a {age:.0f} h).",
        ]
    return "\n".join(lignes) + "\n"


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Résumé Markdown de la dernière exécution")
    parser.add_argument("--run-id", help="exécution à résumer (par défaut : la plus récente)")
    parser.add_argument("--sortie", type=Path, help="fichier où écrire (sinon : écran)")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    if not settings.duckdb_path.exists():
        texte = "## Pipeline quotidien\n\nAucune base : le pipeline n'a pas démarré.\n"
    else:
        texte = rapport(settings.duckdb_path, args.run_id)
    texte = masquer_secrets(texte)  # le rapport est affiché sur GitHub et dans l'issue
    if args.sortie:
        args.sortie.write_text(texte, encoding="utf-8")
    else:
        print(texte)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
