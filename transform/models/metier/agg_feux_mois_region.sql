-- Couche métier : activité des feux probables par mois et par région.
-- Montre que les feux ont lieu toute l'année, avec des pics différents selon les régions
-- (fin d'hiver dans les Pyrénées, été en Méditerranée...). Base de la « carte de chaleur »
-- région x mois du tableau de bord.
--
-- Une ligne par région et par mois où il y a eu au moins un feu probable. nb_jours_couverts
-- dit combien de jours du mois ont été collectés : un mois incomplet n'est pas comparable.

with mois_region as (

    select
        code_region,
        cast(date_trunc('month', date_acquisition) as date) as mois,
        sum(nb_mailles_feu) as nb_mailles_jours,
        sum(nb_detections) as nb_detections,
        count(distinct date_acquisition) as nb_jours_avec_feu
    from {{ ref('agg_feux_jour_departement') }}
    group by code_region, cast(date_trunc('month', date_acquisition) as date)

),

couverture as (

    select cast(date_trunc('month', jour) as date) as mois, count(*) as nb_jours_couverts
    from ({{ jours_couverts() }}) as j
    group by cast(date_trunc('month', jour) as date)

)

select
    m.code_region || '-' || strftime(m.mois, '%Y-%m') as region_mois_id,
    m.code_region,
    year(m.mois) as annee,
    month(m.mois) as numero_mois,
    m.mois,
    m.nb_mailles_jours,
    m.nb_detections,
    m.nb_jours_avec_feu,
    coalesce(c.nb_jours_couverts, 0) as nb_jours_couverts,
    coalesce(c.nb_jours_couverts, 0) >= dayofmonth(last_day(m.mois)) as est_mois_complet
from mois_region as m
left join couverture as c using (mois)
