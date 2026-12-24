#!/usr/bin/env bash
# La base DuckDB entre deux exécutions : deux copies dans la release, écrites à tour de rôle.
# Écraser un fichier de release, c'est le supprimer puis l'envoyer : avec une seule copie,
# un envoi coupé perdrait la base. Ici, la copie la plus récente n'est jamais touchée.
#
#   base.sh restaurer      -> data/feux.duckdb
#   base.sh sauvegarder
#
# BASE : fichier à restaurer ou à sauvegarder (data/feux.duckdb par défaut).
# NIVEAU_GZIP : 9 par défaut ; 1 pour l'Australie, où 9 prendrait plusieurs minutes de plus.
set -euo pipefail

COPIES=(feux.duckdb.gz feux-2.duckdb.gz)
ESSAIS=4
BASE="${BASE:-data/feux.duckdb}"
PAUSE="${PAUSE:-15}" # secondes, multipliées par le numéro de l'essai

# Copies entièrement envoyées, de la plus récente à la plus ancienne.
lister() {
  gh release view "$RELEASE_TAG" --json assets --jq '[.assets[]
    | select(.state == "uploaded" and (.name | IN("feux.duckdb.gz", "feux-2.duckdb.gz")))]
    | sort_by(.updatedAt) | reverse | .[].name'
}

# Un échec réseau n'est jamais pris pour « pas de copie » : la commande est retentée,
# puis le script s'arrête en erreur.
insister() {
  local essai
  for ((essai = 1; essai <= ESSAIS; essai++)); do
    if "$@"; then return 0; fi
    echo "Essai $essai : échec de « $1 »." >&2
    if ((essai < ESSAIS)); then sleep $((PAUSE * essai)); fi
  done
  return 1
}

telecharger() {
  rm -f "data/$1"
  gh release download "$RELEASE_TAG" --pattern "$1" --dir data && gunzip -t "data/$1"
}

envoyer() { gh release upload "$RELEASE_TAG" "$1" --clobber; }

restaurer() {
  local liste copie
  mkdir -p data "$(dirname "$BASE")"
  liste=$(insister lister) || { echo "::error::Release illisible."; exit 1; }
  if [ -z "$liste" ]; then
    echo "::error::La release n'a aucune copie de la base."
    exit 1
  fi
  for copie in $liste; do
    if insister telecharger "$copie"; then
      gunzip -c "data/$copie" > "$BASE"
      rm "data/$copie"
      echo "Base restaurée depuis $copie : $(du -h "$BASE" | cut -f1)"
      return 0
    fi
    echo "::warning::Copie $copie illisible, essai de la précédente."
  done
  echo "::error::Aucune copie de la base n'a pu être restaurée."
  exit 1
}

sauvegarder() {
  local liste cible
  liste=$(insister lister) || { echo "::error::Release illisible."; exit 1; }
  cible=${COPIES[0]}
  if [ "$(head -n 1 <<< "$liste")" = "$cible" ]; then cible=${COPIES[1]}; fi
  gzip "-${NIVEAU_GZIP:-9}" -c "$BASE" > "$cible"
  insister envoyer "$cible" || { echo "::error::Envoi de la base impossible."; exit 1; }
  echo "Sauvegarde dans $cible : $(du -h "$cible" | cut -f1)"
}

case "${1:-}" in
  restaurer | sauvegarder) "$1" ;;
  *) echo "Usage : base.sh restaurer|sauvegarder" >&2; exit 2 ;;
esac
