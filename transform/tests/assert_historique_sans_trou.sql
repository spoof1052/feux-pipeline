-- Alerte (non bloquante) sur chaque fenêtre en échec qu'aucune autre n'a rechargée depuis :
-- `feux-ingest` la redemande cinq fois, puis abandonne. À relancer avec `feux-historique`.

{{ config(severity='warn') }}

with jours as (

    select
        source, status, window_start, window_end,
        cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date) as jour
    from {{ source('meta', 'ingestion_windows') }}

)

select distinct e.source, e.window_start, e.window_end
from jours as e
where e.status = 'failed' and not exists (
    select 1 from jours as s
    where s.status = 'success' and s.source = e.source and s.jour = e.jour
)
