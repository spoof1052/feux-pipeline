-- Cohérence entre agrégats : le total mensuel par région doit égaler le total quotidien
-- par département, en détections comme en mailles-jours.

with jour as (
    select
        coalesce(sum(nb_detections), 0) as detections,
        coalesce(sum(nb_mailles_feu), 0) as mailles
    from {{ ref('agg_feux_jour_departement') }}
),

mois as (
    select
        coalesce(sum(nb_detections), 0) as detections,
        coalesce(sum(nb_mailles_jours), 0) as mailles
    from {{ ref('agg_feux_mois_region') }}
)

select *
from jour, mois
where jour.detections <> mois.detections or jour.mailles <> mois.mailles
