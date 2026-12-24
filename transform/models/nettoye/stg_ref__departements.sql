-- Couche nettoyée : contours des départements, convertis en géométries exploitables.
-- Matérialisé en table : la conversion GeoJSON -> géométrie et le calcul de surface
-- ne doivent pas être refaits à chaque requête (le rattachement spatial s'en sert).

{{ config(materialized='table') }}

with source as (

    select * from {{ source('referentiel', 'ref_departements') }}
    -- Le fichier contient aussi les collectivités d'outre-mer (Saint-Pierre-et-Miquelon,
    -- Saint-Barthélemy, Saint-Martin, Wallis-et-Futuna, Polynésie, Nouvelle-Calédonie, TAAF,
    -- Clipperton) : ce ne sont pas des départements et elles n'appartiennent à aucune région.
    -- On garde les 96 départements métropolitains (codes à 2 caractères, dont 2A et 2B)
    -- et les 5 départements d'outre-mer.
    -- En Australie, le tri des régions NRM est déjà fait au chargement.
    where '{{ pays() }}' = 'australie'
        or length(code) = 2 or code in ('971', '972', '973', '974', '976')

),

geo as (

    select
        code as code_departement,
        nom as nom_departement,
        code_region,
        '{{ pays() }}' = 'australie' or length(code) = 2 as est_metropole,
        ST_GeomFromGeoJSON(geometrie_geojson) as geometrie,
        source_url,
        loaded_at as charge_le
    from source

)

select
    *,
    -- Rectangle englobant : un filtre de comparaison simple, qui écarte d'emblée la plupart
    -- des départements avant le test « point dans polygone » (millions de points sur 25 ans).
    ST_XMin(geometrie) as longitude_min,
    ST_XMax(geometrie) as longitude_max,
    ST_YMin(geometrie) as latitude_min,
    ST_YMax(geometrie) as latitude_max,
    -- Surface en projection Lambert-93 (EPSG:2154), la projection légale en métropole.
    -- Elle n'est pas valable outre-mer, d'où le NULL (hors de l'emprise actuelle de toute façon).
    -- Australie : projection équivalente nationale (GDA94 / Australian Albers, EPSG:3577).
    case
        when est_metropole then
            round(ST_Area(ST_Transform(
                geometrie, 'EPSG:4326',
                '{{ "EPSG:3577" if pays() == "australie" else "EPSG:2154" }}', always_xy := true
            )) / 1e6, 1)
    end as superficie_km2
from geo
