-- Alerte (non bloquante) si la dernière exécution d'ingestion n'a pas entièrement réussi.
-- Les données déjà chargées restent valables : c'est la fraîcheur qui bloque si le
-- problème dure.

{{ config(severity='warn') }}

select run_id, started_at, status, windows_failed, error
from {{ source('meta', 'ingestion_runs') }}
where status <> 'running' and {{ est_ingestion_quotidienne() }}
qualify row_number() over (order by started_at desc) = 1
    and status <> 'success'
