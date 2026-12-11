-- Couche nettoyée : contours des communes citées par la BDIFF, en Lambert-93 (mètres) pour
-- mesurer des distances, avec leur rectangle englobant en degrés pour un préfiltre rapide.

{{ config(materialized='table') }}

with geo as (

    select
        code as code_commune,
        nom as nom_commune,
        code_departement,
        ST_GeomFromGeoJSON(geometrie_geojson) as geometrie
    from {{ source('referentiel', 'ref_communes') }}

)

select
    code_commune,
    nom_commune,
    code_departement,
    ST_Transform(geometrie, 'EPSG:4326', 'EPSG:2154', always_xy := true) as geometrie_l93,
    ST_XMin(geometrie) as longitude_min,
    ST_XMax(geometrie) as longitude_max,
    ST_YMin(geometrie) as latitude_min,
    ST_YMax(geometrie) as latitude_max
from geo
