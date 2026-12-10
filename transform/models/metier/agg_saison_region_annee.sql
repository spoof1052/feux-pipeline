-- Couche métier : la saison des feux, par région et par année.
-- Répond à « la saison commence-t-elle plus tôt ? ».
--
-- Le premier feu de l'année est trop sensible à un événement isolé (un brûlage en janvier).
-- On définit donc le début de saison comme le jour où la région atteint 10 % de son total
-- annuel de mailles en feu, et la fin comme le jour des 90 % (seuils réglables dans
-- dbt_project.yml). Seul VIIRS est utilisé, pour ne pas mélanger des résolutions différentes.
--
-- Une année n'est comparable que si elle est entièrement couverte par l'ingestion :
-- d'où nb_jours_couverts et est_annee_complete, calculés à partir de l'historique des fenêtres.

with jour_region as (

    select
        code_region,
        date_acquisition,
        annee,
        count(distinct maille_id) as nb_mailles_feu
    from {{ ref('fct_detections') }}
    where est_feu_probable and instrument = 'VIIRS'
    group by code_region, date_acquisition, annee

),

cumul as (

    select
        *,
        sum(nb_mailles_feu) over (
            partition by code_region, annee order by date_acquisition
            rows between unbounded preceding and current row
        ) as cumul_mailles,
        sum(nb_mailles_feu) over (partition by code_region, annee) as total_mailles
    from jour_region

),

saison as (

    select
        code_region,
        annee,
        any_value(total_mailles) as nb_mailles_feu,
        count(*) as nb_jours_avec_feu,
        min(date_acquisition) as premier_jour_feu,
        min(date_acquisition) filter (
            where cumul_mailles >= {{ var('saison_seuil_debut') }} * total_mailles
        ) as date_debut_saison,
        min(date_acquisition) filter (
            where cumul_mailles >= {{ var('saison_seuil_fin') }} * total_mailles
        ) as date_fin_saison,
        arg_max(date_acquisition, nb_mailles_feu) as date_pic
    from cumul
    group by code_region, annee

),

-- Journées réellement couvertes par au moins une fenêtre d'ingestion réussie.
jours_couverts as (

    select distinct cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date)
        as jour
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success'

),

couverture as (

    select year(jour) as annee, count(*) as nb_jours_couverts
    from jours_couverts
    group by year(jour)

)

select
    s.code_region || '-' || s.annee as region_annee_id,
    s.code_region,
    s.annee,
    s.nb_mailles_feu,
    s.nb_jours_avec_feu,
    s.premier_jour_feu,
    s.date_debut_saison,
    dayofyear(s.date_debut_saison) as jour_debut_saison,
    s.date_fin_saison,
    dayofyear(s.date_fin_saison) as jour_fin_saison,
    s.date_pic,
    coalesce(c.nb_jours_couverts, 0) as nb_jours_couverts,
    coalesce(c.nb_jours_couverts, 0)
        >= dayofyear(make_date(s.annee, 12, 31)) as est_annee_complete
from saison as s
left join couverture as c using (annee)
