-- Cohérence : chaque feu probable appartient à exactement une maille-jour et à un épisode.
-- Les totaux par épisode doivent donc égaler le total des feux probables.

with faits as (
    select
        count(*) as detections,
        count(distinct (maille_id, date_acquisition)) as mailles_jours
    from {{ ref('fct_detections') }}
    where est_feu_probable
),

episodes as (
    select
        coalesce(sum(nb_detections), 0) as detections,
        coalesce(sum(nb_mailles_jours), 0) as mailles_jours
    from {{ ref('agg_episodes') }}
)

select *
from faits, episodes
where faits.detections <> episodes.detections
    or faits.mailles_jours <> episodes.mailles_jours
