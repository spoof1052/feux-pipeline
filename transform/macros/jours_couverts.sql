{# Jours réellement couverts par au moins une fenêtre d'ingestion réussie.
   Sert à savoir si une période (une saison, un mois) est complète et donc comparable. #}
{% macro jours_couverts() %}
    select distinct cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date)
        as jour
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success'
{% endmacro %}
