-- Couche nettoyée, étape 3 : repérer les sources de chaleur qui ne sont pas des feux.
--
-- Un point chaud n'est pas toujours un feu de végétation : hauts-fourneaux, raffineries,
-- torchères, centrales... chauffent au même endroit toute l'année. Deux règles :
--
-- 1. Statistique : une maille vue chaude au moins `site_persistant_min_jours` jours distincts,
--    répartis sur au moins `site_persistant_min_etendue_jours` jours. Un vrai feu ne brûle
--    pas le même kilomètre carré à plusieurs reprises sur des semaines. Il faut un mois
--    d'historique pour qu'elle se déclenche.
-- 2. Registre : une maille à moins de `site_industriel_distance_km` km d'un établissement du
--    Registre des émissions polluantes (IREP), vue chaude au moins `site_industriel_min_jours`
--    jours. Elle repère une aciérie dès ses premiers jours, sans écarter un feu isolé près
--    d'une usine.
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

),

-- Établissement industriel le plus proche de chaque maille (distance approchée, en km :
-- largement assez précise à moins de quelques kilomètres). Le filtre sur la latitude
-- évite de comparer chaque maille à tous les établissements de France.
proches as (

    select
        m.maille_id,
        arg_min(s.nom, d.distance_km) as site_industriel_proche,
        min(d.distance_km) as distance_site_industriel_km
    from par_maille as m
    inner join {{ ref('stg_ref__sites_industriels') }} as s
        on abs(s.latitude - m.latitude_moyenne) < 0.05
    cross join lateral (
        select sqrt(
            pow((s.latitude - m.latitude_moyenne) * 111.32, 2)
            + pow(
                (s.longitude - m.longitude_moyenne)
                * 111.32 * cos(radians(m.latitude_moyenne)),
                2
            )
        ) as distance_km
    ) as d
    group by m.maille_id

),

verdicts as (

    select
        m.*,
        date_diff('day', m.premiere_detection, m.derniere_detection) as etendue_jours,
        p.site_industriel_proche,
        round(p.distance_site_industriel_km, 2) as distance_site_industriel_km,
        m.nb_jours_distincts >= {{ var('site_persistant_min_jours') }}
            and date_diff('day', m.premiere_detection, m.derniere_detection)
                >= {{ var('site_persistant_min_etendue_jours') }}
            as est_persistant_statistique,
        coalesce(
            p.distance_site_industriel_km <= {{ var('site_industriel_distance_km') }}
            and m.nb_jours_distincts >= {{ var('site_industriel_min_jours') }},
            false
        ) as est_site_industriel
    from par_maille as m
    left join proches as p using (maille_id)

)

select
    *,
    est_persistant_statistique or est_site_industriel as est_site_persistant
from verdicts
