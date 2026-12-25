#!/usr/bin/env bash
# Alertes par issue GitHub (le propriétaire est prévenu par e-mail). Aucun service tiers.
#
#   alerte.sh bilan <étiquette> <titre> <success|failure> <effet> [rapport.md]
#       ouvre l'issue au premier échec, la complète ensuite, la ferme quand tout réussit.
#   alerte.sh retard <workflow.yml> <étiquette> <titre>
#       même alerte si ce workflow n'a pas réussi depuis 36 h (une exécution qui ne démarre
#       pas ne peut pas le signaler elle-même : c'est l'autre pays qui regarde).
#
# LIEN : adresse de l'exécution. PROPRIETAIRE : compte à prévenir. GH_REPO : dépôt.
set -euo pipefail

RETARD_MAX_H=36

ouvrir() { # étiquette, titre, fichier du message
  local ouverte
  gh label create "$1" --color B60205 --description "Ouverte et fermée automatiquement" 2> /dev/null || true
  ouverte=$(gh issue list --label "$1" --state open --json number --jq '.[0].number // empty')
  if [ -n "$ouverte" ]; then
    gh issue comment "$ouverte" --body-file "$3"
  else
    gh issue create --label "$1" --title "$2" --body-file "$3"
  fi
}

bilan() {
  local ouverte
  if [ "$3" = success ]; then
    ouverte=$(gh issue list --label "$1" --state open --json number --jq '.[0].number // empty')
    if [ -n "$ouverte" ]; then gh issue close "$ouverte" --comment "Rétabli : $LIEN"; fi
    return 0
  fi
  { echo "@$PROPRIETAIRE, l'exécution $LIEN a échoué. $4"; echo; cat "${5:-/dev/null}"; } > alerte.md
  ouvrir "$1" "$2" alerte.md
}

retard() {
  local derniere age essai
  # Une panne de l'API ne doit pas faire échouer un pipeline réussi : on renonce avec un avertissement.
  for essai in 1 2 3; do
    if derniere=$(gh run list --workflow "$1" --status success --limit 1 --json updatedAt --jq '.[0].updatedAt // empty'); then break; fi
    if ((essai == 3)); then echo "::warning::$1 : API GitHub injoignable, retard non vérifié."; return 0; fi
    sleep $((${PAUSE:-10} * essai))
  done
  if [ -z "$derniere" ]; then echo "$1 : aucune réussite connue."; return 0; fi
  age=$((($(date +%s) - $(date -d "$derniere" +%s)) / 3600))
  echo "$1 : dernière réussite il y a $age h."
  if ((age <= RETARD_MAX_H)); then return 0; fi
  echo "@$PROPRIETAIRE, « $1 » n'a pas réussi depuis $age h. GitHub a pu retarder ou suspendre la tâche programmée : voir l'onglet Actions." > alerte.md
  ouvrir "$2" "$3" alerte.md
}

case "${1:-}" in
  bilan | retard) "$@" ;;
  *) echo "Usage : alerte.sh bilan|retard ..." >&2; exit 2 ;;
esac
