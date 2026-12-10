-- Couche nettoyée : contours des départements, convertis en géométries exploitables.
-- Matérialisé en table : la conversion GeoJSON -> géométrie et le calcul de surface
-- ne doivent pas être refaits à chaque requête (le rattachement spatial s'en sert).

{{ config(materialized='table') }}

with source as (

    select * from {{ source('referentiel', 'ref_departements') }}

),

geo as (

    select
        code as code_departement,
        nom as nom_departement,
        code_region,
        code not like '97%' as est_metropole,
        ST_GeomFromGeoJSON(geometrie_geojson) as geometrie,
        source_url,
        loaded_at as charge_le
    from source

)

select
    *,
    -- Surface en projection Lambert-93 (EPSG:2154), la projection légale en métropole.
    -- Elle n'est pas valable outre-mer, d'où le NULL (hors de l'emprise actuelle de toute façon).
    case
        when est_metropole then
            round(ST_Area(ST_Transform(geometrie, 'EPSG:4326', 'EPSG:2154', always_xy := true))
                / 1e6, 1)
    end as superficie_km2
from geo
