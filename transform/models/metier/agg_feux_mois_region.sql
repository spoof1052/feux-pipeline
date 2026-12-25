-- Couche métier : activité des feux probables par mois et par région.
-- Montre que les feux ont lieu toute l'année, avec des pics différents selon les régions
-- (fin d'hiver dans les Pyrénées, été en Méditerranée...). Base de la « carte de chaleur »
-- région x mois du tableau de bord.
--
-- Une ligne par région et par mois où il y a eu au moins un feu probable. nb_jours_couverts
-- dit combien de jours du mois ont été observés : un mois incomplet n'est pas comparable. En
-- Australie, un mois entièrement collecté reste complet même si le satellite s'est tu quelques
-- jours (juillet 2023) : ces jours manquent pour toujours, et le site le signale.
-- Les mailles-jours d'écobuages, de brûlages agricoles et de brûlages isolés (type_feu de
-- leur épisode) sont comptées à part, pour pouvoir les retirer du total.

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

par_type as (

    select
        m.code_region,
        cast(date_trunc('month', m.date_acquisition) as date) as mois,
        count(*) filter (where e.type_feu = 'écobuage') as nb_mailles_jours_ecobuage,
        count(*) filter (where e.type_feu = 'agricole') as nb_mailles_jours_agricole,
        count(*) filter (where e.type_feu = 'brûlage isolé') as nb_mailles_jours_brulage_isole
    from {{ ref('fct_mailles_jours') }} as m
    inner join {{ ref('agg_episodes') }} as e using (episode_id)
    group by all

),

couverture as (

    select
        cast(date_trunc('month', c.jour) as date) as mois,
        count(o.jour) as nb_jours_couverts,
        count(*) as nb_jours_collectes
    from ({{ jours_couverts() }}) as c
    left join ({{ jours_couverts(observes=true) }}) as o using (jour)
    group by all

)

select
    m.code_region || '-' || strftime(m.mois, '%Y-%m') as region_mois_id,
    m.code_region,
    year(m.mois) as annee,
    month(m.mois) as numero_mois,
    m.mois,
    m.nb_mailles_jours,
    coalesce(t.nb_mailles_jours_ecobuage, 0) as nb_mailles_jours_ecobuage,
    coalesce(t.nb_mailles_jours_agricole, 0) as nb_mailles_jours_agricole,
    coalesce(t.nb_mailles_jours_brulage_isole, 0) as nb_mailles_jours_brulage_isole,
    m.nb_detections,
    m.nb_jours_avec_feu,
    coalesce(c.nb_jours_couverts, 0) as nb_jours_couverts,
    coalesce(c.nb_jours_collectes, 0) >= dayofmonth(last_day(m.mois)) as est_mois_complet
from mois_region as m
left join par_type as t using (code_region, mois)
left join couverture as c using (mois)
