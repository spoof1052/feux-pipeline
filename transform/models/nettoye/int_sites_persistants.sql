-- Couche nettoyée, étape 3 : repérer les sources de chaleur persistantes.
--
-- Un point chaud n'est pas toujours un feu de végétation : hauts-fourneaux, raffineries,
-- torchères, centrales... chauffent au même endroit toute l'année. Un vrai feu, lui, ne
-- brûle pas le même kilomètre carré à plusieurs reprises sur des semaines.
-- Règle : une maille vue chaude au moins `site_persistant_min_jours` jours distincts,
-- répartis sur au moins `site_persistant_min_etendue_jours` jours, est une source persistante.
--
-- Recalculé en entier à chaque fois : chaque nouvelle journée peut changer le verdict
-- d'une maille (et donc de ses anciennes détections). La table reste petite (une ligne par maille).

{{ config(materialized='table') }}

with par_maille as (

    select
        maille_id,
        count(*) as nb_detections,
        count(distinct date_acquisition) as nb_jours_distincts,
        min(date_acquisition) as premiere_detection,
        max(date_acquisition) as derniere_detection,
        avg(latitude) as latitude_moyenne,
        avg(longitude) as longitude_moyenne,
        any_value(code_departement) as code_departement
    from {{ ref('int_detections_localisees') }}
    group by maille_id

)

select
    *,
    date_diff('day', premiere_detection, derniere_detection) as etendue_jours,
    nb_jours_distincts >= {{ var('site_persistant_min_jours') }}
        and date_diff('day', premiere_detection, derniere_detection)
            >= {{ var('site_persistant_min_etendue_jours') }}
        as est_site_persistant
from par_maille
