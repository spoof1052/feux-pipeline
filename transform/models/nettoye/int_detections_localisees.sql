-- Couche nettoyée, étape 2 : rattacher chaque détection à un département (point dans polygone)
-- et à une maille de la grille.
--
-- Incrémental : le test spatial est l'opération la plus coûteuse du pipeline (et le sera
-- encore plus à l'échelle du monde). On ne traite donc que les détections arrivées depuis
-- la dernière exécution. Si le référentiel des départements change :
--   uv run feux-transform build --full-refresh

{{
    config(
        materialized='incremental',
        unique_key='detection_id',
        on_schema_change='append_new_columns'
    )
}}

with detections as (

    select * from {{ ref('stg_firms__detections') }}
    where latitude is not null and longitude is not null
    {% if is_incremental() %}
        and ingere_le > (select coalesce(max(ingere_le), timestamp '1900-01-01') from {{ this }})
    {% endif %}

),

departements as (

    select
        code_departement, code_region, geometrie,
        longitude_min, longitude_max, latitude_min, latitude_max
    from {{ ref('stg_ref__departements') }}

),

localisees as (

    select
        d.*,
        dep.code_departement,
        dep.code_region
    from detections as d
    left join departements as dep
        -- Rectangle englobant d'abord (comparaisons simples), polygone ensuite.
        on d.longitude between dep.longitude_min and dep.longitude_max
        and d.latitude between dep.latitude_min and dep.latitude_max
        -- GeoJSON est en (longitude, latitude) : x = longitude.
        and ST_Contains(dep.geometrie, ST_Point(d.longitude, d.latitude))
    -- Un point pile sur une frontière peut toucher deux départements : on n'en garde qu'un.
    qualify row_number() over (
        partition by d.detection_id order by dep.code_departement nulls last
    ) = 1

)

select
    *,
    code_departement is not null as est_en_france,
    -- Identifiant de maille : indices de ligne et de colonne dans la grille.
    cast(floor(latitude / {{ var('taille_maille_deg') }}) as bigint) || '_'
        || cast(floor(longitude / {{ var('taille_maille_deg') }}) as bigint) as maille_id
from localisees
