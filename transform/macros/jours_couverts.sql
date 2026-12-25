{# Jours réellement couverts par au moins une fenêtre d'ingestion réussie.
   Sert à savoir si une période (une saison, un mois) est complète et donc comparable.
   `instrument` (MODIS, VIIRS) : ne compter que les fenêtres des produits de cet instrument,
   et renvoyer aussi la colonne instrument.
   `observes` : retirer les jours où le satellite n'a rien envoyé. #}
{% macro jours_couverts(par_instrument=false, observes=false) %}
    select distinct
        {% if par_instrument -%}
        case
            when source like 'VIIRS%' then 'VIIRS'
            when source like 'MODIS%' then 'MODIS'
            when source like 'LANDSAT%' then 'LANDSAT'
        end as instrument,
        {% endif -%}
        cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date) as jour
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success'
    {%- if observes %}
    except
    select jour from {{ ref('int_jours_sans_satellite') }}
    {%- endif %}
{% endmacro %}
