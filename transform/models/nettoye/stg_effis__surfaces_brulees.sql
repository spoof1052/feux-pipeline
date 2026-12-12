-- Couche nettoyée : surfaces brûlées EFFIS en France, en Lambert-93 (mètres) pour mesurer
-- des distances, avec leur rectangle englobant en degrés pour un préfiltre rapide.
--
-- Les dates EFFIS sont celles des images où la cicatrice apparaît puis grandit : elles
-- encadrent le feu, sans donner l'heure de départ ni d'extinction.

{{ config(materialized='table') }}

with geo as (

    select
        id as surface_id,
        cast(debut_le as date) as date_debut,
        cast(coalesce(fin_le, debut_le) as date) as date_fin_brute,
        province,
        commune,
        surface_ha,
        classe,
        ST_GeomFromGeoJSON(geometrie_geojson) as geometrie
    from {{ source('effis', 'effis_surfaces_brulees') }}

)

select
    surface_id,
    date_debut,
    greatest(date_debut, date_fin_brute) as date_fin,
    province,
    commune,
    surface_ha,
    classe,
    ST_Transform(geometrie, 'EPSG:4326', 'EPSG:2154', always_xy := true) as geometrie_l93,
    ST_XMin(geometrie) as longitude_min,
    ST_XMax(geometrie) as longitude_max,
    ST_YMin(geometrie) as latitude_min,
    ST_YMax(geometrie) as latitude_max
from geo
